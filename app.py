#!/usr/bin/env python3
"""Imprimatur — suivi de thèses et de manuscrits : parties en Markdown, relecture sur le modèle des PR, calendrier à rebours, contrôle des références.

Comptes : HTTP Basic contre l'auth.db d'un hub (lecture seule), échoue FERMÉ. Les rôles (interne, directeur, relecteur) se donnent par projet (table membres).
Figures et tableaux : syntaxe de pandoc-crossref, ![Légende](fig:cle) et « Table: Titre {#tbl:cle} » avant le tableau, appelés par [@fig:cle] ; numérotés tout seuls. Une image ne se remplace pas : une version relue reste ce qu'elle était.
Règles : seul l'interne écrit le texte ; seul un directeur valide ; une validation porte sur UNE version ; les commentaires d'une relecture restent invisibles tant qu'elle n'est pas rendue.
IA : un modèle local lit le guide de la faculté (ia.py) et propose des règles ; un humain retient ou écarte, tout est au journal. Elle n'écrit jamais dans le manuscrit.
Un projet « demo » laisse un compte admin jouer chaque rôle. Aucune donnée patient ici.

    python app.py --auth-db auth.db [--db imprimatur.db] [--port 5103] [--mail-script notify.py --mail-a moi@exemple.fr] [--magos http://127.0.0.1:8200 --modele nom]
    python app.py --semer            # (re)crée la thèse fictive
"""
import argparse, base64, difflib, hashlib, html, io, json, math, os, re, secrets, shutil, sqlite3, subprocess, sys, threading, time, unicodedata, urllib.error, urllib.parse, urllib.request, zipfile
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from flask import Flask, Response, abort, g, redirect, render_template, request, send_file
from markdown_it import MarkdownIt
from markupsafe import Markup, escape
from PIL import Image

import document, ia, importer, planche, sigles

app = Flask(__name__)
app.config.update(MAX_CONTENT_LENGTH=40 << 20, DB=str(Path(__file__).with_name("imprimatur.db")), AUTH_DB=None, HOTE="", MAIL_SCRIPT=None, MAIL_A=None, MAGOS=None, MODELE=None, RACINES=[], VISITES=None, PIXELS=80_000_000)

SCHEMA = """
CREATE TABLE IF NOT EXISTS projets(id INTEGER PRIMARY KEY, titre TEXT NOT NULL, type TEXT, des TEXT, phase2_debut TEXT, limite TEXT NOT NULL, visee TEXT NOT NULL, demo INTEGER DEFAULT 0, forme TEXT NOT NULL DEFAULT '{}', pieces TEXT NOT NULL DEFAULT '{}', permis TEXT, zotero TEXT);
CREATE TABLE IF NOT EXISTS membres(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, nom TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN('interne','directeur','relecteur')), compte TEXT, mail TEXT);
CREATE TABLE IF NOT EXISTS parties(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, ordre INTEGER, titre TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS versions(id INTEGER PRIMARY KEY, partie INTEGER NOT NULL REFERENCES parties, n INTEGER NOT NULL, texte TEXT NOT NULL, par INTEGER REFERENCES membres, quand TEXT NOT NULL, note TEXT, UNIQUE(partie,n));
CREATE TABLE IF NOT EXISTS relectures(id INTEGER PRIMARY KEY, partie INTEGER NOT NULL REFERENCES parties, n INTEGER NOT NULL, relecteur INTEGER NOT NULL REFERENCES membres, demandee TEXT NOT NULL, rendue TEXT, avis TEXT CHECK(avis IN('valide','reprendre','avis')), resume TEXT);
CREATE TABLE IF NOT EXISTS commentaires(id INTEGER PRIMARY KEY, relecture INTEGER NOT NULL REFERENCES relectures, bloc INTEGER NOT NULL, texte TEXT NOT NULL, propose TEXT, etat TEXT NOT NULL DEFAULT 'ouvert' CHECK(etat IN('ouvert','accepté','traité','refusé')));
CREATE TABLE IF NOT EXISTS reponses(id INTEGER PRIMARY KEY, commentaire INTEGER NOT NULL REFERENCES commentaires, par INTEGER NOT NULL REFERENCES membres, texte TEXT NOT NULL, quand TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS refs(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, cle TEXT NOT NULL, csl TEXT NOT NULL, etat TEXT NOT NULL DEFAULT 'à vérifier', detail TEXT, verifie TEXT, zkey TEXT, zabsent INTEGER DEFAULT 0, UNIQUE(projet,cle));
CREATE TABLE IF NOT EXISTS jalons(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, cle TEXT NOT NULL, libelle TEXT NOT NULL, jours INTEGER, fixe TEXT, nature TEXT, source TEXT, fait TEXT, UNIQUE(projet,cle));
CREATE TABLE IF NOT EXISTS mails(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, a TEXT, objet TEXT, corps TEXT, quand TEXT, parti TEXT);
CREATE TABLE IF NOT EXISTS jury(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, nom TEXT NOT NULL, qualite TEXT NOT NULL, role TEXT NOT NULL, mail TEXT);
CREATE TABLE IF NOT EXISTS images(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, cle TEXT NOT NULL, fichier TEXT NOT NULL, largeur INTEGER, hauteur INTEGER, quand TEXT, UNIQUE(projet,cle));
CREATE TABLE IF NOT EXISTS sigles(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, sigle TEXT NOT NULL, sens TEXT, ignore INTEGER DEFAULT 0, UNIQUE(projet,sigle));
CREATE TABLE IF NOT EXISTS taches(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, texte TEXT NOT NULL, fait TEXT);
CREATE TABLE IF NOT EXISTS destinations(id INTEGER PRIMARY KEY, nom TEXT NOT NULL, genre TEXT NOT NULL CHECK(genre IN('dossier','adresse')), cible TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS envois(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, vers TEXT, fichier TEXT, par TEXT, quand TEXT, etat TEXT);
CREATE TABLE IF NOT EXISTS guides(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, nom TEXT, texte TEXT, quand TEXT, etat TEXT, modele TEXT, ecartees INTEGER);
CREATE TABLE IF NOT EXISTS regles(id INTEGER PRIMARY KEY, guide INTEGER NOT NULL REFERENCES guides, genre TEXT, champ TEXT, valeur TEXT, libelle TEXT, jours INTEGER, citation TEXT, etat TEXT NOT NULL DEFAULT 'proposée');
"""
VERSION, AJOUTS = 2, ["projets ADD genre TEXT NOT NULL DEFAULT 'these'", "projets ADD langue TEXT NOT NULL DEFAULT 'fr'", "projets ADD auteurs TEXT", "projets ADD archive TEXT", "projets ADD source TEXT",
                      "images ADD um_px REAL", "images ADD recette TEXT"]
AVIS = {"valide": "validé", "reprendre": "à reprendre", "avis": "simple avis"}
# ponytail: jours restants supposés par état, parties faites l'une après l'autre ; à remplacer par l'estimation de l'interne si l'alerte sonne trop ou trop peu
RESTE = {"à écrire": 30, "en cours": 20, "à reprendre": 14, "en relecture": 14, "à relire": 14, "validée": 0}
ATTENTE_RELECTURE, ATTENTE_INTERNE, PREAVIS, MAILS_JOUR = 14, 30, 14, 10
# Guide du thésard de Besançon (2025) pour les « règle » ; les « conseil » sont des propositions, modifiables dans la page.
JALONS = [("sujet", "Sujet choisi et accepté par le coordonnateur", None, "règle", "avant la fin du 2e semestre validé de la phase 2"),
          ("donnees", "Données figées", 180, "conseil", ""), ("resultats", "Résultats rédigés", 120, "conseil", ""),
          ("jury", "Jury et date arrêtés, deux créneaux de salle réservés", 90, "conseil", ""),
          ("complet", "Manuscrit complet chez le directeur", 60, "conseil", "se coche tout seul"),
          ("valide", "Toutes les parties validées", 42, "conseil", "se coche tout seul"),
          ("salle", "Salle des thèses confirmée", 30, "règle", "au plus tard un mois avant"),
          ("permis", "Pièces du permis d'imprimer envoyées", 28, "règle", "au plus tard 4 semaines avant"),
          ("exemplaires", "Exemplaire remis à chaque membre du jury", 15, "règle", "impérativement 15 jours avant"),
          ("soutenance", "Soutenance", 0, "règle", "avant la fin de la phase 2")]
AUTO = ("complet", "valide")
FORME = {"police": "Times New Roman", "taille": "12", "interligne": "1.5", "marge": "2.5", "justifie": "oui", "pagination": "arabe", "appel": "exposant"}
APPELS = {"exposant": "{}", "(1)": "({})", "[1]": "[{}]"}
PAGINATIONS = {"arabe": "arabic", "romain": "roman", "aucune": ""}
QUALITES, ROLES_JURY = ("PU-PH", "MCU-PH", "Enseignant associé", "Praticien hospitalier", "Chef de clinique", "Autre"), ("président", "directeur de thèse", "membre")
ROLES = {"these": {"interne": "interne", "directeur": "directeur", "relecteur": "relecteur"}, "article": {"interne": "rédaction", "directeur": "cosignataire", "relecteur": "relecture"}}      # cosignataire : peut valider, comme un directeur
MOTS = {"fr": {"f": ("Figure", "figure"), "t": ("Tableau", "tableau"), "et": " et "}, "en": {"f": ("Figure", "Figure"), "t": ("Table", "Table"), "et": " and "}}
PLAN = {"these": ["Introduction", "Matériel et méthodes", "Résultats", "Discussion", "Conclusion", "Résumé"], "article": ["Abstract", "Introduction", "Methods", "Results", "Discussion"]}
JURY_MIN, JURY_TITULAIRES, RESUME_LIGNES = 4, 3, 15       # guide de Besançon ; l'arrêté du 12 avril 2017 demande trois membres


# ---------- base, comptes, droits ----------
def bd():
    if "con" not in g:
        g.con = ouvrir(base())
    return g.con


def base(): return g.get("visite") or app.config["DB"]      # démonstration publique : une base par visite


def ouvrir(chemin):
    con = sqlite3.connect(chemin, timeout=10); con.row_factory = sqlite3.Row; con.execute("PRAGMA foreign_keys=ON")
    if con.execute("PRAGMA user_version").fetchone()[0] < VERSION:
        con.executescript(SCHEMA)
        for a in AJOUTS:
            try: con.execute("ALTER TABLE " + a)
            except sqlite3.OperationalError as e:
                if "duplicate column" not in str(e): raise
        con.execute(f"PRAGMA user_version={VERSION}"); con.commit()
    return con


@app.teardown_appcontext
def _fermer(_):
    if (c := g.pop("con", None)) is not None:
        c.close()


def q(sql, *a): return [dict(r) for r in bd().execute(sql, a)]
def un(sql, *a): return next(iter(q(sql, *a)), None)


def ecrire(sql, *a):
    with bd() as c:
        return c.execute(sql, a).lastrowid


def maintenant(): return datetime.now().isoformat(timespec="seconds")


@lru_cache(maxsize=256)
def _ok(db, user, pw):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    row = con.execute("SELECT password, salt, role FROM users WHERE username=? AND active=1", (user,)).fetchone(); con.close()
    if not row:
        return None
    stored, salt, role = row
    if salt == "argon2" or stored.startswith("$argon2"):
        from argon2 import PasswordHasher
        try:
            return PasswordHasher().verify(stored, pw) and role
        except Exception:
            return None
    return role if hashlib.sha256((salt + pw).encode()).hexdigest() == stored else None


