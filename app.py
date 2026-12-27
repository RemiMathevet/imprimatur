#!/usr/bin/env python3
"""Imprimatur — suivi de thèses et de manuscrits : parties en Markdown, relecture sur le modèle des PR, calendrier à rebours, contrôle des références.

Comptes : propres à Imprimatur, mot de passe et TOTP, sauf --sans-totp (porte.py), créés par un lien d'activation ; les administrateurs d'un hub peuvent entrer avec leur compte. Les rôles (interne, directeur, relecteur, lecteur) se donnent par projet (table membres).
Figures et tableaux : syntaxe de pandoc-crossref, ![Légende](fig:cle) et « Table: Titre {#tbl:cle} » avant le tableau, appelés par [@fig:cle] ; numérotés tout seuls. Une image ne se remplace pas : une version relue reste ce qu'elle était.
Règles : seul l'interne écrit le texte ; seul un directeur valide ; une validation porte sur UNE version ; les commentaires d'une relecture restent invisibles tant qu'elle n'est pas rendue.
IA : un modèle local lit le guide de la faculté (ia.py) et propose des règles ; un humain retient ou écarte, tout est au journal. Elle n'écrit jamais dans le manuscrit.
Un projet « demo » laisse un compte admin jouer chaque rôle. Aucune donnée patient ici.

    python app.py [--auth-db auth.db] [--db imprimatur.db] [--port 5103] [--mail-script notify.py --mail-a moi@exemple.fr] [--magos http://127.0.0.1:8200 --modele nom]
    python app.py --semer            # (re)crée la thèse fictive
"""
import argparse, base64, difflib, hashlib, hmac, html, io, json, math, os, re, secrets, shutil, sqlite3, subprocess, sys, tempfile, threading, time, unicodedata, urllib.error, urllib.parse, urllib.request, xml.etree.ElementTree as ET, zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import Flask, Response, abort, flash, g, has_request_context, jsonify, redirect, render_template, request, send_file, session
from itsdangerous import BadData, URLSafeTimedSerializer
from markdown_it import MarkdownIt
from markupsafe import Markup, escape
from PIL import Image

import bases, courrier, document, donnees, ia, importer, planche, porte, retour, sauvegarde, sigles, stats

