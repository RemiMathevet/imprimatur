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
import argparse, base64, difflib, hashlib, html, io, json, math, os, re, sqlite3, subprocess, sys, tempfile, threading, time, unicodedata, urllib.error, urllib.parse, urllib.request, zipfile
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from flask import Flask, Response, abort, g, redirect, render_template, request, send_file
from markdown_it import MarkdownIt
from markupsafe import Markup, escape
from PIL import Image

import ia

app = Flask(__name__)
app.config.update(MAX_CONTENT_LENGTH=40 << 20, DB=str(Path(__file__).with_name("imprimatur.db")), AUTH_DB=None, HOTE="", MAIL_SCRIPT=None, MAIL_A=None, MAGOS=None, MODELE=None)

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
CREATE TABLE IF NOT EXISTS guides(id INTEGER PRIMARY KEY, projet INTEGER NOT NULL REFERENCES projets, nom TEXT, texte TEXT, quand TEXT, etat TEXT, modele TEXT, ecartees INTEGER);
CREATE TABLE IF NOT EXISTS regles(id INTEGER PRIMARY KEY, guide INTEGER NOT NULL REFERENCES guides, genre TEXT, champ TEXT, valeur TEXT, libelle TEXT, jours INTEGER, citation TEXT, etat TEXT NOT NULL DEFAULT 'proposée');
"""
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
FORME = {"police": "Times New Roman", "taille": "12", "interligne": "1.5", "marge": "2.5", "justifie": "oui", "pagination": "arabe"}
PAGINATIONS = {"arabe": "arabic", "romain": "roman", "aucune": ""}
QUALITES, ROLES_JURY = ("PU-PH", "MCU-PH", "Enseignant associé", "Praticien hospitalier", "Chef de clinique", "Autre"), ("président", "directeur de thèse", "membre")
JURY_MIN, JURY_TITULAIRES, RESUME_LIGNES = 4, 3, 15       # guide de Besançon ; l'arrêté du 12 avril 2017 demande trois membres


# ---------- base, comptes, droits ----------
def bd():
    if "con" not in g:
        g.con = ouvrir(app.config["DB"])
    return g.con


def ouvrir(chemin):
    con = sqlite3.connect(chemin, timeout=10); con.row_factory = sqlite3.Row; con.execute("PRAGMA foreign_keys=ON"); con.executescript(SCHEMA)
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
        return Response("Authentification requise", 401, {"WWW-Authenticate": 'Basic realm="Imprimatur"'})
    if request.method == "POST":                # HTTP Basic part tout seul : on exige une requête venue du site
        src = urllib.parse.urlparse(request.headers.get("Origin") or request.headers.get("Referer") or "").netloc
        if src not in {request.host, app.config["HOTE"]}:
            abort(403)
    g.compte, g.admin = a.username, role in ("admin", "admin_centre")


@app.after_request
def _entetes(r):
    r.headers["Cache-Control"] = "private, no-store"
    r.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'; form-action 'self'"
    r.headers["X-Content-Type-Options"] = "nosniff"
    return r


def projet(pid, *roles):
    """Projet + rôle de la personne connectée (g.m), 404 si elle n'en est pas ; 403 si son rôle ne convient pas."""
    p = un("SELECT * FROM projets WHERE id=?", pid) or abort(404)
    g.membres = q("SELECT * FROM membres WHERE projet=? ORDER BY id", pid)
    g.m = next((m for m in g.membres if m["compte"] == g.compte), None)
    if p["demo"] and g.admin:
        g.m = next((m for m in g.membres if str(m["id"]) == request.cookies.get("comme")), g.membres[0])
    if not g.m:
        abort(404)
    if roles and g.m["role"] not in roles:
        abort(403)
    g.p = p
    return p


def partie(pid, paid):
    return un("SELECT * FROM parties WHERE id=? AND projet=?", paid, pid) or abort(404)


def nom(mid): return next((m["nom"] for m in g.membres if m["id"] == mid), "?")


# ---------- texte : paragraphes, différences, citations ----------
md = MarkdownIt("commonmark", {"html": False}).enable("table")
OBJET = re.compile(r"(?:!\[(?P<legende>.*)\]\(fig:(?P<fig>[\w.-]+)\)|(?:Table|Tableau)\s*:\s*(?P<titre>.*?)\s*\{#tbl:(?P<tbl>[\w.-]+)\})", re.S)
CITE = re.compile(r"\[(@[\w:.-]+(?:\s*;\s*@[\w:.-]+)*)\]")


def propre(t): return re.sub(r"\n{3,}", "\n\n", t.replace("\r\n", "\n").replace("\r", "\n")).strip()


# ponytail: un paragraphe = ce qui sépare deux lignes vides ; une liste aux puces espacées donne donc plusieurs paragraphes
def blocs(t): return [b for b in re.split(r"\n\s*\n", propre(t)) if b.strip()]


