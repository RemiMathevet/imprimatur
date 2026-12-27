"""Connexion par page pour un petit site Flask : mot de passe et code TOTP, essais ralentis, appareil reconnu 30 jours.

    porte = Porte(app, chercher, "Nom du site", "chemin/secret.key", hote="site.exemple", etat="chemin/porte.db")
    c = porte.qui()        # dans before_request : le compte connecté, ou None

etat : le fichier SQLite où vivent les essais ratés et le dernier code servi. Ils survivent alors à un redémarrage et valent pour tous les processus du service. Sans lui, ils restent en mémoire.

chercher(identifiant) rend None ou un dict : cle, mdp (argon2, ou SHA-256 avec sel), sel, totp (secret base32, vide = pas de code), et ce que le site veut garder.
Un compte coupé, un mot de passe ou un TOTP changé ferment aussitôt toutes les sessions."""
import base64, contextlib, hashlib, hmac, html, os, re, secrets, sqlite3, struct, threading, time
from pathlib import Path
from urllib.parse import quote

from flask import Response, make_response, redirect, request, session
from flask.sessions import SecureCookieSessionInterface
from itsdangerous import BadData, URLSafeTimedSerializer

APPAREIL, SESSION = 30 * 86400, 7 * 86400
FENETRE, ESSAIS = 900, {"compte": 20, "ip": 30, "deux": 5}     # échecs permis en 15 minutes
ARGON = threading.BoundedSemaphore(4)       # un argon2 prend 64 Mio : cent à la fois rempliraient la mémoire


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


PAGE = """<!doctype html><html lang="fr"{attributs}><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Connexion · {nom}</title><link rel="icon" href="data:,"><link rel="stylesheet" href="/static/style.css"><link rel="stylesheet" href="/static/themes.css"></head>
<body class="seuil"><h1><svg viewBox="0 0 24 24" width="34" height="34" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10" stroke-width="2"/><path d="M7.5 12.5l3 3 6-7" stroke-width="2.4"/></svg>{nom}</h1>{souci}{aide}<form method="post" action="/connexion"><input type="hidden" name="suite" value="{suite}"><label>{libelle}<input name="identifiant" value="{identifiant}" autocomplete="username" autocapitalize="none" required autofocus></label><label>Mot de passe<input name="mdp" type="password" autocomplete="current-password" required></label>{code}<button>Entrer</button></form></body></html>"""      # habillée par la feuille de l'application, servie sans session
CODE = """\n<label>Code à 6 chiffres<input name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="16"><span class="doux">Celui de ton application. Vide si cet appareil est déjà reconnu{codes}.</span></label>"""