@app.before_request
def _auth():
    a = request.authorization
    role = _ok(app.config["AUTH_DB"], a.username, a.password or "") if a and a.username else None
    if not role:
        return Response("Démonstration publique : identifiant soffoet, mot de passe soffoet" if app.config["VISITES"] else "Authentification requise", 401, {"WWW-Authenticate": 'Basic realm="Imprimatur"'})
    if request.method == "POST":                # HTTP Basic part tout seul : on exige une requête venue du site
        src = urllib.parse.urlparse(request.headers.get("Origin") or request.headers.get("Referer") or "").netloc
        if src not in {request.host, app.config["HOTE"]}:
            abort(403)
    g.compte, g.admin = a.username, role in ("admin", "admin_centre")
    if app.config["VISITES"]: ouvrir_visite()


def ouvrir_visite():
    """Chaque visiteur a sa copie : personne ne voit ce qu'un autre écrit ou envoie. Les plus anciennes s'effacent."""
    R, c = Path(app.config["VISITES"]), request.cookies.get("visite", ""); d = R / c
    if not re.fullmatch(r"[0-9a-f]{32}", c) or not d.is_dir():
        for vieux in sorted((x for x in R.iterdir() if x.is_dir()), key=lambda x: x.stat().st_mtime):
            if len([*R.iterdir()]) < 150 and shutil.disk_usage(R).free > 100 << 20: break
            shutil.rmtree(vieux, ignore_errors=True)
        g.nouvelle = c = secrets.token_hex(16); shutil.copytree(Path(app.config["DB"]).parent, R / c, ignore=lambda *_: [R.name]); d = R / c
    os.utime(d); g.visite = str(d / Path(app.config["DB"]).name)


@app.after_request
def _entetes(r):
    r.headers["Cache-Control"] = "private, no-store"
    r.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'; form-action 'self'"
    r.headers["X-Content-Type-Options"] = "nosniff"
    if g.get("nouvelle"): r.set_cookie("visite", g.nouvelle, samesite="Lax", httponly=True, secure=request.host == app.config["HOTE"])
    return r


def projet(pid, *roles):
    """Projet + rôle de la personne connectée (g.m), 404 si elle n'en est pas ; 403 si son rôle ne convient pas."""
    p = un("SELECT * FROM projets WHERE id=?", pid) or abort(404)
    g.membres = q("SELECT * FROM membres WHERE projet=? ORDER BY id", pid)
    g.m = next((m for m in g.membres if g.compte in (m["compte"] or "").split()), None)
    if p["demo"] and g.admin:
        g.m = next((m for m in g.membres if str(m["id"]) == request.cookies.get("comme")), g.membres[0])
    if not g.m:
        abort(404)
    if roles and g.m["role"] not in roles:
        abort(403)
    if p["archive"] and request.method == "POST" and not request.path.endswith("/archiver"):
        abort(403)
    p["these"] = p["genre"] == "these"; g.p = p
    return p


def partie(pid, paid):
    return un("SELECT * FROM parties WHERE id=? AND projet=?", paid, pid) or abort(404)


def nom(mid): return next((m["nom"] for m in g.membres if m["id"] == mid), "?")


# ---------- texte : paragraphes, différences, citations ----------
md = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")      # une image vient de la base, jamais d'une adresse : LibreOffice irait la chercher
OBJET = re.compile(r"(?:!\[(?P<legende>.*)\]\(fig:(?P<fig>[\w.-]+)\)|(?:Table|Tableau)\s*:\s*(?P<titre>.*?)\s*\{#tbl:(?P<tbl>[\w.-]+)\})", re.S)
CITE = re.compile(r"( ?)\[(@[\w:.-]+(?:\s*;\s*@[\w:.-]+)*)\]")


def propre(t): return re.sub(r"\n{3,}", "\n\n", t.replace("\r\n", "\n").replace("\r", "\n")).strip()


# ponytail: un paragraphe = ce qui sépare deux lignes vides ; une liste aux puces espacées donne donc plusieurs paragraphes
def blocs(t): return [b for b in re.split(r"\n\s*\n", propre(t)) if b.strip()]


def est_objet(k): return k[:4] in ("fig:", "tbl:")
def cles(t, objets=False): return [k for m in CITE.finditer(t) for k in (x.strip()[1:] for x in m[2].split(";")) if est_objet(k) == objets]


def objet(b):
    """(clé, légende) si ce paragraphe est une figure ou le titre d'un tableau, sinon None."""
    m = OBJET.fullmatch(b.strip())
    return m and ((f"fig:{m['fig']}", m["legende"].strip()) if m["fig"] else (f"tbl:{m['tbl']}", m["titre"]))


def numeroter(textes, connues):
    """{clé: n°} dans l'ordre d'apparition : références (style Vancouver), figures et tableaux, trois suites séparées."""
    refs, objets = {}, {}
    for t in textes:
        for k in cles(t):
            if k in connues: refs.setdefault(k, len(refs) + 1)
        for o in filter(None, map(objet, blocs(t))): objets.setdefault(o[0], 1 + sum(k[:4] == o[0][:4] for k in objets))
    return refs | objets


def numeros(pid):
    return numeroter([x["texte"] for x in parties(pid)], {r["cle"] for r in q("SELECT cle FROM refs WHERE projet=?", pid)})


def images(pid):
    if "images" not in g: g.images = {r["cle"]: r for r in q("SELECT * FROM images WHERE projet=?", pid)}
    return g.images


def dossier_images(): return Path(base()).with_name("figures")


def suite(N):
    """1, 2, 3, 5 → « 1–3,5 »."""
    out = []
    for n in N:
        if out and n == out[-1][-1] + 1: out[-1].append(n)
        else: out.append([n])
    return ",".join(f"{x[0]}–{x[-1]}" if len(x) > 2 else ",".join(map(str, x)) for x in out)


def ancre(k): return re.sub(r"\W", "-", k)


def rendre(t, num, largeur=None):
    """HTML du texte. largeur (en pixels) : pour l'export, images incluses dans le document et ramenées à cette largeur d'affichage, sans toucher au fichier."""
    L = MOTS[g.p["langue"]]; appel = (FORME | json.loads(g.p["forme"]))["appel"]

    def cite(m):
        ks = [k.strip()[1:] for k in m[2].split(";")]; bons = sorted(num[k] for k in ks if k in num and not est_objet(k)); O = [f"{L[k[0]][1]}\u00a0{num[k]}" for k in ks if k in num and est_objet(k)]; n = suite(bons)
        return ("" if appel == "exposant" and bons and not O else m[1]) + L["et"].join(O) + ((f'<sup class="cite">{n}</sup>' if appel == "exposant" else APPELS[appel].format(n)) if bons else "") + "".join(f'<span class="ko cite">[{k} : clé inconnue]</span>' for k in ks if k not in num)

    def poser(k, legende):
        lib, h = f'<p class="legende">{f"""<a name="{ancre(k)}"></a>""" if largeur else ""}<b>{L[k[0]][0]} {num.get(k, "?")}.</b> {CITE.sub(cite, md.renderInline(legende)) or "<span class=ko>légende à écrire</span>"}</p>', ""
        if k[0] == "t": return lib
        i = images(g.p["id"]).get(k[4:])
        if not i: return f'<p class="ko">[Image « {escape(k[4:])} » absente : ajoute-la dans Figures]</p>' + lib
        src = f"/p/{g.p['id']}/figure/{k[4:]}" if not largeur else f"data:image/{i['fichier'].rsplit('.')[-1]};base64," + base64.b64encode((dossier_images() / i["fichier"]).read_bytes()).decode()
        return f'<p class="image"><img src="{src}" alt="{escape(legende)}"{f" width={min(largeur, i["largeur"])}" if largeur else ""}></p>' + lib
    out, tas = [], []
    for b in blocs(t) + [None]:
        o = b and objet(b)
        if (o or b is None) and tas: out.append(CITE.sub(cite, md.render("\n\n".join(tas)))); tas = []
        if o: out.append(poser(*o))
        elif b: tas.append(b)
    return Markup("".join(out))


def mots(a, b):
    """Différence mot à mot, en HTML échappé."""
    A, B = (re.findall(r"\s+|\w+|[^\w\s]", x) for x in (a, b)); out = []
    for op, i, j, k, l in difflib.SequenceMatcher(None, A, B, autojunk=False).get_opcodes():
        if op == "equal":
            out.append(escape("".join(A[i:j])))
        else:
            out += [Markup("<del>{}</del>").format("".join(A[i:j]))] * (j > i) + [Markup("<ins>{}</ins>").format("".join(B[k:l]))] * (l > k)
    return Markup("").join(out)


def differences(a, b):
    """[(genre, contenu)] ; genre = égal (nombre de paragraphes), change, ajout, retrait."""
    A, B, out = blocs(a), blocs(b), []
    for op, i, j, k, l in difflib.SequenceMatcher(None, A, B, autojunk=False).get_opcodes():
        if op == "equal":
            out.append(("égal", j - i)); continue
        n = min(j - i, l - k)
        out += [("change", mots(x, y)) for x, y in zip(A[i:i + n], B[k:k + n])] + [("retrait", x) for x in A[i + n:j]] + [("ajout", y) for y in B[k + n:l]]
    return out


def places(a, b):
    """{indice d'un paragraphe de a: indice du même paragraphe, intact, dans b}."""
    return {m.a + d: m.b + d for m in difflib.SequenceMatcher(None, blocs(a), blocs(b), autojunk=False).get_matching_blocks() for d in range(m.size)}


# ---------- état des parties : qui a la main, depuis quand ----------
def parties(pid):
    if (vu := g.get("parties")) and vu[0] == pid:
        return vu[1]
    out = q("SELECT * FROM parties WHERE projet=? ORDER BY ordre", pid)
    interne = next((m["id"] for m in g.membres if m["role"] == "interne"), None); directeurs = {m["id"] for m in g.membres if m["role"] == "directeur"}
    for pa in out:
        v = un("SELECT * FROM versions WHERE partie=? ORDER BY n DESC LIMIT 1", pa["id"]) or {"n": 0, "texte": "", "quand": None}
        R = q("SELECT * FROM relectures WHERE partie=? ORDER BY id", pa["id"]); attente = [r for r in R if not r["rendue"]]
        avis = [r for r in R if r["rendue"] and r["relecteur"] in directeurs and r["avis"] != "avis"]
        dernier = max(avis, key=lambda r: r["rendue"], default=None)
        etat, main, depuis = "en cours", interne, v["quand"]
        if not v["texte"]:
            etat = "à écrire"
        elif attente:
            etat, main, depuis = "en relecture", attente[0]["relecteur"], attente[0]["demandee"]
        elif dernier and dernier["avis"] == "valide":
            etat, main, depuis = ("validée", None, dernier["rendue"]) if dernier["n"] == v["n"] else ("à relire", interne, v["quand"])
        elif dernier and dernier["n"] == v["n"]:
            etat, depuis = "à reprendre", dernier["rendue"]
        pa.update(n=v["n"], texte=v["texte"], quand=v["quand"], etat=etat, main=main, depuis=depuis, relectures=R, attente=attente,
                  ouverts=un("SELECT count(*) c FROM commentaires c JOIN relectures r ON r.id=c.relecture WHERE r.partie=? AND r.rendue IS NOT NULL AND c.etat='ouvert'", pa["id"])["c"],
                  au_directeur=any(r["relecteur"] in directeurs for r in R), mots=len(re.findall(r"\w+", v["texte"])))
    g.parties = (pid, out)
    return out


# ---------- calendrier et alertes ----------
def jour(s): return date.fromisoformat(s[:10])


def ouvre(d):
    while d.weekday() > 4:
        d -= timedelta(1)
    return d