app = Flask(__name__)
app.config.update(MAX_CONTENT_LENGTH=40 << 20, OCULARIUM="", LIAISON="", DB=str(Path(__file__).with_name("imprimatur.db")), AUTH_DB=None, HOTE="", MAIL_SCRIPT=None, MAIL_A=None, MAGOS=None, MODELE=None, SAUVEGARDE=None, RACINES=[], RACINES_DONNEES=[], VISITES=None, PRIVE=None, SANS_TOTP=False, PIXELS=80_000_000)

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
CREATE TABLE IF NOT EXISTS donnees(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, nom TEXT NOT NULL, nature TEXT NOT NULL CHECK(nature IN('brute','traitée')), origine TEXT NOT NULL CHECK(origine IN('fichier','chemin','adresse','nominatif')), lieu TEXT NOT NULL, copie TEXT, taille INTEGER, modifie TEXT, sha TEXT, nombre INTEGER, licence TEXT, issu INTEGER REFERENCES donnees, script TEXT, quand TEXT NOT NULL, vu TEXT, etat TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS anciens(id INTEGER PRIMARY KEY, genre TEXT NOT NULL CHECK(genre IN('donnees','images')), objet INTEGER NOT NULL, fichier TEXT NOT NULL, fiche TEXT NOT NULL, par TEXT, quand TEXT NOT NULL, note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS tirages(id INTEGER PRIMARY KEY, donnee INTEGER NOT NULL REFERENCES donnees, partie INTEGER NOT NULL REFERENCES parties, cle TEXT NOT NULL, feuille TEXT, colonnes TEXT NOT NULL, sha TEXT);
CREATE TABLE IF NOT EXISTS comptes(id INTEGER PRIMARY KEY, cle TEXT NOT NULL UNIQUE, nom TEXT NOT NULL, mail TEXT UNIQUE, mdp TEXT, totp TEXT, attente TEXT, secours TEXT, admin INTEGER DEFAULT 0, lecture INTEGER DEFAULT 0, actif INTEGER DEFAULT 1, lien TEXT, lien_fin TEXT, cree TEXT, active TEXT);
CREATE TABLE IF NOT EXISTS liens(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, nom TEXT NOT NULL, sha TEXT NOT NULL UNIQUE, lames INTEGER DEFAULT 0, par TEXT, quand TEXT NOT NULL, fin TEXT NOT NULL, vu TEXT);
CREATE TABLE IF NOT EXISTS brouillons(partie INTEGER NOT NULL REFERENCES parties, qui TEXT NOT NULL, texte TEXT NOT NULL, base INTEGER NOT NULL, jeton TEXT NOT NULL, quand TEXT NOT NULL, PRIMARY KEY(partie,qui));
CREATE TABLE IF NOT EXISTS lectures(membre INTEGER NOT NULL, partie INTEGER NOT NULL, quand TEXT NOT NULL, PRIMARY KEY(membre,partie));
CREATE TABLE IF NOT EXISTS retours(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, nom TEXT NOT NULL, contenu BLOB NOT NULL, quand TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS articles(doi TEXT PRIMARY KEY, lu TEXT NOT NULL, texte TEXT NOT NULL, quand TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS appuis(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, cle TEXT NOT NULL, doi TEXT NOT NULL, phrase TEXT NOT NULL, verdict TEXT NOT NULL, passage TEXT NOT NULL, raison TEXT NOT NULL, lu TEXT NOT NULL, modele TEXT, quand TEXT NOT NULL, decision TEXT CHECK(decision IN('bonne','à revoir')), par TEXT, decide TEXT, UNIQUE(projet,cle,doi,phrase));
CREATE TABLE IF NOT EXISTS criteres(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, texte TEXT NOT NULL, par TEXT, quand TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS analyses(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, n INTEGER NOT NULL, tour INTEGER NOT NULL, donnee INTEGER NOT NULL REFERENCES donnees, sha TEXT, reglages TEXT NOT NULL, resultat TEXT NOT NULL, figure BLOB, critere INTEGER REFERENCES criteres, par TEXT, quand TEXT NOT NULL, UNIQUE(projet,n,tour));
CREATE TABLE IF NOT EXISTS guides(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, nom TEXT, texte TEXT, quand TEXT, etat TEXT, modele TEXT, ecartees INTEGER);
CREATE TABLE IF NOT EXISTS regles(id INTEGER PRIMARY KEY, guide INTEGER NOT NULL REFERENCES guides, genre TEXT, champ TEXT, valeur TEXT, libelle TEXT, jours INTEGER, citation TEXT, etat TEXT NOT NULL DEFAULT 'proposée');
"""
VERSION, AJOUTS = 11, ["images ADD source TEXT", "destinations ADD sens TEXT NOT NULL DEFAULT 'envoi'", "projets ADD genre TEXT NOT NULL DEFAULT 'these'", "projets ADD langue TEXT NOT NULL DEFAULT 'fr'", "projets ADD auteurs TEXT", "projets ADD archive TEXT", "projets ADD source TEXT",
                      "images ADD um_px REAL", "membres ADD lecture INTEGER DEFAULT 0", "images ADD recette TEXT", "images ADD stat INTEGER", "projets ADD ia_hors TEXT"]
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
PAGINATIONS = {"arabe": "arabic", "romain": "lroman", "aucune": ""}
QUALITES, ROLES_JURY = ("PU-PH", "MCU-PH", "Enseignant associé", "Praticien hospitalier", "Chef de clinique", "Autre"), ("président", "directeur de thèse", "membre")
ROLES = {"these": {"interne": "interne", "directeur": "directeur", "relecteur": "relecteur", "lecteur": "lecture seule"}, "article": {"interne": "rédaction", "directeur": "cosignataire", "relecteur": "relecture", "lecteur": "lecture seule"}}      # cosignataire : peut valider, comme un directeur
MOTS = {"fr": {"f": ("Figure", "figure"), "t": ("Tableau", "tableau"), "et": " et "}, "en": {"f": ("Figure", "Figure"), "t": ("Table", "Table"), "et": " and "}}
PLAN = {"these": ["Introduction", "Matériel et méthodes", "Résultats", "Discussion", "Conclusion", "Résumé"], "article": ["Abstract", "Introduction", "Methods", "Results", "Discussion"]}
JURY_MIN, JURY_TITULAIRES, RESUME_LIGNES = 4, 3, 15       # guide de Besançon ; l'arrêté du 12 avril 2017 demande trois membres


# ---------- base, comptes, droits ----------
def reglage(nom): return Path(app.config["DB"]).with_name(nom + ".json")      # « ia », « courrier », « bases » : à part de la base, donc ni clé ni mot de passe dans ses copies ou dans les exports


def garder_reglage(nom, m):
    f = reglage(nom); t = f.with_name(f.name + ".neuf"); t.unlink(missing_ok=True)
    with open(os.open(t, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as s: json.dump(m, s, ensure_ascii=False)
    os.replace(t, f)


def lire_bases():
    try: return [] if app.config["VISITES"] else json.loads(reglage("bases").read_text())
    except (OSError, ValueError): return []


def lire_courrier():
    try: return None if app.config["VISITES"] else json.loads(reglage("courrier").read_text())
    except (OSError, ValueError): return None


def modele_ia():
    """Le modèle en service : celui réglé dans Paramètres, sinon celui du lancement, sinon None. Ce dictionnaire porte la clé : une page n'en reçoit que montrable()."""
    if app.config["VISITES"]: return None
    try: m = json.loads(reglage("ia").read_text())
    except FileNotFoundError: m = app.config["MAGOS"] and dict(genre="magos", url=app.config["MAGOS"], modele=app.config["MODELE"], cle="", hors=None)
    except (ValueError, OSError): m = None      # réglage abîmé : coupée, et à refaire dans Paramètres
    return m and m | {"nom": m["modele"] + (f" (chez {m['hors']})" if m["hors"] else "")}


def garder_modele(m): garder_reglage("ia", {k: m[k] for k in ("genre", "url", "modele", "cle", "hors")})


def montrable(m): return m and {k: m[k] for k in ("genre", "url", "modele", "hors", "nom")} | {"cle": f"…{m['cle'][-4:]}" if len(m["cle"]) >= 16 else "gardée" if m["cle"] else ""}


def envoi_permis(p, m):
    """Les phrases d'un manuscrit ne sortent que si la personne qui l'écrit l'a permis, et vers cet hôte-là seulement."""
    return not m["hors"] or json.loads(p["ia_hors"] or "{}").get("hote") == m["hors"]


def bd():
    if "con" not in g:
        g.con = ouvrir(base())
    return g.con


def base(): return g.get("visite") or app.config["DB"]      # démonstration publique : une base par visite


def ouvrir(chemin):
    con = sqlite3.connect(chemin, timeout=10); con.row_factory = sqlite3.Row; con.execute("PRAGMA foreign_keys=ON")
    if (avant := con.execute("PRAGMA user_version").fetchone()[0]) < VERSION:
        con.executescript(SCHEMA)
        for a in AJOUTS:
            try: con.execute("ALTER TABLE " + a)
            except sqlite3.OperationalError as e:
                if "duplicate column" not in str(e): raise
        if avant < 6: con.execute("INSERT OR IGNORE INTO lectures SELECT m.id, pa.id, ? FROM membres m JOIN parties pa ON pa.projet=m.projet", (maintenant(),))      # au passage à la version 6, l'ancien n'est pas « nouveau »
        con.execute(f"PRAGMA user_version={VERSION}"); con.commit()
    return con


@app.teardown_appcontext
def _fermer(_):
    if (c := g.pop("con", None)) is not None:
        c.close()


def q(sql, *a): return [dict(r) for r in bd().execute(sql, a)]
def un(sql, *a): return next(iter(q(sql, *a)), None)


@contextmanager
def seul():
    """Lire puis écrire sans que personne n'écrive entre les deux, tout ou rien. Un seul() dans un autre en fait partie : seul le plus grand valide."""
    b = bd()
    if b.in_transaction: yield b
    else:
        with b: b.execute("BEGIN IMMEDIATE"); yield b


def ecrire(sql, *a):
    with seul() as b: return b.execute(sql, a).lastrowid


def ecrire_si(sql, *a):
    with seul() as b: return b.execute(sql, a).rowcount


def poser(chemin, octets):
    """Écrit un fichier entier ou pas du tout : celui qui porte déjà ce nom peut servir à un autre manuscrit."""
    chemin.parent.mkdir(exist_ok=True, mode=0o700); d, x = tempfile.mkstemp(prefix=".", dir=chemin.parent)
    try:
        with os.fdopen(d, "wb") as f: f.write(octets); f.flush(); os.fsync(d)
        os.replace(x, chemin)
    except BaseException: os.unlink(x); raise


def maintenant(): return datetime.now().isoformat(timespec="seconds")


def chercher(identifiant):
    """Compte d'Imprimatur (clé ou mail), sinon administrateur du hub avec son TOTP. En démonstration : le compte affiché, et au besoin un compte de présentation."""
    if (v := app.config["PRIVE"]) and identifiant == v["cle"]: return {"cle": v["cle"], "mdp": v["mdp"], "sel": "argon2", "admin": True, "lecture": False, "nom": v["cle"]}
    if app.config["VISITES"]: return {"cle": "soffoet", "mdp": hashlib.sha256(b"-soffoet").hexdigest(), "sel": "-", "admin": True, "lecture": False, "nom": "soffoet"} if identifiant == "soffoet" else None
    sans = {"totp": ""} if app.config["SANS_TOTP"] else {}; con = ouvrir(app.config["DB"])
    try:
        if m := re.fullmatch(r"lien:(\d{1,9})", identifiant):      # invité d'un lien de lecture : une session, pas de mot de passe
            l = con.execute("SELECT * FROM liens WHERE id=? AND fin>?", (int(m[1]), maintenant())).fetchone(); return l and {"cle": identifiant, "mdp": "$argon2 lien " + l["sha"], "admin": False, "lecture": True, "nom": l["nom"], "lien": dict(l)}
        c = con.execute("SELECT * FROM comptes WHERE (cle=? OR mail=?) AND actif=1 AND mdp IS NOT NULL", (identifiant, identifiant.lower())).fetchone()
        dici = c or con.execute("SELECT 1 FROM comptes WHERE cle=? OR mail=?", (identifiant, identifiant.lower())).fetchone()
    finally: con.close()
    if c: return dict(c) | {"sel": "argon2"} | sans if c["totp"] or c["lecture"] or sans else None      # avec TOTP, seul un compte partagé, en lecture seule, s'en passe
    if dici: return None                        # un compte d'ici, coupé ou pas encore activé : son homonyme du hub n'hérite pas de ses manuscrits
    h = app.config["AUTH_DB"] and porte.hub(app.config["AUTH_DB"], ("admin", "admin_centre"))(identifiant)
    return h and h | {"admin": True, "lecture": False} | sans


def secours(cle, code):
    """Consomme un code de secours."""
    h = hashlib.sha256(re.sub(r"\W", "", code).upper().encode()).hexdigest(); con = ouvrir(app.config["DB"])
    try:
        with con:
            c = con.execute("SELECT id, secours FROM comptes WHERE cle=?", (cle,)).fetchone(); L = json.loads(c["secours"] or "[]") if c else []
            if h not in L: return False
            return con.execute("UPDATE comptes SET secours=? WHERE id=? AND secours=?", (json.dumps([x for x in L if x != h]), c["id"], c["secours"])).rowcount == 1
    finally: con.close()


def installer():
    """Pages de connexion ; à appeler une fois la configuration connue."""
    aide = '<p class="doux">Démonstration publique : identifiant <b>soffoet</b>, mot de passe <b>soffoet</b>, pas de code.</p>' if app.config["VISITES"] else ""
    a_cote = lambda nom: Path(app.config["VISITES"] or app.config["DB"]).with_name(nom)      # à côté de la base ; en démonstration, à côté des espaces des visiteurs
    app.config["PORTE"] = porte.Porte(app, chercher, "Imprimatur", a_cote("secret.key"), app.config["HOTE"], aide=aide, secours=secours, code=not (app.config["SANS_TOTP"] or app.config["VISITES"]), etat=lambda: a_cote("porte.db"))
    app.config["PORTE"].attributs = lambda: "".join(f' data-{k}="{v}"' for k, v in affichage().items() if v not in ("auto", "normale"))      # valeurs prises dans AFFICHAGE : rien à échapper
    if app.config["OCULARIUM"]: app.config["PORTE"].apres = app.config["OCULARIUM"] + "/sortie"      # se déconnecter ferme les deux
    app.config["PORTE"].publics = lambda: ("soffoet",) if app.config["VISITES"] else ()      # un compte que tout le monde partage : seules les limites par adresse le gardent


@app.before_request
def _auth():
    liaison_ = request.endpoint in ("liaison", "regler_figures", "servir_original") and "X-Liaison" in request.headers      # Ocularium, au nom d'un compte
    if request.method != "POST" and (request.content_length or "Transfer-Encoding" in request.headers): abort(400)      # un GET avec un corps de formulaire passerait pour une lecture et écrirait quand même
    if request.method == "POST" and not liaison_:                # une requête venue du site, sinon rien
        src = urllib.parse.urlparse(request.headers.get("Origin") or request.headers.get("Referer") or "").netloc
        if not src or src not in {request.host, *app.config["HOTE"].split()}: abort(403)      # « Origin: null » vient d'une page isolée : pas du site
    if request.endpoint in ("connexion", "deconnexion", "static", "invitation", "ouvrir_lien", "sortie"): return
    c = par_liaison() if liaison_ else app.config["PORTE"].qui()
    if not c: return app.config["PORTE"].refuser()
    g.compte, g.admin, g.lecture, g.qui = c["cle"], bool(c["admin"]), bool(c["lecture"]), c["nom"]; g.lien = c.get("lien") if isinstance(c.get("lien"), dict) else None      # un compte a aussi une colonne « lien » : l'empreinte de son lien d'activation
    if g.lien and request.endpoint not in ("lire", "export", "servir_figure", "passe", "liaison") and (request.endpoint, request.method) != ("parametres", "POST"): return redirect("/lire") if request.method == "GET" else abort(403)      # un invité n'a qu'une page, et le réglage de son affichage
    if g.lecture and request.method == "POST" and request.endpoint != "parametres": abort(403)      # l'affichage ne touche que son cookie
    if app.config["VISITES"]: ouvrir_visite()


VISITE_VERROU = threading.Lock()


def ouvrir_visite():
    """Chaque visiteur a sa copie : personne ne voit ce qu'un autre écrit ou envoie. Les plus anciennes s'effacent.
    Le compte de présentation a sa base et ses copies à part : un cookie de visite ne passe pas d'un compte à l'autre."""
    v = app.config["PRIVE"]; D = Path(v["db"] if v and g.compte == v["cle"] else app.config["DB"]); R, c = D.parent / "visites", g.get("visiteur", request.cookies.get("visite", "")); d = R / c
    if not re.fullmatch(r"[0-9a-f]{32}", c) or not d.is_dir():
        if "visiteur" in g: abort(401)      # Ocularium demande pour une copie effacée : il renverra la personne ici
        with VISITE_VERROU:
            vieux_ = []
            for x in R.iterdir():
                try:
                    if x.is_dir(): vieux_.append((x.stat().st_mtime, x))
                except FileNotFoundError: pass
            for quand_, vieux in sorted(vieux_):
                if len([*R.iterdir()]) < 150 and shutil.disk_usage(R).free > 100 << 20: break
                if time.time() - quand_ < 1800: abort(503)      # tous les espaces servent : celui d'un visiteur au travail n'est pas repris pour un nouveau venu
                shutil.rmtree(vieux, ignore_errors=True)
            g.nouvelle = c = secrets.token_hex(16); shutil.copytree(D.parent, R / c, ignore=lambda *_: [R.name, "secret.key", "liaison.key", "ia.json", "courrier.json", "bases.json", "porte.db", "porte.db-journal"]); d = R / c
    try: os.utime(d)
    except FileNotFoundError: pass
    g.visite = str(d / D.name)


@app.after_request
def _entetes(r):
    r.headers["Cache-Control"] = "public, max-age=2592000" if request.path.startswith("/static/polices/") else "private, no-store"
    r.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'; form-action 'self' " + app.config["OCULARIUM"]      # la connexion peut mener à Ocularium
    r.headers["X-Content-Type-Options"] = "nosniff"; r.headers["Referrer-Policy"] = "same-origin"      # un lien d'activation ne fuit pas
    if g.get("nouvelle"): r.set_cookie("visite", g.nouvelle, samesite="Lax", httponly=True, secure=app.config["PORTE"].sur())
    return r


def joignable(m): return bool(m["compte"]) or jouable(g.p)      # sans compte, personne ne rendra la relecture : sauf dans la thèse fictive, où l'on joue chaque rôle


def jouable(p):
    """Un administrateur joue chaque rôle de la thèse fictive ; dans la démonstration, de tout manuscrit, puisque la copie est à lui."""
    return g.admin and (p["demo"] or bool(app.config["VISITES"]) and len(g.membres) > 1)


def projet(pid, *roles):
    """Projet + rôle de la personne connectée (g.m), 404 si elle n'en est pas ; 403 si son rôle ne convient pas."""
    p = un("SELECT * FROM projets WHERE id=?", pid) or abort(404)
    g.membres = q("SELECT * FROM membres WHERE projet=? ORDER BY id", pid)
    for m in g.membres:
        if m["lecture"]: m["role"] = "lecteur"
    g.m = next((m for m in g.membres if g.compte in (m["compte"] or "").split()), None)
    if p["demo"] and g.admin:
        g.m = next((m for m in g.membres if str(m["id"]) == request.cookies.get("comme")), g.membres[0])
    elif jouable(p): g.m = next((m for m in g.membres if str(m["id"]) == request.cookies.get("comme")), g.m)
    elif p["demo"] and not g.m:                 # la thèse fictive se lit avec n'importe quel compte
        g.m = {"id": 0, "nom": g.qui, "role": "lecteur"}
    if g.get("lien"): g.m = {"id": 0, "nom": g.qui, "role": "lecteur"} if pid == g.lien["projet"] else None
    if g.m and g.lecture: g.m = g.m | {"role": "lecteur"}
    if not g.m:
        abort(404)
    if request.endpoint == "comme": return p      # changer de rôle n'écrit rien, et la route vérifie elle-même qu'on y a droit : sans cela, qui joue le lecteur ne pourrait plus en sortir
    if roles and g.m["role"] not in roles or request.method == "POST" and g.m["role"] == "lecteur":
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
md.validateLink = lambda u: bool(re.match(r"(?:https?:|mailto:|#)", u.strip(), re.I))      # ni smb:, ni macro:, ni chemin de fichier : le lien part aussi dans le Word
OBJET = re.compile(r"(?:!\[(?P<legende>.*)\]\(fig:(?P<fig>[\w.-]+)\)|(?:Table|Tableau)\s*:(?P<titre>.*?)\{#tbl:(?P<tbl>[\w.-]+)\})", re.S)      # un seul morceau prend les blancs : trois qui se les partagent, c'était un temps cubique
CHIFFRE = re.compile(r"\[@stat:(\d{1,6})\.(\w{1,20})\]")      # un chiffre calculé : [@stat:3.effet]
CITE = re.compile(r"( ?)\[(@[\w:.-]+(?:\s*;\s*@[\w:.-]+)*)\]")


def propre(t): return re.sub(r"\n{3,}", "\n\n", t.replace("\r\n", "\n").replace("\r", "\n")).strip()


# ponytail: un paragraphe = ce qui sépare deux lignes vides ; une liste aux puces espacées donne donc plusieurs paragraphes
def blocs(t): return [b for b in re.split(r"\n\s*\n", propre(t)) if b.strip()]


TITRE = re.compile(r" {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")


def titres_de(t):
    """Les titres d'un texte : [(n° de ligne, niveau 2 à 4, titre tel qu'il est tapé)]. Titre « ## », sous-titre « ### », sous-sous-titre « #### »."""
    # ponytail: un « # » dans un bloc de code compterait pour un titre ; une thèse n'a pas de code
    return [(n, min(max(len(m[1]), 2), 4), m[2]) for n, l in enumerate(t.split("\n")) if (m := TITRE.match(l)) and m[2].strip("# \t")]


def plan(t):
    """Les titres d'une partie : [(retrait 0 à 2, titre nu, n° du bloc où il se trouve)]."""
    return [(niveau - 2, Markup(md.renderInline(CITE.sub("", brut))).striptags().strip(), i) for i, b in enumerate(blocs(t)) for _, niveau, brut in titres_de(b)]


def trancher(t, *rangs):
    """Le texte coupé devant ses titres de ces rangs, croissants ; un rang au-delà du dernier vaut la fin."""
    L, T = t.split("\n"), titres_de(t); B = [0, *(T[r][0] if r < len(T) else len(L) for r in rangs), len(L)]
    return ["\n".join(L[a:b]) for a, b in zip(B, B[1:])]


def recoller(*x): return propre("\n\n".join(s.strip("\n") for s in x if s.strip()))


def gestes(TT, i, k):
    """(fin, {geste: où}) pour le titre de rang k de la partie i. TT : les titres de chaque partie. Un titre couvre tout jusqu'au prochain titre de son niveau ou au-dessus (rang « fin »), et ne se pose
    jamais au milieu de ce qu'un autre couvre plus bas que lui. Au bord de sa partie, il passe dans la voisine. À droite, il lui faut un titre de son niveau au-dessus, dont il devient la sous-partie."""
    T = TT[i]; n = T[k][1]; pose = lambda T, j: next((j for j in range(j, len(T)) if T[j][1] <= n), len(T)); fin = pose(T, k + 1); avant = next((j for j in range(k - 1, -1, -1) if T[j][1] <= n), None); G = {"renommer": (i, k), "apres": (i, fin)}
    if avant is not None or i: G["monter"] = (i, avant) if avant is not None else (i - 1, len(TT[i - 1]))
    if fin < len(T) or i + 1 < len(TT): G["descendre"] = (i, pose(T, fin + 1)) if fin < len(T) else (i + 1, pose(TT[i + 1], 0))
    if n > 2: G["gauche"] = (i, k)
    if n < 4: G["dedans"] = (i, fin)
    if avant is not None and T[avant][1] == n and max(x[1] for x in T[k:fin]) < 4: G["droite"] = (i, k)
    return fin, G


def retoucher(X, i, k, acte, neuf=""):
    """Un geste du plan sur les textes X des parties. k None : la partie elle-même, où l'on ajoute un titre. Rend ({n° de partie: son nouveau texte}, (partie, rang) où se trouve ensuite le titre)."""
    TT = [titres_de(t) for t in X]; t = X[i]; fin, G = gestes(TT, i, k) if k is not None else (len(TT[i]), {"dedans": (i, len(TT[i]))}); y, j = G[acte]
    if acte in ("dedans", "apres"): a, d = trancher(t, fin); return {i: recoller(a, "#" * (2 if k is None else TT[i][k][1] + (acte == "dedans")) + " " + neuf, d)}, (i, fin)
    if y != i: a, s, d = trancher(t, k, fin); e, f = trancher(X[y], j); return {i: recoller(a, d), y: recoller(e, s, f)}, (y, j)
    if acte in ("monter", "descendre"): a, b, c, d = trancher(t, *sorted((j, k, fin))); return {i: recoller(a, c, b, d)}, (i, j if j < k else j - fin + k)
    a, s, d = trancher(t, k, fin); L = s.split("\n"); L[0] = "#" * TT[i][k][1] + " " + neuf if acte == "renommer" else L[0]
    for n, niveau, _ in titres_de(s) if acte != "renommer" else (): L[n] = re.sub(r"^ {0,3}#+", "#" * (niveau + (1 if acte == "droite" else -1)), L[n])
    return {i: recoller(a, "\n".join(L), d)}, (i, k)


def est_objet(k): return k[:4] in ("fig:", "tbl:")
def cles(t, objets=False): return [k for m in CITE.finditer(t) for k in (x.strip()[1:] for x in m[2].split(";")) if est_objet(k) == objets and not k.startswith("stat:")]


def objet(b):
    """(clé, légende) si ce paragraphe est une figure ou le titre d'un tableau, sinon None."""
    m = OBJET.fullmatch(b.strip())
    return m and ((f"fig:{m['fig']}", m["legende"].strip()) if m["fig"] else (f"tbl:{m['tbl']}", m["titre"].strip()))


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


def voit_lames(): return bool(app.config["OCULARIUM"]) and bool(g.lien["lames"] if g.get("lien") else g.m["role"] != "lecteur")      # la lecture seule n'ouvre pas les données, sauf un lien qui le dit
def ancre(k): return re.sub(r"\W", "-", k)


def poser_chiffres(t, lier=False):
    """Remplace chaque [@stat:3.effet] par sa valeur ; lier : True, en HTML avec un lien vers le calcul ; None, en HTML sans lien ; False, en clair."""
    def un_(m):
        a = analyses(g.p["id"]).get(int(m[1])); v = a and a["R"]["chiffres"].get(m[2])
        if v is None: return m[0]                                  # inconnu : rendre() le dira en rouge
        return f'<a class="chiffre{" att" if a["perime"] else ""}" href="/p/{g.p["id"]}/stats/{a["n"]}" title="{"Les données ont changé depuis ce calcul" if a["perime"] else "Calculé, voir le détail"}">{escape(v)}</a>' if lier else str(escape(v)) if lier is None else v
    return CHIFFRE.sub(un_, t)


def rendre(t, num, largeur=None):
    """HTML du texte. largeur (en pixels) : pour l'export, images incluses dans le document et ramenées à cette largeur d'affichage, sans toucher au fichier."""
    lier = True if not largeur and not g.get("lien") and g.m["role"] != "lecteur" else None; L = MOTS[g.p["langue"]]; appel = (FORME | json.loads(g.p["forme"]))["appel"]

    def cite(m):
        ks = [k.strip()[1:] for k in m[2].split(";")]; bons = sorted(num[k] for k in ks if k in num and not est_objet(k)); O = [f"{L[k[0]][1]}\u00a0{num[k]}" for k in ks if k in num and est_objet(k)]; n = suite(bons)
        return ("" if appel == "exposant" and bons and not O else m[1]) + L["et"].join(O) + ((f'<sup class="cite">{n}</sup>' if appel == "exposant" else APPELS[appel].format(n)) if bons else "") + "".join(f'<span class="ko cite">[{k} : clé inconnue]</span>' for k in ks if k not in num)

    def poser(k, legende):
        lib, h = f'<p class="legende">{f"""<a name="{ancre(k)}"></a>""" if largeur else ""}<b>{L[k[0]][0]} {num.get(k, "?")}.</b> {CITE.sub(cite, poser_chiffres(md.renderInline(legende), lier)) or "<span class=ko>légende à écrire</span>"}</p>', ""
        if k[0] == "t": return lib
        i = images(g.p["id"]).get(k[4:])
        if not i: return f'<p class="ko">[Image « {escape(k[4:])} » absente : ajoute-la dans Figures]</p>' + lib
        src = f"/p/{g.p['id']}/figure/{k[4:]}" if not largeur else f"data:image/{i['fichier'].rsplit('.')[-1]};base64," + base64.b64encode((dossier_images() / i["fichier"]).read_bytes()).decode()
        region = f'<p class="doux"><a href="{app.config["OCULARIUM"]}{escape(i["source"])}">région d’origine dans Ocularium</a></p>' if (i["source"] or "").startswith("/voir/") and not largeur and voit_lames() else ""
        return f'<p class="image"><img src="{src}" alt="{escape(poser_chiffres(legende))}"{f" width={min(largeur, i["largeur"])}" if largeur else ""}></p>' + lib + region
    out, tas = [], []
    for b in blocs(t) + [None]:
        o = b and objet(b)
        if (o or b is None) and tas: out.append(CITE.sub(cite, poser_chiffres(md.render("\n\n".join(tas)), lier))); tas = []
        if o: out.append(poser(*o))
        elif b: tas.append(b)
    return Markup("".join(out))


def mots(a, b):
    """Différence mot à mot, en HTML échappé."""
    A, B = (re.findall(r"\s+|\w+\s?|[^\w\s]", x) for x in (a, b)); out = []      # l'espace reste collée à son mot : sans le jeton « espace » partout, difflib va vingt fois plus vite
    if len(A) * len(B) > 1_500_000: return Markup("<del>{}</del><ins>{}</ins>").format(a, b)      # ponytail: au-delà de mille mots de part et d'autre, tout l'ancien puis tout le nouveau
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
    """{indice d'un paragraphe de a: indice du même paragraphe, intact, dans b}. Déplacé tel quel, c'est toujours lui : ses commentaires le suivent."""
    A, B = blocs(a), blocs(b); P = {m.a + d: m.b + d for m in difflib.SequenceMatcher(None, A, B, autojunk=False).get_matching_blocks() for d in range(m.size)}; libres = {}
    for j in sorted(set(range(len(B))) - set(P.values()), reverse=True): libres.setdefault(B[j], []).append(j)
    return P | {i: libres[x].pop() for i, x in enumerate(A) if i not in P and libres.get(x)}


# ---------- état des parties : qui a la main, depuis quand ----------
def parties(pid):
    if (vu := g.get("parties")) and vu[0] == pid:
        return vu[1]
    out = q("SELECT * FROM parties WHERE projet=? ORDER BY ordre, id", pid); miens = {b["partie"]: b["quand"] for b in q("SELECT partie, quand FROM brouillons WHERE qui=?", g.get("compte"))}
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
        pa.update(brouillon=miens.get(pa["id"]), n=v["n"], texte=v["texte"], quand=v["quand"], note=v.get("note"), etat=etat, main=main, depuis=depuis, relectures=R, attente=attente,
                  ouverts=un("SELECT count(*) c FROM commentaires c JOIN relectures r ON r.id=c.relecture WHERE r.partie=? AND r.rendue IS NOT NULL AND c.etat='ouvert'", pa["id"])["c"],
                  au_directeur=any(r["relecteur"] in directeurs for r in R), mots=len(re.findall(r"\w+", v["texte"])))
    g.parties = (pid, out)
    return out


# ---------- calendrier et alertes ----------
def jour(s): return date.fromisoformat(s[:10])
def jour_saisi(s): d = jour(s); 2000 <= d.year <= 2100 or (_ for _ in ()).throw(ValueError("date hors du siècle")); return d      # « 0001-01-01 » passait, puis le calendrier débordait sur chaque page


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
    for x in tirages(p["id"]):
        if x["perime"]: A.append(("att", f"Tableau « {x['cle']} » : les données « {x['nom']} » ont changé depuis.", f"{url}/donnees/{x['donnee']}"))
    for a in analyses(p["id"]).values():
        if a["perime"] and any(sert(a["n"], x["texte"]) for x in parties(p["id"])): A.append(("att", f"Calcul n° {a['n']} : les données « {a['nom']} » ont changé depuis.", f"{url}/stats/{a['n']}"))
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
    """Journal dans la base, puis envoi, sans pièce jointe. Avec un serveur SMTP réglé dans Paramètres : à la personne elle-même, MAILS_JOUR par jour au plus. Sinon, avec --mail-script : tout vers la seule adresse d'essai."""
    corps = f"{corps}\n\n{'https://' + app.config['HOTE'].split()[0] + lien if app.config['HOTE'] else lien}"
    m = lire_courrier(); vers_ = adresse_de(a) if m and not p["demo"] else None
    deja = un("SELECT count(*) c FROM mails WHERE quand>=? AND parti LIKE 'env%' AND (a=? OR ?)", date.today().isoformat(), a["nom"], not m)["c"]
    actif = bool(m) or app.config["MAIL_SCRIPT"] and app.config["MAIL_A"]
    parti = "non envoyé : envoi coupé" if not actif else "non envoyé : la thèse fictive n'écrit à personne" if m and p["demo"] else "non envoyé : pas d'adresse pour cette personne" if m and not vers_ else "non envoyé : plafond du jour atteint" if deja >= MAILS_JOUR else "envoi en cours"
    i = ecrire("INSERT INTO mails(projet,a,objet,corps,quand,parti) VALUES(?,?,?,?,?,?)", p["id"], a["nom"], objet, corps, maintenant(), parti)
    g.parti = parti
    if parti == "envoi en cours":
        k = (f"[Imprimatur] {objet}", corps, m, vers_) if m else (f"[Imprimatur, maquette] {objet}", f"Maquette : ce mail irait à {a['nom']} ({a['role']}).\n\n{corps}")
        threading.Thread(target=_envoyer, args=(base(), i, *k), daemon=True).start()


def adresse_de(a):
    """L'adresse notée dans le manuscrit, sinon celle du compte, s'il est ouvert."""
    return a.get("mail") or next((c["mail"] for x in (a.get("compte") or "").split() if (c := un("SELECT mail FROM comptes WHERE cle=? AND actif=1", x)) and c["mail"]), None)


def _envoyer(db, i, objet, corps, m=None, vers_=None):
    try:
        if m: courrier.envoyer(m, vers_, objet, corps)
        else: subprocess.run([sys.executable, app.config["MAIL_SCRIPT"], "--subject", objet, "--body", "-", "--to", app.config["MAIL_A"]], input=corps, text=True, check=True, capture_output=True, timeout=60)
        etat = "envoyé"
    except Exception as e:                      # jamais le détail : il peut contenir l'adresse ou un identifiant
        etat = f"échec de l'envoi : {e}" if isinstance(e, courrier.Panne) else f"échec de l'envoi ({type(e).__name__})"
    con = ouvrir(db)
    try:
        with con: con.execute("UPDATE mails SET parti=? WHERE id=?", (etat, i))
    finally: con.close()


# ---------- références ----------
def simple(s): return re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKD", html.unescape(re.sub(r"<[^<>]+>", "", s or ""))).encode("ascii", "ignore").decode().lower()).strip()
def annee(c): return str(((c.get("issued") or {}).get("date-parts") or [[""]])[0][0] or "")
def auteur(c): a = (c.get("author") or [{}])[0]; return a.get("family") or a.get("literal") or a.get("name") or ""
def titre(c): t = c.get("title") or ""; return html.unescape(t[0] if isinstance(t, list) and t else t or "")


def initiales(p): return "".join(m if m.isupper() and len(m) < 4 else m[0] for m in re.sub(r"[^\w\s-]", "", p).replace("-", " ").split())      # « Claude Jean » et « CJ » → CJ


def ref_saine(c):
    """Une référence venue d'un fichier a la forme attendue : sinon la page Références, qui porte le bouton pour la retirer, tomberait avec elle."""
    try: return isinstance(c, dict) and bool(titre(c)) and isinstance(c.get("DOI") or "", str) and bool(vancouver(c)) and annee(c) is not None and auteur(c) is not None
    except Exception: return False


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
                return 200, json.loads(r.read(16 << 20))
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
        with donnees.ouvreur().open(urllib.request.Request(ZOTERO + u, headers={"Zotero-API-Version": "3", "User-Agent": "imprimatur/0.1"} | ({"Zotero-API-Key": z["cle"]} if z.get("cle") else {})), timeout=25) as r:      # une redirection emporterait la clé
            return json.loads(r.read(32 << 20)), int(r.headers.get("Total-Results") or 0)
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
            r = next((r for r in libres if r["zkey"] == zkey), None) or (doi and next((r for r in libres if not r["zkey"] and signe(r["c"])[0] == doi), None)) or next((r for r in libres if not r["zkey"] and simple(titre(c)) and signe(r["c"])[1] == ti and not (doi and signe(r["c"])[0])), None)      # deux « Reply » de la même année, DOI différents, ne sont pas la même référence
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
    con = None
    try:
        con = ouvrir(db)
        for r in con.execute("SELECT * FROM refs WHERE projet=? ORDER BY id", (pid,)).fetchall():
            try: etat, detail = controler(json.loads(r["csl"]))
            except Exception: etat, detail = "introuvable", "référence mal formée : retire-la, puis ajoute-la de nouveau"
            with con:
                con.execute("UPDATE refs SET etat=?, detail=?, verifie=? WHERE id=? AND csl=?", (etat, detail, maintenant(), r["id"], r["csl"]))
            time.sleep(1)                       # Crossref limite les demandes rapprochées
    finally:
        if con is not None: con.close()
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
@app.template_filter("octets")
def octets_fr(n):
    for u in ("octets", "ko", "Mo", "Go"):
        if n < 1000 or u == "Go": return f"{n:.{0 if u == 'octets' else 1}f} {u}".replace(".", ",")
        n /= 1000


@app.template_filter("fr")
def fr(d, an=True):
    if not d: return ""
    d = jour(d) if isinstance(d, str) else d
    return f"{'1er' if d.day == 1 else d.day} {'janv. févr. mars avril mai juin juill. août sept. oct. nov. déc.'.split()[d.month - 1]}" + (f" {d.year}" if an else "")


@app.template_filter("il_y_a")
def il_y_a(s):
    n = (date.today() - jour(s)).days
    return "aujourd'hui" if n <= 0 else "hier" if n == 1 else f"il y a {n} jours"


app.jinja_env.globals.update(plan=plan, affichage=lambda: affichage(), NON_REPRIS=retour.NON_REPRIS, nouveautes=lambda: nouveautes(), SANS_TOTP=lambda: app.config["SANS_TOTP"], OCULARIUM=lambda: app.config["OCULARIUM"], jouable=jouable, VISITES=lambda: bool(app.config["VISITES"]), ROLES_=ROLES, APPELS=APPELS, nom=nom, AVIS=AVIS, jj=jj, g=g, PAGINATIONS=PAGINATIONS)


def page(gabarit, onglet="manuscrit", code=200, **k): return render_template(gabarit, p=g.p, onglet=onglet, m=g.m, **k), code
JETON = re.compile(r"(/(?:lire|invitation)/|billet=)[\w.~%-]+")
def masquer(s): return JETON.sub(r"\1…", s)      # la base ne garde que l'empreinte d'un lien : le journal d'accès ne doit pas garder le lien lui-même
def champ(n): return request.form.get(n, "").strip() if request.method == "POST" else ""      # seul un POST écrit : les garde-fous de rôle, d'origine et d'archive ne regardent que lui


LONG = 300_000      # signes d'une partie : au-delà d'une thèse entière, et le rendu Markdown devient lent pour tout le monde


def texte_poste(n="texte", plafond=LONG):
    t = propre(request.form.get(n, "")); len(t) > plafond and abort(Response(f"Texte trop long : {plafond} signes au plus.", 413)); return t


def mes_projets(): return q("SELECT * FROM projets WHERE id=?", g.lien["projet"]) if g.get("lien") else [p for p in q("SELECT * FROM projets ORDER BY demo, id") if p["demo"] or any(g.compte in (m["compte"] or "").split() for m in q("SELECT compte FROM membres WHERE projet=?", p["id"]))]


@app.route("/")
def accueil():
    P = [p for p in mes_projets() if not p["archive"]]
    for p in P:
        p["these"] = projet(p["id"])["these"]; p["parties"], p["alertes"] = parties(p["id"]), alertes(p); p["suivant"] = next((j for j in calendrier(p) if not j["ok"]), None); p["reste"] = un("SELECT count(*) c FROM taches WHERE projet=? AND fait IS NULL", p["id"])["c"] if not p["source"] or g.m["role"] == "interne" else 0      # liste de travail de l'auteur
    return render_template("accueil.html", P=P, p=None, m=None, SV=etat_sauvegarde() if g.admin else None)


@app.route("/p/<int:pid>")
def manuscrit(pid):
    p = projet(pid); J = calendrier(p); A_ = request.args
    return page("projet.html", L=plan_de(p, parties(pid)), ouvert=A_.get("plan"), souci=A_.get("souci"), fait="fait" in A_, ou=A_.get("ou", 0, int), sans_auteur=not interne()["nom"], P=parties(pid), A=alertes(p), suivant=next((j for j in J if not j["ok"]), None), marge=marge(p, J) if J else None, T=q("SELECT * FROM taches WHERE projet=? ORDER BY fait IS NOT NULL, id", pid))


def plan_de(p, P):
    """Le plan du manuscrit : une ligne par partie, puis par titre, avec les gestes que la personne connectée peut y faire. Une partie encore reprise d'un fichier tenu ailleurs garde son texte : y toucher couperait la reprise."""
    TT, L, ecrit = [titres_de(propre(x["texte"])) for x in P], [], g.m["role"] == "interne"; libre_ = [ecrit and not (p["source"] and x["note"] == "importée") for x in P]
    for i, x in enumerate(P):
        G = {a: j for a, j in (("monter", i - 1), ("descendre", i + 1)) if 0 <= j < len(P)} | {"apres": i} | ({} if p["source"] else {"renommer": i}) | ({"supprimer": i} if not x["n"] and len(P) > 1 else {}) | ({"dedans": i} if libre_[i] else {})
        L.append(dict(pa=x, k=None, r=0, cle=str(x["id"]), titre=x["titre"], brut=x["titre"], bloc=None, G=G if ecrit or g.m["role"] == "directeur" else {}))
        L += [dict(pa=x, k=k, r=r + 1, cle=f"{x['id']}-{k}", titre=ti, brut=TT[i][k][2], bloc=b, G={a: ou for a, ou in gestes(TT, i, k)[1].items() if libre_[ou[0]]} if libre_[i] else {}) for k, (r, ti, b) in enumerate(plan(x["texte"]))]
    return L


@app.post("/p/<int:pid>/plan")
def regler_plan(pid):
    """Un geste du plan. Une partie change de rang ou de titre ; un titre du texte part avec tout ce qu'il couvre, et chaque texte touché devient une nouvelle version. Tout ou rien."""
    p = projet(pid, "interne", "directeur"); acte, k, neuf = champ("acte"), request.form.get("rang", type=int), re.sub(r"\s+", " ", champ("titre")).lstrip("# ")[:200]; paid = request.form.get("partie", 0, int); partie(pid, paid)
    if acte not in ("monter", "descendre", "gauche", "droite", "renommer", "dedans", "apres", "supprimer") or acte in ("renommer", "dedans", "apres") and not neuf: abort(400)
    if (k is not None or acte == "dedans") and g.m["role"] != "interne": abort(403)      # toucher au texte, c'est écrire
    def vers_(paid, k=None, **plus): cle = str(paid) if k is None else f"{paid}-{k}"; return redirect(f"/p/{pid}?{urllib.parse.urlencode({'plan': cle} | plus)}#plan-{cle}")
    with seul() as b:
        g.pop("parties", None); P = parties(pid); l = next((l for l in plan_de(p, P) if l["pa"]["id"] == paid and l["k"] == k), None)
        if not l or acte not in l["G"] or (k is not None or acte == "dedans") and champ("n") != str(l["pa"]["n"]): return vers_(paid, souci="change")      # la page affichée n'est plus à jour
        x, ids = l["pa"], [y["id"] for y in P]; i = ids.index(paid)
        if k is None and acte != "dedans":
            neuf = neuf[:120]
            if acte in ("renommer", "apres") and any(cle_titre(y["titre"]) == cle_titre(neuf) for y in P if acte == "apres" or y is not x): return vers_(paid, souci="titre")      # « Reprendre mon travail » reconnaît une partie à son titre
            if acte == "renommer": b.execute("UPDATE parties SET titre=? WHERE id=?", (neuf, paid))
            elif acte == "apres": paid = b.execute("INSERT INTO parties(projet,titre) VALUES(?,?)", (pid, neuf)).lastrowid; ids.insert(i + 1, paid)
            elif acte == "supprimer":
                if un("SELECT 1 FROM brouillons WHERE partie=?", paid): return vers_(paid, souci="pleine")
                b.execute("DELETE FROM lectures WHERE partie=?", (paid,)); b.execute("DELETE FROM parties WHERE id=?", (paid,)); ids.remove(paid); paid = ids[max(i - 1, 0)]
            else: j = l["G"][acte]; ids[i], ids[j] = ids[j], ids[i]
            b.executemany("UPDATE parties SET ordre=? WHERE id=?", [*map(tuple, enumerate(ids))]); return vers_(paid)
        T, (y, j) = retoucher([propre(z["texte"]) for z in P], i, k, acte, neuf)
        for z in T:
            if P[z]["brouillon"]: return vers_(paid, k, souci="brouillon", ou=ids[z])      # il partirait de l'ancien plan, et reviendrait dessus
            if len(T[z]) > LONG: abort(Response(f"Texte trop long : {LONG} signes au plus.", 413))
        dit = f"« {l['titre'][:80]} » "; dit = {i: dit + f"passé dans « {P[y]['titre']} »", y: dit + f"venu de « {x['titre']} »"} if y != i else {i: f"« {neuf[:80]} » ajouté" if acte in ("dedans", "apres") else dit + {"monter": "monté", "descendre": "descendu", "gauche": "décalé à gauche", "droite": "décalé à droite", "renommer": f"renommé « {neuf[:80]} »"}[acte]}
        for z, t in T.items():
            if t != P[z]["texte"]: b.execute("INSERT INTO versions(partie,n,texte,par,quand,note) VALUES(?,?,?,?,?,?)", (ids[z], P[z]["n"] + 1, t, g.m["id"], maintenant(), "plan : " + dit[z]))
        if y != i:      # un tableau tiré d'un jeu de données part avec son paragraphe
            for r in q("SELECT id, cle FROM tirages WHERE partie=?", paid):
                if f"{{#tbl:{r['cle']}}}" in T[y] and f"{{#tbl:{r['cle']}}}" not in T[i]: b.execute("UPDATE tirages SET partie=? WHERE id=?", (ids[y], r["id"]))
        return vers_(ids[y], j, fait=1)


@app.post("/p/<int:pid>/comme")
def comme(pid):
    p = projet(pid)
    if not (jouable(p) and champ("membre") in {str(m["id"]) for m in g.membres}):
        abort(403)
    r = redirect(f"/p/{pid}"); r.set_cookie("comme", champ("membre"), samesite="Lax", httponly=True, secure=app.config["PORTE"].sur())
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
    projet(pid); partie(pid, paid); pa = next(x for x in parties(pid) if x["id"] == paid); num = numeros(pid); ouverte(paid)
    mienne = next((r for r in pa["attente"] if r["relecteur"] == g.m["id"]), None)
    return page("partie.html", enregistre=session.pop("enregistre", "") == f"{pid}-{paid}", pa=pa, plan=plan(pa["texte"]), B=[rendre(b, num) for b in blocs(pa["texte"])], F=fils(paid, pa["texte"]), mienne=mienne,
                V=q("SELECT * FROM versions WHERE partie=? ORDER BY n DESC", paid), relecteurs=[m for m in g.membres if m["role"] in ("directeur", "relecteur") and joignable(m) and m["id"] not in {r["relecteur"] for r in pa["attente"]}])


@app.route("/p/<int:pid>/partie/<int:paid>/ecrire", methods=["GET", "POST"])
def ecrire_partie(pid, paid):
    dit_ref = lambda k, c: " ".join(str(x) for x in (((c.get("author") or [{}])[0].get("family") or k), (((c.get("issued") or {}).get("date-parts") or [[""]])[0] or [""])[0]) if x) + (" · " + titre(c)[:60] if titre(c) else "")      # « Khong 2016 · Sampling… » plutôt que la clé
    projet(pid, "interne"); partie(pid, paid); pa = next(x for x in parties(pid) if x["id"] == paid); refs = dict(refs=[(r["cle"], dit_ref(r["cle"], json.loads(r["csl"]))) for r in q("SELECT cle, csl FROM refs WHERE projet=? ORDER BY cle", pid)], objets=list({f["cle"]: f | {"legende": poser_chiffres(f["legende"])} for f in figures_de(pid)}.values()), images=sorted(images(pid)), chiffres=[(f"stat:{n}.{k}", f"{v} ({DITS.get(k, k)}, calcul n° {n})") for n, a in analyses(pid).items() for k, v in a["R"]["chiffres"].items()])
    b = un("SELECT * FROM brouillons WHERE partie=? AND qui=?", paid, g.compte)
    if request.method == "GET":
        return page("ecrire.html", pa=pa, texte=b["texte"] if b else pa["texte"], base=b["base"] if b else pa["n"], refs=refs, conflit=False, b=b)
    texte = texte_poste()
    with seul():                                # deux enregistrements au même instant : le second voit la version du premier
        g.pop("parties"); pa = next(x for x in parties(pid) if x["id"] == paid); conflit = texte != pa["texte"] and champ("base") != str(pa["n"])
        if texte != pa["texte"] and not conflit: ecrire("INSERT INTO versions(partie,n,texte,par,quand,note) VALUES(?,?,?,?,?,?)", paid, pa["n"] + 1, texte, g.m["id"], maintenant(), champ("note"))
        if not conflit: ecrire("DELETE FROM brouillons WHERE partie=? AND qui=?", paid, g.compte)
        if texte != pa["texte"] and not conflit: flash(f"Version {pa['n'] + 1} enregistrée.", "ok")
    if conflit: return page("ecrire.html", pa=pa, texte=texte, base=pa["n"], refs=refs, conflit=True, b=b, code=409)
    session["enregistre"] = f"{pid}-{paid}"      # dit à la page suivante d'effacer la copie du navigateur ; un simple « ?enregistre= » dans un lien reçu l'effaçait aussi
    return redirect(f"/p/{pid}/partie/{paid}?enregistre={paid}")


@app.post("/p/<int:pid>/partie/<int:paid>/brouillon")
def garder_brouillon(pid, paid):
    """Ce qui se tape, gardé au fil de l'eau : ni version, ni signal aux relecteurs, et personne d'autre ne le voit.
    jeton : l'état que ce navigateur a vu. Un autre appareil a écrit depuis : 409, rien n'est écrasé."""
    projet(pid, "interne"); partie(pid, paid); texte = texte_poste(); jeton = ""
    with seul():
        b = un("SELECT jeton, quand FROM brouillons WHERE partie=? AND qui=?", paid, g.compte) or {"jeton": "", "quand": ""}; v = un("SELECT n, texte, par FROM versions WHERE partie=? ORDER BY n DESC LIMIT 1", paid) or {"n": 0, "texte": "", "par": None}
        if champ("jeton") != b["jeton"]: return {"quand": b["quand"]}, 409
        if champ("acte") == "jeter" or texte == v["texte"]: ecrire("DELETE FROM brouillons WHERE partie=? AND qui=?", paid, g.compte)
        else: jeton = secrets.token_hex(8); ecrire("INSERT OR REPLACE INTO brouillons(partie,qui,texte,base,jeton,quand) VALUES(?,?,?,?,?,?)", paid, g.compte, texte, min(request.form.get("base", 0, int), v["n"]), jeton, maintenant())
    return {"jeton": jeton, "version": v["n"], "par": nom(v["par"])}


@app.post("/p/<int:pid>/apercu")
def apercu(pid):
    projet(pid); t = texte_poste(); paid = request.form.get("partie", 0, int)      # numéros du manuscrit entier, avec ce texte à la place de l'ancien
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
    qui = next((m for m in g.membres if m["role"] in ("directeur", "relecteur") and joignable(m) and str(m["id"]) == champ("relecteur")), None) if g.m["role"] == "interne" else g.m
    if not qui or not pa["n"]: abort(400)
    with seul():
        r = (un("SELECT id FROM relectures WHERE partie=? AND relecteur=? AND rendue IS NULL", paid, qui["id"]) or {}).get("id"); neuve = not r
        if neuve: r = ecrire("INSERT INTO relectures(partie,n,relecteur,demandee) VALUES(?,?,?,?)", paid, pa["n"], qui["id"], maintenant())
        if neuve and g.m["role"] == "interne":
            mail(p, qui, f"Relecture demandée : {pa0['titre']}", f"{g.m['nom']} te demande de relire « {pa0['titre']} », version {pa['n']}.", f"/p/{pid}/relecture/{r}")
        if g.m["role"] == "interne": flash(f"Relecture de la version {pa['n']} demandée à {qui['nom']}." if neuve else f"{qui['nom']} a déjà cette relecture à rendre : rien de plus n'est parti.", "ok" if neuve else "att")
    return redirect(f"/p/{pid}/partie/{paid}" if g.m["role"] == "interne" else f"/p/{pid}/relecture/{r}")


def nouveautes():
    """Ce qui attend la personne connectée, du plus récent au plus ancien : relectures à rendre, et ce que d'autres ont fait dans une partie depuis qu'elle l'a ouverte (30 jours au plus).
    Qui écrit voit les relectures rendues, les réponses et les versions des autres ; qui relit, les demandes et les réponses à ses remarques. Dans la thèse fictive : selon le rôle joué."""
    if not g.get("compte") or g.lecture: return []
    N, noms, limite = [], {m["id"]: m["nom"] for m in q("SELECT id, nom FROM membres")}, (datetime.now() - timedelta(30)).isoformat()
    for m in q("SELECT m.id, m.projet, m.role, m.compte, p.demo FROM membres m JOIN projets p ON p.id=m.projet WHERE p.archive IS NULL AND coalesce(m.lecture,0)=0"):
        if g.compte not in (m["compte"] or "").split() and not (g.admin and (m["demo"] or app.config["VISITES"]) and str(m["id"]) == request.cookies.get("comme")): continue
        N += map(dict, bd().execute("""SELECT e.*, pa.titre, pa.projet, p.titre manuscrit, e.quand > :limite AND e.quand > coalesce((SELECT quand FROM lectures WHERE membre=:m AND partie=e.partie),'') neuf FROM (
              SELECT 'demande' genre, id, partie, demandee quand, NULL qui, NULL avis, 0 n FROM relectures WHERE relecteur=:m AND rendue IS NULL
              UNION ALL SELECT 'rendue', r.id, partie, rendue, relecteur, avis, (SELECT count(*) FROM commentaires WHERE relecture=r.id) FROM relectures r WHERE :ecrit AND rendue IS NOT NULL AND relecteur<>:m
              UNION ALL SELECT 'reponse', x.id, r.partie, x.quand, x.par, NULL, 0 FROM reponses x JOIN commentaires c ON c.id=x.commentaire JOIN relectures r ON r.id=c.relecture WHERE r.rendue IS NOT NULL AND x.par<>:m AND (:ecrit OR r.relecteur=:m)
              UNION ALL SELECT 'version', id, partie, quand, par, NULL, n FROM versions WHERE :ecrit AND par<>:m AND coalesce(note,'')<>'importée') e
            JOIN parties pa ON pa.id=e.partie JOIN projets p ON p.id=pa.projet WHERE pa.projet=:p AND (neuf OR e.genre='demande')""", dict(m=m["id"], p=m["projet"], ecrit=m["role"] == "interne", limite=limite)))
    for x in N:
        qui, r = noms.get(x["qui"], "?"), f"{x['n']} remarque{'s' if x['n'] > 1 else ''}"; x["cle"] = f"{x['genre']}{x['id']}"; x["lien"] = f"/p/{x['projet']}/" + (f"relecture/{x['id']}" if x["genre"] == "demande" else f"partie/{x['partie']}")
        x["dit"] = {"demande": "Relecture demandée", "rendue": f"{qui} a relu : {AVIS.get(x['avis'], '')}{', ' + r if x['n'] else ''}", "reponse": f"{qui} a répondu à une remarque", "version": f"{qui} a écrit la version {x['n']}"}[x["genre"]]
    return sorted(N, key=lambda x: (x["neuf"], x["quand"]), reverse=True)


@app.route("/nouveautes")
def liste_nouveautes(): return jsonify([{k: x[k] for k in ("cle", "dit", "titre", "manuscrit", "lien")} for x in nouveautes() if x["neuf"]])


def ouverte(paid):
    """La personne vient de voir cette partie."""
    if g.m["id"] and not g.lecture: ecrire("INSERT INTO lectures VALUES(?,?,?) ON CONFLICT(membre,partie) DO UPDATE SET quand=excluded.quand", g.m["id"], paid, maintenant())


def ma_relecture(pid, rid):
    p = projet(pid, "directeur", "relecteur")
    r = un("SELECT r.*, pa.titre, v.texte FROM relectures r JOIN parties pa ON pa.id=r.partie JOIN versions v ON v.partie=r.partie AND v.n=r.n WHERE r.id=? AND pa.projet=? AND r.relecteur=?", rid, pid, g.m["id"]) or abort(404)
    return p, r


@app.route("/p/<int:pid>/relecture/<int:rid>")
def relire(pid, rid):
    p, r = ma_relecture(pid, rid)
    if r["rendue"] or p["archive"]: return redirect(f"/p/{pid}/partie/{r['partie']}")      # archivé : la relecture attend que le manuscrit sorte des archives
    ouverte(r["partie"])
    num, B = numeros(pid), blocs(r["texte"]); C = q("SELECT * FROM commentaires WHERE relecture=? ORDER BY id", rid)
    for c in C: c["diff"] = mots(B[c["bloc"]], c["propose"]) if c["propose"] else None
    avant = un("SELECT r.n, v.texte FROM relectures r JOIN versions v ON v.partie=r.partie AND v.n=r.n WHERE r.partie=? AND r.relecteur=? AND r.rendue IS NOT NULL ORDER BY r.rendue DESC, r.id DESC LIMIT 1", r["partie"], g.m["id"])
    intacts = set(places(avant["texte"], r["texte"]).values()) if avant else set()
    return page("relire.html", r=r, C=C, avant=avant, B=[dict(i=i, src=b, html=rendre(b, num), neuf=bool(avant) and i not in intacts, C=[c for c in C if c["bloc"] == i]) for i, b in enumerate(B)])


@app.post("/p/<int:pid>/relecture/<int:rid>/commenter")
def commenter(pid, rid):
    _, r = ma_relecture(pid, rid); B = blocs(r["texte"]); i = request.form.get("bloc", -1, int)
    if r["rendue"] or not 0 <= i < len(B): abort(400)
    propose = texte_poste("propose", 20_000); propose = None if not propose or propose == B[i] else propose; texte = champ("texte") or ("Correction proposée." if propose else "")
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
    with seul():
        neuve = ecrire_si("UPDATE relectures SET rendue=?, avis=?, resume=? WHERE id=? AND rendue IS NULL", maintenant(), avis, champ("resume"), rid)      # un double clic n'envoie qu'un mail
        for i in (m for m in g.membres if m["role"] == "interne" and neuve):
            n = len(C); s = "s" if n > 1 else ""
            mail(p, i, f"{r['titre']} : {AVIS[avis]}", f"{g.m['nom']} a relu « {r['titre']} », version {r['n']}.\nAvis : {AVIS[avis]}. {n or 'Aucun'} commentaire{s}, dont {sum(bool(c['propose']) for c in C)} avec correction proposée."
                 + (f"\n\n« {champ('resume')} »" if champ("resume") else ""), f"/p/{pid}/partie/{r['partie']}")
    if neuve: flash(f"Relecture rendue : {AVIS[avis]}, {len(C) or 'aucun'} commentaire{'s' if len(C) > 1 else ''}. L'interne en est averti.", "ok")
    return redirect(f"/p/{pid}/partie/{r['partie']}")


@app.post("/p/<int:pid>/commentaire/<int:cid>")
def repondre(pid, cid):
    projet(pid)
    with seul(): return _repondre(pid, cid)      # le texte et la remarque changent ensemble


def _repondre(pid, cid):
    c = un("""SELECT c.*, r.partie, r.n, r.relecteur, v.texte vt FROM commentaires c JOIN relectures r ON r.id=c.relecture JOIN parties pa ON pa.id=r.partie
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
            ecrire("UPDATE projets SET visee=?, limite=? WHERE id=?", jour_saisi(champ("visee")).isoformat(), jour_saisi(champ("limite")).isoformat(), pid)
        elif acte in ("fait", "defait"):
            ecrire("UPDATE jalons SET fait=? WHERE id=? AND projet=?", maintenant() if acte == "fait" else None, int(champ("jalon")), pid)
        elif acte == "delais":
            for j in calendrier(p):
                if j["jours"] is not None and j["cle"] != "soutenance":
                    ecrire("UPDATE jalons SET jours=? WHERE id=? AND projet=?", min(max(int(champ(f"j{j['id']}")), 0), 1500), j["id"], pid)
        elif acte == "mail":
            A = alertes(p); J = calendrier(p); s = next((j for j in J if not j["ok"]), None)
            mail(p, interne() | {"role": "interne"}, "Point d'étape", (f"Prochaine échéance : {s['libelle']}, le {fr(s['vise'])}.\n\n" if s else "") + ("À surveiller :\n" + "\n".join("- " + a[1] for a in A) if A else "Rien à signaler."), f"/p/{pid}/calendrier")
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
        ecrire("DELETE FROM refs WHERE id=? AND projet=?", request.form.get("ref", 0, int), pid); return redirect(ici)
    if acte == "doi":
        doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", champ("doi"), flags=re.I); code, r = lire_json("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="")) if doi else (404, None)
        if code != 200: return redirect(ici + ("?souci=doi" if code == 404 else "?souci=panne"))
        m = r["message"]; items = [{k: m[k] for k in ("DOI", "author", "issued", "volume", "issue", "page", "type") if m.get(k)} | {"title": titre(m), "container-title": html.unescape((m.get("container-title") or [""])[0])}]
    elif acte == "zotero":
        try:
            f = request.files.get("fichier"); items = json.loads(f.read() if f and f.filename else champ("json")); items = items if isinstance(items, list) else items["items"]
            assert items and all(ref_saine(c) for c in items)
        except Exception: return redirect(ici + "?souci=json")
    else: abort(400)
    with seul():
        prises = {r["cle"] for r in q("SELECT cle FROM refs WHERE projet=?", pid)}; dois = {(json.loads(r["csl"]).get("DOI") or "").lower() for r in q("SELECT csl FROM refs WHERE projet=?", pid)} - {""}
        for c in items:
            if (c.get("DOI") or "").lower() in dois: continue
            k = cle_libre(c, prises); prises.add(k); dois.add((c.get("DOI") or "").lower()); dois.discard("")
            ecrire("INSERT INTO refs(projet,cle,csl) VALUES(?,?,?)", pid, k, json.dumps(c, ensure_ascii=False))
    return redirect(ici)


# --- l'article cité soutient-il la phrase ? Le modèle local lit, le code vérifie le passage, une personne tranche
EPMC, NCBI = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?format=json&resultType=core&query=", "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pmc&rettype=xml&id="
ABREGE = re.compile(r"\b(?:al|cf|figs?|tab|vs|dr|pr|ex|no|approx|spp?|resp|[a-z])\.$", re.I)      # ce point-là n'achève pas une phrase
EN_LECTURE, PANNES = set(), {}


def phrases(t):
    """[(phrase, celle d'avant)] : sans les titres ; une puce, une ligne de tableau ou une légende compte pour elle-même."""
    out = []
    for b in blocs(t):
        P = []
        for u in re.split(r"\n(?=\s*(?:[-*+]\s|\d+[.)]\s|\|))", "\n".join(l for l in b.split("\n") if not re.match(r"\s{0,3}#", l))):
            u = re.sub(r"(?<! al)(?<! cf)([.!?…])\s*((?:\[@[^\]]*\]\s*)+)", lambda m: f" {m[2].strip()}{m[1]} ", re.sub(r"\s+", " ", u))      # « … fin. [@x] » : l'appel va avec la phrase d'avant
            for s in re.split(r"(?<=[.!?…])\s+(?=[«\"“(*_]*\s?[A-ZÀ-ÝŒ0-9])", u.strip()):
                if P and ABREGE.search(P[-1]): P[-1] += " " + s
                elif s: P.append(s.strip())
        out += [(s, P[i - 1] if i else "") for i, s in enumerate(P)]
    return out


def couples(pid):
    """Chaque (phrase, référence citée) du texte actuel, avec le verdict déjà rendu s'il porte sur la même phrase et le même article."""
    R = {r["cle"]: r | {"doi": (json.loads(r["csl"]).get("DOI") or "").strip()} for r in q("SELECT * FROM refs WHERE projet=?", pid)}; V = {(a["cle"], a["doi"], a["phrase"]): a for a in q("SELECT * FROM appuis WHERE projet=?", pid)}; out = {}
    for x in parties(pid):
        for s, avant in phrases(poser_chiffres(x["texte"])):
            for k in cles(s):
                if k in R: out.setdefault((k, s), dict(cle=k, phrase=s, avant=avant, doi=R[k]["doi"], etat=R[k]["etat"], partie=x["id"], titre=x["titre"], appui=V.get((k, R[k]["doi"], s))))
    return list(out.values())


def designer(phrase, k):
    """La phrase telle que le modèle la lit : la référence jugée est marquée, les autres aussi."""
    def marque(m): K = [x.strip()[1:] for x in m[2].split(";")]; return m[1] + ("⟦ICI⟧" if k in K else "") + ("⟦autre⟧" if any(x != k and not est_objet(x) for x in K) else "")
    return re.sub(r"\*+|\]\((?:fig):[^)]*\)|\{#tbl:[^}]*\}|!\[", "", CITE.sub(marque, phrase)).strip()


def lire_octets(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "imprimatur/0.1"}), timeout=30) as r: return r.read(20 << 20)


def texte_article(octets):
    """Titres, paragraphes et tableaux d'un article du NCBI, sans les appels de référence ; vide si l'éditeur ne donne pas le corps."""
    def t(e): return "" if e.tag == "xref" and e.get("ref-type") == "bibr" else (e.text or "") + "".join(t(x) + (x.tail or "") for x in e)
    b = ET.fromstring(octets).find(".//body")
    return "\n\n".join(s for e in ([] if b is None else b.iter()) if e.tag in ("title", "p", "tr") and (s := re.sub(r"\s+", " ", " ".join(map(t, e)) if e.tag == "tr" else t(e)).strip()))


def article(con, doi, lire=None, octets=None):
    """(ce qui a été lu, texte) ; ("", "") si rien n'est lisible ; None si Europe PMC ne répond pas. Seul le DOI part ; l'article entier, quand il est libre, vient du NCBI."""
    a = con.execute("SELECT lu, texte FROM articles WHERE doi=?", (doi.lower(),)).fetchone()
    if a: return a["lu"], a["texte"]
    code, r = (lire or lire_json)(EPMC + urllib.parse.quote('DOI:"%s"' % doi.replace('"', "")))
    if code != 200: return None
    if not isinstance((r or {}).get("resultList"), dict): return None
    X = [x for x in r["resultList"].get("result") or [] if (x.get("doi") or "").lower() == doi.lower()]; x = max(X, key=lambda x: (x.get("isOpenAccess") == "Y", len(x.get("abstractText") or "")), default={}); net = lambda s: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()
    lu, texte, garder = "résumé", net(x.get("abstractText")), True
    if x.get("isOpenAccess") == "Y" and re.fullmatch(r"PMC\d+", x.get("pmcid") or ""):
        try: corps = texte_article((octets or lire_octets)(NCBI + x["pmcid"][3:]))
        except Exception as e: app.logger.warning("article libre illisible : %s", type(e).__name__); corps, garder = "", False      # le résumé sert aujourd'hui, l'article sera redemandé
        if corps: lu, texte = "article entier", texte + "\n\n" + corps
    if not texte: return "", ""
    texte = net(x.get("title")) + "\n\n" + texte
    if len(texte) > ia.LU_MAX: lu, texte = "début de l'article", texte[:ia.LU_MAX]
    if garder:
        with con: con.execute("INSERT OR IGNORE INTO articles VALUES(?,?,?,?)", (doi.lower(), lu, texte, maintenant()))
    return lu, texte


def lire_articles(db, pid, X, m):
    """Un article à la fois, toutes ses phrases à la suite. Chaque verdict est gardé dès qu'il est rendu : arrêtée, la lecture reprend où elle en était."""
    con = ouvrir(db); lus = {}
    try:
        for c in sorted(X, key=lambda c: c["doi"]):
            if not envoi_permis(con.execute("SELECT ia_hors FROM projets WHERE id=?", (pid,)).fetchone(), m): PANNES[pid] = "L’autorisation d’envoi a été retirée : la lecture s’est arrêtée. Ce qui est lu est gardé."; break
            if c["doi"] not in lus: lus = {c["doi"]: article(con, c["doi"])}; time.sleep(.4)
            if lus[c["doi"]] is None: PANNES[pid] = "Europe PMC ne répond pas pour certains articles. Relance plus tard : rien n’est perdu."; continue
            lu, texte = lus[c["doi"]]
            v = ia.juger(designer(c["phrase"], c["cle"]), designer(c["avant"], ""), texte, m) if texte else dict(verdict="non vérifiable", passage="", raison="Ni résumé ni article libre chez Europe PMC.")
            with con: con.execute("INSERT OR IGNORE INTO appuis(projet,cle,doi,phrase,verdict,passage,raison,lu,modele,quand) VALUES(?,?,?,?,?,?,?,?,?,?)", (pid, c["cle"], c["doi"], c["phrase"], v["verdict"], v["passage"], v["raison"], lu, m["nom"] if texte else None, maintenant()))
    except ia.Panne as e: PANNES[pid] = f"{e} La lecture s’est arrêtée ; ce qui est lu est gardé."
    except Exception as e: app.logger.warning("lecture des articles arrêtée : %s", type(e).__name__); PANNES[pid] = "Le modèle ne répond plus. Relance plus tard : ce qui est lu est gardé."
    finally: con.close(); EN_LECTURE.discard(pid)


@app.route("/p/<int:pid>/appuis")
def voir_appuis(pid):
    p = projet(pid, "interne", "directeur", "relecteur"); num = numeros(pid); C = couples(pid); m = modele_ia()
    for c in C:
        c["num"] = num.get(c["cle"]); c["html"] = Markup(CITE.sub(lambda m: m[1] + " ".join(f"<b>[{num[k]}]</b>" if k == c["cle"] else f"[{num[k]}]" for k in (x.strip()[1:] for x in m[2].split(";")) if k in num), str(escape(re.sub(r"\*+", "", c["phrase"])))))
    L = [c for c in C if c["appui"]]; ouverts = [c for c in L if not c["appui"]["decision"]]
    return page("appuis.html", "references", groupes=[(v, [c for c in ouverts if c["appui"]["verdict"] == v]) for v in ia.VERDICTS], tranches=[c for c in L if c["appui"]["decision"]], attente=len(R := [c for c in C if c["doi"] and not c["appui"]]), restent=R, total=len(C), lus=len(L),
                sans=sorted((c for c in C if not c["doi"]), key=lambda c: (c["num"] or 0, c["cle"])), livres=bool(lire_bases()), M=montrable(m), permis=bool(m) and envoi_permis(p, m), accord=json.loads(p["ia_hors"] or "null"), jetons=ia.LU_MAX // 4, encours=pid in EN_LECTURE, panne=PANNES.get(pid))


@app.route("/p/<int:pid>/livres", methods=["GET", "POST"])
def livres(pid):
    """Une phrase cherchée dans les bases du service. En POST : une phrase de manuscrit n'a rien à faire dans une adresse ni dans un journal. Rien n'est gardé."""
    projet(pid, "interne", "directeur", "relecteur"); B = lire_bases(); T = []
    phrase = re.sub(r"\s+([.,;])", r"\1", re.sub(r"⟦\w+⟧|\s+", " ", designer(poser_chiffres(champ("phrase")[:4000]), ""))).strip()[:2000] if request.method == "POST" else ""
    if phrase and B:
        if len(phrase) < 8: abort(400)
        def une(b):
            try: return b["nom"], bases.chercher(b, phrase), None
            except bases.Panne as e: return b["nom"], [], str(e)
            except Exception as e: app.logger.warning("base bibliographique illisible : %s", type(e).__name__); return b["nom"], [], "Cette base a rendu quelque chose d'illisible."
        with ThreadPoolExecutor(8) as X: T = list(X.map(une, B))
    return page("livres.html", "references", bases=[b["nom"] for b in B], phrase=phrase, trouve=T)


@app.post("/p/<int:pid>/appuis")
def regler_appuis(pid):
    p = projet(pid, "interne", "directeur"); ici = f"/p/{pid}/appuis"; m = modele_ia()
    if champ("acte") == "autoriser":            # seule la personne qui écrit ; l'hôte est celui qu'elle a lu à l'écran
        if g.m["role"] != "interne": abort(403)
        if not m or not m["hors"] or champ("hote") != m["hors"]: abort(409)
        ecrire("UPDATE projets SET ia_hors=? WHERE id=?", json.dumps({"hote": m["hors"], "par": g.m["nom"], "quand": maintenant()}, ensure_ascii=False), pid); return redirect(ici)
    if champ("acte") == "retirer": ecrire("UPDATE projets SET ia_hors=NULL WHERE id=?", pid); return redirect(ici)
    if champ("acte") == "lire":
        if not m or not envoi_permis(p, m): abort(409)
        X = [c for c in couples(pid) if c["doi"] and not c["appui"]]
        if X and pid not in EN_LECTURE:
            EN_LECTURE.add(pid); PANNES.pop(pid, None); threading.Thread(target=lire_articles, args=(base(), pid, X, m), daemon=True).start()
        return redirect(ici)
    i, d = request.form.get("appui", 0, int), champ("decision")
    if d not in ("bonne", "à revoir", ""): abort(400)
    if not ecrire_si("UPDATE appuis SET decision=?, par=?, decide=? WHERE id=? AND projet=?", d or None, d and g.m["nom"], d and maintenant(), i, pid): abort(404)
    return redirect(ici + f"#a{i}")


@app.route("/p/<int:pid>/mails")
def voir_mails(pid):
    projet(pid)
    return page("mails.html", "mails", M=q("SELECT * FROM mails WHERE projet=? ORDER BY id DESC LIMIT 50", pid))


# --- ce qui change de fichier sans changer de fiche : une donnée déposée, une image
CHANGE = {"donnees": ("copie", "lieu", "taille", "sha"), "images": ("fichier", "largeur", "hauteur", "um_px", "source", "recette")}      # ce qui suit le fichier ; son nom d'abord
def dossier_de(genre): return dossier_donnees() if genre == "donnees" else dossier_images()
def ancien(genre, objet, i): return un("SELECT * FROM anciens WHERE id=? AND genre=? AND objet=?", i, genre, objet) or abort(404)


def original(source):
    """L'image du manuscrit d'où part une figure annotée dans Ocularium, ou None."""
    return m[1] if (m := re.match(r"/figure/([\w-]+\.\w+)\?", source or "")) else None


def retenue(fichier, pid=None): return un("SELECT cle FROM images WHERE instr(source, ?) AND projet=coalesce(?, projet)", f"/figure/{fichier}?", pid)      # sans l'original, ses marques ne se déplaceraient plus


def jeter(genre, fichier, demande=False):
    """Efface un fichier que plus rien ne cite. demande : quelqu'un veut qu'il disparaisse ; une version précédente tirée de lui ne le retient pas."""
    if not fichier or un(f"SELECT 1 FROM {genre} WHERE {CHANGE[genre][0]}=?", fichier) or un("SELECT 1 FROM anciens WHERE genre=? AND fichier=?", genre, fichier): return
    if genre == "images" and (retenue(fichier) or not demande and un("SELECT 1 FROM anciens WHERE genre='images' AND instr(fiche, ?)", f"/figure/{fichier}?")): return
    (dossier_de(genre) / fichier).unlink(missing_ok=True)


def jeter_tous(genre, F):
    for f in F: jeter(genre, f)


def changer(genre, i, neuf, note):
    """Nouveau fichier pour cette fiche ; l'ancien reste dans son historique, avec qui, quand et pourquoi. Rend les fichiers à jeter, s'ils ne servent plus, une fois la base validée : en démonstration, un gros ancien ne se garde pas."""
    K = CHANGE[genre]
    with seul():
        x = un(f"SELECT * FROM {genre} WHERE id=?", i); f = dossier_de(genre) / x[K[0]]; garde = x[K[0]] != neuf[K[0]] and (not app.config["VISITES"] or f.is_file() and f.stat().st_size < 1 << 20)
        if garde: ecrire("INSERT INTO anciens(genre,objet,fichier,fiche,par,quand,note) VALUES(?,?,?,?,?,?,?)", genre, i, x[K[0]], json.dumps({k: x[k] for k in K}, ensure_ascii=False), g.m["nom"], maintenant(), note)
        ecrire(f"UPDATE {genre} SET {', '.join(k + '=?' for k in K)}, {'vu' if genre == 'donnees' else 'quand'}=? WHERE id=?", *(neuf.get(k) for k in K), maintenant(), i); g.pop("images", None)
    return [x[K[0]], original(x.get("source"))]


def oublier(genre, x):
    """Retire une fiche, son historique et leurs fichiers."""
    A = q("SELECT fichier, fiche FROM anciens WHERE genre=? AND objet=?", genre, x["id"]); F = {x[CHANGE[genre][0]], *(a["fichier"] for a in A), *(original(i.get("source")) for i in (x, *(json.loads(a["fiche"]) for a in A)))}
    with seul(): ecrire(f"DELETE FROM {genre} WHERE id=?", x["id"]); ecrire("DELETE FROM anciens WHERE genre=? AND objet=?", genre, x["id"])
    for f in F: jeter(genre, f)


def regler_ancien(genre, x):
    """Une version précédente : la reprendre, ou l'effacer pour de bon (elle montrait un nom, un numéro)."""
    a = ancien(genre, x["id"], request.form.get("ancien", 0, int)); f = json.loads(a["fiche"])
    if (o := original(f.get("source"))) and not (dossier_images() / o).is_file(): f["source"] = None      # original effacé depuis : l'image reste, ses marques sont fixées
    if champ("acte") == "revenir": jeter_tous(genre, changer(genre, x["id"], f, f"retour à la version remplacée le {fr(a['quand'])}")); flash("Version reprise. Celle d'avant est dans l'historique.", "ok")
    elif genre == "images" and (r := retenue(a["fichier"], x["projet"])): flash(f"La figure annotée « {r['cle']} » part de cette image. Mets-y d'abord une autre image, puis efface celle-ci.", "ko")
    else: ecrire("DELETE FROM anciens WHERE id=?", a["id"]); jeter(genre, a["fichier"], True); jeter(genre, original(f.get("source"))); flash("Version précédente effacée.", "ok")


# --- figures et tableaux
def est_tableau(b): return bool(re.match(r"\s*\|.*\n\s*\|[-:| ]+\|\s*(\n|$)", b))


def origine_de(pid, cle):
    """Le jeu de données d'où vient ce tableau : par « En faire un tableau », ou par un calcul. None : il est tapé dans le texte."""
    if m := re.fullmatch(r"tbl:stat-(\d{1,6})", cle): return (analyses(pid).get(int(m[1])) or {}).get("donnee")
    return next((t["donnee"] for t in tirages(pid) if "tbl:" + t["cle"] == cle), None)


def figures_de(pid):
    P, num, I = parties(pid), numeros(pid), images(pid); appels = {k for x in P for k in cles(x["texte"], objets=True)}
    O = [o[0] for x in P for b in blocs(x["texte"]) if (o := objet(b))]
    return [dict(cle=o[0], bloc=i, tableau=B[i + 1] if o[0][0] == "t" and est_tableau("".join(B[i + 1:i + 2])) else "", double=O.count(o[0]) > 1, fig=o[0][0] == "f", n=num[o[0]], legende=o[1], titre=x["titre"], partie=x["id"], appele=o[0] in appels, manque=o[0][0] == "f" and o[0][4:] not in I) for x in P for B in [blocs(x["texte"])] for i, b in enumerate(B) if (o := objet(b))]


@app.route("/p/<int:pid>/figures")
def voir_figures(pid):
    projet(pid); F = figures_de(pid); num = numeros(pid); I = images(pid); prises = {f["cle"][4:] for f in F if f["fig"]}; anciens = {}
    for a in q("SELECT a.* FROM anciens a JOIN images i ON i.id=a.objet WHERE a.genre='images' AND i.projet=? ORDER BY a.id DESC", pid): anciens.setdefault(a["objet"], []).append(a)
    perimes = {i["id"]: m[1] for i in I.values() if (m := re.search(r"&copie=([\w.-]+)", i["source"] or "")) and m[1] in I and I[m[1]]["fichier"] != original(i["source"])}
    for f in F: f["image"], f["jeu"] = I.get(f["cle"][4:]) if f["fig"] else None, None if f["fig"] else origine_de(pid, f["cle"])
    for f in F: f["html"] = rendre(f"![{f['legende']}]({f['cle']})" if f["fig"] else f"Table: {f['legende']} {{#{f['cle']}}}\n\n{f['tableau']}", num)
    nus = [dict(html=rendre(b, num), bloc=i, titre=x["titre"], partie=x["id"]) for x in parties(pid) for B in [blocs(x["texte"])] for i, b in enumerate(B) if est_tableau(b) and not (i and (o := objet(B[i - 1])) and o[0][0] == "t")]
    planches = [i | {"sources": s, "vieille": any(c in I and I[c]["quand"] > i["quand"] for c in s)} for i in I.values() if i["recette"] for s in [json.loads(i["recette"])["images"]]]
    return page("figures.html", "figures", F=F, nus=nus, planches=planches, anciens=anciens, perimes=perimes, originaux={original(i["source"]) for i in I.values()}, annoter=annoter, libres=[i for c, i in sorted(I.items()) if c not in prises], souci=request.args.get("souci"), ajoutee=request.args.get("ajoutee"), recente=I.get(request.args.get("ajoutee")), remplacee="remplacee" in request.args)


def originaux(pid):
    """{fichier: nom et µm par pixel} des images que ce manuscrit montre, a montrées, ou d'où part une figure annotée."""
    O = {}; A = q("SELECT i.cle, a.fiche FROM anciens a JOIN images i ON i.id=a.objet WHERE a.genre='images' AND i.projet=? ORDER BY a.id DESC", pid)
    I = [*q("SELECT * FROM images WHERE projet=?", pid), *(json.loads(a["fiche"]) | {"cle": a["cle"]} for a in A)]
    for i in I:
        if (i.get("largeur") or 0) * (i.get("hauteur") or 0) <= app.config["PIXELS"]: O.setdefault(i["fichier"], dict(nom=i["cle"], um=i.get("um_px")))
    for i in I:
        if (o := original(i.get("source"))) and (dossier_images() / o).is_file(): O.setdefault(o, dict(nom=i["cle"], um=None))
    return O


def annoter(i):
    """Adresse où marquer cette image dans Ocularium. Une figure calculée et une planche se redessinent : on en annote une copie."""
    copie = i["stat"] or i["recette"]; s = i["source"] if not (o := original(i["source"])) or (dossier_images() / o).is_file() else None
    return f"{app.config['OCULARIUM']}{s + '&' if s else '/figure/' + i['fichier'] + '?'}pour={i['projet']}&{'copie' if copie else 'figure'}={urllib.parse.quote(i['cle'])}"


@app.post("/p/<int:pid>/figures")
def regler_figures(pid):
    projet(pid, "interne"); ici = f"/p/{pid}/figures"
    if champ("acte") == "retirer":
        i = images(pid).get(champ("cle")) or abort(404)
        if un("SELECT 1 FROM versions v JOIN parties pa ON pa.id=v.partie WHERE pa.projet=? AND instr(v.texte, ?)", pid, f"(fig:{i['cle']})"): abort(409)      # une version, même ancienne, la montre encore
        oublier("images", i); return redirect(ici)
    if champ("acte") in ("revenir", "effacer"): regler_ancien("images", images(pid).get(champ("cle")) or abort(404)); return redirect(ici)
    vieille = images(pid).get(champ("remplace")) if champ("remplace") else None
    if champ("remplace") and (not vieille or vieille["stat"]): return redirect(ici + "?souci=remplace")      # retirée entre-temps, ou dessinée par un calcul : elle suit ses données
    f = request.files.get("image"); cle = ajouter_image(pid, f.read() if f else b"", (champ("cle") or Path(f.filename or "").stem)[:200] if f else "", nombre(champ("um")), source=s if (s := champ("source")) and SOURCE.fullmatch(s) and (not (o := original(s)) or o in originaux(pid)) else None, remplace=vieille)
    if not cle: return redirect(ici + "?souci=image")
    return redirect(f"{ici}?ajoutee={cle}{'&remplacee=1' if vieille else ''}")


def ajouter_image(pid, octets, nomf, um=None, recette=None, source=None, stat=None, remplace=None):
    """Clé de l'image rangée, ou None si ce n'est ni un PNG ni un JPEG. Le fichier d'origine n'est ni réduit ni recompressé. remplace : l'image dont elle prend la place, partout où le texte la montre."""
    try:
        with Image.open(io.BytesIO(octets), formats=("PNG", "JPEG")) as im: genre, (l, h) = im.format, im.size; im.verify()      # ces deux décodeurs seulement : pas d'EPS, que Pillow confierait à Ghostscript
        ext = {"PNG": "png", "JPEG": "jpeg"}[genre]
    except Exception: return None
    if app.config["VISITES"] and sum(f.stat().st_size for f in dossier_images().glob("*")) + len(octets) > 40 << 20: return None
    fichier = f"{hashlib.sha256(octets).hexdigest()[:24]}.{ext}"; poser(dossier_images() / fichier, octets)
    if remplace: jeter_tous("images", changer("images", remplace["id"], dict(fichier=fichier, largeur=l, hauteur=h, um_px=um, source=source, recette=recette), "refaite dans Ocularium" if source else "planche refaite" if recette else "image remplacée")); return remplace["cle"]
    with seul():
        debut = re.sub(r"[^\w-]+", "-", simple(nomf).replace(" ", "-")).strip("-")[:40] or "image"; cle, n = debut, 1; prises = {r["cle"] for r in q("SELECT cle FROM images WHERE projet=?", pid)}
        while cle in prises: n += 1; cle = f"{debut}-{n}"
        ecrire("INSERT INTO images(projet,cle,fichier,largeur,hauteur,quand,um_px,recette,source,stat) VALUES(?,?,?,?,?,?,?,?,?,?)", pid, cle, fichier, l, h, maintenant(), um, recette, source, stat); g.pop("images", None)
    return cle


# --- données
ORIGINES = {"fichier": "fichier déposé, copie figée", "chemin": "chemin sur le serveur", "adresse": "adresse web ou IP", "nominatif": "nominatives, sur une machine locale"}
LIGNES_TABLEAU = 60


def dossier_donnees(): return Path(base()).with_name("donnees")
def lectures(genre): return (app.config["RACINES_DONNEES"] if genre == "dossier" else []) if app.config["VISITES"] else [d["cible"] for d in q("SELECT cible FROM destinations WHERE sens='lecture' AND genre=?", genre) if genre == "adresse" or dossier_permis(d["cible"], "RACINES_DONNEES")]
def tirages(pid): return [t | {"perime": t["sha"] != t["actuel"] and f"{{#tbl:{t['cle']}}}" in t["texte"]} for t in q("SELECT t.*, d.nom, d.sha actuel, d.projet, (SELECT texte FROM versions v WHERE v.partie=t.partie ORDER BY n DESC LIMIT 1) texte FROM tirages t JOIN donnees d ON d.id=t.donnee WHERE d.projet=? ORDER BY t.id", pid)]


def sans_parametres(adresse): return re.split(r"[?#]", adresse)[0]      # une adresse notée avant que les paramètres soient refusés : ce qui suit « ? » peut être un jeton d'accès


def manifeste(D, joints):
    """Même forme que les manifestes de données brutes habituels. Un chemin du serveur ou d'une machine locale n'en sort jamais, un paramètre d'adresse non plus."""
    noms = {d["id"]: d["nom"] for d in D}; ou = {"fichier": "conservé au service", "chemin": "conservé au service", "nominatif": "données nominatives, conservées localement, non diffusées"}
    L = [("file", "url", "downloaded", "size_bytes", "sha256", "nature", "licence", "derived_from", "script")] + [(d["nom"], "dans cette archive" if d["id"] in joints else sans_parametres(d["lieu"]) if d["origine"] == "adresse" else ou[d["origine"]], d["quand"], d["taille"], d["sha"], d["nature"], d["licence"], noms.get(d["issu"]), d["script"]) for d in D]
    return "".join("\t".join(re.sub(r"^(?=[=+\-@])", "'", re.sub(r"\s+", " ", str(v if v is not None else ""))) for v in l) + "\n" for l in L)      # une case qui commence par = + - @ serait une formule dans un tableur


def disponibilite(D, langue):
    """Brouillon de « Data availability », à relire et à coller."""
    fr_ = langue == "fr"; X = lambda *o: [d for d in D if d["origine"] in o]; liste = lambda L: ", ".join(d["nom"] + (f" ({d['licence']})" if d["licence"] else "") for d in L); S = []
    if A := X("adresse"): S.append(("Données accessibles en ligne : " if fr_ else "Data available online: ") + " ; ".join(f"{d['nom']}, {sans_parametres(d['lieu'])}" + (f" ({d['licence']})" if d["licence"] else "") for d in A) + ".")
    if A := X("fichier"): S.append((f"Fournies en supplément : {liste(A)}." if fr_ else f"Provided as supplementary files: {liste(A)}."))
    if A := X("chemin"): S.append((f"Disponibles sur demande motivée auprès des auteurs : {liste(A)}." if fr_ else f"Available from the authors on reasonable request: {liste(A)}."))
    if X("nominatif"): S.append("Les données individuelles des patients ne peuvent pas être partagées." if fr_ else "Individual patient data cannot be shared.")
    return " ".join(S)


def octets_de(d):
    """Contenu actuel d'un jeu lisible. Les données nominatives ne passent jamais par ici."""
    if d["origine"] == "nominatif": raise donnees.Refus("Données nominatives : elles ne se lisent que sur leur machine.")
    if d["copie"]:
        try: return (dossier_donnees() / d["copie"]).read_bytes()
        except FileNotFoundError: raise donnees.Refus("Cette copie n'est plus sur le disque du serveur : remplace le fichier.")
    if d["origine"] == "adresse":
        if not donnees.adresse_permise(d["lieu"], lectures("adresse")): raise donnees.Refus("Adresse non déclarée par l'administrateur : notée, jamais ouverte.")
        return donnees.telecharger(d["lieu"], du_reseau(d["lieu"]))
    c = donnees.permis(d["lieu"], lectures("dossier"))
    if not c: raise donnees.Refus("Dossier non déclaré par l'administrateur : noté, jamais ouvert.")
    if not c.is_file(): raise donnees.Refus("Ce n'est pas un fichier." if c.exists() else "Fichier introuvable.")
    if c.stat().st_size > donnees.LU_MAX: raise donnees.Refus("Fichier de plus de 40 Mo : noté et surveillé, pas affiché.")
    return c.read_bytes()


def releve(origine, lieu):
    """Ce qu'on peut savoir d'un chemin ou d'une adresse, sans rien ouvrir qui ne soit déclaré. Refus si c'est nominatif."""
    x = dict(taille=None, modifie=None, sha=None, nombre=None, etat="noté sans être ouvert")
    if origine == "adresse" and donnees.adresse_permise(lieu, lectures("adresse")):
        o = donnees.telecharger(lieu, du_reseau(lieu)); x.update(taille=len(o), sha=hashlib.sha256(o).hexdigest(), etat="lu")
        if donnees.ext(urllib.parse.urlparse(lieu).path) in donnees.TABLEAUX: donnees.sain(o, urllib.parse.urlparse(lieu).path)
    elif origine == "chemin" and (c := donnees.permis(lieu, lectures("dossier"))):
        if not c.exists(): raise donnees.Refus("Rien à cet endroit sur le serveur.")
        if c.is_file() and donnees.ext(c.name) in donnees.TABLEAUX and c.stat().st_size <= donnees.LU_MAX: donnees.sain(c.read_bytes(), c.name)
        t, m, s, n = donnees.mesurer(c); x.update(taille=t, modifie=m, sha=s, nombre=n, etat="lu")
    return x


def du_reseau(url):
    """L'adresse reste dans le réseau du service : on la joint sans le proxy de l'environnement."""
    try: return not ia.dehors(url)
    except ia.Panne: return False


def verifier_depot(octets, nomf):
    if donnees.ext(nomf) not in donnees.TABLEAUX + donnees.IMAGES: raise donnees.Refus("Ici, seulement un CSV, un TSV, un Excel (.xlsx), un JSON, un PNG ou un JPEG. Pour le reste, donne un chemin ou une adresse.")
    donnees.image(octets) if donnees.ext(nomf) in donnees.IMAGES else donnees.sain(octets, nomf)


def deposer(octets, nomf):
    verifier_depot(octets, nomf)
    if app.config["VISITES"] and sum(f.stat().st_size for D in (dossier_donnees(), dossier_images()) if D.is_dir() for f in D.glob("*")) + len(octets) > 40 << 20: raise donnees.Refus("40 Mo au plus par visite.")
    s = hashlib.sha256(octets).hexdigest(); copie = f"{s[:24]}.{donnees.ext(nomf)}"; poser(dossier_donnees() / copie, octets)
    return dict(copie=copie, taille=len(octets), sha=s, etat="copie figée")


def suspect(*x): return any(donnees.VALEURS.fullmatch(m) for m in re.split(r"[/\\_.\s-]+", " ".join(x)))      # un numéro d'examen dans un nom de fichier
def la_donnee(pid, did): return un("SELECT * FROM donnees WHERE id=? AND projet=?", did, pid) or abort(404)


@app.route("/p/<int:pid>/donnees", methods=["GET", "POST"])
def page_donnees(pid):
    p = projet(pid, *(["interne"] if request.method == "POST" else [])); souci = None
    if request.method == "POST":
        o, lieu, f = champ("origine"), champ("lieu")[:500], request.files.get("fichier"); x = {}
        if o not in ORIGINES or champ("nature") not in ("brute", "traitée") or not champ("nom"): abort(400)
        try:
            if o == "fichier":
                if not f or not f.filename: raise donnees.Refus("Choisis un fichier.")
                lieu = re.sub(r"[^\w.() -]+", "_", Path(f.filename.replace("\\", "/")).name)[-120:]
            elif not lieu: raise donnees.Refus("Donne le chemin ou l'adresse.")
            if suspect(lieu, champ("nom")): raise donnees.Refus("Le nom ou le chemin contient ce qui ressemble à un numéro d'examen ou de sécurité sociale.")
            issu = request.form.get("issu", 0, int) or None; issu and la_donnee(pid, issu)      # tout se vérifie avant d'écrire : un fichier refusé ne reste pas sur le disque
            if o == "fichier": x = deposer(f.read(), lieu)
            elif o == "nominatif": x = {"etat": "jamais ouvert"}
            elif o == "adresse" and ("?" in lieu or "#" in lieu): raise donnees.Refus("Adresse à écrire sans rien après « ? » ou « # » : un jeton d'accès y finirait dans le manifeste et dans la déclaration de disponibilité. Donne l'adresse publique du fichier, ou dépose le fichier lui-même.")
            elif o == "adresse" and ((u := urllib.parse.urlparse(lieu if "//" in lieu else "//" + lieu)).username or u.password or "@" in u.netloc): raise donnees.Refus("Adresse à écrire sans identifiant ni mot de passe.")
            else: x = releve(o, lieu)
            x = dict(projet=pid, nom=champ("nom")[:120], nature=champ("nature"), origine=o, lieu=lieu, licence=champ("licence")[:120] or None, issu=issu, script=champ("script")[:300] or None, quand=maintenant(), vu=maintenant()) | x
            ecrire(f"INSERT INTO donnees({','.join(x)}) VALUES({','.join('?' * len(x))})", *x.values()); return redirect(f"/p/{pid}/donnees")
        except donnees.Refus as e: souci = str(e)
    D = q("SELECT * FROM donnees WHERE projet=? ORDER BY id", pid); noms = {d["id"]: d["nom"] for d in D}
    for d in D: d["parent"] = noms.get(d["issu"])
    return page("donnees.html", "donnees", D=D, visible=visible, ORIGINES=ORIGINES, souci=souci, F=request.form, dispo=disponibilite(D, p["langue"]), code=400 if souci else 200)


@app.route("/p/<int:pid>/donnees/<int:did>", methods=["GET", "POST"])
def page_donnee(pid, did):
    projet(pid, *(["interne"] if request.method == "POST" else ["interne", "directeur", "relecteur"])); d = la_donnee(pid, did); ici = f"/p/{pid}/donnees/{did}"; souci = T = None; acte = champ("acte"); lisible = d["origine"] != "nominatif" and donnees.ext(urllib.parse.urlparse(d["lieu"]).path if d["origine"] == "adresse" else d["lieu"]) in donnees.TABLEAUX
    try:
        if acte == "retirer":
            if q("SELECT 1 FROM tirages WHERE donnee=?", did) or q("SELECT 1 FROM donnees WHERE issu=?", did) or q("SELECT 1 FROM analyses WHERE donnee=?", did): raise donnees.Refus("Un tableau du manuscrit, un calcul ou un autre jeu en dépend.")
            oublier("donnees", d); return redirect(f"/p/{pid}/donnees")
        if acte in ("revenir", "effacer"): regler_ancien("donnees", d); return redirect(ici)
        if acte in ("verifier", "adopter") and d["origine"] in ("chemin", "adresse"):
            x = releve(d["origine"], d["lieu"]); meme = (x["sha"], x["taille"], x["nombre"]) == (d["sha"], d["taille"], d["nombre"]) and (x["sha"] or x["modifie"] == d["modifie"])
            if acte == "adopter" or d["etat"] == "noté sans être ouvert": ecrire("UPDATE donnees SET taille=?, modifie=?, sha=?, nombre=?, etat=?, vu=? WHERE id=?", x["taille"], x["modifie"], x["sha"], x["nombre"], x["etat"], maintenant(), did)
            else: ecrire("UPDATE donnees SET etat=?, vu=? WHERE id=?", "inchangé" if meme else "changé", maintenant(), did)
            return redirect(ici)
        if acte == "remplacer" and d["origine"] == "fichier" and (f := request.files.get("fichier")) and f.filename:
            lieu = re.sub(r"[^\w.() -]+", "_", Path(f.filename.replace("\\", "/")).name)[-120:]
            if suspect(lieu): raise donnees.Refus("Le nom ou le chemin contient ce qui ressemble à un numéro d'examen ou de sécurité sociale.")
            jeter_tous("donnees", changer("donnees", did, deposer(f.read(), lieu) | {"lieu": lieu}, "fichier remplacé")); return redirect(ici)
        brut = octets_de(d) if lisible else None
        if lisible: T = donnees.sain(brut, d["lieu"])
        if acte in ("tableau", "refaire") and T:
            t = next((t for t in tirages(pid) if t["id"] == request.form.get("tirage", 0, int)), None) if acte == "refaire" else dict(partie=request.form.get("partie", 0, int), feuille=request.form.get("feuille", ""), colonnes=json.dumps(request.form.getlist("colonne", int)))
            if not t or t["feuille"] not in T: abort(400)
            if d["sha"] != hashlib.sha256(brut).hexdigest(): raise donnees.Refus("Les données ont changé : adopte d'abord la nouvelle version.")
            partie(pid, t["partie"]); texte = next(x["texte"] for x in parties(pid) if x["id"] == t["partie"]); n = next(x["n"] for x in parties(pid) if x["id"] == t["partie"]); md_ = donnees.markdown(T, t["feuille"], json.loads(t["colonnes"]), LIGNES_TABLEAU)
            if acte == "tableau":
                debut = "d-" + (re.sub(r"[^a-z0-9]+", "-", simple(d["nom"])).strip("-")[:30] or "jeu"); cle, i = debut, 1; prises = {f["cle"] for f in figures_de(pid)}
                while f"tbl:{cle}" in prises: i += 1; cle = f"{debut}-{i}"
                neuf = f"{texte}\n\nTable: {' '.join(re.sub(r'[{}]', ' ', champ('titre')).split())[:300]} {{#tbl:{cle}}}\n\n{md_}".strip()
            else:
                cle = t["cle"]; neuf, k = re.subn(rf"(\{{#tbl:{re.escape(cle)}\}}[^\n]*\n+)(?:\|[^\n]*(?:\n|$))+", lambda m: m[1] + md_ + "\n", texte, count=1)
                if not k: raise donnees.Refus("Ce tableau n'est plus dans le texte.")
            with seul() as c:
                c.execute("INSERT INTO versions(partie,n,texte,par,quand,note) VALUES(?,?,?,?,?,?)", (t["partie"], n + 1, propre(neuf), g.m["id"], maintenant(), f"Tableau « {cle} » tiré de « {d['nom']} »"))
                if acte == "tableau": c.execute("INSERT INTO tirages(donnee,partie,cle,feuille,colonnes,sha) VALUES(?,?,?,?,?,?)", (did, t["partie"], cle, t["feuille"], t["colonnes"], d["sha"]))
                else: c.execute("UPDATE tirages SET sha=? WHERE id=?", (d["sha"], t["id"]))
            return redirect(f"/p/{pid}/partie/{t['partie']}")
        if acte: abort(400)
    except donnees.Refus as e: souci = str(e)
    except sqlite3.IntegrityError: souci = "La partie vient d'être enregistrée ailleurs. Recommence."
    bouge = None
    if d["origine"] == "chemin" and d["etat"] != "changé" and d["taille"] is not None and (c := donnees.permis(d["lieu"], lectures("dossier"))): bouge = "introuvable" if not c.exists() else "changé" if c.is_file() and donnees.mesurer(c, False)[:2] != (d["taille"], d["modifie"]) else None
    return page("donnee.html", "donnees", d=d, visible=visible, T=T or {}, souci=souci, bouge=bouge, ORIGINES=ORIGINES, tires=[t for t in tirages(pid) if t["donnee"] == did], calculs=[a for a in analyses(pid).values() if a["donnee"] == did and a["perime"]], anciens=q("SELECT * FROM anciens WHERE genre='donnees' AND objet=? ORDER BY id DESC", did), corriger=bool(T) and corrigeable(d) and donnees.tient(T), P=parties(pid), issu=d["issu"] and la_donnee(pid, d["issu"]), LIGNES_TABLEAU=LIGNES_TABLEAU, code=400 if souci and request.method == "POST" else 200)


@app.route("/p/<int:pid>/donnees/<int:did>/fichier")
def fichier_donnee(pid, did):
    projet(pid, "interne", "directeur", "relecteur"); d = la_donnee(pid, did); d["copie"] or abort(404)
    if i := request.args.get("ancien", 0, int): d = json.loads(ancien("donnees", did, i)["fiche"])
    if not (f := dossier_donnees() / d["copie"]).is_file(): abort(404)
    return send_file(f, download_name=d["lieu"], as_attachment=True, mimetype="application/octet-stream")


# --- un petit tableau se corrige à l'écran, qu'il soit dans un fichier déposé ou tapé dans le texte
class Perime(Exception): pass
def corrigeable(d): return d["origine"] == "fichier" and donnees.ext(d["lieu"]) in donnees.GRILLE
def uni(s): return re.sub(r"\r\n?", "\n", s)      # un formulaire rend tout saut de ligne en CR LF


def saisie():
    """La grille postée : (titres des colonnes, [(rang d'origine ou None, cases)]), sans les lignes à retirer ni les lignes vides. Les anciennes dans l'ordre, puis les neuves."""
    C, V, O, X = ([uni(v) for v in request.form.getlist(k)] for k in ("h", "c", "o", "retire")); n = len(C); rangs = [int(o) for o in O if re.fullmatch(r"\d{1,6}", o)]
    if not n or len(V) != len(O) * n or rangs != sorted(set(rangs)) or O != [*map(str, rangs), *[""] * (len(O) - len(rangs))]: abort(400)
    return C, [(int(o) if o else None, l) for o, l in zip(O, (V[i:i + n] for i in range(0, len(V), n))) if any(v.strip() for v in l) and not (o and o in X)]


def reporter(L, G):
    """(lignes à écrire, cases tapées, ce qui change en toutes lettres). Une case non touchée garde ses blancs et ses sauts de ligne."""
    if any(o is not None and o >= len(L) for o, _ in G): abort(400)
    S, tapees, corrigees = [], [], 0
    for o, l in G:
        A = L[o] if o is not None else [None] * len(l); neuf = [a if a is not None and uni(a) == v else v.strip() for a, v in zip(A, l)]; t = [v for a, v in zip(A, neuf) if a != v]
        S.append((o, neuf)); tapees += t; corrigees += len(t) if o is not None else 0
    if not S: raise donnees.Refus("Il ne resterait aucune ligne.")
    neuves = sum(o is None for o, _ in S); dit = lambda n, quoi, fait: [f"{n} {quoi}{'s' * (n > 1)} {fait}{'s' * (n > 1)}"] if n else []
    return S, tapees, ", ".join(dit(neuves, "ligne", "ajoutée") + dit(len(L) - len(S) + neuves, "ligne", "retirée") + dit(corrigees, "case", "corrigée"))


def grille(C, lignes, code=200, **k):
    """Trois lignes vides en bas : sans JavaScript aussi, on ajoute un cas."""
    return page("grille.html", "donnees" if k["genre"] == "donnees" else "figures", C=C, lignes=lignes + [(None, [""] * len(C))] * 3, larges=[min(max(6, len(c), *(len(l[i]) for _, l in lignes)), 28) for i, c in enumerate(C)], code=code, **k)


@app.route("/p/<int:pid>/donnees/<int:did>/modifier", methods=["GET", "POST"])
def modifier_donnee(pid, did):
    """Chaque enregistrement est une nouvelle copie figée ; l'ancienne reste dans l'historique, et ce qui en dépend est dit « à refaire »."""
    p = projet(pid, "interne"); d = la_donnee(pid, did); fiche = f"/p/{pid}/donnees/{did}"; souci, perime, code = None, False, 200
    if p["archive"] or not corrigeable(d): return redirect(fiche)
    try:
        if not donnees.tient(T := tables(d)): raise donnees.Refus("Tableau trop grand pour être corrigé à l'écran : télécharge-le, corrige-le dans ton tableur, puis remplace le fichier.")
    except donnees.Refus as e: flash(str(e), "att"); return redirect(fiche)
    f = request.values.get("feuille", next(iter(T)))
    if f not in T: abort(404)
    C, L = T[f]; lignes = list(enumerate(L))
    if request.method == "POST":
        H, G = saisie()
        try:
            if H != [uni(c) for c in C]: C = H; raise donnees.Refus("Le fichier a été remplacé entre-temps par un autre, qui n'a pas les mêmes colonnes : ta saisie, encore affichée ici, ne peut pas s'y enregistrer.")
            if champ("sha") != d["sha"]: raise Perime
            S, tapees, bilan = reporter(L, G)
            if not bilan: flash("Rien n'a changé.", "att"); return redirect(fiche)
            if x := next((v for v in tapees if donnees.VALEURS.fullmatch(v)), None): raise donnees.Refus(f"« {x} » ressemble à un numéro d'examen ou de sécurité sociale, ou à un mail. Mets plutôt un code dont la correspondance reste sur ta machine.")
            o = donnees.recrire(octets_de(d), d["lieu"], f, S)
            with seul():
                if la_donnee(pid, did)["sha"] != d["sha"]: raise Perime
                vieux = changer("donnees", did, deposer(o, d["lieu"]) | {"lieu": d["lieu"]}, bilan + (f" : {n}" if (n := champ("note")[:200]) else ""))
            jeter_tous("donnees", vieux); flash(f"Nouvelle copie figée : {bilan}.", "ok"); return redirect(fiche)
        except Perime: perime, code, lignes = True, 409, [(i if i < len(L) else None, l) for i, (_, l) in enumerate(G)]
        except donnees.Refus as e: souci, code, lignes = str(e), 400, G
    return grille(C, lignes, code, genre="donnees", nom=d["nom"] + (f", {f}" if f else ""), retour=fiche, actuel=fiche, caches=dict(sha=d["sha"], feuille=f), souci=souci, perime=perime)


@app.route("/p/<int:pid>/partie/<int:paid>/tableau/<int:bloc>", methods=["GET", "POST"])
def modifier_tableau(pid, paid, bloc):
    """Un tableau tapé dans le texte : l'enregistrer fait une version de la partie. Celui qui vient d'un jeu de données s'y corrige, sinon il ne lui correspondrait plus."""
    p = projet(pid, "interne"); partie(pid, paid); ici = f"/p/{pid}/figures"; souci, perime, code = None, False, 200; emp = lambda b: hashlib.sha256(b.encode()).hexdigest()[:16]
    if p["archive"]: return redirect(ici)

    def lu(avant=""):
        """Le tableau reconnu à son contenu : un paragraphe ajouté plus haut par un autre ne fait pas écrire à côté."""
        g.pop("parties", None); pa = next(x for x in parties(pid) if x["id"] == paid); B = blocs(pa["texte"]); i = min((i for i, b in enumerate(B) if est_tableau(b) and (emp(b) == avant if avant else i == bloc)), key=lambda i: abs(i - bloc), default=None)
        if i is None: return pa, B, i, None, [], [], []
        t = B[i].split("\n"); o = objet(B[i - 1]) if i else None; C = donnees.cases_md(t[0]); return pa, B, i, o and o[0][0] == "t" and o or None, t, C, [donnees.cases_md(l, len(C)) for l in t[2:]]
    pa, B, i, o, t, C, L = lu(); lignes = list(enumerate(L))
    if request.method == "GET" and i is None: abort(404)
    if request.method == "GET" and o and (did := origine_de(pid, o[0])): return redirect(f"/p/{pid}/donnees/{did}/modifier")
    if request.method == "POST":
        H, G = saisie(); H = [h.strip() for h in H]
        try:
            with seul():
                pa, B, i, o, t, C, L = lu(champ("avant") or "?")
                if i is None: raise Perime
                if len(H) != len(C): abort(400)
                if o and origine_de(pid, o[0]): abort(409)
                S, _, bilan = reporter(L, G); bilan = ", ".join(x for x in (bilan, "en-tête corrigé" if H != C else "") if x)
                if bilan:
                    B[i] = "\n".join([donnees.ligne_md(H) if H != C else t[0], t[1], *(donnees.ligne_md(l) if r is None or l != L[r] else t[2 + r] for r, l in S)])
                    ecrire("INSERT INTO versions(partie,n,texte,par,quand,note) VALUES(?,?,?,?,?,?)", paid, pa["n"] + 1, propre("\n\n".join(B)), g.m["id"], maintenant(), "tableau : " + bilan + (f" : {n}" if (n := champ("note")[:200]) else ""))
            flash(f"Version {pa['n'] + 1} de « {pa['titre']} » enregistrée : {bilan}." if bilan else "Rien n'a changé.", "ok" if bilan else "att"); return redirect(ici)
        except Perime:
            pa, B, i, o, t, C, L = lu(); perime, code, C, lignes = True, 409, H, [(k if len(C) == len(H) and k < len(L) else None, l) for k, (_, l) in enumerate(G)]; i = i if t and len(donnees.cases_md(t[0])) == len(H) else None
        except donnees.Refus as e: souci, code, C, lignes = str(e), 400, H, G
    return grille(C, lignes, code, genre="texte", nom=poser_chiffres(o[1]) if o and o[1] else "Tableau", retour=ici, actuel=f"/p/{pid}/partie/{paid}", caches=dict(avant=emp(B[i]) if i is not None else "?"), souci=souci, perime=perime, perdu=perime and i is None, brouillon=pa["brouillon"], partie=pa["titre"])


# --- Ocularium : la visionneuse n'a ni comptes ni copie des données, elle les demande ici
SOURCE = re.compile(r"/(voir/[0-9a-f]{20}|figure/[\w-]{1,60}\.(png|jpeg))\?[\w=.,&-]{1,400}")


def signe(sel): return URLSafeTimedSerializer(app.config["LIAISON"] or abort(404), salt=sel)


def par_liaison():
    """Compte au nom duquel Ocularium demande : clé partagée sur ce serveur, jamais par le tunnel, et jeton de session encore bon."""
    egal = lambda a, b: hmac.compare_digest(a.encode(), b.encode()); L = request.headers
    if not app.config["LIAISON"] or "CF-Connecting-IP" in L or not egal(L["X-Liaison"], app.config["LIAISON"]): return None
    c = chercher(urllib.parse.unquote(L.get("X-Compte", ""))); j, _, v = L.get("X-Jeton", "").partition(".")
    if app.config["VISITES"]: g.visiteur = v
    return c if c and egal(j, app.config["PORTE"].jeton(c)) else None


@app.route("/passe")
def passe():
    """Une seule connexion : un billet signé, bon une minute et pour ce navigateur seul. L'adresse de retour ne vient jamais de la requête."""
    etat = request.args.get("etat", ""); c = app.config["PORTE"].qui()
    if not re.fullmatch(r"[0-9a-f]{32}", etat): abort(404)
    if g.lien and not g.lien["lames"]: return redirect("/lire")
    return redirect(app.config["OCULARIUM"] + "/entrer?billet=" + signe("passe").dumps({"c": c["cle"], "j": app.config["PORTE"].jeton(c) + ("." + Path(g.visite).parent.name if app.config["VISITES"] else ""), "etat": etat}))


@app.route("/sortie")
def sortie():
    """Déconnexion demandée dans Ocularium."""
    try: c = signe("sortie").loads(request.args.get("billet", ""), max_age=60)
    except BadData: abort(404)
    if session.get("c") == c: session.clear()
    return redirect("/connexion")


def visible(d):
    """Chemin réel d'un jeu qu'Ocularium peut montrer, ou None. Jamais des données nominatives, ni un dossier non déclaré."""
    if d["origine"] == "fichier": return dossier_donnees().resolve() / d["copie"] if donnees.ext(d["copie"]) in donnees.IMAGES else None
    c = donnees.permis(d["lieu"], lectures("dossier")) if d["origine"] == "chemin" else None
    return c if c and (c.is_dir() or c.is_file() and donnees.ext(c.name) in donnees.VUES) else None


@app.route("/liaison")
def liaison():
    """Ce que le compte peut voir et où il peut envoyer une figure. Mêmes règles que les pages : la lecture seule n'ouvre pas les données."""
    if "X-Liaison" not in request.headers: abort(404)
    P = []
    for p in mes_projets():
        projet(p["id"]); D = q("SELECT * FROM donnees WHERE projet=? ORDER BY id", p["id"]) if voit_lames() else []
        peut = g.m["role"] == "interne" and not p["archive"]      # figures : ce qu'une région peut remplacer, ni un calcul ni une planche
        P.append(dict(id=p["id"], titre=p["titre"], langue=p["langue"], peut=peut, figures=[i["cle"] for i in q("SELECT cle FROM images WHERE projet=? AND stat IS NULL AND recette IS NULL ORDER BY id DESC", p["id"])] if peut else [], originaux=originaux(p["id"]) if peut else {}, donnees=[dict(id=d["id"], nom=d["nom"], chemin=str(c)) for d in D if (c := visible(d))]))
    return jsonify(nom=g.qui, lecture=g.lecture, invite=bool(g.lien), espace=Path(g.visite).parent.name if app.config["VISITES"] else "", projets=P)


def nombre(s):
    """Nombre positif saisi à la française, ou None."""
    try: v = float((s or "").replace(",", ".")); return v if 0 < v < 1e6 else None
    except ValueError: return None


@app.route("/p/<int:pid>/planche", methods=["GET", "POST"])
def faire_planche(pid):
    projet(pid, "interne"); I = sorted(images(pid).values(), key=lambda i: i["id"]); souci = None; vieille = images(pid).get(request.values.get("refaire", "")); vieille = vieille if vieille and vieille["recette"] else None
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
                cle = ajouter_image(pid, octets, champ("cle") or "planche", recette=json.dumps(dict(images=[i["cle"] for _, i in choix], colonnes=col, lettres=lettres, barre=barre), ensure_ascii=False), remplace=vieille)
                return redirect(f"/p/{pid}/figures?ajoutee={cle}{'&remplacee=1' if vieille else ''}")
    avant = json.loads((vieille or {}).get("recette") or "{}")
    return page("planche.html", "figures", vieille=vieille, I=[i for i in I if not i["recette"]], souci=souci, avant=avant, F=request.form)


@app.route("/p/<int:pid>/sigles", methods=["GET", "POST"])
def page_sigles(pid):
    projet(pid, *(["interne"] if request.method == "POST" else [])); S = liste_sigles(pid)
    if request.method == "POST":
        for x in S:
            s = request.form.get("s_" + x["sigle"], "").strip()[:200]; ecrire("INSERT INTO sigles(projet,sigle,sens,ignore) VALUES(?,?,?,?) ON CONFLICT(projet,sigle) DO UPDATE SET sens=excluded.sens, ignore=excluded.ignore", pid, x["sigle"], s if s != x["auto"] else None, int("i_" + x["sigle"] in request.form))
        return redirect(f"/p/{pid}/sigles?fait=1")
    proposer(S, g.p)
    return page("sigles.html", "sigles", S=S)


@app.route("/p/<int:pid>/figure/<cle>")
def servir_figure(pid, cle):
    projet(pid, *(["interne", "directeur", "relecteur"] if "ancien" in request.args else [])); i = images(pid).get(cle) or abort(404)
    if "ancien" in request.args: i = json.loads(ancien("images", i["id"], request.args.get("ancien", 0, int))["fiche"])
    if not (f := dossier_images().resolve() / i["fichier"]).is_file(): abort(404)
    if "vignette" in request.args:
        if i["largeur"] * i["hauteur"] > app.config["PIXELS"]: abort(404)
        try: return Response(planche.vignette(str(f), f.stat().st_mtime_ns), mimetype="image/jpeg")
        except (OSError, ValueError, SyntaxError): abort(404)
    return send_file(f, mimetype="image/" + i["fichier"].rsplit(".")[-1])


@app.route("/p/<int:pid>/original/<fichier>")
def servir_original(pid, fichier):
    """L'image telle quelle, pour Ocularium : il la demande à chaque ouverture et n'en garde pas de copie."""
    projet(pid, "interne")
    if fichier not in originaux(pid) or not (f := dossier_images().resolve() / fichier).is_file(): abort(404)
    return send_file(f)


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


CONNUS = json.loads(Path(__file__).with_name("sigles_connus.json").read_text(encoding="utf-8"))


def proposer(S, p):
    """Sens possibles d'un sigle : saisis ou développés dans mes autres manuscrits de même langue, puis liste courante. Proposés, jamais appliqués seuls."""
    connus = {}
    for a in mes_projets():
        if a["id"] != p["id"] and a["langue"] == p["langue"]:
            for r in q("SELECT sigle, sens FROM sigles WHERE projet=? AND sens IS NOT NULL AND ignore=0", a["id"]): connus.setdefault(r["sigle"], []).append(r["sens"])
            for x in sigles.relever([v["texte"] for v in q("SELECT (SELECT texte FROM versions v WHERE v.partie=pa.id ORDER BY n DESC LIMIT 1) texte FROM parties pa WHERE projet=?", a["id"]) if v["texte"]]):
                if x["sens"]: connus.setdefault(x["sigle"], []).append(x["sens"])
    for x in S: x["choix"] = [] if x["sens"] else list({simple(y): y for y in reversed(connus.get(x["sigle"], []) + CONNUS[p["langue"]].get(x["sigle"], []))}.values())[::-1]


def titre_court(l): return re.split(r"(?<=[^\W\d]{2})\. (?=[A-ZÀ-Ý0-9])", l, maxsplit=1)[0].rstrip(".")      # la première phrase de la légende, pour les tables


def produire(p, fmt):
    """(octets, nom du fichier) du manuscrit entier. Le zip est fait pour travailler ailleurs, puis revenir par /retour : jamais de données brutes ni nominatives."""
    pid = p["id"]; num, P = numeros(pid), parties(pid); nomf = f"{re.sub(r'[^a-z0-9]+', '-', simple(p['titre']))[:60].strip('-') or 'manuscrit'}.{fmt}"
    if fmt == "zip":                            # tout le manuscrit hors de l'outil : texte, images, références, lisible par pandoc et par /nouveau
        out, I = io.BytesIO(), images(pid); chemin = lambda m: f"](figures/{m[1]}.{I[m[1]]['fichier'].rsplit('.')[-1]}){{#fig:{m[1]}}}" if m[1] in I else m[0]
        tete = "".join(f"{k}: {json.dumps(v, ensure_ascii=False)}\n" for k, v in (("title", p["titre"]), ("author", p["auteurs"] or interne()["nom"]), ("affiliations", p["des"])) if v)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manuscrit.md", f"---\n{tete}---\n\n" + "\n\n".join(f"# {x['titre']}\n\n" + re.sub(r"\]\(fig:([\w.-]+)\)", chemin, x["texte"]) for x in P) + "\n")
            z.writestr("references.json", json.dumps([json.loads(r["csl"]) | {"id": r["cle"]} for r in q("SELECT cle, csl FROM refs WHERE projet=? ORDER BY id", pid)], ensure_ascii=False, indent=1))
            for c, i in I.items(): z.write(dossier_images() / i["fichier"], f"figures/{c}.{i['fichier'].rsplit('.')[-1]}")
            restees, S = [], {}
            if D := q("SELECT * FROM donnees WHERE projet=? ORDER BY id", pid):
                for d in D:
                    try:
                        if d["nature"] == "brute" or d["origine"] not in ("fichier", "chemin"): raise donnees.Refus("données brutes" if d["nature"] == "brute" else ORIGINES[d["origine"]])
                        o, n = octets_de(d), f"{d['id']}_{Path(d['lieu']).name}"
                        if donnees.ext(n) in donnees.TABLEAUX: donnees.sain(o, n)      # le fichier a pu changer depuis qu'il a été déclaré
                        elif donnees.ext(n) not in donnees.IMAGES: raise donnees.Refus("ni un tableau ni une image : rien ne peut y chercher des colonnes nominatives")
                        z.writestr("donnees/" + n, o); S[d["id"]] = hashlib.sha256(o).hexdigest()
                    except (donnees.Refus, OSError) as e: restees.append(f"- {d['nom']} : {e if isinstance(e, donnees.Refus) else 'fichier illisible'}\n")
                z.writestr("donnees/MANIFEST.tsv", manifeste(D, S))
            z.writestr("imprimatur.json", json.dumps({"parties": empreintes([(x["titre"], x["texte"]) for x in P]), "donnees": S, "chiffres": {f"stat:{n}.{k}": v for n, a in analyses(pid).items() for k, v in a["R"]["chiffres"].items()}}))
            if shutil.which("soffice"): z.writestr("manuscrit.docx", document.convertir(travail(p, [(x["titre"], x["texte"]) for x in P]), "docx", section=None).getvalue())
            z.writestr("LISEZMOI.txt", LISEZMOI + ("\nRestées au service :\n" + "".join(restees) if restees else ""))
        return out.getvalue(), nomf
    s = style(p); large = int((21 - 2 * s["marge"]) / 2.54 * 96); R = {r["cle"]: json.loads(r["csl"]) for r in q("SELECT cle, csl FROM refs WHERE projet=?", pid)}; titres = []

    def signet(m):
        titres.append((int(m[1]), f"t{len(titres)}", Markup(re.sub(r"<[^>]+>", "", m[2])))); return f'<h{m[1]}><a name="{titres[-1][1]}"></a>{m[2]}</h{m[1]}>'
    corps = []
    for x in P:
        if x["n"] and not x["texte"].strip(): continue              # vidée exprès : elle sort du document ; jamais écrite, elle reste « à écrire »
        titres.append((1, f"t{len(titres)}", x["titre"])); a = titres[-1][1]; corps.append((a, x["titre"], Markup(re.sub(r"<h([23])>(.*?)</h\1>", signet, rendre(x["texte"], num, large), flags=re.S)) if x["texte"] else None))
    if num and R: titres.append((1, "refs", "References" if p["langue"] == "en" else "Références"))
    F = list({f["cle"]: f for f in figures_de(pid)}.values()); court = lambda f: Markup(re.sub(r"</?p>", "", rendre(titre_court(CITE.sub("", poser_chiffres(f["legende"]))), num, large)))
    marque = f"§SECTION:{secrets.token_hex(8)}§" if p["these"] else None
    gabarit = render_template("export.html" if p["these"] else "export_article.html", p=p, s=s, fmt=fmt, auteur=interne()["nom"], P=corps, R=[vancouver(R[k]) for k in sorted((k for k in num if not est_objet(k)), key=num.get)], T=titres,
                              F=[(ancre(f["cle"]), f["n"], court(f)) for f in F if f["fig"]], B=[(ancre(f["cle"]), f["n"], court(f)) for f in F if not f["fig"]],
                              S=[x for x in liste_sigles(pid) if x["sens"] and not x["ignore"]], J=q("SELECT * FROM jury WHERE projet=? ORDER BY role='membre', id", pid), section_marque=marque)
    if fmt == "html": return gabarit.encode(), nomf
    return document.convertir(gabarit, fmt, premiere=corps[0][0] if corps else None, chiffres=s["pagination"], section=marque).getvalue(), nomf


@app.route("/p/<int:pid>/export.<fmt>")
def export(pid, fmt):
    if fmt not in ("docx", "pdf", "html", "zip"): abort(404)
    octets, nomf = produire(projet(pid, *(("interne", "directeur", "relecteur") if fmt == "zip" else ())), fmt)      # le zip porte des données : fermé à la lecture seule
    return send_file(io.BytesIO(octets), download_name=nomf, as_attachment=True)


# --- statistiques : stats.py calcule ; ici on choisit, on garde la trace de chaque essai, on relie le texte au calcul
DITS = {"n": "effectif", "effet": "effet", "ic": "intervalle à 95 %", "p": "p", "a": "premier groupe", "b": "second groupe", "na": "effectif du premier", "nb": "effectif du second", "rc": "rapport de cotes", "change": "cas qui changent", "ecartes": "cas incomplets", "accord": "cas d'accord", "accord_pc": "accord brut", "accord_ic": "intervalle de l'accord", "biais": "différence moyenne", "biais_ic": "intervalle de la différence", "inf": "limite basse", "sup": "limite haute",
        "sens": "sensibilité", "spec": "spécificité", "vpp": "valeur prédictive positive", "vpn": "valeur prédictive négative", "malades": "cas atteints", "autres": "cas non atteints", "seuil": "seuil"} | {f"{k}_{x}": f"{'intervalle' if x == 'ic' else 'effectifs'} de {v}" for k, v in (("sens", "la sensibilité"), ("spec", "la spécificité"), ("vpp", "la VPP"), ("vpn", "la VPN")) for x in ("ic", "n")}


def analyses(pid):
    """{numéro: dernier passage de ce calcul}, avec les passages d'avant ; perime : les données ont changé depuis."""
    if (vu := g.get("analyses")) and vu[0] == pid: return vu[1]
    out = {}
    for a in q("SELECT a.id, a.n, a.tour, a.donnee, a.sha, a.reglages, a.resultat, a.critere, a.par, a.quand, a.figure IS NOT NULL dessin, d.nom, d.sha actuel FROM analyses a JOIN donnees d ON d.id=a.donnee WHERE a.projet=? ORDER BY a.n, a.tour", pid):
        v = out.get(a["n"]); out[a["n"]] = a | {"D": json.loads(a["reglages"]), "R": json.loads(a["resultat"]), "perime": a["sha"] != a["actuel"], "passes": v["passes"] + [v] if v else []}
    g.analyses = (pid, out); return out


def sert(n, t): return f"[@stat:{n}." in t or f"{{#tbl:stat-{n}}}" in t
def lisible(d): return d["origine"] != "nominatif" and donnees.ext(urllib.parse.urlparse(d["lieu"]).path if d["origine"] == "adresse" else d["lieu"]) in donnees.TABLEAUX


COLONNES = ("groupe", "mesure", "a", "b", "reference", "patient")


def reglages(F):
    """Ce qui a été choisi dans le formulaire ; stats.py vérifie que cela a un sens."""
    D = {k: v for k in ("question", "feuille", "unite", "resume", "test", "ref", "valeur", "ordre", "malade", "positif", "sens", "seuil") if (v := F.get(k, "").strip()[:300])} | {k: v for k in (*(stats.ROLES.get(F.get("question")) or ("groupe",)), "patient") if (v := F.get(k, None, int)) is not None}
    if D.get("question") == "decrire": D["colonnes"] = F.getlist("colonnes", int)[:40]
    if D.get("unite") != "plusieurs": D.pop("patient", 0); D.pop("resume", 0)
    return D


def tables(d):
    if not lisible(d): raise donnees.Refus("Ce jeu n’est pas un tableau qu’Imprimatur sait lire.")
    o = octets_de(d)
    if d["sha"] != hashlib.sha256(o).hexdigest(): raise donnees.Refus("Les données ont changé : adopte d’abord la nouvelle version, dans leur fiche.")
    return donnees.sain(o, d["lieu"])


def compter(d, D):
    """(réglages complets, résultat, figure). Hors de toute transaction : cela peut prendre quelques secondes."""
    T = tables(d); f = D.get("feuille", "")
    if f not in T: raise donnees.Refus(f"La feuille « {f} » n’est plus dans le fichier.")
    C, L = T[f]

    def place(i, nom):      # refait sur un fichier neuf : la colonne se retrouve par son nom, elle a pu bouger
        if i < len(C) and C[i] == nom: return i
        if C.count(nom) != 1: raise donnees.Refus(f"La colonne « {nom} » n’est plus dans le fichier : fais un nouveau calcul.")
        return C.index(nom)
    chaque = lambda f, v, *w: [f(*x) for x in zip(v, *w)] if isinstance(v, list) else f(v, *w); D = D | {k: chaque(place, D[k], nom) for k, nom in D.get("entetes", {}).items()}
    R, fig = stats.calculer(C, L, D, g.p["langue"]); return D | R.pop("options") | {"test": R["test"], "entetes": {k: chaque(lambda i: C[i], D[k]) for k in ("colonnes", *COLONNES) if k in D}}, R, fig


def inscrire(d, D, R, fig, critere=None, n=None):
    """Au journal ; rend le numéro. Le même calcul sur les mêmes données n'est pas compté deux fois. n : c'est ce calcul-là, refait."""
    pid = g.p["id"]
    with seul():
        g.pop("analyses", None); A = analyses(pid)
        if n is None:
            if deja := next((a["n"] for a in A.values() if a["donnee"] == d["id"] and a["sha"] == d["sha"] and a["D"] == D), None): return deja
            if critere and (pris := next((a["n"] for a in A.values() if a["critere"] == critere), None)): raise donnees.Refus(f"Le critère principal a déjà son calcul, le n° {pris}. Celui-ci est secondaire.")
        elif A[n]["sha"] == d["sha"]: return n      # double clic : déjà refait
        n = n or max(A, default=0) + 1; v = A.get(n); k = dict(projet=pid, n=n, tour=v["tour"] + 1 if v else 1, donnee=d["id"], sha=d["sha"], reglages=json.dumps(D, ensure_ascii=False), resultat=json.dumps(R, ensure_ascii=False), figure=fig, critere=v["critere"] if v else critere, par=g.m["nom"], quand=maintenant())
        ecrire(f"INSERT INTO analyses({','.join(k)}) VALUES({','.join('?' * len(k))})", *k.values()); g.pop("analyses", None)
    return n


@app.route("/p/<int:pid>/stats", methods=["GET", "POST"])
def page_stats(pid):
    projet(pid, *(["interne", "directeur"] if request.method == "POST" else ["interne", "directeur", "relecteur"]))
    if request.method == "POST":
        if not (t := champ("critere")): abort(400)
        ecrire("INSERT INTO criteres(projet,texte,par,quand) VALUES(?,?,?,?)", pid, t[:400], g.m["nom"], maintenant()); return redirect(f"/p/{pid}/stats")
    A = analyses(pid); K = q("SELECT * FROM criteres WHERE projet=? ORDER BY id DESC", pid); tests = sum("p" in a["R"]["brut"] for a in A.values())
    for k in K: k["avant"] = sum(min([a, *a["passes"]], key=lambda x: x["tour"])["quand"] < k["quand"] for a in A.values())
    return page("stats.html", "stats", A=sorted(A.values(), key=lambda a: -a["n"]), K=K, tests=tests, hasard=round(100 * (1 - .95 ** tests)), J=[d for d in q("SELECT * FROM donnees WHERE projet=? ORDER BY id", pid) if lisible(d)], Q=stats.QUESTIONS, LIB=stats.LIBELLES, dans={n: [x["titre"] for x in parties(pid) if sert(n, x["texte"]) or f"(fig:stat-{n})" in x["texte"]] for n in A})


@app.route("/p/<int:pid>/donnees/<int:did>/stats", methods=["GET", "POST"])
def faire_stats(pid, did):
    projet(pid, "interne"); d = la_donnee(pid, did); D = reglages(request.form if request.method == "POST" else request.args); K = un("SELECT * FROM criteres WHERE projet=? ORDER BY id DESC LIMIT 1", pid); T, prop, souci = {}, None, None
    try:
        T = tables(d); D["feuille"] = D.get("feuille") or next(iter(T))
        if D["feuille"] not in T or D.get("question", "decrire") not in stats.QUESTIONS: abort(400)
        if request.method == "POST": return redirect(f"/p/{pid}/stats/{inscrire(d, *compter(d, D), K['id'] if K and champ('principal') else None)}")
        if "unite" in D: prop = stats.proposer(*T[D["feuille"]], D)
    except donnees.Refus as e: souci = str(e)
    pris = K and next((a["n"] for a in analyses(pid).values() if a["critere"] == K["id"]), None)
    return page("stats_faire.html", "stats", d=d, D=D, T=T, C=T.get(D.get("feuille"), [[], []])[0], prop=prop, souci=souci, Q=stats.QUESTIONS, LIB=stats.LIBELLES, K=K, pris=pris, code=400 if souci and request.method == "POST" else 200)


@app.route("/p/<int:pid>/stats/<int:n>", methods=["GET", "POST"])
def page_analyse(pid, n):
    projet(pid, *(["interne"] if request.method == "POST" else ["interne", "directeur", "relecteur"])); a = analyses(pid).get(n) or abort(404); R = a["R"]; ici = f"/p/{pid}/stats/{n}"; souci = None; quoi = champ("quoi"); lie = lambda t: re.sub(r"⟦(\w+)⟧", lambda m: f"[@stat:{n}.{m[1]}]", t)
    try:
        if champ("acte") == "refaire" and a["perime"]:
            d = la_donnee(pid, a["donnee"]); neuf = compter(d, a["D"])
            with seul(): inscrire(d, *neuf, n=n); vieux = refaire_objets(pid, analyses(pid)[n])
            jeter("images", vieux)      # une fois la base validée
            return redirect(ici)
        if quoi in ("resultat", "methode", "tableau", "figure"):
            with seul():
                partie(pid, paid := request.form.get("partie", 0, int)); g.pop("parties", None); tous = "\n\n".join(x["texte"] for x in parties(pid)); x = next(x for x in parties(pid) if x["id"] == paid)
                if quoi == "tableau":
                    if f"{{#tbl:stat-{n}}}" in tous: raise donnees.Refus("Ce tableau est déjà dans le texte.")
                    b = f"Table: {lie(R['legende'])} {{#tbl:stat-{n}}}\n\n{R['tableau']}"
                elif quoi == "figure":
                    if not a["dessin"]: raise donnees.Refus("Ce calcul n’a pas de figure.")
                    cle = (un("SELECT cle FROM images WHERE projet=? AND stat=?", pid, n) or {}).get("cle") or ajouter_image(pid, dessin(a), f"stat-{n}", stat=n) or abort(409); b = f"![{lie(R['legende_figure'])}](fig:{cle})"
                    if f"(fig:{cle})" in tous: raise donnees.Refus("Cette figure est déjà dans le texte.")
                else: b = lie(R[quoi])
                ecrire("INSERT INTO versions(partie,n,texte,par,quand,note) VALUES(?,?,?,?,?,?)", paid, x["n"] + 1, propre(f"{x['texte']}\n\n{b}"), g.m["id"], maintenant(), f"Calcul n° {n} : {dict(resultat='phrase', methode='méthode', tableau='tableau', figure='figure')[quoi]}")
            return redirect(f"/p/{pid}/partie/{paid}#p{len(blocs(x['texte']))}")
        if request.method == "POST": abort(400)
    except donnees.Refus as e: souci = str(e)
    except sqlite3.IntegrityError: souci = "La partie vient d'être enregistrée ailleurs. Recommence."
    voir = lambda t: Markup(re.sub(r"⟦(\w+)⟧", lambda m: f"<b>{escape(R['chiffres'].get(m[1], '?'))}</b>", str(escape(t)))); devine = lambda motif: next((x["id"] for x in parties(pid) if re.search(motif, simple(x["titre"]))), None)
    return page("analyse.html", "stats", a=a, R=R, voir=voir, voir_ancien=lambda v: " ; ".join(v["R"]["chiffres"][k] for k in ("effet", "ic", "p") if k in v["R"]["chiffres"]) or f"n = {v['R']['chiffres']['n']}", P=parties(pid), par_defaut={"resultat": devine("result"), "tableau": devine("result"), "figure": devine("result"), "methode": devine("method")}, tableau=Markup(md.render(R["tableau"])), souci=souci, Q=stats.QUESTIONS, LIB=stats.LIBELLES, DITS=DITS,
                K=un("SELECT * FROM criteres WHERE id=?", a["critere"]) if a["critere"] else None, dans=[x for x in parties(pid) if sert(n, x["texte"]) or f"(fig:stat-{n})" in x["texte"]], code=409 if souci else 200)


def dessin(a): return bd().execute("SELECT figure FROM analyses WHERE id=?", (a["id"],)).fetchone()[0]


def refaire_objets(pid, a):
    """Le tableau et la figure d'un calcul refait suivent, dans le texte ; les phrases, reliées, suivent d'elles-mêmes. Rend l'ancien fichier de la figure."""
    n, R, vieux = a["n"], a["R"], None
    if (i := un("SELECT * FROM images WHERE projet=? AND stat=?", pid, n)) and a["dessin"]:
        o = dessin(a); f = f"{hashlib.sha256(o).hexdigest()[:24]}.png"; poser(dossier_images() / f, o)
        with Image.open(io.BytesIO(o)) as im: ecrire("UPDATE images SET fichier=?, largeur=?, hauteur=?, quand=? WHERE id=?", f, *im.size, maintenant(), i["id"])
        vieux = i["fichier"] if i["fichier"] != f else None
    g.pop("parties", None)
    for x in parties(pid):
        neuf, k = re.subn(rf"(\{{#tbl:stat-{n}\}}[^\n]*\n+)(?:\|[^\n]*(?:\n|$))+", lambda m: m[1] + R["tableau"] + "\n", x["texte"], count=1)
        if k and propre(neuf) != x["texte"]: ecrire("INSERT INTO versions(partie,n,texte,par,quand,note) VALUES(?,?,?,?,?,?)", x["id"], x["n"] + 1, propre(neuf), g.m["id"], maintenant(), f"Calcul n° {n} refait : tableau mis à jour")
    return vieux


@app.route("/p/<int:pid>/stats/<int:n>/figure")
def figure_analyse(pid, n):
    projet(pid, "interne", "directeur", "relecteur"); a = analyses(pid).get(n) or abort(404)
    return send_file(io.BytesIO(dessin(a) or abort(404)), mimetype="image/png", max_age=0)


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


def ranger(pid, I):
    """Range des images ; rend ({clé demandée: clé donnée} quand elles diffèrent, refus). Une image déjà là n'est pas doublée."""
    neufs, refus = {}, []
    for k, o in I.items():
        sha = hashlib.sha256(o).hexdigest()[:24]; c = next((x["cle"] for x in images(pid).values() if x["fichier"].startswith(sha)), None) or ajouter_image(pid, o, k)
        if not c: refus.append(f"image refusée : {k}")
        elif c != k: neufs[k] = c
    return neufs, refus


def renommer(texte, neufs): return propre(re.sub(r"(?<=fig:)[\w.-]+", lambda m: neufs.get(m[0], m[0]), texte))


def verser(pid, mid, doc):
    """Verse un manuscrit lu par importer.py. Peut se relancer : une partie retouchée dans Imprimatur n'est jamais écrasée. Rend ce qui a changé."""
    with seul() as b:
        neufs, bilan = ranger(pid, doc["images"])
        R = {r["cle"]: r for r in q("SELECT * FROM refs WHERE projet=?", pid)}
        for k, c in doc["refs"]:
            c = json.dumps(c, ensure_ascii=False)
            if k not in R: b.execute("INSERT INTO refs(projet,cle,csl) VALUES(?,?,?)", (pid, k, c))
            elif R[k]["csl"] != c: b.execute("UPDATE refs SET csl=?, etat='à vérifier', detail=NULL WHERE id=?", (c, R[k]["id"])); bilan.append(f"référence changée : {k}")
        la = {r["titre"]: r["id"] for r in q("SELECT id, titre FROM parties WHERE projet=?", pid)}
        for i, (ti, texte) in enumerate(doc["parties"]):
            texte = renommer(texte, neufs); pa = la.pop(ti, None) or b.execute("INSERT INTO parties(projet,ordre,titre) VALUES(?,?,?)", (pid, i, ti)).lastrowid
            v = un("SELECT n, texte, note FROM versions WHERE partie=? ORDER BY n DESC LIMIT 1", pa) or {"n": 0, "texte": "", "note": "importée"}
            if v["texte"] == texte: continue
            if v["note"] != "importée": bilan.append(f"« {ti} » retouchée dans Imprimatur : laissée telle quelle"); continue
            b.execute("INSERT INTO versions(partie,n,texte,par,quand,note) VALUES(?,?,?,?,?,'importée')", (pa, v["n"] + 1, texte, mid, maintenant()))
            if v["n"]: bilan.append(f"« {ti} » : version {v['n'] + 1}")
        bilan += [f"« {ti} » n'est plus dans le fichier" for ti in la]
    return bilan


# --- travailler ailleurs : le zip emporté, puis repris
LISEZMOI = """Dossier de travail tiré d'Imprimatur.

manuscrit.docx   à modifier dans Word. Garde le style « Titre 1 » des parties et ce qui est entre crochets : [@cle] appelle une référence, [@stat:3.effet] un chiffre calculé, [fig:cle] légende une figure.
manuscrit.md     le même texte en Markdown, si tu préfères. Ne modifie que l'un des deux.
figures/         les images, en pleine résolution. Une image nouvelle peut se coller dans Word ; pour la pleine résolution, ajoute-la plutôt dans Figures.
donnees/         les données traitées. Garde le numéro au début du nom ; un fichier ajouté ici sera proposé comme donnée nouvelle.

LIMITE : Word n'est repris qu'en partie. Ne reviennent pas : """ + retour.NON_REPRIS + """. Ce qui manque est listé avant d'enregistrer.

Au retour, dans Imprimatur : page du manuscrit, « Reprendre mon travail ». Le Word seul suffit, ou ce dossier recompressé en zip. Rien n'est enregistré avant que tu aies vu les changements.
"""


def cle_titre(t): return simple(t) or t
def empreinte(t): return hashlib.sha256(t.encode()).hexdigest()[:16]
def empreintes(P): return {cle_titre(ti): empreinte(t) for ti, t in P}


def travail(p, P, reperes=False):
    """HTML du Word de travail. reperes : sans images, un repère devant chaque paragraphe, pour savoir ce que Word en fait."""
    pid = p["id"]; s, I = style(p), images(pid); large = int((21 - 2 * s["marge"]) / 2.54 * 96); R = [] if reperes else q("SELECT cle, csl FROM refs WHERE projet=? ORDER BY cle", pid)

    def bloc(n, b):
        o = objet(b); i = I.get(o[0][4:]) if o and o[0][0] == "f" and not reperes else None
        vue = f'<p><img src="data:image/{i["fichier"].rsplit(".")[-1]};base64,{base64.b64encode((dossier_images() / i["fichier"]).read_bytes()).decode()}" width="{min(large, i["largeur"])}"></p>' if i else ""
        return (f"<p>§{n}§</p>" if reperes else "") + vue + (f"<p>[{o[0]}] {md.renderInline(o[1])}</p>" if o else md.render(b))
    corps = "".join(f"<h1>{escape(ti)}</h1>" + "".join(bloc(n, b) for n, b in enumerate(blocs(t))) for ti, t in P)
    return render_template("travail.html", p=p, s=s, corps=Markup(corps), E=json.dumps(empreintes(P)), R=[(r["cle"], vancouver(json.loads(r["csl"]))) for r in R], CH=[(f"stat:{n}.{k}", v) for n, a in analyses(p["id"]).items() for k, v in a["R"]["chiffres"].items() if not reperes], MEMOIRE=retour.MEMOIRE, reperes=reperes)


def comparer(p, nomf, octets):
    """Ce qu'un fichier travaillé ailleurs changerait ici. N'écrit rien.
    Chaque partie est comparée à la version emportée, reconnue à son empreinte ; à défaut, à la version actuelle."""
    pid = p["id"]; word = doc = None; notes, S, D, N = [], {}, [], []; nu = lambda n: n.split("/")[-1]; E = {}
    if octets[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(octets)); N = [n for n in z.namelist() if not n.endswith("/") and not nu(n).startswith((".", "~$")) and not n.startswith("__MACOSX")]
        if sum(i.file_size for i in z.infolist()) > 300 << 20: raise donnees.Refus("Archive trop grosse une fois ouverte.")
        if "word/document.xml" in N: word, N = octets, []
        else:
            if n := next((n for n in N if nu(n).lower().endswith(".docx")), None): word = z.read(n)
            if any(n.lower().endswith(".md") for n in N): doc = importer.lire_zip(octets, cle_libre, saine=ref_saine)
            if n := next((n for n in N if nu(n) == "imprimatur.json"), None): x = json.loads(z.read(n)); E, S = x["parties"], x["donnees"]
    elif nomf.lower().endswith(".md"): doc = importer.lire(importer.texte_de(octets), None, None, cle_libre)
    else: raise donnees.Refus("Il faut le Word de travail (.docx), le Markdown (.md) ou le dossier zip. Un ancien .doc ou un PDF ne se reprend pas.")
    if not word and not doc and not any("donnees" in n.split("/")[:-1] for n in N): raise donnees.Refus("Ni Word, ni Markdown, ni données dans ce fichier : rien à reprendre.")
    lu = word and retour.lire(word)
    if lu:
        E = lu["empreintes"] or E; notes += lu["notes"]
        if not lu["parties"] and not doc: raise donnees.Refus("Aucun titre de partie dans ce Word : chaque partie doit commencer par un titre de style « Titre 1 ».")
    A = {cle_titre(x["titre"]): x for x in parties(pid)}; P, B, vus = [], {}, set()
    if len(A) < len(parties(pid)): notes.append("Deux parties portent le même titre : au retour, seule la dernière est comparée. Renomme l'une des deux dans « Propriétés », puis emporte à nouveau.")
    for k, x in A.items(): B[k] = next((v for v in q("SELECT n, texte FROM versions WHERE partie=? ORDER BY n DESC", x["id"]) if empreinte(v["texte"]) == E.get(k)), None) or {"n": x["n"], "texte": x["texte"]}
    connue = any(E.get(k) == empreinte(B[k]["texte"]) for k in A); colle = lambda t: "\n\n".join(blocs(t))
    F = {}
    if lu:                                      # la version emportée repasse par le même chemin : ce qui en sort pareil n'a pas été touché
        for ti, L in retour.lire(document.convertir(travail(p, [(A[k]["titre"], B[k]["texte"]) for k in A], reperes=True), "docx", section=None).getvalue())["parties"]:
            f = F[cle_titre(ti)] = []
            for b in L: f.append([]) if re.fullmatch(r"§\d+§", b) else f[-1].append(b)
    recu = {}
    for ti, L in lu["parties"] if lu else (): k = cle_titre(ti); recu.setdefault(k, [ti, None, None])[1] = colle(retour.rebaser(blocs(B[k]["texte"]), F.get(k, []), L)) if k in A else colle("\n\n".join(L))
    for ti, t in doc["parties"] if doc else (): recu.setdefault(cle_titre(ti), [ti, None, None])[2] = colle(t)
    pareil = lambda a, b: a.split() == b.split()
    for k, (ti, w, m) in recu.items():
        vus.add(k); x = A.get(k); b = colle(B[k]["texte"]) if x else ""; change = [t for t in (w, m) if t and not pareil(t, b)]
        if len(change) == 2 and not pareil(*change): notes.append(f"« {ti} » a changé dans le Word et dans le Markdown : c'est le Word qui est pris.")
        if not change or x and pareil(change[0], x["texte"]): continue
        P.append(dict(id=x and x["id"], n=x["n"] if x else 0, titre=x["titre"] if x else ti, texte=change[0], etat=x["etat"] if x else "", conflit=bool(x) and B[k]["n"] != x["n"], base=B[k]["n"] if x else 0, D=differences(x["texte"] if x else "", change[0])))
    if manque := [x["titre"] for k, x in A.items() if x["n"] and k not in vus] if recu else []: notes.append("Absent du fichier, laissé tel quel : " + ", ".join(manque) + ".")
    if recu and not connue: notes.append("Ce fichier ne dit pas de quelle version il part : il est comparé à la version actuelle.")
    I = {k: o for src in (doc, lu) if src for k, o in src["images"].items() if any(f"(fig:{k})" in x["texte"] for x in P)}
    for k in [k for k in I if k in images(pid)]:
        if not images(pid)[k]["fichier"].startswith(hashlib.sha256(I.pop(k)).hexdigest()[:24]): notes.append(f"L'image « {k} » a changé : remplace-la dans Figures.")
    for n in N:
        if "donnees" not in n.split("/")[:-1] or nu(n) == "MANIFEST.tsv": continue
        o = z.read(n); s = hashlib.sha256(o).hexdigest(); m = re.fullmatch(r"(\d{1,9})_(.+)", nu(n)); d = m and un("SELECT * FROM donnees WHERE id=? AND projet=?", int(m[1]), pid)
        if d and s in (S.get(m[1]), d["sha"]): continue
        try:
            if d and d["origine"] != "fichier": raise donnees.Refus("elle est lue par son chemin : remplace le fichier sur le serveur.")
            if suspect(nu(n)): raise donnees.Refus("son nom contient ce qui ressemble à un numéro d'examen.")
            verifier_depot(o, nu(n)); D.append(dict(fichier=nu(n), id=d and d["id"], nom=d["nom"] if d else Path(nu(n)).stem[:120], octets=o, lieu=re.sub(r"[^\w.() -]+", "_", m[2] if d else nu(n))[-120:]))
        except donnees.Refus as e: notes.append(f"Donnée « {nu(n)} » laissée de côté : {e}")
    refs = [(k, c) for k, c in doc["refs"] if not un("SELECT 1 FROM refs WHERE projet=? AND cle=?", pid, k)] if doc and any(nu(n) == "references.json" for n in N) else []
    return dict(parties=P, images=I, donnees=D, refs=refs, notes=notes)


@app.route("/p/<int:pid>/retour", methods=["GET", "POST"])
def reprendre(pid):
    """Un manuscrit travaillé ailleurs revient : on montre ce qui change, puis chaque partie cochée devient une nouvelle version."""
    ouvrir_grand(); p = projet(pid, "interne"); souci = None; ici = f"/p/{pid}/retour"
    if request.method == "POST" and champ("acte") == "reprendre":
        r = un("SELECT * FROM retours WHERE id=? AND projet=?", request.form.get("retour", 0, int), pid)
        if not r: return redirect(ici)
        C = comparer(p, r["nom"], r["contenu"]); note = f"Reprise de « {r['nom']} »"
        choix = [x for i, x in enumerate(C["parties"]) if champ(f"partie{x['id']}" if x["id"] else f"neuve{i}") == str(x["n"])]      # le numéro vu à l'écran : une version arrivée entre-temps n'est pas couverte sans être vue
        faites, anciens = [], []
        try:
            if any(x["id"] and champ(f"partie{x['id']}") not in ("", str(x["n"])) for x in C["parties"]): raise sqlite3.IntegrityError      # cochée sur une version qui n'est plus la dernière
            with seul() as b:
                if not b.execute("DELETE FROM retours WHERE id=?", (r["id"],)).rowcount: return redirect(ici)      # déjà repris dans un autre onglet
                neufs, _ = ranger(pid, {k: o for k, o in C["images"].items() if any(f"(fig:{k})" in x["texte"] for x in choix)})
                for x in choix:
                    paid = x["id"] or b.execute("INSERT INTO parties(projet,ordre,titre) VALUES(?,(SELECT coalesce(max(ordre),0)+1 FROM parties WHERE projet=?),?)", (pid, pid, x["titre"][:120])).lastrowid
                    faites.append(b.execute("INSERT INTO versions(partie,n,texte,par,quand,note) VALUES(?,?,?,?,?,?)", (paid, x["n"] + 1, renommer(x["texte"], neufs), g.m["id"], maintenant(), note)).lastrowid)
                if champ("refs"): b.executemany("INSERT INTO refs(projet,cle,csl) VALUES(?,?,?)", [(pid, k, json.dumps(c, ensure_ascii=False)) for k, c in C["refs"]])
                for x in C["donnees"]:
                    if champ("donnee:" + x["fichier"]) != "1": continue
                    y = deposer(x["octets"], x["lieu"])
                    if x["id"]: anciens += changer("donnees", x["id"], y | {"lieu": x["lieu"]}, note)
                    else: y |= dict(vu=maintenant(), projet=pid, nom=x["nom"], nature="traitée", origine="fichier", lieu=x["lieu"], quand=maintenant()); b.execute(f"INSERT INTO donnees({','.join(y)}) VALUES({','.join('?' * len(y))})", (*y.values(),))
            for f in anciens: jeter("donnees", f)
            return redirect(f"{ici}?fait={','.join(map(str, faites)) or 0}")
        except sqlite3.IntegrityError: souci = "Une partie vient d'être enregistrée ailleurs. Dépose le fichier une seconde fois."
        except donnees.Refus as e: souci = str(e)
    elif request.method == "POST":
        f = request.files.get("fichier"); nomf = re.sub(r"[^\w.() -]+", "_", Path((f.filename if f else "").replace("\\", "/")).name)[-120:]; octets = f.read() if f else b""
        try:
            if not octets: raise donnees.Refus("Choisis un fichier.")
            C = comparer(p, nomf, octets)
        except donnees.Refus as e: souci = str(e)
        except Exception as e: app.logger.warning("retour illisible : %s", type(e).__name__); souci = "Fichier illisible. Enregistre-le de nouveau depuis Word, au format .docx."
        else:
            with seul() as b: b.execute("DELETE FROM retours WHERE projet=? OR quand<?", (pid, (datetime.now() - timedelta(7)).isoformat())); i = b.execute("INSERT INTO retours(projet,nom,contenu,quand) VALUES(?,?,?,?)", (pid, nomf, octets, maintenant())).lastrowid
            return page("retour.html", C=C, nomf=nomf, retour=i, souci=None, faites=None)
    F = request.args.get("fait"); faites = None if F is None else [v for x in F.split(",")[:60] if x.isdigit() and (v := un("SELECT v.n, v.partie, pa.titre FROM versions v JOIN parties pa ON pa.id=v.partie WHERE v.id=? AND pa.projet=?", int(x), pid))]
    return page("retour.html", C=None, souci=souci, faites=faites, code=400 if souci else 200)


@app.errorhandler(document.Occupe)
def occupe(_): return "Trop d'exports sont déjà en cours : réessaie dans une minute.", 503, {"Retry-After": "60"}


@app.errorhandler(413)
def trop_gros(_): return f"Fichier trop gros : {request.max_content_length >> 20} Mo au plus. Pour reprendre un manuscrit, le Word seul suffit.", 413


def ouvrir_grand():
    """Un Word entier avec ses photos pèse vite plus que les 40 Mo d'un fichier ordinaire."""
    if not app.config["VISITES"]: request.max_content_length = 200 << 20


# --- lien de lecture : une page, sans compte, jusqu'à une date
def adresse_publique(): return f"https://{app.config['HOTE'].split()[0]}" if app.config["HOTE"] else request.host_url.rstrip("/")


@app.route("/lire/<j>")
def ouvrir_lien(j):
    if app.config["VISITES"]: abort(404)
    l = un("SELECT * FROM liens WHERE sha=? AND fin>?", hashlib.sha256(j.encode()).hexdigest(), maintenant())
    if not l: return render_template("lire.html", p=None), 404
    PORTE = app.config["PORTE"]; c = PORTE.qui()
    if c and not c.get("lien") and any(c["cle"] in (m["compte"] or "").split() for m in q("SELECT compte FROM membres WHERE projet=?", l["projet"])): return redirect(f"/p/{l['projet']}")      # déjà de l'équipe : son compte reste ouvert
    ecrire("UPDATE liens SET vu=? WHERE id=?", maintenant(), l["id"]); i = chercher(f"lien:{l['id']}"); session.clear(); session.permanent = True; session.update(c=i["cle"], j=PORTE.jeton(i)); return redirect("/lire")


@app.route("/lire")
def lire():
    if not g.lien: return redirect("/")
    p = projet(g.lien["projet"]); pid = p["id"]; num = numeros(pid); R = {r["cle"]: json.loads(r["csl"]) for r in q("SELECT cle, csl FROM refs WHERE projet=?", pid)}; P = [x for x in parties(pid) if x["n"]]
    return page("lire.html", P=[(f"p{x['id']}", x["titre"], rendre(x["texte"], num)) for x in P], maj=max((x["quand"] for x in P), default=None), R=[vancouver(R[k]) for k in sorted((k for k in num if not est_objet(k)), key=num.get)], fin=g.lien["fin"])


def libre(gabarit, code=200, **k): return render_template(gabarit, p=None, m=None, onglet="", **k), code


@app.route("/nouveau", methods=["GET", "POST"])
def nouveau():
    ouvrir_grand()
    if request.method == "GET": return libre("nouveau.html", ROLES=ROLES, souci=None, F={})
    genre, langue, role = champ("genre"), champ("langue"), champ("role")
    if genre not in PLAN or langue not in MOTS or role not in ("interne", "directeur"): abort(400)
    refaire = lambda s: libre("nouveau.html", 400, ROLES=ROLES, souci=s, F=request.form)
    doc = None; f = request.files.get("fichier")
    if f and f.filename:
        o = f.read()
        if o[:4] == b"\xd0\xcf\x11\xe0": return refaire("Ancien format Word (.doc), ou Word protégé par un mot de passe : enregistre-le en .docx, sans mot de passe.")
        try: doc = importer.lire(importer.texte_de(o), None, None, cle_libre) if o[:2] != b"PK" else importer.lire_word(o, cle_libre) if "word/document.xml" in zipfile.ZipFile(io.BytesIO(o)).namelist() else importer.lire_zip(o, cle_libre, neuf=True, saine=ref_saine)
        except Exception as e: app.logger.warning("fichier de départ illisible : %s", type(e).__name__); return refaire("Fichier illisible : il faut un Word (.docx), un Markdown (.md) ou un zip exporté d'Imprimatur.")
        langue = doc["langue"]
    titre_ = champ("titre") or (doc or {}).get("titre"); limite = visee = ""
    if not titre_ or not champ("nom"): return refaire("Il manque le titre ou ton nom.")
    if genre == "these":
        try: limite = jour_saisi(champ("limite")).isoformat(); visee = jour_saisi(champ("visee")).isoformat() if champ("visee") else ouvre(jour(limite) - timedelta(150)).isoformat()
        except ValueError: return refaire("Pour une thèse, donne la fin de la phase 2.")
    with seul() as c:
        pid, mid = creer(c, titre_[:300], genre, langue, role, champ("nom")[:120], g.compte, champ("des")[:200] or (doc or {}).get("affiliation", ""), champ("auteurs")[:500] or (doc or {}).get("auteurs", ""), limite, visee, vide=not doc)
        if doc:
            n = lambda k, mot: f"{k} {mot}{'s' if k > 1 else ''}"; images_ = len(doc["images"]); suite_ = doc["alertes"] + verser(pid, mid, doc)
            c.executemany("INSERT INTO taches(projet,texte) VALUES(?,?)", [(pid, t[:400]) for t in [f"Relire l'import de « {Path(f.filename).name[-80:]} » : {n(len(doc['parties']), 'partie')}, {n(len(doc['refs']), 'référence')}, {n(images_, 'image')}. Vérifie qu'aucune image ne montre ni étiquette, ni nom, ni numéro de cas.", *suite_]])
    return redirect(f"/p/{pid}")


def comptes(): return {} if app.config["VISITES"] else {c["cle"]: c["nom"] for c in q("SELECT cle, nom FROM comptes WHERE actif=1 ORDER BY nom")}      # pour donner un accès


def inviter(con, cid):
    """Lien d'activation, à usage unique, sept jours. Il remplace le mot de passe et le TOTP ; rien ne change tant qu'il ne sert pas."""
    j = secrets.token_urlsafe(24); con.execute("UPDATE comptes SET lien=?, lien_fin=?, attente=? WHERE id=?", (hashlib.sha256(j.encode()).hexdigest(), (datetime.now() + timedelta(7)).isoformat(timespec="seconds"), porte.secret_neuf(), cid))
    return (f"https://{app.config['HOTE'].split()[0]}" if app.config["HOTE"] else request.host_url.rstrip("/") if has_request_context() else "") + "/invitation/" + j      # sans nom public déclaré : l'adresse par laquelle l'administrateur est venu


def au_hub(cle):
    if not app.config["AUTH_DB"]: return False
    h = sqlite3.connect(f"file:{app.config['AUTH_DB']}?mode=ro", uri=True)
    try: return bool(h.execute("SELECT 1 FROM users WHERE username=?", (cle,)).fetchone())
    finally: h.close()


def nouveau_compte(con, nom_, lecture=False, admin=False):
    base_ = re.sub(r"[^a-z0-9]+", "-", simple(nom_)).strip("-") or "compte"; cle, n = base_, 1
    while con.execute("SELECT 1 FROM comptes WHERE cle=?", (cle,)).fetchone() or au_hub(cle): n += 1; cle = f"{base_}-{n}"      # ni la clé d'un autre compte, ni celle d'un compte du hub : il prendrait ses manuscrits
    return con.execute("INSERT INTO comptes(cle,nom,lecture,admin,cree) VALUES(?,?,?,?,?)", (cle, nom_, int(lecture), int(admin), maintenant())).lastrowid


@app.route("/comptes", methods=["GET", "POST"])
def page_comptes():
    if not g.admin or app.config["VISITES"]: abort(403)
    lien, pour = None, None
    if request.method == "POST":
        acte, c = champ("acte"), un("SELECT * FROM comptes WHERE id=?", request.form.get("id", 0, int))
        with seul() as b:
            if acte == "creer" and champ("nom"): i = nouveau_compte(b, champ("nom")[:120], champ("genre") == "partage"); lien, pour = inviter(b, i), champ("nom")
            elif acte == "lien" and c: lien, pour = inviter(b, c["id"]), c["nom"]
            elif acte == "actif" and c: b.execute("UPDATE comptes SET actif=1-actif, lien=NULL WHERE id=?", (c["id"],))
            else: abort(400)
        if lien: return page_parametres(lien=lien, pour=pour)
    return vers("comptes")


def liste_comptes():
    C = q("SELECT id, cle, nom, mail, lecture, admin, actif, active, lien IS NOT NULL AND lien_fin>? attend, lien_fin FROM comptes ORDER BY nom", maintenant())
    for c in C: c["ou"] = [r["titre"] for r in q("SELECT p.titre, m.compte FROM membres m JOIN projets p ON p.id=m.projet WHERE m.compte IS NOT NULL ORDER BY p.id") if c["cle"] in r["compte"].split()]
    return C


@app.route("/invitation/<j>", methods=["GET", "POST"])
def invitation(j):
    """La personne choisit elle-même son mail et son mot de passe, et règle son application TOTP s'il en faut une. Ouvrir le lien ne le consomme pas."""
    if app.config["VISITES"]: abort(404)
    c = un("SELECT * FROM comptes WHERE lien=? AND lien_fin>? AND actif=1", hashlib.sha256(j.encode()).hexdigest(), maintenant()); souci = None
    if not c: return render_template("invitation.html", c=None), 404
    coder = not (c["lecture"] or app.config["SANS_TOTP"])
    if request.method == "POST":
        m, mdp = champ("mail").lower()[:200], request.form.get("mdp", ""); pas = None if not coder else porte.pas_du_code(c["attente"], champ("code"))
        if app.config["PORTE"].bloque(c["cle"]): souci = "Trop d'essais. Attends un quart d'heure."
        elif not c["lecture"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", m): souci = "Cette adresse mail n'a pas la bonne forme."
        elif not 12 <= len(mdp) <= 200: souci = "Le mot de passe doit avoir 12 caractères au moins."
        elif mdp != request.form.get("encore"): souci = "Les deux mots de passe sont différents."
        elif m and un("SELECT 1 FROM comptes WHERE mail=? AND id<>?", m, c["id"]): souci = "Cette adresse sert déjà à un autre compte."
        elif coder and pas is None: souci = "Ce code n'est pas le bon. Vérifie l'heure du téléphone, puis essaie le suivant."; app.config["PORTE"].noter_echec(c["cle"])
        else:
            codes = [] if not coder else ["-".join(secrets.token_hex(2).upper() for _ in range(3)) for _ in range(8)]
            if not ecrire_si("UPDATE comptes SET mail=?, mdp=?, totp=?, secours=?, attente=NULL, lien=NULL, active=? WHERE id=? AND lien=?", m or None, porte.hacher(mdp), c["attente"] if coder else None, json.dumps([hashlib.sha256(x.replace("-", "").encode()).hexdigest() for x in codes]), maintenant(), c["id"], c["lien"]): abort(409)
            return app.config["PORTE"].connaitre(app.make_response(render_template("invitation.html", c=c, codes=codes, fait=True)), chercher(c["cle"]))
    otp = f"otpauth://totp/{urllib.parse.quote('Imprimatur:' + c['nom'])}?secret={c['attente']}&issuer=Imprimatur"
    return render_template("invitation.html", c=c, coder=coder, otp=otp, qr=qr(otp), souci=souci, F=request.form), 400 if souci else 200


def qr(texte):
    """QR code en SVG."""
    import qrcode
    x = qrcode.QRCode(border=2); x.add_data(texte); M = x.get_matrix(); n = len(M)
    return Markup(f'<svg viewBox="0 0 {n} {n}" width="220" height="220" role="img" aria-label="QR code à lire avec l’application"><rect width="{n}" height="{n}" fill="#fff"/><path d="' + "".join(f"M{x} {y}h1v1h-1z" for y, L in enumerate(M) for x, b in enumerate(L) if b) + '" fill="#000"/></svg>')


DUREES = (7, 15, 30, 90)


@app.route("/p/<int:pid>/proprietes", methods=["GET", "POST"])
def proprietes(pid):
    p = projet(pid, "interne", "directeur"); ici = f"/p/{pid}/proprietes"; acte = champ("acte")
    voir = lambda lien=None: page("proprietes.html", "", ROLES=ROLES[p["genre"]], comptes=comptes(), souci=request.args.get("souci"), M=g.membres, lien=lien, pour=champ("nom"), DUREES=DUREES, L=q("SELECT * FROM liens WHERE projet=? AND fin>? ORDER BY id DESC", pid, maintenant()))
    if request.method == "GET": return voir()
    if acte == "lien" and not app.config["VISITES"]:
        if not champ("nom") or champ("jours") not in map(str, DUREES): abort(400)
        j = secrets.token_urlsafe(24); ecrire("INSERT INTO liens(projet,nom,sha,lames,par,quand,fin) VALUES(?,?,?,?,?,?,?)", pid, champ("nom")[:120], hashlib.sha256(j.encode()).hexdigest(), int(champ("lames") == "1"), g.m["nom"], maintenant(), (datetime.now() + timedelta(int(champ("jours")))).isoformat(timespec="seconds"))
        return voir(f"{adresse_publique()}/lire/{j}")      # affiché une fois : la base n'en garde que l'empreinte
    if acte == "couper": ecrire("DELETE FROM liens WHERE id=? AND projet=?", request.form.get("lien", 0, int), pid); return redirect(ici + "#liens")
    if acte == "titre":
        if not champ("titre") or champ("langue") not in MOTS: abort(400)
        ecrire("UPDATE projets SET titre=?, auteurs=?, des=?, langue=? WHERE id=?", champ("titre")[:300], champ("auteurs")[:500], champ("des")[:200], champ("langue"), pid)
    elif acte == "membre":
        role, compte = champ("role"), champ("compte")
        if not champ("nom") or role not in ROLES[p["genre"]] or (compte and compte not in comptes()): abort(400)
        if compte and any(compte in (m["compte"] or "").split() for m in g.membres): return redirect(ici + "?souci=deja")      # la première ligne l'emporterait : le nouveau rôle resterait lettre morte
        if role == "directeur" and g.m["role"] == "interne" and not g.admin and any(m["role"] == "directeur" for m in g.membres): return redirect(ici + "?souci=directeur")      # on ne se choisit pas un second validateur
        ecrire("INSERT INTO membres(projet,nom,role,compte,lecture) VALUES(?,?,?,?,?)", pid, champ("nom")[:120], "relecteur" if role == "lecteur" else role, compte or None, int(role == "lecteur"))
    elif acte == "retirer":
        mid = request.form.get("membre", 0, int); cible = next((m for m in g.membres if m["id"] == mid), None)
        if mid == g.m["id"]: return redirect(ici + "?souci=toi")
        if not cible: return redirect(ici)
        garde = cible["role"] == "directeur" and g.m["role"] == "interne" and not g.admin      # tant que la personne qui valide n'a rien rendu, l'interne peut corriger son choix ; ensuite, ce n'est plus à lui de la retirer
        try:
            with seul() as b:                   # une relecture demandée et pas rendue ne le sera plus : elle laisserait la partie « en relecture » pour toujours
                b.execute("DELETE FROM commentaires WHERE relecture IN (SELECT id FROM relectures WHERE relecteur=? AND rendue IS NULL)", (mid,)); b.execute("DELETE FROM relectures WHERE relecteur=? AND rendue IS NULL", (mid,))
                try: b.execute("DELETE FROM membres WHERE id=? AND projet=?", (mid, pid))
                except sqlite3.IntegrityError:
                    if garde: raise             # rien n'est défait : la transaction entière est abandonnée
                    b.execute("UPDATE membres SET compte=NULL WHERE id=? AND projet=?", (mid, pid))      # a écrit ou relu : on garde son nom, on lui retire l'accès
        except sqlite3.IntegrityError: return redirect(ici + "?souci=valide")
    else: abort(400)
    return redirect(ici)


@app.post("/p/<int:pid>/archiver")
def archiver(pid):
    p = projet(pid, "interne", "directeur"); ecrire("UPDATE projets SET archive=? WHERE id=?", None if p["archive"] else maintenant(), pid)
    return redirect(f"/p/{pid}" if p["archive"] else "/archives")


@app.route("/archives")
def archives(): return libre("archives.html", P=[p for p in mes_projets() if p["archive"]])


# --- envoi vers le service : dossier (partage réseau monté sur ce serveur) ou adresse (WebDAV : PUT). Seul un admin règle les destinations.
def dossier_permis(c, racines="RACINES"): return any(Path(c).resolve().is_relative_to(Path(r).resolve()) for r in app.config[racines])


AFFICHAGE = {"theme": {"auto": "Comme l’appareil", "clair": "Clair", "sombre": "Sombre", "malvoyant": "Malvoyant, fond noir", "malvoyant-clair": "Malvoyant, fond blanc", "terminal": "Terminal", "win98": "Windows 98", "synthwave": "Synthwave"},
             "taille": {"petite": "Petite", "normale": "Normale", "grande": "Grande", "geante": "Très grande"}, "largeur": {"normale": "Normale", "large": "Large", "pleine": "Toute la fenêtre"}}


FANTAISIE = ("terminal", "win98", "synthwave")      # pour le plaisir : rangés à part, repliés


def affichage():
    """Le choix de cet appareil, dans son cookie : lu par le serveur, donc appliqué dès l'ouverture de la page. Une valeur inconnue est ignorée."""
    v = dict(zip(AFFICHAGE, request.cookies.get("affichage", "").split(".")))
    return {k: v[k] if v.get(k) in C else "auto" if k == "theme" else "normale" for k, C in AFFICHAGE.items()}


def ouvert(d): return d["genre"] == "dossier" and Path(d["cible"]).is_dir() and os.access(d["cible"], os.R_OK if d["sens"] == "lecture" else os.W_OK)


def venu(): de = request.values.get("de", ""); return de if re.fullmatch(r"/p/\d+[\w/-]*", de) else None      # le manuscrit d'où l'on vient


def vers(ancre=""): return redirect("/parametres" + (f"?de={venu()}" if venu() else "") + (f"#{ancre}" if ancre else ""))


@app.route("/parametres", methods=["GET", "POST"])
def parametres():
    if request.method == "POST":
        neuf = {k: champ(k) for k, C in AFFICHAGE.items() if champ(k) in C} or abort(400); ici = champ("ici"); r = redirect(ici, 303) if re.fullmatch(r"/(?!/)[\w/.-]*", ici) else vers()      # depuis le menu : on reste sur sa page
        r.set_cookie("affichage", ".".join((affichage() | neuf).values()), max_age=400 * 86400, samesite="Lax", httponly=True, secure=app.config["PORTE"].sur()); return r
    return page_parametres()


def page_parametres(**k):
    c = app.config
    if not g.admin or c["VISITES"]: return libre("parametres.html", de=venu(), serveur=None, AFFICHAGE=AFFICHAGE, FANTAISIE=FANTAISIE)
    serveur = [("Connexion", "mot de passe seul" if c["SANS_TOTP"] else "mot de passe et code"), ("Visionneuse Ocularium", c["OCULARIUM"] or "non reliée"), ("Dossiers que je peux ouvrir en lecture", c["RACINES_DONNEES"]), ("Dossiers où je peux déposer", c["RACINES"])]
    return libre("parametres.html", **dict(dict(F={}, souci=None, lien=None, FI={}, souci_ia=None, essai=None, FC={}, souci_mail=None, essai_mail=None, FB={}, souci_base=None, essai_base=None, au_choix=[]), **k), B=[{x: b[x] for x in ("nom", "url", "outil")} | {"jeton": bool(b["jeton"])} for b in lire_bases()], MC=(m := lire_courrier()) and m | {"mdp": bool(m["mdp"])}, MODES=courrier.MODES, MAILS_JOUR=MAILS_JOUR, script=bool(c["MAIL_SCRIPT"] and c["MAIL_A"]), mon_mail=mon_mail(), SV=etat_sauvegarde(), M=montrable(modele_ia()), ia_ici=reglage("ia").exists(), lance=c["MODELE"] if c["MAGOS"] else None, de=venu(), serveur=serveur, AFFICHAGE=AFFICHAGE, FANTAISIE=FANTAISIE, C=liste_comptes(), racines=c["RACINES"], lectures=c["RACINES_DONNEES"], D=[d | {"ouvert": ouvert(d)} for d in q("SELECT * FROM destinations ORDER BY nom")])


@app.post("/parametres/bases")
def regler_bases():
    """Les bases bibliographiques du service (MCP), essayées aussitôt. Le jeton s'écrit, ne se relit jamais."""
    if not g.admin or app.config["VISITES"]: abort(403)
    B, acte, nom = lire_bases(), champ("acte"), champ("nom"); b = next((x for x in B if x["nom"] == nom), None)
    if acte == "retirer": garder_reglage("bases", [x for x in B if x is not b]); return vers("bases")
    if acte == "garder":
        F = {k: champ(k) for k in ("nom", "adresse", "outil")}
        if not b and len(B) >= 8: return page_parametres(souci_base="Huit bases au plus.", FB=F)
        try: neuve, L = bases.regler(nom, champ("adresse"), request.form.get("jeton", ""), champ("outil"), b)
        except bases.Panne as e: return page_parametres(souci_base=str(e), FB=F)
        except Exception as e: app.logger.warning("base bibliographique illisible : %s", type(e).__name__); return page_parametres(souci_base="Cette base a rendu quelque chose d'illisible.", FB=F)
        if not neuve: return page_parametres(souci_base="Cette base a plusieurs outils : choisis celui qui cherche, puis donne à nouveau le jeton.", FB=F, au_choix=L)
        garder_reglage("bases", [x for x in B if x is not b] + [neuve]); b = neuve
    elif acte != "essayer": abort(400)
    elif not b: abort(409)
    return page_parametres(essai_base=bases.essayer(b))


def mon_mail(): return (un("SELECT mail FROM comptes WHERE cle=?", g.compte) or {"mail": None})["mail"]


@app.post("/parametres/mails")
def regler_courrier():
    """Le serveur SMTP du service, essayé aussitôt par un mail à l'administrateur."""
    if not g.admin or app.config["VISITES"]: abort(403)
    acte, m = champ("acte"), lire_courrier()
    if acte == "retirer": reglage("courrier").unlink(missing_ok=True); return vers("mails")
    if acte == "garder":
        try: m = courrier.regler(champ("serveur"), champ("port"), champ("mode"), champ("compte"), request.form.get("mdp", ""), champ("expediteur"), m)
        except courrier.Panne as e: return page_parametres(souci_mail=str(e), FC={k: champ(k) for k in ("serveur", "port", "mode", "compte", "expediteur", "essai")})
        garder_reglage("courrier", m)
    elif acte != "essayer": abort(400)
    elif not m: abort(409)
    a = champ("essai") or mon_mail() or ""
    if not courrier.ADRESSE.fullmatch(a): return page_parametres(essai_mail=(False, "Il manque l'adresse où envoyer l'essai."))
    try: courrier.envoyer(m, a, "[Imprimatur] Essai", "Les mails d'Imprimatur partent bien par ce serveur." + (f"\n\nhttps://{app.config['HOTE'].split()[0]}/" if app.config["HOTE"] else "")); r = True, "Le serveur a pris le mail d'essai. Regarde s'il est arrivé, y compris dans les indésirables."
    except courrier.Panne as e: r = False, str(e)
    return page_parametres(essai_mail=r)


def etat_sauvegarde():
    """None si aucune sauvegarde n'est réglée ; sinon etat.json, plus « vieille » si la dernière réussite a plus de deux jours."""
    d = app.config["SAUVEGARDE"]
    if not d or app.config["VISITES"]: return None
    e = sauvegarde.etat(d) or ETAT_SAUVE; return e | {"dossier": d, "encours": SAUVE.locked(), "vieille": not e.get("quand") or e["quand"] < (datetime.now() - timedelta(2)).isoformat()}


SAUVE, ETAT_SAUVE = threading.Lock(), {}      # ETAT_SAUVE : pour le cas où le dossier de sauvegarde lui-même est injoignable


def sauver():
    if SAUVE.acquire(blocking=False):
        try: e = sauvegarde.faire(app.config["DB"], app.config["SAUVEGARDE"]); ETAT_SAUVE.clear(); ETAT_SAUVE.update(e); app.logger.warning("sauvegarde : %s", "échec, " + e["raison"] if e.get("echec") else e["copie"])
        finally: SAUVE.release()


def veiller():
    """Une copie chaque nuit après 2 h 30 ; tout de suite si la dernière a plus d'un jour ; après un échec, un nouvel essai par heure."""
    while True:
        e = sauvegarde.etat(app.config["SAUVEGARDE"]); t = datetime.now(); nuit = t.replace(hour=2, minute=30, second=0); nuit -= timedelta(t < nuit)
        if (e.get("quand") or "") < nuit.isoformat(timespec="seconds"): sauver()
        time.sleep(3600 if ETAT_SAUVE.get("echec") else 300)


@app.post("/parametres/sauvegarde")
def sauver_maintenant():
    if not g.admin or not app.config["SAUVEGARDE"] or app.config["VISITES"]: abort(403)
    t = threading.Thread(target=sauver, daemon=True); t.start(); t.join(5); return vers("sauvegarde")      # le plus souvent fini en moins de 5 s : la page montre déjà le résultat


@app.post("/parametres/ia")
def regler_modele():
    """Le modèle dont se sert Imprimatur, essayé aussitôt. La clé s'écrit, ne se relit jamais."""
    if not g.admin or app.config["VISITES"]: abort(403)
    acte, m, plus = champ("acte"), modele_ia(), ""
    if acte == "retirer": reglage("ia").unlink(missing_ok=True); return vers("ia")
    if acte == "garder":
        avant = m
        try: m = ia.regler(champ("adresse"), champ("modele"), request.form.get("cle", ""), champ("relais") == "oui", avant)
        except ia.Panne as e: return page_parametres(souci_ia=str(e), FI={k: champ(k) for k in ("adresse", "modele", "relais")})
        if avant and avant["cle"] and not m["cle"]: plus = " La clé de l’ancienne adresse n’a pas suivi : donne la nouvelle s’il en faut une."
        garder_modele(m); m = modele_ia()
    elif acte != "essayer": abort(400)
    elif not m: abort(409)
    bon, dit = ia.essayer(m); return page_parametres(essai=(bon, dit + plus))


@app.route("/destinations", methods=["GET", "POST"])
def destinations():
    if not g.admin or app.config["VISITES"]: abort(403)
    souci = None
    if request.method == "POST":
        if champ("acte") == "retirer": ecrire("DELETE FROM destinations WHERE id=?", request.form.get("id", 0, int)); return vers("dossiers")
        c = champ("cible"); genre = "adresse" if re.match(r"https?://", c) else "dossier"; sens = "lecture" if champ("sens") == "lecture" else "envoi"
        if not champ("nom") or not c: souci = "Il manque le nom ou la cible."
        elif genre == "adresse" and ((u := urllib.parse.urlparse(c)).username or u.password or "@" in u.netloc or not u.hostname): souci = "Adresse à écrire sans identifiant : http://10.1.2.3/theses"
        elif genre == "dossier" and not dossier_permis(c, "RACINES_DONNEES" if sens == "lecture" else "RACINES"): souci = "Ce dossier n'est pas dans ceux que le serveur autorise."
        elif genre == "dossier" and not (Path(c).is_dir() and os.access(c, os.R_OK if sens == "lecture" else os.W_OK)): souci = "Ce dossier n'existe pas sur le serveur, ou il m'est fermé."
        else: ecrire("INSERT INTO destinations(nom,genre,cible,sens) VALUES(?,?,?,?)", champ("nom")[:80], genre, c, sens)
        if souci: return page_parametres(souci=souci, F=request.form)
    return vers("dossiers")


@app.route("/p/<int:pid>/envoyer", methods=["GET", "POST"])
def envoyer(pid):
    p = projet(pid, "interne", "directeur"); D = [] if app.config["VISITES"] else q("SELECT * FROM destinations WHERE sens='envoi' ORDER BY nom")
    if request.method == "POST":
        d = next((x for x in D if x["id"] == request.form.get("vers", 0, int)), None) or abort(400); fmt = champ("fmt")
        if fmt not in ("docx", "pdf", "html", "zip"): abort(400)
        octets, nomf = produire(p, fmt); nomf = f"{nomf.rsplit('.')[0]}_{datetime.now():%Y-%m-%d_%Hh%Mm%S}.{fmt}"
        try:
            if d["genre"] == "dossier":
                if not dossier_permis(d["cible"]): raise PermissionError
                with open(Path(d["cible"]) / nomf, "xb") as f: f.write(octets)
            else: donnees.ouvreur(du_reseau(d["cible"])).open(urllib.request.Request(d["cible"].rstrip("/") + "/" + nomf, octets, {"Content-Type": "application/octet-stream", "User-Agent": "imprimatur/0.1"}, method="PUT"), timeout=60).close()
            etat = "déposé"
        except Exception as e: etat = f"échec ({getattr(e, 'code', '') or type(e).__name__})"
        ecrire("INSERT INTO envois(projet,vers,fichier,par,quand,etat) VALUES(?,?,?,?,?,?)", pid, d["nom"], nomf, g.m["nom"], maintenant(), etat); return redirect(f"/p/{pid}/envoyer")
    return page("envoyer.html", "", BR=[x["titre"] for x in parties(pid) if x["brouillon"]], D=D, E=q("SELECT * FROM envois WHERE projet=? ORDER BY id DESC LIMIT 20", pid))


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
    t = next((x["texte"] for x in P if simple(x["titre"]).startswith("resume")), ""); m = re.search(r"^[^\w\n]*mots.?cl[ée]s[^\w\n]*:[^\w\n]*(.+)$", t, re.M | re.I)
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
    with seul():
        if not ecrire_si("UPDATE projets SET permis=? WHERE id=? AND permis IS NULL", maintenant(), pid): abort(409)
        ecrire("UPDATE jalons SET fait=? WHERE projet=? AND cle='permis'", maintenant(), pid)
        mail(p, {"nom": "Scolarité du 3e cycle", "role": "scolarité"}, "Demande de permis d'imprimer", f"{g.m['nom']} demande le permis d'imprimer pour « {p['titre']} », soutenance visée le {fr(p['visee'])}.\n\nPièces : permis signé par le président du jury, page de couverture avec le jury, résumé et mots-clés, rapport du président, adresses des membres du jury.", ici)
    if g.parti != "envoi en cours": flash("Demande notée ici. Le courrier à la scolarité n’est pas parti : Imprimatur n’a pas son adresse. Envoie-lui le dossier toi-même.", "att")
    return redirect(ici)


@app.route("/p/<int:pid>/permis.docx")
def dossier(pid):
    """Couverture, résumé et jury. Le formulaire officiel du permis reste celui de la faculté : l'outil ne l'imite pas."""
    p = projet(pid); p["these"] or abort(404); texte, mc = resume_de(parties(pid))
    return send_file(document.convertir(render_template("dossier.html", p=p, s=style(p), auteur=interne()["nom"], resume=rendre(texte, {}, 600), mc=mc, J=q("SELECT * FROM jury WHERE projet=? ORDER BY role='membre', id", pid)), "docx", section=None), download_name="dossier-permis-d-imprimer.docx", as_attachment=True)


# --- IA : lecture du guide de la faculté, journal
def _lire_guide(db, gid, texte, m):
    con = ouvrir(db)
    try:
        R, n = ia.lire_guide(texte, m)
        with con:
            con.executemany("INSERT INTO regles(guide,genre,champ,valeur,libelle,jours,citation) VALUES(?,?,?,?,?,?,?)", [(gid, r["genre"], r["champ"], r["valeur"], r["libelle"], r["jours"], r["citation"]) for r in R])
            con.execute("UPDATE guides SET etat='lu', ecartees=? WHERE id=?", (n, gid))
    except Exception as e:
        with con: con.execute("UPDATE guides SET etat=? WHERE id=?", (f"échec de la lecture : {e}" if isinstance(e, ia.Panne) else f"échec de la lecture ({type(e).__name__})", gid))
    finally: con.close()


@app.route("/p/<int:pid>/ia")
def page_ia(pid):
    p = projet(pid); G = q("SELECT id, nom, quand, etat, modele, ecartees, length(texte) car FROM guides WHERE projet=? ORDER BY id DESC", pid); deja = {j["jours"]: j["libelle"] for j in calendrier(p) if j["nature"] == "règle" and j["jours"]}
    for x in G:
        x["R"] = q("SELECT * FROM regles WHERE guide=? ORDER BY genre, id", x["id"])
        for r in x["R"]: r["deja"] = deja.get(r["jours"]) if r["genre"] == "délai" else None
    return page("ia.html", "ia", G=G, forme=FORME | json.loads(p["forme"]), M=montrable(modele_ia()), encours=any(x["etat"] == "lecture en cours" for x in G), citations=q("SELECT modele, count(*) n, sum(decision IS NOT NULL) tranchees, max(quand) quand FROM appuis WHERE projet=? AND modele IS NOT NULL GROUP BY modele", pid), souci=request.args.get("souci"))


@app.post("/p/<int:pid>/ia")
def regler_ia(pid):
    p = projet(pid, "interne", "directeur"); acte = champ("acte"); ici = f"/p/{pid}/ia"
    if acte == "guide":
        m = modele_ia()
        if not m or un("SELECT 1 FROM guides WHERE projet=? AND etat='lecture en cours'", pid): abort(409)
        if champ("hote") != (m["hors"] or ""): return redirect(ici + "?souci=dehors")      # le modèle a changé d'endroit depuis l'affichage : rien ne part sans l'avoir dit
        f = request.files.get("fichier"); nomf, texte = "consignes collées", request.form.get("texte", "")
        if f and f.filename:
            nomf = Path(f.filename).name[:120]; octets = f.read()
            try: texte = ia.texte_pdf(octets) if octets[:5] == b"%PDF-" else octets.decode("utf-8")
            except Exception: return redirect(ici + "?souci=fichier")
        if not re.search(r"\w", texte): return redirect(ici + "?souci=vide")
        i = ecrire("INSERT INTO guides(projet,nom,texte,quand,etat,modele) VALUES(?,?,?,?,?,?)", pid, nomf, texte[:400000], maintenant(), "lecture en cours", m["nom"])
        threading.Thread(target=_lire_guide, args=(base(), i, texte[:400000], m), daemon=True).start()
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
    ap.add_argument("--db", default=os.environ.get("IMPRIMATUR_DB") or app.config["DB"]); ap.add_argument("--auth-db", help="hub facultatif : ses administrateurs entrent avec leur mot de passe et leur TOTP"); ap.add_argument("--admin", metavar="NOM", help="crée un compte administrateur et affiche son lien d'activation"); ap.add_argument("--port", type=int, default=5103); ap.add_argument("--hote", default=os.environ.get("IMPRIMATUR_HOTE", ""))
    ap.add_argument("--mail-script"); ap.add_argument("--mail-a"); ap.add_argument("--magos"); ap.add_argument("--sauvegarde", metavar="DOSSIER", help="copie la base, les figures et les données chaque nuit dans ce dossier, sur un autre disque si possible"); ap.add_argument("--derriere-proxy", action="store_true", help="un proxy HTTPS est devant : l'adresse du visiteur est la dernière de X-Forwarded-For"); ap.add_argument("--modele", default="Qwen4-35B-direct"); ap.add_argument("--ecoute", default="127.0.0.1"); ap.add_argument("--ocularium", default="", help="adresse publique de la visionneuse Ocularium ; la clé partagée se crée dans liaison.key, à côté de la base"); ap.add_argument("--racine-export", action="append", default=[], help="dossier où l'envoi au service a le droit d'écrire"); ap.add_argument("--racine-donnees", action="append", default=[], help="dossier où l'onglet Données a le droit de lire"); ap.add_argument("--demo", action="store_true", help="démonstration publique : une copie par visiteur, rien ne sort"); ap.add_argument("--demo-prive", metavar="DOSSIER", help="préparé par demo/presenter.py : un second compte de démonstration, pour montrer un vrai manuscrit"); ap.add_argument("--semer", action="store_true"); ap.add_argument("--sans-totp", action="store_true", help="mot de passe seul, sans code : pour un réseau fermé")
    a = ap.parse_args()
    if a.semer:
        import maquette
        maquette.semer(ouvrir(a.db)); print("Thèse fictive créée dans " + a.db); sys.exit()
    app.config.update(DB=a.db, AUTH_DB=a.auth_db, HOTE=a.hote, SANS_TOTP=a.sans_totp, MAIL_SCRIPT=a.mail_script, MAIL_A=a.mail_a, MAGOS=a.magos, MODELE=a.modele, RACINES=a.racine_export, RACINES_DONNEES=a.racine_donnees, SAUVEGARDE=a.sauvegarde, OCULARIUM=a.ocularium.rstrip("/"), LIAISON=porte.cle_de(Path(a.db).with_name("liaison.key")) if a.ocularium else "")
    if a.admin:
        with ouvrir(a.db) as c: print("À ouvrir dans les sept jours : " + (f"http://127.0.0.1:{a.port}" if not a.hote else "") + inviter(c, nouveau_compte(c, a.admin, admin=True)))
        sys.exit()
    ouvrir(a.db).close()                        # créée ou mise à jour avant de servir ; rien d'ouvert ne passe au processus qui sert
    if a.demo:
        import maquette
        v = Path(a.db).parent / "visites"; v.mkdir(exist_ok=True); app.config.update(VISITES=str(v), PIXELS=20_000_000, MAX_CONTENT_LENGTH=8 << 20, MAGOS=None, MAIL_SCRIPT=None)
        if a.demo_prive:
            d = Path(a.db).parent.parent / "prive"; shutil.rmtree(d, ignore_errors=True); shutil.copytree(a.demo_prive, d); (d / "visites").mkdir(exist_ok=True)
            app.config["PRIVE"] = json.loads((d / "compte.json").read_text()) | {"db": str(d / "demo.db")}; (d / "compte.json").unlink()
        for x in (a.db, *([app.config["PRIVE"]["db"]] if app.config["PRIVE"] else [])):
            with ouvrir(x) as c: maquette.semer(c); maquette.guide(c); maquette.dossiers(c, a.racine_donnees)
            c.close()
    installer()
    if a.derriere_proxy:
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=0)
    os.chmod(a.db, 0o600)                       # la base peut porter une clé Zotero
    import socket, struct, time
    import gunicorn.glogging
    from gunicorn.app.base import BaseApplication
    from gunicorn.workers.gthread import ThreadWorker

    def couper_les_muets(arbitre):              # une connexion qui n'envoie plus rien rend son fil après 30 s ; le système passe ce réglage à chaque connexion acceptée
        for e in arbitre.LISTENERS: e.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, struct.pack("ll", 30, 0))

    class Fils(ThreadWorker):
        def handle(self, conn):                 # raccrocher dans le fil de la requête : gunicorn attend l'autre bout 2 s dans sa boucle commune, et n'accepte plus personne pendant ce temps
            r = super().handle(conn)
            if r is False:                      # et lire ce qui arrive encore : sinon « Fichier trop gros » se perd dans une coupure
                fin = time.monotonic() + 120
                try:
                    conn.sock.shutdown(socket.SHUT_WR); conn.sock.settimeout(2)
                    while time.monotonic() < fin and conn.sock.recv(1 << 20): pass
                except OSError: pass
                try: conn.sock.shutdown(socket.SHUT_RD)
                except OSError: pass
            return r

    class Journal(gunicorn.glogging.Logger):
        def atoms(self, *a): return {k: masquer(v) if isinstance(v, str) else v for k, v in super().atoms(*a).items()}

    class Serveur(BaseApplication):
        def load_config(self):                  # un seul processus : essais de mot de passe, verrous et travaux en cours vivent en mémoire. ponytail: 100 fils ; au-delà, nginx devant
            for k, v in dict(bind=a.ecoute if a.ecoute.startswith("unix:") else f"[{a.ecoute}]:{a.port}" if ":" in a.ecoute else f"{a.ecoute}:{a.port}", workers=1, worker_class=Fils, threads=100, keepalive=0, timeout=120,
                             limit_request_line=8190, umask=0o022, accesslog="-", logger_class=Journal, control_socket_disable=True, when_ready=couper_les_muets).items(): self.cfg.set(k, v)

        def load(self):                         # à chaque démarrage du processus qui sert : une lecture interrompue ne reste pas « en cours »
            with ouvrir(a.db) as c: c.execute("UPDATE guides SET etat='échec de la lecture (redémarrage)' WHERE etat='lecture en cours'")
            c.close()
            if a.sauvegarde and not a.demo: threading.Thread(target=veiller, daemon=True).start()
            return app
    Serveur().run()
