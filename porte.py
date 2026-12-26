"""Connexion par page pour un petit site Flask : mot de passe et code TOTP, essais ralentis, appareil reconnu 30 jours.

    porte = Porte(app, chercher, "Nom du site", "chemin/secret.key", hote="site.exemple")
    c = porte.qui()        # dans before_request : le compte connecté, ou None

chercher(identifiant) rend None ou un dict : cle, mdp (argon2, ou SHA-256 avec sel), sel, totp (secret base32, vide = pas de code), et ce que le site veut garder.
Un compte coupé, un mot de passe ou un TOTP changé ferment aussitôt toutes les sessions."""
import base64, hashlib, hmac, html, os, secrets, struct, threading, time
from pathlib import Path
from urllib.parse import quote

from flask import Response, make_response, redirect, request, session
from flask.sessions import SecureCookieSessionInterface
from itsdangerous import BadData, URLSafeTimedSerializer

APPAREIL, SESSION = 30 * 86400, 7 * 86400
FENETRE, ESSAIS = 900, {"compte": 20, "ip": 30, "deux": 5}     # échecs permis en 15 minutes


def code_totp(secret, pas):
    h = hmac.new(base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True), struct.pack(">Q", pas), "sha1").digest(); i = h[-1] & 15
    return f"{(struct.unpack('>I', h[i:i + 4])[0] & 0x7fffffff) % 10**6:06d}"