def calendrier(p):
    if p["genre"] != "these": return []
    P, limite, visee, out = parties(p["id"]), ouvre(jour(p["limite"])), jour(p["visee"]), []
    auto = {"complet": all(x["texte"] and x["au_directeur"] for x in P), "valide": all(x["etat"] == "validée" for x in P)}
    for j in q("SELECT * FROM jalons WHERE projet=? ORDER BY fixe IS NULL, jours DESC", p["id"]):
        j["vise"], j["tard"] = (jour(j["fixe"]),) * 2 if j["fixe"] else (visee - timedelta(j["jours"]), limite - timedelta(j["jours"]))
        j["auto"] = j["cle"] in AUTO; j["ok"] = auto[j["cle"]] if j["auto"] else bool(j["fait"]); j["dans"] = (j["vise"] - date.today()).days
        out.append(j)
    return out


def marge(p, J):
    """Jours libres une fois le travail restant fait : (pour la date visée, pour la date limite, travail restant)."""
    r = sum(RESTE[x["etat"]] for x in parties(p["id"])); v = next(j for j in J if j["cle"] == "valide"); t = date.today()
    return (v["vise"] - t).days - r, (v["tard"] - t).days - r, r


def jj(n): return f"{n} jour{'s' if n > 1 else ''}"


def alertes(p):
    A, J, url = [], calendrier(p), f"/p/{p['id']}"
    if J and jour(p["visee"]) > ouvre(jour(p["limite"])):
        A.append(("ko", "La date visée dépasse la date limite.", url + "/calendrier"))
    mv, ml, r = marge(p, J) if J else (0, 0, 0)
    if ml < 0:
        A.append(("ko", f"Il reste environ {jj(r)} de travail : même la date limite ne tient plus ({jj(-ml)} de trop).", url + "/calendrier"))
    elif mv < 0:
        A.append(("ko", f"Il reste environ {jj(r)} de travail : la date visée ne tient plus ({jj(-mv)} de trop). La date limite tient encore.", url + "/calendrier"))
    for j in J:
        if not j["ok"] and j["dans"] < 0:
            A.append(("ko" if j["nature"] == "règle" else "att", f"{j['libelle']} : prévu il y a {jj(-j['dans'])}.", url + "/calendrier"))
        elif not j["ok"] and j["dans"] <= PREAVIS:
            A.append(("att", f"{j['libelle']} : " + (f"dans {jj(j['dans'])}." if j["dans"] else "aujourd'hui."), url + "/calendrier"))
    for x in parties(p["id"]):
        lien = f"{url}/partie/{x['id']}"
        for a in x["attente"]:
            if (d := (date.today() - jour(a["demandee"])).days) > ATTENTE_RELECTURE:
                A.append(("att", f"{x['titre']} : relecture attendue de {nom(a['relecteur'])} depuis {jj(d)}.", lien))
        if not p["source"] and x["etat"] in ("en cours", "à reprendre", "à relire") and (d := (date.today() - jour(max(x["quand"], x["depuis"]))).days) > ATTENTE_INTERNE:
            A.append(("att", f"{x['titre']} : pas de nouvelle version depuis {jj(d)}.", lien))
    citees = {k for x in parties(p["id"]) for k in cles(x["texte"])}
    for ref in q("SELECT cle, etat FROM refs WHERE projet=? AND etat IN('rétractée','introuvable')", p["id"]):
        if ref["cle"] in citees:
            A.append(("ko", f"Référence {ref['etat']} citée : {ref['cle']}.", url + "/references"))
    return sorted(A, key=lambda a: a[0] != "ko")


def conseils_date(d):
    out = []
    if d.weekday() > 4: out.append("C'est un week-end.")
    if (d.month, d.day) >= (12, 18) or (d.month, d.day) <= (1, 4) or (7, 10) <= (d.month, d.day) <= (8, 31):
        out.append("La salle des thèses n'est pas disponible pendant les vacances de Noël et la fermeture d'été : vérifie les dates.")
    if d.month in (6, 9, 10): out.append("Juin, septembre et octobre sont les mois les plus chargés, selon la faculté de Lille.")
    return out


# ---------- mails ----------
def mail(p, a, objet, corps, lien):
    """Journal dans la base ; envoi réel seulement vers MAIL_A (maquette), sans pièce jointe, MAILS_JOUR par jour au plus."""
    corps = f"{corps}\n\n{'https://' + app.config['HOTE'] + lien if app.config['HOTE'] else lien}"
    deja = un("SELECT count(*) c FROM mails WHERE quand>=? AND parti LIKE 'envoyé%'", date.today().isoformat())["c"]
    actif = app.config["MAIL_SCRIPT"] and app.config["MAIL_A"]
    parti = "envoi en cours" if actif and deja < MAILS_JOUR else "non envoyé : plafond du jour atteint" if actif else "non envoyé : envoi coupé"
    i = ecrire("INSERT INTO mails(projet,a,objet,corps,quand,parti) VALUES(?,?,?,?,?,?)", p["id"], a["nom"], objet, corps, maintenant(), parti)
    if parti == "envoi en cours":
        threading.Thread(target=_envoyer, args=(base(), i, f"[Imprimatur, maquette] {objet}", f"Maquette : ce mail irait à {a['nom']} ({a['role']}).\n\n{corps}"), daemon=True).start()


def _envoyer(db, i, objet, corps):
    try:
        subprocess.run([sys.executable, app.config["MAIL_SCRIPT"], "--subject", objet, "--body", "-", "--to", app.config["MAIL_A"]], input=corps, text=True, check=True, capture_output=True, timeout=60)
        etat = "envoyé"
    except Exception as e:                      # jamais le détail : il peut contenir l'adresse ou un identifiant
        etat = f"échec de l'envoi ({type(e).__name__})"
    con = ouvrir(db)
    with con:
        con.execute("UPDATE mails SET parti=? WHERE id=?", (etat, i))
    con.close()


# ---------- références ----------
def simple(s): return re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKD", html.unescape(re.sub(r"<[^>]+>", "", s or ""))).encode("ascii", "ignore").decode().lower()).strip()
def annee(c): return str(((c.get("issued") or {}).get("date-parts") or [[""]])[0][0] or "")
def auteur(c): a = (c.get("author") or [{}])[0]; return a.get("family") or a.get("literal") or a.get("name") or ""
def titre(c): t = c.get("title") or ""; return html.unescape(t[0] if isinstance(t, list) and t else t or "")


def initiales(p): return "".join(m if m.isupper() and len(m) < 4 else m[0] for m in re.sub(r"[^\w\s-]", "", p).replace("-", " ").split())      # « Claude Jean » et « CJ » → CJ


def vancouver(c):
    if c.get("imprime"): return re.sub(r"\*", "", c["imprime"])      # référence importée : son texte ne change pas
    A = [(a.get("family") or a.get("literal") or a.get("name") or "") + (" " + initiales(a["given"]) if a.get("given") else "") for a in c.get("author") or []]
    j = c.get("container-title") or ""; j = html.unescape(j[0] if isinstance(j, list) and j else j or ""); vol = str(c.get("volume") or "") + (f"({c['issue']})" if c.get("issue") else "")
    fin = f"{annee(c)}" + (f";{vol}" if vol else "") + (f":{c['page']}" if c.get("page") else "")
    return " ".join(x.rstrip(".") + "." for x in (", ".join(A[:6]) + (", et al" if len(A) > 6 else ""), titre(c), j, fin) if x.strip())


def lire_json(url):
    """(code HTTP ou None si pas de réponse, contenu)."""
    for essai in (0, 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "imprimatur/0.1"}), timeout=20) as r:
                return 200, json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 429 or essai:
                return e.code, None
            time.sleep(5)
        except Exception:
            return None, None


ZOTERO = "https://api.zotero.org"


def zotero_lire(z, lire=None):
    """[(clé Zotero, clé de citation ou None, CSL)] de toute la bibliothèque ou collection. Lecture seule."""
    def web(u):
        with urllib.request.urlopen(urllib.request.Request(ZOTERO + u, headers={"Zotero-API-Version": "3", "User-Agent": "imprimatur/0.1"} | ({"Zotero-API-Key": z["cle"]} if z.get("cle") else {})), timeout=25) as r:
            return json.load(r), int(r.headers.get("Total-Results") or 0)
    base, out, debut, total = f"/{z['type']}/{z['id']}" + (f"/collections/{z['collection']}" if z.get("collection") else ""), [], 0, 1
    while debut < min(total, 3000):             # ponytail: tout relire à chaque synchro ; passer à ?since=version au-delà de quelques milliers
        X, total = (lire or web)(f"{base}/items/top?include=csljson,data&limit=100&start={debut}"); debut += 100
        for x in X:
            d = x.get("data") or {}
            if x.get("csljson") and d.get("itemType") not in ("attachment", "note", "annotation") and titre(x["csljson"]):
                m = re.search(r"^Citation Key:\s*(\S+)", d.get("extra") or "", re.M | re.I); out.append((x["key"], d.get("citationKey") or (m and m[1]), x["csljson"]))
    return out


def zotero_fusion(con, pid, X):
    """Ajoute et met à jour, ne supprime JAMAIS : une référence peut être citée. La clé de citation d'une référence connue ne bouge pas."""
    R = [dict(r) for r in con.execute("SELECT * FROM refs WHERE projet=?", (pid,))]; bilan = {"ajoutées": 0, "mises à jour": 0, "inchangées": 0, "absentes de Zotero": 0}; vus, prises = set(), {r["cle"] for r in R}
    for r in R: r["c"] = json.loads(r["csl"])
    signe = lambda c: ((c.get("DOI") or "").lower(), simple(titre(c)) + annee(c))
    with con:
        for zkey, cle, c in X:
            c = {k: v for k, v in c.items() if k != "id"}; doi, ti = signe(c); libres = [r for r in R if r["id"] not in vus]
            r = next((r for r in libres if r["zkey"] == zkey), None) or next((r for r in libres if not r["zkey"] and ((doi and signe(r["c"])[0] == doi) or signe(r["c"])[1] == ti)), None)
            if not r:
                k = cle_libre(c | {"id": cle or ""}, prises); prises.add(k); con.execute("INSERT INTO refs(projet,cle,csl,zkey) VALUES(?,?,?,?)", (pid, k, json.dumps(c, ensure_ascii=False), zkey)); bilan["ajoutées"] += 1; continue
            vus.add(r["id"]); change = {k: v for k, v in r["c"].items() if k != "id"} != c
            if change: con.execute("UPDATE refs SET csl=?, etat='à vérifier', detail=NULL WHERE id=?", (json.dumps(c, ensure_ascii=False), r["id"]))
            con.execute("UPDATE refs SET zkey=?, zabsent=0 WHERE id=?", (zkey, r["id"])); bilan["mises à jour" if change else "inchangées"] += 1
        for r in R:
            if r["zkey"] and r["id"] not in vus: con.execute("UPDATE refs SET zabsent=1 WHERE id=?", (r["id"],)); bilan["absentes de Zotero"] += 1
    return bilan


def controler(c, lire=lire_json):
    """(état, détail) d'une référence CSL. Seul le DOI part vers Crossref et doi.org. Une panne n'est JAMAIS « introuvable »."""
    doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", (c.get("DOI") or "").strip(), flags=re.I)
    if not doi:
        return "sans DOI", "à vérifier à la main"
    u = urllib.parse.quote(doi, safe=""); code, r = lire("https://api.crossref.org/works/" + u)
    if code == 404:
        code2, h = lire("https://doi.org/api/handles/" + u)
        if code2 == 404: return "introuvable", "ce DOI n'existe pas"
        return "à vérifier", "DOI valide, mais hors de Crossref : à vérifier à la main" if code2 == 200 else "doi.org ne répond pas, à relancer"
    if code != 200:
        return "à vérifier", "Crossref ne répond pas ou limite les demandes, à relancer"
    m = r["message"]; maj = {x.get("type", "") for x in m.get("updated-by") or []}; T = titre(m)
    if any("retract" in x or "withdraw" in x for x in maj) or re.match(r"\W*(retracted|withdrawn)\b", T, re.I):
        return "rétractée", "signalée rétractée par Crossref"
    ans = {str(d[0][0]) for k in ("issued", "published-print", "published-online") if (d := (m.get(k) or {}).get("date-parts")) and d[0][0]}; E = []
    if difflib.SequenceMatcher(None, simple(titre(c)), simple(T)).ratio() < .85: E.append(f"titre chez Crossref : « {T} »")
    if ans and annee(c) not in ans: E.append(f"année {annee(c) or 'absente'}, Crossref dit {' ou '.join(sorted(ans))}")
    if auteur(m) and simple(auteur(c)) != simple(auteur(m)): E.append(f"premier auteur {auteur(c) or 'absent'}, Crossref dit {auteur(m)}")
    note = "une correction ou une mise en garde a été publiée" if maj else ""
    return ("écart", " ; ".join(E + [note] * bool(note))) if E else ("concordante", note)