def est_objet(k): return k[:4] in ("fig:", "tbl:")
def cles(t, objets=False): return [k for m in CITE.finditer(t) for k in (x.strip()[1:] for x in m[1].split(";")) if est_objet(k) == objets]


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


def dossier_images(): return Path(app.config["DB"]).with_name("figures")


def rendre(t, num, largeur=None):
    """HTML du texte. largeur (en pixels) : pour l'export, images incluses dans le document et ramenées à cette largeur d'affichage, sans toucher au fichier."""
    def cite(m):
        ks = [k.strip()[1:] for k in m[1].split(";")]; bons = sorted(num[k] for k in ks if k in num and not est_objet(k)); O = [f"{'figure' if k[0] == 'f' else 'tableau'}\u00a0{num[k]}" for k in ks if k in num and est_objet(k)]
        return " et ".join(O) + (f'<sup class="cite">{",".join(map(str, bons))}</sup>' if bons else "") + "".join(f'<span class="ko cite">[{k} : clé inconnue]</span>' for k in ks if k not in num)

    def poser(k, legende):
        lib, h = f'<p class="legende"><b>{"Figure" if k[0] == "f" else "Tableau"} {num.get(k, "?")}.</b> {CITE.sub(cite, md.renderInline(legende)) or "<span class=ko>légende à écrire</span>"}</p>', ""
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
    A, J, visee, url = [], calendrier(p), jour(p["visee"]), f"/p/{p['id']}"
    if visee > ouvre(jour(p["limite"])):
        A.append(("ko", "La date visée dépasse la date limite.", url + "/calendrier"))
    mv, ml, r = marge(p, J)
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
        if x["etat"] in ("en cours", "à reprendre", "à relire") and (d := (date.today() - jour(max(x["quand"], x["depuis"]))).days) > ATTENTE_INTERNE:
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
        threading.Thread(target=_envoyer, args=(app.config["DB"], i, f"[Imprimatur, maquette] {objet}", f"Maquette : ce mail irait à {a['nom']} ({a['role']}).\n\n{corps}"), daemon=True).start()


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


app.jinja_env.globals.update(nom=nom, AVIS=AVIS, jj=jj, g=g, PAGINATIONS=PAGINATIONS)


def page(gabarit, onglet="manuscrit", code=200, **k): return render_template(gabarit, p=g.p, onglet=onglet, m=g.m, **k), code
def champ(n): return request.form.get(n, "").strip()


@app.route("/")
def accueil():
    P = [p for p in q("SELECT * FROM projets ORDER BY id") if (p["demo"] and g.admin) or un("SELECT 1 FROM membres WHERE projet=? AND compte=?", p["id"], g.compte)]
    for p in P:
        projet(p["id"]); p["parties"], p["alertes"] = parties(p["id"]), alertes(p); p["suivant"] = next((j for j in calendrier(p) if not j["ok"]), None)
    return render_template("accueil.html", P=P)


@app.route("/p/<int:pid>")
def manuscrit(pid):
    p = projet(pid); J = calendrier(p)
    return page("projet.html", P=parties(pid), A=alertes(p), suivant=next((j for j in J if not j["ok"]), None), marge=marge(p, J))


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
    p = projet(pid); J = calendrier(p)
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
    if acte == "verifier":
        if pid not in EN_COURS:
            EN_COURS.add(pid); threading.Thread(target=verifier, args=(app.config["DB"], pid), daemon=True).start()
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
    return page("figures.html", "figures", F=F, libres=[i for c, i in sorted(images(pid).items()) if c not in prises], souci=request.args.get("souci"), ajoutee=request.args.get("ajoutee"))


@app.post("/p/<int:pid>/figures")
def regler_figures(pid):
    projet(pid, "interne"); ici = f"/p/{pid}/figures"
    if champ("acte") == "retirer":
        i = images(pid).get(champ("cle")) or abort(404)
        if un("SELECT 1 FROM versions v JOIN parties pa ON pa.id=v.partie WHERE pa.projet=? AND instr(v.texte, ?)", pid, f"(fig:{i['cle']})"): abort(409)      # une version, même ancienne, la montre encore
        ecrire("DELETE FROM images WHERE id=?", i["id"])
        if not un("SELECT 1 FROM images WHERE fichier=?", i["fichier"]): (dossier_images() / i["fichier"]).unlink(missing_ok=True)
        return redirect(ici)
    f = request.files.get("image"); octets = f.read() if f else b""
    try:
        with Image.open(io.BytesIO(octets)) as im: genre, (l, h) = im.format, im.size; im.verify()
        ext = {"PNG": "png", "JPEG": "jpeg"}[genre]
    except Exception: return redirect(ici + "?souci=image")
    fichier = f"{hashlib.sha256(octets).hexdigest()[:24]}.{ext}"; dossier_images().mkdir(exist_ok=True); (dossier_images() / fichier).write_bytes(octets)      # fichier d'origine, ni réduit ni recompressé
    base = re.sub(r"\W+", "-", simple(champ("cle") or Path(f.filename or "").stem)).strip("-")[:40] or "image"; cle, n = base, 1
    while cle in images(pid): n += 1; cle = f"{base}-{n}"
    ecrire("INSERT INTO images(projet,cle,fichier,largeur,hauteur,quand) VALUES(?,?,?,?,?,?)", pid, cle, fichier, l, h, maintenant())
    return redirect(ici + "?ajoutee=" + cle)