def cle_de(fichier):
    """Clé secrète d'un fichier, créée au premier lancement, lisible du service seul."""
    f = Path(fichier)
    if not f.exists():
        with open(os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as s: s.write(secrets.token_hex(32))
    return f.read_text()


class Porte:
    def __init__(self, app, chercher, nom, secret, hote="", libelle="Mail ou identifiant", aide="", secours=None, code=True, etat=None):
        """hote : nom public, ou plusieurs séparés par une espace (cookies « Secure » quand on y passe). secours(cle, code) consomme un code de secours et dit s'il était bon. code=False : aucun compte n'a de code, la page n'en demande pas. etat : un chemin, ou une fonction qui le rend."""
        self.chercher, self.nom, self.hotes, self.libelle, self.aide, self.secours, self.code = chercher, nom, hote.split(), libelle, aide, secours, code
        self.fichier, self.ouvert, self.verrou, self.apres = etat, (None, None), threading.Lock(), "/connexion"      # apres : où mène la déconnexion
        self.publics = lambda: ()                   # identifiants partagés par tout le monde (démonstration) : pas de limite « par compte », qui fermerait la porte à tous
        self.attributs = lambda: ""                 # attributs de <html> de la page de connexion : l'application y met son habillage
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

    def cles(self, identifiant): i = identifiant.lower(); return (("deux", f"{i}|{self.ip()}"), *([] if i in self.publics() else [("compte", i)]), ("ip", self.ip()))

    @contextlib.contextmanager
    def etat(self):
        """Les essais ratés et le dernier code servi, lus et écrits d'un seul tenant : le verrou pour les fils de ce processus, la transaction SQLite pour les autres processus."""
        f = str((self.fichier() if callable(self.fichier) else self.fichier) or ":memory:"); ici = (os.getpid(), f)
        with self.verrou:
            if self.ouvert[0] != ici:           # premier usage, fichier déplacé, ou processus né d'un fork : une connexion SQLite ne passe pas d'un processus à l'autre
                if f != ":memory:": os.close(os.open(f, os.O_WRONLY | os.O_CREAT, 0o600))      # des identifiants et des adresses : lisible du service seul
                e = sqlite3.connect(f, timeout=10, isolation_level=None, check_same_thread=False)
                e.executescript("CREATE TABLE IF NOT EXISTS echecs(sorte TEXT NOT NULL, cle TEXT NOT NULL, t REAL NOT NULL); CREATE INDEX IF NOT EXISTS echecs_cle ON echecs(sorte, cle); CREATE TABLE IF NOT EXISTS servis(compte TEXT PRIMARY KEY, pas INTEGER NOT NULL)")
                self.ouvert = (ici, e)
            e = self.ouvert[1]; e.execute("BEGIN IMMEDIATE")
            try: yield e
            except BaseException: e.execute("ROLLBACK"); raise
            else: e.execute("COMMIT")

    def bloque(self, identifiant, connu=False, essai=None):
        """essai : l'instant de celui qui se présente, compté s'il passe. Compter et juger d'un seul tenant : cent essais au même instant ne passent pas tous."""
        K = self.cles(identifiant)
        with self.etat() as e:
            e.execute("DELETE FROM echecs WHERE t<=?", (time.time() - FENETRE,))
            non = any(e.execute("SELECT count(*) FROM echecs WHERE sorte=? AND cle=?", k).fetchone()[0] >= ESSAIS[k[0]] for k in K[:1 if connu else 3])      # un appareil reconnu n'est pas gêné par les essais des autres
            if essai and not non: e.executemany("INSERT INTO echecs VALUES(?,?,?)", [(*k, essai) for k in K])
            return non

    def oublier(self):
        """Efface les essais ratés : tout le monde peut réessayer."""
        with self.etat() as e: e.execute("DELETE FROM echecs")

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
        if p is not None:
            with self.etat() as e: return e.execute("INSERT INTO servis VALUES(?,?) ON CONFLICT(compte) DO UPDATE SET pas=excluded.pas WHERE excluded.pas>servis.pas", (c["cle"], p)).rowcount == 1      # un code ne sert qu'une fois, quel que soit le processus qui le reçoit
        return bool(code and self.secours and self.secours(c["cle"], code))

    def noter_echec(self, identifiant):
        K = self.cles(identifiant)
        with self.etat() as e: e.executemany("INSERT INTO echecs VALUES(?,?,?)", [(*k, time.time()) for k in K])

    def connexion(self):
        suite = request.values.get("suite", "/"); suite = suite if re.fullmatch(r"/(?![/\\])[^\x00-\x20\\]*", suite) else "/"      # un chemin d'ici : Werkzeug ôte une tabulation en écrivant l'en-tête, et « /\t/ailleurs » deviendrait « //ailleurs »
        identifiant, souci, etat = request.form.get("identifiant", "").strip()[:120], "", 200
        if request.method == "POST":
            c = self.chercher(identifiant); t = time.time(); qui = c["cle"] if c else identifiant      # compté sous la clé du compte : son adresse ne donne pas une seconde série d'essais
            if self.bloque(qui, c and self.reconnu(c), t): souci, etat = "Trop d'essais. Attends un quart d'heure.", 429
            else:
                with ARGON: bon = bon_mdp(c or self.leurre(), request.form.get("mdp", "")[:500])
                if c and bon and self.second(c, request.form.get("code", "").strip()[:16]):
                    K = self.cles(qui)
                    with self.etat() as e: e.execute("DELETE FROM echecs WHERE sorte=? AND cle=?", K[0]); e.executemany("DELETE FROM echecs WHERE sorte=? AND cle=? AND t=?", [(*k, t) for k in K[1:]])      # la série de cette personne sur cet appareil s'efface ; ailleurs, seul cet essai-ci
                    return self.connaitre(redirect(suite, 303), c)
                souci, etat = "Identifiant, mot de passe ou code refusé." if self.code else "Identifiant ou mot de passe refusé.", 401
        e = html.escape
        return make_response(PAGE.format(attributs=self.attributs(), nom=e(self.nom), souci=f'<p class="ko">{e(souci)}</p>' if souci else "", aide=self.aide, code=CODE.format(codes=" ; un code de secours marche aussi" if self.secours else "") if self.code else "", suite=e(suite), identifiant=e(identifiant), libelle=e(self.libelle)), etat)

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