EN_COURS = set()


def verifier(db, pid):
    try:
        con = ouvrir(db)
        for r in con.execute("SELECT * FROM refs WHERE projet=? ORDER BY id", (pid,)).fetchall():
            etat, detail = controler(json.loads(r["csl"]))
            with con:
                con.execute("UPDATE refs SET etat=?, detail=?, verifie=? WHERE id=? AND csl=?", (etat, detail, maintenant(), r["id"], r["csl"]))
            time.sleep(1)                       # Crossref limite les demandes rapprochées
        con.close()
    finally:
        EN_COURS.discard(pid)


def cle_libre(c, prises):
    k = c.get("id") or c.get("citation-key") or ""; k = c.get("citation-key") or k
    if not re.fullmatch(r"[\w:.-]+", str(k)) or str(k).isdigit():
        k = (re.sub(r"\W", "", simple(auteur(c))) or "ref") + annee(c)
    base, i = str(k), 0
    while k in prises:
        i += 1; k = f"{base}{chr(96 + i)}" if i < 27 else f"{base}-{i}"
    return str(k)


# ---------- pages ----------
@app.template_filter("fr")
def fr(d, an=True):
    if not d: return ""
    d = jour(d) if isinstance(d, str) else d
    return f"{'1er' if d.day == 1 else d.day} {'janv. févr. mars avril mai juin juill. août sept. oct. nov. déc.'.split()[d.month - 1]}" + (f" {d.year}" if an else "")


@app.template_filter("il_y_a")
def il_y_a(s):
    n = (date.today() - jour(s)).days
    return "aujourd'hui" if n <= 0 else "hier" if n == 1 else f"il y a {n} jours"


app.jinja_env.globals.update(VISITES=lambda: bool(app.config["VISITES"]), ROLES_=ROLES, APPELS=APPELS, nom=nom, AVIS=AVIS, jj=jj, g=g, PAGINATIONS=PAGINATIONS)


def page(gabarit, onglet="manuscrit", code=200, **k): return render_template(gabarit, p=g.p, onglet=onglet, m=g.m, **k), code
def champ(n): return request.form.get(n, "").strip()


def mes_projets(): return [p for p in q("SELECT * FROM projets ORDER BY demo, id") if (p["demo"] and g.admin) or any(g.compte in (m["compte"] or "").split() for m in q("SELECT compte FROM membres WHERE projet=?", p["id"]))]


@app.route("/")
def accueil():
    P = [p for p in mes_projets() if not p["archive"]]
    for p in P:
        projet(p["id"]); p["parties"], p["alertes"] = parties(p["id"]), alertes(p); p["suivant"] = next((j for j in calendrier(p) if not j["ok"]), None); p["reste"] = un("SELECT count(*) c FROM taches WHERE projet=? AND fait IS NULL", p["id"])["c"]
    return render_template("accueil.html", P=P, p=None, m=None)


@app.route("/p/<int:pid>")
def manuscrit(pid):
    p = projet(pid); J = calendrier(p)
    return page("projet.html", P=parties(pid), A=alertes(p), suivant=next((j for j in J if not j["ok"]), None), marge=marge(p, J) if J else None, T=q("SELECT * FROM taches WHERE projet=? ORDER BY fait IS NOT NULL, id", pid))


@app.post("/p/<int:pid>/comme")
def comme(pid):
    p = projet(pid)
    if not (p["demo"] and g.admin and champ("membre") in {str(m["id"]) for m in g.membres}):
        abort(403)
    r = redirect(f"/p/{pid}"); r.set_cookie("comme", champ("membre"), samesite="Lax", httponly=True, secure=request.host == app.config["HOTE"])
    return r


def fils(paid, texte):
    """Commentaires rendus, rangés sous leur paragraphe dans le texte actuel ; clé None = paragraphe modifié depuis."""
    out = {}
    for c in q("""SELECT c.*, r.n, r.relecteur, r.rendue, v.texte vt FROM commentaires c JOIN relectures r ON r.id=c.relecture JOIN versions v ON v.partie=r.partie AND v.n=r.n
                  WHERE r.partie=? AND r.rendue IS NOT NULL ORDER BY c.id""", paid):
        c["origine"] = blocs(c["vt"])[c["bloc"]]; c["reponses"] = q("SELECT * FROM reponses WHERE commentaire=? ORDER BY id", c["id"])
        c["diff"] = mots(c["origine"], c["propose"]) if c["propose"] else None
        ou = places(c.pop("vt"), texte).get(c["bloc"]); c["applicable"] = ou is not None
        if ou is not None or c["etat"] == "ouvert":
            out.setdefault(ou, []).append(c)
    return out


@app.route("/p/<int:pid>/partie/<int:paid>")
def voir_partie(pid, paid):
    projet(pid); partie(pid, paid); pa = next(x for x in parties(pid) if x["id"] == paid); num = numeros(pid)
    mienne = next((r for r in pa["attente"] if r["relecteur"] == g.m["id"]), None)
    return page("partie.html", pa=pa, B=[rendre(b, num) for b in blocs(pa["texte"])], F=fils(paid, pa["texte"]), mienne=mienne,
                V=q("SELECT * FROM versions WHERE partie=? ORDER BY n DESC", paid), relecteurs=[m for m in g.membres if m["role"] != "interne" and m["id"] not in {r["relecteur"] for r in pa["attente"]}])


@app.route("/p/<int:pid>/partie/<int:paid>/ecrire", methods=["GET", "POST"])
def ecrire_partie(pid, paid):
    projet(pid, "interne"); partie(pid, paid); pa = next(x for x in parties(pid) if x["id"] == paid); refs = dict(refs=[r["cle"] for r in q("SELECT cle FROM refs WHERE projet=? ORDER BY cle", pid)], objets=list({f["cle"]: f for f in figures_de(pid)}.values()), images=sorted(images(pid)))
    if request.method == "GET":
        return page("ecrire.html", pa=pa, texte=pa["texte"], base=pa["n"], refs=refs, conflit=False)
    texte = propre(request.form.get("texte", ""))
    if texte != pa["texte"]:
        conflit = champ("base") != str(pa["n"])
        if not conflit:
            try:
                ecrire("INSERT INTO versions(partie,n,texte,par,quand,note) VALUES(?,?,?,?,?,?)", paid, pa["n"] + 1, texte, g.m["id"], maintenant(), champ("note"))
            except sqlite3.IntegrityError:      # deux enregistrements au même instant
                conflit = True
        if conflit:
            return page("ecrire.html", pa=pa, texte=texte, base=pa["n"], refs=refs, conflit=True, code=409)
    return redirect(f"/p/{pid}/partie/{paid}?enregistre={paid}")


@app.post("/p/<int:pid>/apercu")
def apercu(pid):
    projet(pid); t = propre(request.form.get("texte", "")); paid = request.form.get("partie", 0, int)      # numéros du manuscrit entier, avec ce texte à la place de l'ancien
    return str(rendre(t, numeroter([t if x["id"] == paid else x["texte"] for x in parties(pid)], {r["cle"] for r in q("SELECT cle FROM refs WHERE projet=?", pid)})))


@app.route("/p/<int:pid>/partie/<int:paid>/diff")
def diff(pid, paid):
    projet(pid); pa = partie(pid, paid); V = {v["n"]: v for v in q("SELECT * FROM versions WHERE partie=? ORDER BY n", paid)}
    a, b = request.args.get("de", 0, int), request.args.get("a", max(V, default=0), int)
    if b not in V or (a and a not in V): abort(404)
    return page("diff.html", pa=pa, a=a, b=b, D=differences(V[a]["texte"] if a else "", V[b]["texte"]))


# --- relectures
@app.post("/p/<int:pid>/partie/<int:paid>/relecture")
def demander(pid, paid):
    """L'interne demande une relecture ; un directeur ou un relecteur peut aussi en ouvrir une de lui-même. La version courante est figée."""
    p = projet(pid); pa0 = partie(pid, paid); pa = next(x for x in parties(pid) if x["id"] == paid)
    qui = next((m for m in g.membres if m["role"] != "interne" and str(m["id"]) == champ("relecteur")), None) if g.m["role"] == "interne" else g.m
    if not qui or not pa["n"]: abort(400)
    r = next((r["id"] for r in pa["attente"] if r["relecteur"] == qui["id"]), None)
    if not r:
        r = ecrire("INSERT INTO relectures(partie,n,relecteur,demandee) VALUES(?,?,?,?)", paid, pa["n"], qui["id"], maintenant())
        if g.m["role"] == "interne":
            mail(p, qui, f"Relecture demandée : {pa0['titre']}", f"{g.m['nom']} te demande de relire « {pa0['titre']} », version {pa['n']}.", f"/p/{pid}/relecture/{r}")
    return redirect(f"/p/{pid}/partie/{paid}" if g.m["role"] == "interne" else f"/p/{pid}/relecture/{r}")


def ma_relecture(pid, rid):
    p = projet(pid, "directeur", "relecteur")
    r = un("SELECT r.*, pa.titre, v.texte FROM relectures r JOIN parties pa ON pa.id=r.partie JOIN versions v ON v.partie=r.partie AND v.n=r.n WHERE r.id=? AND pa.projet=? AND r.relecteur=?", rid, pid, g.m["id"]) or abort(404)
    return p, r


@app.route("/p/<int:pid>/relecture/<int:rid>")
def relire(pid, rid):
    p, r = ma_relecture(pid, rid)
    if r["rendue"]: return redirect(f"/p/{pid}/partie/{r['partie']}")
    num, B = numeros(pid), blocs(r["texte"]); C = q("SELECT * FROM commentaires WHERE relecture=? ORDER BY id", rid)
    for c in C: c["diff"] = mots(B[c["bloc"]], c["propose"]) if c["propose"] else None
    avant = un("SELECT r.n, v.texte FROM relectures r JOIN versions v ON v.partie=r.partie AND v.n=r.n WHERE r.partie=? AND r.relecteur=? AND r.rendue IS NOT NULL ORDER BY r.rendue DESC, r.id DESC LIMIT 1", r["partie"], g.m["id"])
    intacts = set(places(avant["texte"], r["texte"]).values()) if avant else set()
    return page("relire.html", r=r, C=C, avant=avant, B=[dict(i=i, src=b, html=rendre(b, num), neuf=bool(avant) and i not in intacts, C=[c for c in C if c["bloc"] == i]) for i, b in enumerate(B)])


@app.post("/p/<int:pid>/relecture/<int:rid>/commenter")
def commenter(pid, rid):
    _, r = ma_relecture(pid, rid); B = blocs(r["texte"]); i = request.form.get("bloc", -1, int)
    if r["rendue"] or not 0 <= i < len(B): abort(400)
    propose = propre(request.form.get("propose", "")); propose = None if not propose or propose == B[i] else propose; texte = champ("texte") or ("Correction proposée." if propose else "")
    if texte: ecrire("INSERT INTO commentaires(relecture,bloc,texte,propose) VALUES(?,?,?,?)", rid, i, texte, propose)
    return redirect(f"/p/{pid}/relecture/{rid}#b{i}")