@app.route("/p/<int:pid>/figure/<cle>")
def servir_figure(pid, cle):
    projet(pid); i = images(pid).get(cle) or abort(404)
    return send_file(dossier_images().resolve() / i["fichier"], mimetype="image/" + i["fichier"].rsplit(".")[-1])


# --- export
def style(p):
    """Mise en forme de l'export ; valeurs contrôlées avant d'entrer dans la feuille de style."""
    f = FORME | json.loads(p["forme"]); nb = lambda k, a, b: min(max(float(f[k]), a), b)
    return dict(police=re.sub(r"[^\w -]", "", f["police"])[:40], taille=nb("taille", 8, 16), interligne=nb("interligne", 1, 3) * 100, marge=nb("marge", 1, 5), justifie=f["justifie"] == "oui", pagination=PAGINATIONS[f["pagination"]])


def paginer(octets):
    """Règle du guide : couverture sans numéro, puis page 1 sur un recto. Deux sections dans le docx de LibreOffice."""
    src, out = zipfile.ZipFile(io.BytesIO(octets)), io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n in src.namelist():
            d = src.read(n)
            if n == "word/document.xml":
                x = d.decode(); x = re.sub(r'w:top="(\d+)" w:footer="\d+" w:bottom="\d+"', r'w:top="\1" w:footer="708" w:bottom="\1"', x); format_ = "".join(re.search(rf"<w:{b}[^>]*/>", x)[0] for b in ("pgSz", "pgMar"))
                i = re.search(r'<w:r>(<w:rPr></w:rPr>)?<w:br w:type="page"/></w:r>', x); j = x.rindex("</w:pPr>", 0, i.start())
                x = x[:j] + f'<w:sectPr><w:type w:val="nextPage"/>{format_}</w:sectPr>' + x[j:i.start()] + x[i.end():]; k = x.rindex("<w:sectPr>")
                d = (x[:k] + x[k:].replace('w:type w:val="nextPage"', 'w:type w:val="oddPage"').replace("<w:pgNumType ", '<w:pgNumType w:start="1" ')).encode()
            z.writestr(n, d)
    return out.getvalue()


def soffice(d, source, filtre, *plus): subprocess.run(["soffice", f"-env:UserInstallation=file://{d}/profil", "--headless", *plus, "--convert-to", filtre, "--outdir", d, f"{d}/{source}"], check=True, capture_output=True, timeout=90)


def convertir(corps, fmt, pages=False):
    """HTML → docx ; le PDF est tiré de ce même docx, donc identique."""
    corps = re.sub(r' class="(titre|image|legende)[^"]*"', ' align="center"', corps).replace(' class="cite"', "").replace("<table>", '<table border="1" cellspacing="0" cellpadding="4" width="100%">')      # LibreOffice ignore les classes, et une classe sur <sup> lui fait perdre l'exposant
    with tempfile.TemporaryDirectory() as d:    # profil LibreOffice à part : sinon une fenêtre ouverte bloque la conversion
        (Path(d) / "m.html").write_text(corps, encoding="utf-8")
        soffice(d, "m.html", "docx", "--infilter=HTML (StarWriter)"); f = Path(d) / "m.docx"
        if pages: f.write_bytes(paginer(f.read_bytes()))
        if fmt == "pdf": soffice(d, "m.docx", 'pdf:writer_pdf_Export:{"IsSkipEmptyPages":{"type":"boolean","value":"false"}}')
        return io.BytesIO((Path(d) / f"m.{fmt}").read_bytes())


def interne(): return next(m for m in g.membres if m["role"] == "interne")