def pas_du_code(secret, code, t=None):
    """Le pas de 30 s auquel correspond le code (une minute et demie de tolérance), ou None."""
    n = int((time.time() if t is None else t) // 30); code = "".join(code.split())
    return next((p for p in (n, n - 1, n + 1) if hmac.compare_digest(code_totp(secret, p).encode(), code.encode())), None)


def secret_neuf(): return base64.b32encode(secrets.token_bytes(20)).decode()


def hacher(mdp):
    from argon2 import PasswordHasher
    return PasswordHasher().hash(mdp)


def bon_mdp(c, mdp):
    if c.get("sel") in (None, "", "argon2") or c["mdp"].startswith("$argon2"):
        from argon2 import PasswordHasher
        try: return PasswordHasher().verify(c["mdp"], mdp)
        except Exception: return False
    return hmac.compare_digest(hashlib.sha256((c["sel"] + mdp).encode()).hexdigest(), c["mdp"])


PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Connexion · {nom}</title><link rel="icon" href="data:,">
<style>:root{{color-scheme:light dark}}body{{font:16px/1.5 system-ui,sans-serif;max-width:22rem;margin:12vh auto 0;padding:0 16px}}h1{{font:600 1.5rem Georgia,serif}}label{{display:block;margin:14px 0}}input{{font:inherit;width:100%;box-sizing:border-box;padding:9px 10px;min-height:44px}}button{{font:inherit;font-weight:600;padding:9px 18px;min-height:44px}}.ko{{color:light-dark(#ac231b,#f08a81)}}.doux{{opacity:.75;font-size:.9rem}}</style></head>
<body><h1>{nom}</h1>{souci}{aide}<form method="post" action="/connexion"><input type="hidden" name="suite" value="{suite}"><label>{libelle}<input name="identifiant" value="{identifiant}" autocomplete="username" autocapitalize="none" required autofocus></label><label>Mot de passe<input name="mdp" type="password" autocomplete="current-password" required></label>{code}<button>Entrer</button></form></body></html>"""
CODE = """\n<label>Code à 6 chiffres<input name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="16"><span class="doux">Celui de ton application. Vide si cet appareil est déjà reconnu{codes}.</span></label>"""


def cle_de(fichier):
    """Clé secrète d'un fichier, créée au premier lancement, lisible du service seul."""
    f = Path(fichier)
    if not f.exists():
        with open(os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as s: s.write(secrets.token_hex(32))
    return f.read_text()


class Porte:
    def __init__(self, app, chercher, nom, secret, hote="", libelle="Mail ou identifiant", aide="", secours=None, code=True):
        """hote : nom public, ou plusieurs séparés par une espace (cookies « Secure » quand on y passe). secours(cle, code) consomme un code de secours et dit s'il était bon. code=False : aucun compte n'a de code, la page n'en demande pas."""
        self.chercher, self.nom, self.hotes, self.libelle, self.aide, self.secours, self.code = chercher, nom, hote.split(), libelle, aide, secours, code
        self.echecs, self.pas, self.verrou, self.apres = {}, {}, threading.Lock(), "/connexion"      # apres : où mène la déconnexion
        app.secret_key = cle_de(secret); self.signe = URLSafeTimedSerializer(app.secret_key, salt="appareil"); porte = self

        class Cookies(SecureCookieSessionInterface):
            def get_cookie_secure(self, app): return porte.sur()
            def should_set_cookie(self, app, s): return s.modified or super().should_set_cookie(app, s) and "text/html" in request.headers.get("Accept", "")      # une image encore en route ne rouvre pas une session fermée
        app.session_interface = Cookies(); app.config.update(PERMANENT_SESSION_LIFETIME=SESSION, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True)
        app.add_url_rule("/connexion", "connexion", self.connexion, methods=["GET", "POST"]); app.add_url_rule("/deconnexion", "deconnexion", self.deconnexion, methods=["POST"]); app.after_request(self.prive)

    def prive(self, r):
        """Un cache public (Cloudflare garde les images) servirait la réponse à qui n'est pas connecté."""
        if not r.cache_control.no_store: r.cache_control.public = None; r.cache_control.private = True
        return r

    def sur(self): return request.host in self.hotes
    def ip(self): return (request.headers.get("CF-Connecting-IP") if request.remote_addr in ("127.0.0.1", "::1", "<local>", None, "") else None) or request.remote_addr or "?"
    def jeton(self, c): return hashlib.sha256(f"{c['mdp']}|{c.get('totp') or ''}".encode()).hexdigest()[:24]

    def qui(self):
        c = self.chercher(session["c"]) if session.get("c") else None
        return c if c and hmac.compare_digest(session.get("j", ""), self.jeton(c)) else None

    def refuser(self):
        """Réponse à qui n'est pas connecté."""
        if request.method == "GET" and "text/html" in request.headers.get("Accept", ""): return redirect("/connexion?suite=" + quote(request.full_path.rstrip("?")))
        return Response("Connexion requise", 401)

    def cles(self, identifiant): i = identifiant.lower(); return (("deux", f"{i}|{self.ip()}"), ("compte", i), ("ip", self.ip()))

    def bloque(self, identifiant, connu=False):
        with self.verrou:
            t = time.time(); self.echecs = {k: v for k, L in self.echecs.items() if (v := [x for x in L if t - x < FENETRE])}
            return any(len(self.echecs.get(k, ())) >= ESSAIS[k[0]] for k in self.cles(identifiant)[:1 if connu else 3])      # un appareil reconnu n'est pas gêné par les essais des autres

    def connaitre(self, r, c):
        """Ouvre la session et reconnaît l'appareil."""
        session.clear(); session.permanent = True; session.update(c=c["cle"], j=self.jeton(c))
        r.set_cookie("appareil", self.signe.dumps([c["cle"], self.jeton(c)]), max_age=APPAREIL, httponly=True, samesite="Lax", secure=self.sur())
        return r

    def reconnu(self, c):
        try: return self.signe.loads(request.cookies.get("appareil", ""), max_age=APPAREIL) == [c["cle"], self.jeton(c)]
        except BadData: return False

    def second(self, c, code):
        if not c.get("totp") or self.reconnu(c): return True
        p = pas_du_code(c["totp"], code) if code else None
        with self.verrou:
            if p is not None and p > self.pas.get(c["cle"], 0): self.pas[c["cle"]] = p; return True      # un code ne sert qu'une fois
        return bool(code and p is None and self.secours and self.secours(c["cle"], code))

    def noter_echec(self, identifiant):
        with self.verrou:
            for k in self.cles(identifiant): self.echecs.setdefault(k, []).append(time.time())

    def connexion(self):
        suite = request.values.get("suite", "/"); suite = suite if suite[:1] == "/" and suite[:2] not in ("//", "/\\") and "\n" not in suite and "\r" not in suite else "/"
        identifiant, souci, etat = request.form.get("identifiant", "").strip()[:120], "", 200
        if request.method == "POST":
            c = self.chercher(identifiant)
            if self.bloque(identifiant, c and self.reconnu(c)): souci, etat = "Trop d'essais. Attends un quart d'heure.", 429
            else:
                bon = bon_mdp(c or self.leurre(), request.form.get("mdp", "")[:500])
                if c and bon and self.second(c, request.form.get("code", "").strip()[:16]):
                    with self.verrou: self.echecs.pop(self.cles(identifiant)[0], None)
                    return self.connaitre(redirect(suite, 303), c)
                self.noter_echec(identifiant)
                souci, etat = "Identifiant, mot de passe ou code refusé." if self.code else "Identifiant ou mot de passe refusé.", 401
        e = html.escape
        return make_response(PAGE.format(nom=e(self.nom), souci=f'<p class="ko">{e(souci)}</p>' if souci else "", aide=self.aide, code=CODE.format(codes=" ; un code de secours marche aussi" if self.secours else "") if self.code else "", suite=e(suite), identifiant=e(identifiant), libelle=e(self.libelle)), etat)

    def leurre(self):                           # un compte inconnu prend le même temps qu'un compte connu
        if not hasattr(self, "_leurre"): self._leurre = {"mdp": hacher(secrets.token_hex(8))}
        return self._leurre

    def deconnexion(self): session.clear(); return redirect(self.apres, 303)


def hub(base, roles=None):
    """chercher() sur l'auth.db d'un hub, en lecture seule : seuls les comptes actifs, du bon rôle, et qui ont un TOTP."""
    import sqlite3

    def chercher(identifiant):
        con = sqlite3.connect(f"file:{base}?mode=ro", uri=True); con.row_factory = sqlite3.Row
        try: u = con.execute("SELECT * FROM users WHERE username=? AND active=1", (identifiant,)).fetchone()
        finally: con.close()
        if not u or not u["totp_secret"] or (roles and u["role"] not in roles): return None
        return {"cle": u["username"], "mdp": u["password"], "sel": u["salt"], "totp": u["totp_secret"], "role": u["role"], "nom": u["username"]}
    return chercher