@app.post("/p/<int:pid>/relecture/<int:rid>/retirer/<int:cid>")
def retirer(pid, rid, cid):
    _, r = ma_relecture(pid, rid)
    if r["rendue"]: abort(400)
    ecrire("DELETE FROM commentaires WHERE id=? AND relecture=?", cid, rid)
    return redirect(f"/p/{pid}/relecture/{rid}")


@app.post("/p/<int:pid>/relecture/<int:rid>/rendre")
def rendre_relecture(pid, rid):
    p, r = ma_relecture(pid, rid); avis = champ("avis"); C = q("SELECT * FROM commentaires WHERE relecture=?", rid)
    if r["rendue"] or avis not in AVIS or (avis == "valide" and g.m["role"] != "directeur"): abort(400)
    ecrire("UPDATE relectures SET rendue=?, avis=?, resume=? WHERE id=? AND rendue IS NULL", maintenant(), avis, champ("resume"), rid)
    for i in (m for m in g.membres if m["role"] == "interne"):
        n = len(C); s = "s" if n > 1 else ""
        mail(p, i, f"{r['titre']} : {AVIS[avis]}", f"{g.m['nom']} a relu « {r['titre']} », version {r['n']}.\nAvis : {AVIS[avis]}. {n or 'Aucun'} commentaire{s}, dont {sum(bool(c['propose']) for c in C)} avec correction proposée."
             + (f"\n\n« {champ('resume')} »" if champ("resume") else ""), f"/p/{pid}/partie/{r['partie']}")
    return redirect(f"/p/{pid}/partie/{r['partie']}")


@app.post("/p/<int:pid>/commentaire/<int:cid>")
def repondre(pid, cid):
    projet(pid); c = un("""SELECT c.*, r.partie, r.n, r.relecteur, v.texte vt FROM commentaires c JOIN relectures r ON r.id=c.relecture JOIN parties pa ON pa.id=r.partie
                           JOIN versions v ON v.partie=r.partie AND v.n=r.n WHERE c.id=? AND pa.projet=? AND r.rendue IS NOT NULL""", cid, pid) or abort(404)
    acte, texte = champ("acte"), champ("texte"); pa = next(x for x in parties(pid) if x["id"] == c["partie"])
    if acte in ("accepter", "traiter", "refuser"):
        if g.m["role"] != "interne" or c["etat"] != "ouvert": abort(403)
        if acte == "refuser" and not texte: return redirect(f"/p/{pid}/partie/{pa['id']}?motif={cid}#c{cid}")
        if acte == "accepter":
            ou = places(c["vt"], pa["texte"]).get(c["bloc"])
            if not c["propose"] or ou is None: abort(409)
            B = blocs(pa["texte"]); B[ou] = c["propose"]
            ecrire("INSERT INTO versions(partie,n,texte,par,quand,note) VALUES(?,?,?,?,?,?)", pa["id"], pa["n"] + 1, "\n\n".join(B), g.m["id"], maintenant(), f"correction de {nom(c['relecteur'])} acceptée")
        ecrire("UPDATE commentaires SET etat=? WHERE id=?", {"accepter": "accepté", "traiter": "traité", "refuser": "refusé"}[acte], cid)
    if texte: ecrire("INSERT INTO reponses(commentaire,par,texte,quand) VALUES(?,?,?,?)", cid, g.m["id"], texte, maintenant())
    return redirect(f"/p/{pid}/partie/{pa['id']}#c{cid}")


# --- calendrier
@app.route("/p/<int:pid>/calendrier")
def voir_calendrier(pid):
    p = projet(pid); p["these"] or abort(404); J = calendrier(p)
    return page("calendrier.html", "calendrier", J=J, marge=marge(p, J), RESTE=RESTE, P=parties(pid), limite=ouvre(jour(p["limite"])), conseils=conseils_date(jour(p["visee"])), A=alertes(p))


@app.post("/p/<int:pid>/calendrier")
def regler(pid):
    p = projet(pid, "interne", "directeur"); acte = champ("acte")
    try:
        if acte == "dates":
            ecrire("UPDATE projets SET visee=?, limite=? WHERE id=?", jour(champ("visee")).isoformat(), jour(champ("limite")).isoformat(), pid)
        elif acte in ("fait", "defait"):
            ecrire("UPDATE jalons SET fait=? WHERE id=? AND projet=?", maintenant() if acte == "fait" else None, int(champ("jalon")), pid)
        elif acte == "delais":
            for j in calendrier(p):
                if j["jours"] is not None and j["cle"] != "soutenance":
                    ecrire("UPDATE jalons SET jours=? WHERE id=? AND projet=?", min(max(int(champ(f"j{j['id']}")), 0), 1500), j["id"], pid)
        elif acte == "mail":
            A = alertes(p); J = calendrier(p); s = next((j for j in J if not j["ok"]), None)
            mail(p, next(m for m in g.membres if m["role"] == "interne"), "Point d'étape", (f"Prochaine échéance : {s['libelle']}, le {fr(s['vise'])}.\n\n" if s else "") + ("À surveiller :\n" + "\n".join("- " + a[1] for a in A) if A else "Rien à signaler."), f"/p/{pid}/calendrier")
        else: abort(400)
    except ValueError:
        abort(400)
    return redirect(f"/p/{pid}/calendrier")


# --- références
@app.route("/p/<int:pid>/references")
def references(pid):
    projet(pid); num = numeros(pid); R = q("SELECT * FROM refs WHERE projet=?", pid); connues = {r["cle"] for r in R}
    for r in R: c = json.loads(r["csl"]); r.update(num=num.get(r["cle"]), texte=vancouver(c), doi=c.get("DOI"))
    z = {k: v for k, v in json.loads(g.p["zotero"] or "{}").items() if k != "cle"} | {"a_cle": bool(json.loads(g.p["zotero"] or "{}").get("cle"))}     # la clé ne ressort jamais
    return page("references.html", "references", z=z, R=sorted(R, key=lambda r: (r["num"] is None, r["num"] or 0, r["cle"])), encours=pid in EN_COURS,
                orphelines=sorted({(k, x["titre"], x["id"]) for x in parties(pid) for k in cles(x["texte"]) if k not in connues}), souci=request.args.get("souci"))


@app.post("/p/<int:pid>/references")
def regler_refs(pid):
    projet(pid); acte = champ("acte"); ici = f"/p/{pid}/references"
    if app.config["VISITES"] and acte in ("verifier", "synchro", "doi"): abort(403)      # la démonstration n'a pas accès à internet
    if acte == "verifier":
        if pid not in EN_COURS:
            EN_COURS.add(pid); threading.Thread(target=verifier, args=(base(), pid), daemon=True).start()
        return redirect(ici)
    if g.m["role"] != "interne": abort(403)
    if acte == "synchro":
        z = json.loads(g.p["zotero"] or "{}")
        if champ("id"):
            z = {"type": champ("type"), "id": champ("id"), "collection": champ("collection"), "cle": champ("cle") or (z.get("cle") if z.get("id") == champ("id") else "")}
            if z["type"] not in ("users", "groups") or not re.fullmatch(r"\d{1,12}", z["id"]) or not re.fullmatch(r"([A-Z0-9]{8})?", z["collection"]) or not re.fullmatch(r"\w{0,64}", z["cle"]): return redirect(ici + "?souci=zotero")
        if not z: return redirect(ici + "?souci=zotero")
        try: bilan = zotero_fusion(bd(), pid, zotero_lire(z))
        except urllib.error.HTTPError as e: return redirect(ici + ("?souci=droit" if e.code in (403, 404) else "?souci=zpanne"))
        except Exception: return redirect(ici + "?souci=zpanne")
        ecrire("UPDATE projets SET zotero=? WHERE id=?", json.dumps(z | {"quand": maintenant(), "bilan": bilan}, ensure_ascii=False), pid); return redirect(ici)
    if acte == "oublier":
        ecrire("UPDATE projets SET zotero=NULL WHERE id=?", pid); return redirect(ici)
    if acte == "retirer":
        ecrire("DELETE FROM refs WHERE id=? AND projet=?", int(champ("ref")), pid); return redirect(ici)
    if acte == "doi":
        doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", champ("doi"), flags=re.I); code, r = lire_json("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="")) if doi else (404, None)
        if code != 200: return redirect(ici + ("?souci=doi" if code == 404 else "?souci=panne"))
        m = r["message"]; items = [{k: m[k] for k in ("DOI", "author", "issued", "volume", "issue", "page", "type") if m.get(k)} | {"title": titre(m), "container-title": html.unescape((m.get("container-title") or [""])[0])}]
    elif acte == "zotero":
        try:
            f = request.files.get("fichier"); items = json.loads(f.read() if f and f.filename else champ("json")); items = items if isinstance(items, list) else items["items"]
            assert items and all(isinstance(c, dict) and titre(c) for c in items); [vancouver(c) for c in items]
        except Exception: return redirect(ici + "?souci=json")
    else: abort(400)
    prises = {r["cle"] for r in q("SELECT cle FROM refs WHERE projet=?", pid)}; dois = {(json.loads(r["csl"]).get("DOI") or "").lower() for r in q("SELECT csl FROM refs WHERE projet=?", pid)} - {""}
    for c in items:
        if (c.get("DOI") or "").lower() in dois: continue
        k = cle_libre(c, prises); prises.add(k); dois.add((c.get("DOI") or "").lower()); dois.discard("")
        ecrire("INSERT INTO refs(projet,cle,csl) VALUES(?,?,?)", pid, k, json.dumps(c, ensure_ascii=False))
    return redirect(ici)


@app.route("/p/<int:pid>/mails")
def voir_mails(pid):
    projet(pid)
    return page("mails.html", "mails", M=q("SELECT * FROM mails WHERE projet=? ORDER BY id DESC LIMIT 50", pid))


# --- figures et tableaux
def figures_de(pid):
    P, num, I = parties(pid), numeros(pid), images(pid); appels = {k for x in P for k in cles(x["texte"], objets=True)}
    O = [o[0] for x in P for b in blocs(x["texte"]) if (o := objet(b))]
    return [dict(cle=o[0], double=O.count(o[0]) > 1, fig=o[0][0] == "f", n=num[o[0]], legende=o[1], titre=x["titre"], partie=x["id"], appele=o[0] in appels, manque=o[0][0] == "f" and o[0][4:] not in I) for x in P for b in blocs(x["texte"]) if (o := objet(b))]


@app.route("/p/<int:pid>/figures")
def voir_figures(pid):
    projet(pid); F = figures_de(pid); num = numeros(pid); prises = {f["cle"][4:] for f in F if f["fig"]}
    for f in F: f["html"] = rendre(f"![{f['legende']}]({f['cle']})" if f["fig"] else f"Table: {f['legende']} {{#{f['cle']}}}", num)
    planches = [i | {"sources": json.loads(i["recette"])["images"]} for i in images(pid).values() if i["recette"]]
    return page("figures.html", "figures", F=F, planches=planches, libres=[i for c, i in sorted(images(pid).items()) if c not in prises], souci=request.args.get("souci"), ajoutee=request.args.get("ajoutee"))


@app.post("/p/<int:pid>/figures")
def regler_figures(pid):
    projet(pid, "interne"); ici = f"/p/{pid}/figures"
    if champ("acte") == "retirer":
        i = images(pid).get(champ("cle")) or abort(404)
        if un("SELECT 1 FROM versions v JOIN parties pa ON pa.id=v.partie WHERE pa.projet=? AND instr(v.texte, ?)", pid, f"(fig:{i['cle']})"): abort(409)      # une version, même ancienne, la montre encore
        ecrire("DELETE FROM images WHERE id=?", i["id"])
        if not un("SELECT 1 FROM images WHERE fichier=?", i["fichier"]): (dossier_images() / i["fichier"]).unlink(missing_ok=True)
        return redirect(ici)
    f = request.files.get("image"); cle = ajouter_image(pid, f.read() if f else b"", champ("cle") or Path(f.filename or "").stem if f else "", nombre(champ("um")))
    if not cle: return redirect(ici + "?souci=image")
    return redirect(ici + "?ajoutee=" + cle)