@app.route("/p/<int:pid>/export.<fmt>")
def export(pid, fmt):
    if fmt not in ("docx", "pdf", "zip"): abort(404)
    p = projet(pid); num = numeros(pid); P = parties(pid); fichier = f"{re.sub(r'[^a-z0-9]+', '-', simple(p['titre']))[:60].strip('-')}.{fmt}"
    if fmt == "zip":                            # tout le manuscrit hors de l'outil : texte, images, références, lisible par pandoc
        out, I = io.BytesIO(), images(pid); chemin = lambda m: f"](figures/{m[1]}.{I[m[1]]['fichier'].rsplit('.')[-1]}){{#fig:{m[1]}}}" if m[1] in I else m[0]
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manuscrit.md", f"---\ntitle: {json.dumps(p['titre'], ensure_ascii=False)}\n---\n\n" + "\n\n".join(f"# {x['titre']}\n\n" + re.sub(r"\]\(fig:([\w.-]+)\)", chemin, x["texte"]) for x in P) + "\n")
            z.writestr("references.json", json.dumps([json.loads(r["csl"]) | {"id": r["cle"]} for r in q("SELECT cle, csl FROM refs WHERE projet=? ORDER BY cle", pid)], ensure_ascii=False, indent=1))
            for c, i in I.items(): z.write(dossier_images() / i["fichier"], f"figures/{c}.{i['fichier'].rsplit('.')[-1]}")
        out.seek(0); return send_file(out, download_name=fichier, as_attachment=True)
    s = style(p); large = int((21 - 2 * s["marge"]) / 2.54 * 96)
    R = {r["cle"]: json.loads(r["csl"]) for r in q("SELECT cle, csl FROM refs WHERE projet=?", pid)}
    corps = render_template("export.html", p=p, s=s, auteur=interne()["nom"], P=[(x["titre"], rendre(x["texte"], num, large) if x["texte"] else None) for x in P], R=[vancouver(R[k]) for k in sorted((k for k in num if not est_objet(k)), key=num.get)])
    return send_file(convertir(corps, fmt, pages=bool(s["pagination"])), download_name=fichier, as_attachment=True)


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
    p = projet(pid); C = conditions(p)
    return page("permis.html", "permis", C=C, pret=all(c[0] for c in C), J=q("SELECT * FROM jury WHERE projet=? ORDER BY role='membre', id", pid), pieces=json.loads(p["pieces"]), QUALITES=QUALITES, ROLES=ROLES_JURY,
                consignes=q("SELECT r.* FROM regles r JOIN guides gu ON gu.id=r.guide WHERE gu.projet=? AND r.etat='retenue' AND r.champ='autre' ORDER BY r.id", pid))


@app.post("/p/<int:pid>/permis")
def regler_permis(pid):
    p = projet(pid, "interne", "directeur"); acte = champ("acte"); ici = f"/p/{pid}/permis"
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
    return send_file(convertir(render_template("dossier.html", p=p, s=style(p), auteur=interne()["nom"], resume=rendre(texte, {}), mc=mc, J=q("SELECT * FROM jury WHERE projet=? ORDER BY role='membre', id", pid)), "docx"), download_name="dossier-permis-d-imprimer.docx", as_attachment=True)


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
        threading.Thread(target=_lire_guide, args=(app.config["DB"], i, texte[:400000]), daemon=True).start()
    elif acte in ("retenir", "ecarter"):
        r = un("SELECT r.*, gu.nom FROM regles r JOIN guides gu ON gu.id=r.guide WHERE r.id=? AND gu.projet=?", request.form.get("regle", 0, int), pid) or abort(404)
        if r["etat"] != "proposée": abort(409)
        ecrire("UPDATE regles SET etat=? WHERE id=?", "retenue" if acte == "retenir" else "écartée", r["id"])
        if acte == "retenir" and r["genre"] == "délai":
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
    maquette.semer(bd(), fin=champ("etat") == "fin"); return redirect(f"/p/{pid}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=app.config["DB"]); ap.add_argument("--auth-db"); ap.add_argument("--port", type=int, default=5103); ap.add_argument("--hote", default="")
    ap.add_argument("--mail-script"); ap.add_argument("--mail-a"); ap.add_argument("--magos"); ap.add_argument("--modele", default="Qwen4-35B-direct"); ap.add_argument("--semer", action="store_true")
    a = ap.parse_args()
    if a.semer:
        import maquette
        maquette.semer(ouvrir(a.db)); sys.exit("Thèse fictive créée dans " + a.db)
    if not a.auth_db: ap.error("--auth-db est obligatoire")
    app.config.update(DB=a.db, AUTH_DB=a.auth_db, HOTE=a.hote, MAIL_SCRIPT=a.mail_script, MAIL_A=a.mail_a, MAGOS=a.magos, MODELE=a.modele)
    with ouvrir(a.db) as c:                     # une lecture interrompue par un redémarrage ne reste pas « en cours »
        c.execute("UPDATE guides SET etat='échec de la lecture (redémarrage)' WHERE etat='lecture en cours'")
    os.chmod(a.db, 0o600)                       # la base peut porter une clé Zotero
    app.run(host="127.0.0.1", port=a.port, threaded=True)