def ajouter_image(pid, octets, nomf, um=None, recette=None):
    """Clé de l'image rangée, ou None si ce n'est ni un PNG ni un JPEG. Le fichier d'origine n'est ni réduit ni recompressé."""
    try:
        with Image.open(io.BytesIO(octets)) as im: genre, (l, h) = im.format, im.size; im.verify()
        ext = {"PNG": "png", "JPEG": "jpeg"}[genre]
    except Exception: return None
    if app.config["VISITES"] and sum(f.stat().st_size for f in dossier_images().glob("*")) + len(octets) > 40 << 20: return None
    fichier = f"{hashlib.sha256(octets).hexdigest()[:24]}.{ext}"; dossier_images().mkdir(exist_ok=True); (dossier_images() / fichier).write_bytes(octets)
    debut = re.sub(r"[^\w-]+", "-", simple(nomf).replace(" ", "-")).strip("-")[:40] or "image"; cle, n = debut, 1; prises = {r["cle"] for r in q("SELECT cle FROM images WHERE projet=?", pid)}
    while cle in prises: n += 1; cle = f"{debut}-{n}"
    ecrire("INSERT INTO images(projet,cle,fichier,largeur,hauteur,quand,um_px,recette) VALUES(?,?,?,?,?,?,?,?)", pid, cle, fichier, l, h, maintenant(), um, recette); g.pop("images", None)
    return cle


def nombre(s):
    """Nombre positif saisi à la française, ou None."""
    try: v = float((s or "").replace(",", ".")); return v if 0 < v < 1e6 else None
    except ValueError: return None


@app.route("/p/<int:pid>/planche", methods=["GET", "POST"])
def faire_planche(pid):
    projet(pid, "interne"); I = sorted(images(pid).values(), key=lambda i: i["id"]); souci = None
    if request.method == "POST":
        choix = sorted(((n, i) for i in I if (n := request.form.get(f"o{i['id']}", type=int))), key=lambda x: (x[0], x[1]["id"]))
        for _, i in choix:
            if (u := nombre(request.form.get(f"u{i['id']}"))) and u != i["um_px"]: ecrire("UPDATE images SET um_px=? WHERE id=?", u, i["id"]); i["um_px"] = u
        col, lettres, barre = min(max(request.form.get("colonnes", 2, int), 1), 6), champ("lettres") if champ("lettres") in ("A", "a") else "", nombre(champ("barre"))
        if not 2 <= len(choix) <= 12: souci = "Choisis de 2 à 12 images."
        elif barre and not all(i["um_px"] for _, i in choix): souci = "Pour une barre d'échelle, donne les µm par pixel de chaque image."
        else:
            try: octets, _, _ = planche.composer([((dossier_images() / i["fichier"]).read_bytes(), i["um_px"]) for _, i in choix], col, lettres, barre, app.config["PIXELS"])
            except planche.Trop as e: souci = f"La planche ferait {e} pixels, c'est trop. Prends moins d'images, ou plus petites."
            else:
                cle = ajouter_image(pid, octets, champ("cle") or "planche", recette=json.dumps(dict(images=[i["cle"] for _, i in choix], colonnes=col, lettres=lettres, barre=barre), ensure_ascii=False))
                return redirect(f"/p/{pid}/figures?ajoutee={cle}")
    avant = json.loads((images(pid).get(request.args.get("refaire", "")) or {}).get("recette") or "{}")
    return page("planche.html", "figures", I=[i for i in I if not i["recette"]], souci=souci, avant=avant, F=request.form)


@app.route("/p/<int:pid>/sigles", methods=["GET", "POST"])
def page_sigles(pid):
    projet(pid, *(["interne"] if request.method == "POST" else [])); S = liste_sigles(pid)
    if request.method == "POST":
        for x in S:
            s = request.form.get("s_" + x["sigle"], "").strip()[:200]; ecrire("INSERT INTO sigles(projet,sigle,sens,ignore) VALUES(?,?,?,?) ON CONFLICT(projet,sigle) DO UPDATE SET sens=excluded.sens, ignore=excluded.ignore", pid, x["sigle"], s if s != x["auto"] else None, int("i_" + x["sigle"] in request.form))
        return redirect(f"/p/{pid}/sigles?fait=1")
    return page("sigles.html", "sigles", S=S)


@app.route("/p/<int:pid>/figure/<cle>")
def servir_figure(pid, cle):
    projet(pid); i = images(pid).get(cle) or abort(404)
    return send_file(dossier_images().resolve() / i["fichier"], mimetype="image/" + i["fichier"].rsplit(".")[-1])


# --- export
def style(p):
    """Mise en forme de l'export ; valeurs contrôlées avant d'entrer dans la feuille de style."""
    f = FORME | json.loads(p["forme"]); nb = lambda k, a, b: min(max(float(f[k]), a), b)
    return dict(police=re.sub(r"[^\w -]", "", f["police"])[:40], taille=nb("taille", 8, 16), interligne=nb("interligne", 1, 3) * 100, marge=nb("marge", 1, 5), justifie=f["justifie"] == "oui", pagination=PAGINATIONS[f["pagination"]], appel=APPELS[f["appel"]])


def interne(): return next((m for m in g.membres if m["role"] == "interne"), {"nom": ""})


def liste_sigles(pid):
    """Sigles relevés dans le texte, corrigés par ce que l'interne a saisi."""
    S = {r["sigle"]: r for r in q("SELECT * FROM sigles WHERE projet=?", pid)}; out = sigles.relever([x["texte"] for x in parties(pid) if not re.match(r"resume|abstract", simple(x["titre"]))])
    for x in out:
        s = S.get(x["sigle"]); x["ignore"] = bool(s and s["ignore"]); x["auto"] = x["sens"]
        if s and s["sens"]: x["sens"] = s["sens"]
    return out


def titre_court(l): return re.split(r"(?<=[^\W\d]{2})\. (?=[A-ZÀ-Ý0-9])", l, maxsplit=1)[0].rstrip(".")      # la première phrase de la légende, pour les tables


def produire(p, fmt):
    """(octets, nom du fichier) du manuscrit entier."""
    pid = p["id"]; num, P = numeros(pid), parties(pid); nomf = f"{re.sub(r'[^a-z0-9]+', '-', simple(p['titre']))[:60].strip('-')}.{fmt}"
    if fmt == "zip":                            # tout le manuscrit hors de l'outil : texte, images, références, lisible par pandoc et par /nouveau
        out, I = io.BytesIO(), images(pid); chemin = lambda m: f"](figures/{m[1]}.{I[m[1]]['fichier'].rsplit('.')[-1]}){{#fig:{m[1]}}}" if m[1] in I else m[0]
        tete = "".join(f"{k}: {json.dumps(v, ensure_ascii=False)}\n" for k, v in (("title", p["titre"]), ("author", p["auteurs"] or interne()["nom"]), ("affiliations", p["des"])) if v)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manuscrit.md", f"---\n{tete}---\n\n" + "\n\n".join(f"# {x['titre']}\n\n" + re.sub(r"\]\(fig:([\w.-]+)\)", chemin, x["texte"]) for x in P) + "\n")
            z.writestr("references.json", json.dumps([json.loads(r["csl"]) | {"id": r["cle"]} for r in q("SELECT cle, csl FROM refs WHERE projet=? ORDER BY id", pid)], ensure_ascii=False, indent=1))
            for c, i in I.items(): z.write(dossier_images() / i["fichier"], f"figures/{c}.{i['fichier'].rsplit('.')[-1]}")
        return out.getvalue(), nomf
    s = style(p); large = int((21 - 2 * s["marge"]) / 2.54 * 96); R = {r["cle"]: json.loads(r["csl"]) for r in q("SELECT cle, csl FROM refs WHERE projet=?", pid)}; titres = []

    def signet(m):
        titres.append((int(m[1]), f"t{len(titres)}", Markup(re.sub(r"<[^>]+>", "", m[2])))); return f'<h{m[1]}><a name="{titres[-1][1]}"></a>{m[2]}</h{m[1]}>'
    corps = []
    for x in P:
        titres.append((1, f"t{len(titres)}", x["titre"])); a = titres[-1][1]; corps.append((a, x["titre"], Markup(re.sub(r"<h([23])>(.*?)</h\1>", signet, rendre(x["texte"], num, large), flags=re.S)) if x["texte"] else None))
    if num and R: titres.append((1, "refs", "References" if p["langue"] == "en" else "Références"))
    F = list({f["cle"]: f for f in figures_de(pid)}.values()); court = lambda f: Markup(re.sub(r"</?p>", "", rendre(titre_court(CITE.sub("", f["legende"])), num)))
    gabarit = render_template("export.html" if p["these"] else "export_article.html", p=p, s=s, fmt=fmt, auteur=interne()["nom"], P=corps, R=[vancouver(R[k]) for k in sorted((k for k in num if not est_objet(k)), key=num.get)], T=titres,
                              F=[(ancre(f["cle"]), f["n"], court(f)) for f in F if f["fig"]], B=[(ancre(f["cle"]), f["n"], court(f)) for f in F if not f["fig"]],
                              S=[x for x in liste_sigles(pid) if x["sens"] and not x["ignore"]], J=q("SELECT * FROM jury WHERE projet=? ORDER BY role='membre', id", pid))
    if fmt == "html": return gabarit.encode(), nomf
    return document.convertir(gabarit, fmt, premiere=corps[0][0] if corps else None, chiffres=s["pagination"]).getvalue(), nomf


@app.route("/p/<int:pid>/export.<fmt>")
def export(pid, fmt):
    if fmt not in ("docx", "pdf", "html", "zip"): abort(404)
    octets, nomf = produire(projet(pid), fmt)
    return send_file(io.BytesIO(octets), download_name=nomf, as_attachment=True)


# --- gestion : nouveau manuscrit, propriétés, archives
def creer(con, titre, genre, langue, role, nomp, compte, des="", auteurs="", limite="", visee="", source=None, vide=True):
    """Nouveau manuscrit, avec le plan habituel si vide ; rend (projet, membre)."""
    forme = {} if genre == "these" else {"appel": "[1]"}
    pid = con.execute("INSERT INTO projets(titre,type,des,limite,visee,genre,langue,auteurs,forme,source) VALUES(?,?,?,?,?,?,?,?,?,?)", (titre, "Thèse d'exercice" if genre == "these" else "Article", des, limite, visee, genre, langue, auteurs, json.dumps(forme), source)).lastrowid
    mid = con.execute("INSERT INTO membres(projet,nom,role,compte) VALUES(?,?,?,?)", (pid, nomp, role, compte)).lastrowid
    if vide: con.executemany("INSERT INTO parties(projet,ordre,titre) VALUES(?,?,?)", [(pid, i, ti) for i, ti in enumerate(PLAN[genre])])
    if genre == "these":
        for cle, lib, jours, nature, src in JALONS: con.execute("INSERT INTO jalons(projet,cle,libelle,jours,fixe,nature,source) VALUES(?,?,?,?,?,?,?)", (pid, cle, lib, jours, jour(limite).replace(year=jour(limite).year - 2, day=min(jour(limite).day, 28)).isoformat() if jours is None else None, nature, src))
    return pid, mid


def verser(pid, mid, doc):
    """Verse un manuscrit lu par importer.py. Peut se relancer : une partie retouchée dans Imprimatur n'est jamais écrasée. Rend ce qui a changé."""
    bilan = []; I = images(pid); neufs = {}
    for k, o in doc["images"].items():
        sha = hashlib.sha256(o).hexdigest()[:24]; c = next((x["cle"] for x in I.values() if x["fichier"].startswith(sha)), None) or ajouter_image(pid, o, k)
        if not c: bilan.append(f"image refusée : {k}")
        elif c != k: neufs[k] = c
    with bd() as b:
        R = {r["cle"]: r for r in q("SELECT * FROM refs WHERE projet=?", pid)}
        for k, c in doc["refs"]:
            c = json.dumps(c, ensure_ascii=False)
            if k not in R: b.execute("INSERT INTO refs(projet,cle,csl) VALUES(?,?,?)", (pid, k, c))
            elif R[k]["csl"] != c: b.execute("UPDATE refs SET csl=?, etat='à vérifier', detail=NULL WHERE id=?", (c, R[k]["id"])); bilan.append(f"référence changée : {k}")
        la = {r["titre"]: r["id"] for r in q("SELECT id, titre FROM parties WHERE projet=?", pid)}
        for i, (ti, texte) in enumerate(doc["parties"]):
            texte = propre(re.sub(r"(?<=fig:)[\w.-]+", lambda m: neufs.get(m[0], m[0]), texte)); pa = la.pop(ti, None) or b.execute("INSERT INTO parties(projet,ordre,titre) VALUES(?,?,?)", (pid, i, ti)).lastrowid
            v = un("SELECT n, texte, note FROM versions WHERE partie=? ORDER BY n DESC LIMIT 1", pa) or {"n": 0, "texte": "", "note": "importée"}
            if v["texte"] == texte: continue
            if v["note"] != "importée": bilan.append(f"« {ti} » retouchée dans Imprimatur : laissée telle quelle"); continue
            b.execute("INSERT INTO versions(partie,n,texte,par,quand,note) VALUES(?,?,?,?,?,'importée')", (pa, v["n"] + 1, texte, mid, maintenant()))
            if v["n"]: bilan.append(f"« {ti} » : version {v['n'] + 1}")
        bilan += [f"« {ti} » n'est plus dans le fichier" for ti in la]
    return bilan


def libre(gabarit, code=200, **k): return render_template(gabarit, p=None, m=None, onglet="", **k), code


@app.route("/nouveau", methods=["GET", "POST"])
def nouveau():
    if request.method == "GET": return libre("nouveau.html", ROLES=ROLES, souci=None, F={})
    genre, langue, role = champ("genre"), champ("langue"), champ("role")
    if genre not in PLAN or langue not in MOTS or role not in ("interne", "directeur"): abort(400)
    refaire = lambda s: libre("nouveau.html", 400, ROLES=ROLES, souci=s, F=request.form)
    doc = None; f = request.files.get("fichier")
    if f and f.filename:
        try: o = f.read(); doc = importer.lire_zip(o, cle_libre) if o[:2] == b"PK" else importer.lire(o.decode("utf-8"), None, None, cle_libre)
        except Exception: return refaire("Fichier illisible : il faut un Markdown (.md) ou un zip exporté d'Imprimatur.")
        langue = doc["langue"]
    titre_ = champ("titre") or (doc or {}).get("titre"); limite = visee = ""
    if not titre_ or not champ("nom"): return refaire("Il manque le titre ou ton nom.")
    if genre == "these":
        try: limite = jour(champ("limite")).isoformat(); visee = jour(champ("visee")).isoformat() if champ("visee") else ouvre(jour(limite) - timedelta(150)).isoformat()
        except ValueError: return refaire("Pour une thèse, donne la fin de la phase 2.")
    with bd() as c: pid, mid = creer(c, titre_[:300], genre, langue, role, champ("nom")[:120], g.compte, champ("des")[:200] or (doc or {}).get("affiliation", ""), champ("auteurs")[:500] or (doc or {}).get("auteurs", ""), limite, visee, vide=not doc)
    if doc: verser(pid, mid, doc)
    return redirect(f"/p/{pid}")


def comptes():
    """Comptes actifs du hub, pour inviter quelqu'un."""
    con = sqlite3.connect(f"file:{app.config['AUTH_DB']}?mode=ro", uri=True)
    try: return [r[0] for r in con.execute("SELECT username FROM users WHERE active=1 ORDER BY username")]
    finally: con.close()


@app.route("/p/<int:pid>/proprietes", methods=["GET", "POST"])
def proprietes(pid):
    p = projet(pid, "interne", "directeur"); ici = f"/p/{pid}/proprietes"; acte = champ("acte")
    if request.method == "GET": return page("proprietes.html", "", ROLES=ROLES[p["genre"]], comptes=comptes(), souci=request.args.get("souci"), M=g.membres)
    if acte == "titre":
        if not champ("titre") or champ("langue") not in MOTS: abort(400)
        ecrire("UPDATE projets SET titre=?, auteurs=?, des=?, langue=? WHERE id=?", champ("titre")[:300], champ("auteurs")[:500], champ("des")[:200], champ("langue"), pid)
    elif acte == "membre":
        role, compte = champ("role"), champ("compte")
        if not champ("nom") or role not in ("interne", "directeur", "relecteur") or (compte and compte not in comptes()): abort(400)
        if role == "directeur" and g.m["role"] == "interne" and not g.admin and any(m["role"] == "directeur" for m in g.membres): return redirect(ici + "?souci=directeur")      # on ne se choisit pas un second validateur
        ecrire("INSERT INTO membres(projet,nom,role,compte) VALUES(?,?,?,?)", pid, champ("nom")[:120], role, compte or None)
    elif acte == "retirer":
        mid = request.form.get("membre", 0, int)
        if mid == g.m["id"]: return redirect(ici + "?souci=toi")
        try: ecrire("DELETE FROM membres WHERE id=? AND projet=?", mid, pid)
        except sqlite3.IntegrityError: ecrire("UPDATE membres SET compte=NULL WHERE id=? AND projet=?", mid, pid)      # a écrit ou relu : on garde son nom, on lui retire l'accès
    elif acte == "partie":
        if not champ("titre"): abort(400)
        ecrire("INSERT INTO parties(projet,ordre,titre) VALUES(?,(SELECT coalesce(max(ordre),0)+1 FROM parties WHERE projet=?),?)", pid, pid, champ("titre")[:120])
    else: abort(400)
    return redirect(ici)


@app.post("/p/<int:pid>/archiver")
def archiver(pid):
    p = projet(pid, "interne", "directeur"); ecrire("UPDATE projets SET archive=? WHERE id=?", None if p["archive"] else maintenant(), pid)
    return redirect(f"/p/{pid}" if p["archive"] else "/archives")


@app.route("/archives")
def archives(): return libre("archives.html", P=[p for p in mes_projets() if p["archive"]])


# --- envoi vers le service : dossier (partage réseau monté sur ce serveur) ou adresse (WebDAV : PUT). Seul un admin règle les destinations.
def dossier_permis(c): return any(Path(c).resolve().is_relative_to(Path(r).resolve()) for r in app.config["RACINES"])


@app.route("/destinations", methods=["GET", "POST"])
def destinations():
    if not g.admin or app.config["VISITES"]: abort(403)
    souci = None
    if request.method == "POST":
        if champ("acte") == "retirer": ecrire("DELETE FROM destinations WHERE id=?", request.form.get("id", 0, int)); return redirect("/destinations")
        c = champ("cible"); genre = "adresse" if re.match(r"https?://", c) else "dossier"
        if not champ("nom") or not c: souci = "Il manque le nom ou la cible."
        elif genre == "adresse" and (urllib.parse.urlparse(c).username or not urllib.parse.urlparse(c).hostname): souci = "Adresse à écrire sans identifiant : http://10.1.2.3/theses"
        elif genre == "dossier" and not dossier_permis(c): souci = "Ce dossier n'est pas dans ceux que le serveur autorise."
        elif genre == "dossier" and not (Path(c).is_dir() and os.access(c, os.W_OK)): souci = "Ce dossier n'existe pas sur le serveur, ou je ne peux pas y écrire."
        else: ecrire("INSERT INTO destinations(nom,genre,cible) VALUES(?,?,?)", champ("nom")[:80], genre, c); return redirect("/destinations")
    return libre("destinations.html", D=q("SELECT * FROM destinations ORDER BY nom"), souci=souci, racines=app.config["RACINES"], F=request.form)


@app.route("/p/<int:pid>/envoyer", methods=["GET", "POST"])
def envoyer(pid):
    p = projet(pid, "interne", "directeur"); D = [] if app.config["VISITES"] else q("SELECT * FROM destinations ORDER BY nom")
    if request.method == "POST":
        d = next((x for x in D if x["id"] == request.form.get("vers", 0, int)), None) or abort(400); fmt = champ("fmt")
        if fmt not in ("docx", "pdf", "html", "zip"): abort(400)
        octets, nomf = produire(p, fmt); nomf = f"{nomf.rsplit('.')[0]}_{datetime.now():%Y-%m-%d_%Hh%Mm%S}.{fmt}"
        try:
            if d["genre"] == "dossier":
                if not dossier_permis(d["cible"]): raise PermissionError
                with open(Path(d["cible"]) / nomf, "xb") as f: f.write(octets)
            else: urllib.request.urlopen(urllib.request.Request(d["cible"].rstrip("/") + "/" + nomf, octets, {"Content-Type": "application/octet-stream", "User-Agent": "imprimatur/0.1"}, method="PUT"), timeout=60).close()
            etat = "déposé"
        except Exception as e: etat = f"échec ({getattr(e, 'code', '') or type(e).__name__})"
        ecrire("INSERT INTO envois(projet,vers,fichier,par,quand,etat) VALUES(?,?,?,?,?,?)", pid, d["nom"], nomf, g.m["nom"], maintenant(), etat); return redirect(f"/p/{pid}/envoyer")
    return page("envoyer.html", "", D=D, E=q("SELECT * FROM envois WHERE projet=? ORDER BY id DESC LIMIT 20", pid))


@app.post("/p/<int:pid>/tache")
def tache(pid):
    p = projet(pid, "interne", "directeur")
    if p["source"]: abort(403)                  # liste tenue ailleurs
    if i := request.form.get("tache", 0, int): ecrire("UPDATE taches SET fait=CASE WHEN fait IS NULL THEN ? END WHERE id=? AND projet=?", maintenant(), i, pid)
    elif champ("texte"): ecrire("INSERT INTO taches(projet,texte) VALUES(?,?)", pid, champ("texte")[:400])
    return redirect(f"/p/{pid}#taches")


# --- permis d'imprimer
def resume_de(P):
    """(texte du résumé, mots-clés) d'après la partie dont le titre commence par « Résumé »."""
    t = next((x["texte"] for x in P if simple(x["titre"]).startswith("resume")), ""); m = re.search(r"^\W*mots.?cl[ée]s\W*:\W*(.+)$", t, re.M | re.I)
    return (t[:m.start()] + t[m.end():] if m else t).strip(), m[1].strip(" *_") if m else ""


def conditions(p):
    """[(fait, libellé, détail, lien)] ; tout doit être fait pour demander le permis."""
    pid, P, visee, limite = p["id"], parties(p["id"]), jour(p["visee"]), ouvre(jour(p["limite"])); u = f"/p/{pid}"; manque = [x["titre"] for x in P if x["etat"] != "validée"]
    citees = {k for x in P for k in cles(x["texte"])}; R = {r["cle"]: r["etat"] for r in q("SELECT cle, etat FROM refs WHERE projet=?", pid)}; mauvaises = sorted(k for k in citees if R.get(k, "introuvable") in ("rétractée", "introuvable")); a_voir = sorted(k for k in citees if R.get(k) in ("à vérifier", "écart"))
    J = q("SELECT * FROM jury WHERE projet=?", pid); tit = sum(x["qualite"] in ("PU-PH", "MCU-PH") for x in J); pres = [x for x in J if x["role"] == "président"]
    F = figures_de(pid); appelees = {k for x in P for k in cles(x["texte"], objets=True)}; boiteuses = sorted({f["cle"] for f in F if f["manque"] or f["double"] or not f["appele"] or not f["legende"]} | (appelees - {f["cle"] for f in F}))
    texte, mc = resume_de(P); n = math.ceil(len(texte) / 95); pieces = json.loads(p["pieces"]); avant = (visee - date.today()).days; delai = next((j["jours"] for j in calendrier(p) if j["cle"] == "permis"), 28)
    return [(not manque, "Toutes les parties validées par le directeur", "Reste : " + ", ".join(manque) if manque else "", u),
            (not mauvaises and not a_voir, "Références citées contrôlées", " ".join(["À corriger : " + ", ".join(mauvaises) + "."] * bool(mauvaises) + ["À vérifier : " + ", ".join(a_voir) + "."] * bool(a_voir)), u + "/references"),
            (not boiteuses, "Figures et tableaux légendés et appelés dans le texte", "À revoir : " + ", ".join(boiteuses) if boiteuses else "", u + "/figures"),
            (bool(texte) and n <= RESUME_LIGNES and bool(mc), f"Résumé de {RESUME_LIGNES} lignes au plus, avec mots-clés", "Résumé à écrire" if not texte else f"environ {n} lignes" + ("" if mc else ", mots-clés absents"), u),
            (len(J) >= JURY_MIN and tit >= JURY_TITULAIRES and len(pres) == 1 and pres[0]["qualite"] == "PU-PH", f"Jury : {JURY_MIN} membres au moins, dont {JURY_TITULAIRES} titulaires, présidé par un PU-PH", f"{len(J)} membre{'s' if len(J) > 1 else ''}, {tit} titulaire{'s' if tit > 1 else ''}" + ("" if pres else ", pas de président"), "#jury"),
            (visee <= limite and avant >= delai, f"Date de soutenance dans {delai} jours au moins, avant la date limite", f"visée le {fr(visee)}, dans {jj(avant)}", u + "/calendrier"),
            (bool(pieces.get("signe")), "Permis d'imprimer signé par le président du jury", "formulaire de la faculté, hors de l'outil", "#pieces"), (bool(pieces.get("rapport")), "Rapport du président du jury reçu", "", "#pieces")]


@app.route("/p/<int:pid>/permis")
def permis(pid):
    p = projet(pid); p["these"] or abort(404); C = conditions(p)
    return page("permis.html", "permis", C=C, pret=all(c[0] for c in C), J=q("SELECT * FROM jury WHERE projet=? ORDER BY role='membre', id", pid), pieces=json.loads(p["pieces"]), QUALITES=QUALITES, ROLES=ROLES_JURY,
                consignes=q("SELECT r.* FROM regles r JOIN guides gu ON gu.id=r.guide WHERE gu.projet=? AND r.etat='retenue' AND r.champ='autre' ORDER BY r.id", pid))


@app.post("/p/<int:pid>/permis")
def regler_permis(pid):
    p = projet(pid, "interne", "directeur"); p["these"] or abort(404); acte = champ("acte"); ici = f"/p/{pid}/permis"
    if acte == "membre":
        if not champ("nom") or champ("qualite") not in QUALITES or champ("role") not in ROLES_JURY: abort(400)
        ecrire("INSERT INTO jury(projet,nom,qualite,role,mail) VALUES(?,?,?,?,?)", pid, champ("nom")[:120], champ("qualite"), champ("role"), champ("mail")[:120]); return redirect(ici + "#jury")
    if acte == "retirer":
        ecrire("DELETE FROM jury WHERE id=? AND projet=?", request.form.get("membre", 0, int), pid); return redirect(ici + "#jury")
    if acte == "piece" and champ("piece") in ("signe", "rapport"):
        d = json.loads(p["pieces"]); d[champ("piece")] = None if d.get(champ("piece")) else maintenant(); ecrire("UPDATE projets SET pieces=? WHERE id=?", json.dumps(d), pid); return redirect(ici + "#pieces")
    if acte != "demander" or g.m["role"] != "interne": abort(400)
    if p["permis"] or not all(c[0] for c in conditions(p)): abort(409)
    ecrire("UPDATE projets SET permis=? WHERE id=?", maintenant(), pid); ecrire("UPDATE jalons SET fait=? WHERE projet=? AND cle='permis'", maintenant(), pid)
    mail(p, {"nom": "Scolarité du 3e cycle", "role": "scolarité"}, "Demande de permis d'imprimer", f"{g.m['nom']} demande le permis d'imprimer pour « {p['titre']} », soutenance visée le {fr(p['visee'])}.\n\nPièces : permis signé par le président du jury, page de couverture avec le jury, résumé et mots-clés, rapport du président, adresses des membres du jury.", ici)
    return redirect(ici)


@app.route("/p/<int:pid>/permis.docx")
def dossier(pid):
    """Couverture, résumé et jury. Le formulaire officiel du permis reste celui de la faculté : l'outil ne l'imite pas."""
    p = projet(pid); texte, mc = resume_de(parties(pid))
    return send_file(document.convertir(render_template("dossier.html", p=p, s=style(p), auteur=interne()["nom"], resume=rendre(texte, {}), mc=mc, J=q("SELECT * FROM jury WHERE projet=? ORDER BY role='membre', id", pid)), "docx"), download_name="dossier-permis-d-imprimer.docx", as_attachment=True)


# --- IA : lecture du guide de la faculté, journal
def _lire_guide(db, gid, texte):
    con = ouvrir(db)
    try:
        R, n = ia.lire_guide(texte, app.config["MAGOS"], app.config["MODELE"])
        with con:
            con.executemany("INSERT INTO regles(guide,genre,champ,valeur,libelle,jours,citation) VALUES(?,?,?,?,?,?,?)", [(gid, r["genre"], r["champ"], r["valeur"], r["libelle"], r["jours"], r["citation"]) for r in R])
            con.execute("UPDATE guides SET etat='lu', ecartees=? WHERE id=?", (n, gid))
    except Exception as e:
        with con: con.execute("UPDATE guides SET etat=? WHERE id=?", (f"échec de la lecture ({type(e).__name__})", gid))
    con.close()


@app.route("/p/<int:pid>/ia")
def page_ia(pid):
    p = projet(pid); G = q("SELECT id, nom, quand, etat, modele, ecartees, length(texte) car FROM guides WHERE projet=? ORDER BY id DESC", pid); deja = {j["jours"]: j["libelle"] for j in calendrier(p) if j["nature"] == "règle" and j["jours"]}
    for x in G:
        x["R"] = q("SELECT * FROM regles WHERE guide=? ORDER BY genre, id", x["id"])
        for r in x["R"]: r["deja"] = deja.get(r["jours"]) if r["genre"] == "délai" else None
    return page("ia.html", "ia", G=G, forme=FORME | json.loads(p["forme"]), actif=bool(app.config["MAGOS"]), modele=app.config["MODELE"], encours=any(x["etat"] == "lecture en cours" for x in G), souci=request.args.get("souci"))


@app.post("/p/<int:pid>/ia")
def regler_ia(pid):
    p = projet(pid, "interne", "directeur"); acte = champ("acte"); ici = f"/p/{pid}/ia"
    if acte == "guide":
        if not app.config["MAGOS"] or un("SELECT 1 FROM guides WHERE projet=? AND etat='lecture en cours'", pid): abort(409)
        f = request.files.get("fichier"); nomf, texte = "consignes collées", request.form.get("texte", "")
        if f and f.filename:
            nomf = Path(f.filename).name[:120]; octets = f.read()
            try: texte = ia.texte_pdf(octets) if octets[:5] == b"%PDF-" else octets.decode("utf-8")
            except Exception: return redirect(ici + "?souci=fichier")
        if len(texte.strip()) < 20: return redirect(ici + "?souci=vide")
        i = ecrire("INSERT INTO guides(projet,nom,texte,quand,etat,modele) VALUES(?,?,?,?,?,?)", pid, nomf, texte[:400000], maintenant(), "lecture en cours", app.config["MODELE"])
        threading.Thread(target=_lire_guide, args=(base(), i, texte[:400000]), daemon=True).start()
    elif acte in ("retenir", "ecarter"):
        r = un("SELECT r.*, gu.nom FROM regles r JOIN guides gu ON gu.id=r.guide WHERE r.id=? AND gu.projet=?", request.form.get("regle", 0, int), pid) or abort(404)
        if r["etat"] != "proposée": abort(409)
        ecrire("UPDATE regles SET etat=? WHERE id=?", "retenue" if acte == "retenir" else "écartée", r["id"])
        if acte == "retenir" and r["genre"] == "délai" and p["these"]:
            ecrire("INSERT INTO jalons(projet,cle,libelle,jours,nature,source) VALUES(?,?,?,?,'règle',?)", pid, f"guide{r['id']}", r["libelle"], r["jours"], f"{r['nom']} : « {r['citation']} »")
        elif acte == "retenir" and r["champ"] in FORME:
            ecrire("UPDATE projets SET forme=? WHERE id=?", json.dumps(json.loads(p["forme"]) | {r["champ"]: r["valeur"]}, ensure_ascii=False), pid)
        return redirect(ici + f"#r{r['id']}")
    elif acte == "forme":
        f = {k: champ(k) for k in FORME}
        try: style({"forme": json.dumps(f)})
        except (ValueError, KeyError): abort(400)
        ecrire("UPDATE projets SET forme=? WHERE id=?", json.dumps(f, ensure_ascii=False), pid)
    else: abort(400)
    return redirect(ici)


@app.post("/p/<int:pid>/remettre")
def remettre(pid):
    """Maquette seulement : remet la thèse fictive dans son état de départ."""
    if not (projet(pid)["demo"] and g.admin): abort(403)
    import maquette
    fin = champ("etat") == "fin"; maquette.semer(bd(), fin)
    if app.config["VISITES"] and not fin: maquette.guide(bd())
    return redirect(f"/p/{pid}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=app.config["DB"]); ap.add_argument("--auth-db"); ap.add_argument("--port", type=int, default=5103); ap.add_argument("--hote", default="")
    ap.add_argument("--mail-script"); ap.add_argument("--mail-a"); ap.add_argument("--magos"); ap.add_argument("--modele", default="Qwen4-35B-direct"); ap.add_argument("--ecoute", default="127.0.0.1"); ap.add_argument("--racine-export", action="append", default=[], help="dossier où l'envoi au service a le droit d'écrire"); ap.add_argument("--demo", action="store_true", help="démonstration publique : une copie par visiteur, rien ne sort"); ap.add_argument("--semer", action="store_true")
    a = ap.parse_args()
    if a.semer:
        import maquette
        maquette.semer(ouvrir(a.db)); sys.exit("Thèse fictive créée dans " + a.db)
    if not a.auth_db: ap.error("--auth-db est obligatoire")
    app.config.update(DB=a.db, AUTH_DB=a.auth_db, HOTE=a.hote, MAIL_SCRIPT=a.mail_script, MAIL_A=a.mail_a, MAGOS=a.magos, MODELE=a.modele, RACINES=a.racine_export)
    with ouvrir(a.db) as c:                     # une lecture interrompue par un redémarrage ne reste pas « en cours »
        c.execute("UPDATE guides SET etat='échec de la lecture (redémarrage)' WHERE etat='lecture en cours'")
    if a.demo:
        import maquette
        v = Path(a.db).parent / "visites"; v.mkdir(exist_ok=True); app.config.update(VISITES=str(v), PIXELS=20_000_000, MAX_CONTENT_LENGTH=8 << 20, MAGOS=None, MAIL_SCRIPT=None)
        with ouvrir(a.db) as c: maquette.semer(c); maquette.guide(c)
    os.chmod(a.db, 0o600)                       # la base peut porter une clé Zotero
    app.run(host=a.ecoute, port=a.port, threaded=True)
