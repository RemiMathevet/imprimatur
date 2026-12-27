"""python test_solidite.py [droits] [concurrence] [interruption] [word] [exports] — sans argument : les cinq familles, ensemble.

droits        chaque route × chaque rôle ; la liste vient de l'application : une route nouvelle sans ligne ici fait échouer
concurrence   des gestes au même instant : aucun texte perdu, aucun doublon, la personne qui arrive seconde est prévenue
interruption  processus tué avant chaque écriture, une par une, puis en plein travail : la base rouvre, tout ou rien, le geste se refait
word          ce qu'un Word rapporte ; ce qu'il ne rapporte pas doit être dit ; un paragraphe intact revient au caractère près
exports       Word et PDF comparés à test_exports.json (--noter pour refaire cette référence après un changement voulu)

Bases jetables, noms fictifs, rien ne sort de la machine. word et exports demandent LibreOffice et poppler."""
import collections, difflib, hashlib, html.parser, http.cookiejar, io, json, os, random, re, resource, shutil, signal, socket, sqlite3, subprocess, sys, tempfile, threading, time, urllib.error, urllib.parse, urllib.request, zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.modules["app"] = sys.modules.get("app") or __import__("app")
from PIL import Image
import app as A, document, maquette, retour

ICI = Path(__file__).parent
FAMILLES = {}
def famille(f): FAMILLES[f.__name__] = f; return f


# ---------- un petit monde : la thèse fictive tenue comme une vraie (projet 1), et le manuscrit de quelqu'un d'autre (projet 2)
GENS = {"i": "camille", "d": "dominique", "r": "alex", "l": "lou", "s": "poste", "x": "autre", "a": "chef"}      # interne, directeur, relecteur, membre en lecture seule, poste partagé, étranger, administrateur


def monde(fin=False):
    d = Path(tempfile.mkdtemp(prefix="imprimatur-")); base = d / "t.db"; A.app.config.update(DB=str(base), AUTH_DB=None, SANS_TOTP=True, MAGOS=None, MAIL_SCRIPT=None, SAUVEGARDE=None)
    con = A.ouvrir(base); maquette.semer(con, fin)
    if "PORTE" not in A.app.config: A.installer()
    with con:
        con.execute("UPDATE projets SET demo=0")
        for cle in GENS.values(): con.execute("INSERT INTO comptes(cle,nom,mdp,lecture,admin,active) VALUES(?,?,?,?,?,'x')", (cle, cle.title(), MDP, int(cle == "poste"), int(cle == "chef")))
        for role, cle in (("interne", "camille"), ("directeur", "dominique"), ("relecteur", "alex")): con.execute("UPDATE membres SET compte=? WHERE projet=1 AND role=?", (cle, role))
        con.execute("INSERT INTO membres(projet,nom,role,compte,lecture) VALUES(1,'Lou','relecteur','lou',1)")
        con.execute("INSERT INTO membres(projet,nom,role,compte) VALUES(1,'Poste du labo','interne','poste')")      # inscrit comme interne : le compte partagé reste pourtant en lecture seule
        A.creer(con, "Le manuscrit de quelqu'un d'autre", "these", "fr", "interne", "Autre", "autre", limite="2030-10-31", visee="2030-05-31")
        for pid, cle in ((1, "alex"), (2, "autre")):
            if pid == 2: con.execute("INSERT INTO membres(projet,nom,role) VALUES(2,'Quelqu''un','directeur')")
            qui = con.execute("SELECT id FROM membres WHERE projet=? AND compte=?", (pid, cle)).fetchone()[0]; pa = con.execute("SELECT id FROM parties WHERE projet=? ORDER BY ordre", (pid,)).fetchone()[0]
            if pid == 2: con.execute("INSERT INTO versions(partie,n,texte,par,quand) VALUES(?,1,'Un texte à lui.\n\nUn second.',?,'2026-01-01T00:00:00')", (pa, qui)); n = 1
            else: n = con.execute("SELECT max(n) FROM versions WHERE partie=?", (pa,)).fetchone()[0]
            for rendue in ("2026-01-02T00:00:00", None):
                r = con.execute("INSERT INTO relectures(partie,n,relecteur,demandee,rendue,avis) VALUES(?,?,?,'2026-01-01T00:00:00',?,?)", (pa, n, qui, rendue, rendue and "avis")).lastrowid
                con.execute("INSERT INTO commentaires(relecture,bloc,texte,propose) VALUES(?,0,'À revoir.','Mieux dit.')", (r,))
            con.execute("INSERT INTO taches(projet,texte) VALUES(?,'une chose à faire')", (pid,)); con.execute("INSERT INTO jury(projet,nom,qualite,role) VALUES(?,'Pr Fictif','PU-PH','membre')", (pid,))
            con.execute("INSERT INTO liens(projet,nom,sha,quand,fin) VALUES(?,'Pr Jury',?,'2026-01-01T00:00:00','2099-01-01T00:00:00')", (pid, hashlib.sha256(f"jeton{pid}".encode()).hexdigest()))
            g = con.execute("INSERT INTO guides(projet,nom,texte,quand,etat) VALUES(?,'guide','x','2026-01-01T00:00:00','lu')", (pid,)).lastrowid; con.execute("INSERT INTO regles(guide,genre,champ,valeur,libelle,citation) VALUES(?,'forme','taille','11','corps 11','« 11 »')", (g,))
        (d / "figures" / "a-lui.png").write_bytes((d / "figures" / "dessin1.png").read_bytes())
        for t in ("images(projet,cle,fichier,largeur,hauteur,quand) VALUES(2,'a-lui','a-lui.png',800,600,'x')", "refs(projet,cle,csl) VALUES(2,'lui2020','{\"title\":\"x\"}')", "donnees(projet,nom,nature,origine,lieu,copie,sha,quand,etat) VALUES(2,'Lui','traitée','fichier','lui.csv','lui.csv','x','x','copie figée')", "analyses(projet,n,tour,donnee,sha,reglages,resultat,figure,quand) SELECT 2, 7, 1, (SELECT id FROM donnees WHERE projet=2), sha, reglages, resultat, figure, quand FROM analyses WHERE projet=1", *(f"appuis(projet,cle,doi,phrase,verdict,passage,raison,lu,quand) VALUES({p},'x','10.1/x','Phrase.','soutient','p','r','résumé','x')" for p in (1, 2))): con.execute("INSERT INTO " + t)
        con.execute("INSERT INTO destinations(nom,genre,cible,sens) VALUES('Dossier du service','dossier',?,'envoi')", (str(d / "service"),)); (d / "service").mkdir(); (d / "donnees" / "lui.csv").write_text("a;b\n1;2\n")
    A.app.config["RACINES"] = [str(d / "service")]
    return d, con


import porte
MDP = porte.hacher("mot de passe")


class Client:
    """Navigateur d'une personne. qui : une lettre de GENS, « v » pour l'invité d'un lien de lecture, « - » sans compte."""
    def __init__(self, qui, jeton="jeton1"):
        self.k = A.app.test_client(); self.h = {"Origin": "http://localhost", "Accept": "text/html"}
        if qui == "v": assert self.k.get("/lire/" + jeton).location == "/lire"
        elif qui != "-":
            with self.k.session_transaction() as s: s.update(c=GENS[qui], j=A.app.config["PORTE"].jeton(A.chercher(GENS[qui])))
    def lire(self, u): return self.k.get(u, headers=self.h)
    def poster(self, u, corps=None, **f): return self.k.post(u, data=(corps or {}) | f, headers=self.h)


def valeur(con, sql, *a): return (con.execute(sql, a).fetchone() or [None])[0]
def tout(con): return "\n".join(con.iterdump())
def fichiers(d): return {str(f.relative_to(d)): hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(d.rglob("*")) if f.is_file() and not f.name.startswith("t.db") and not f.suffix == ".key"}
def png(couleur, taille=(40, 30)): b = io.BytesIO(); Image.new("RGB", taille, couleur).save(b, "PNG"); return b.getvalue()


# ---------- droits
@famille
def droits():
    d, con = monde(); A.app.config["SAUVEGARDE"] = tempfile.mkdtemp(); A.verifier = lambda db, pid: A.EN_COURS.discard(pid); A.lire_json = lambda u: (404, None); A.zotero_lire = lambda z: []; A.document.convertir = lambda *a, **k: io.BytesIO(b"PK")
    v = lambda s, *a: valeur(con, s, *a); P = dict(con.execute("SELECT titre, id FROM parties WHERE projet=1")); M = dict(con.execute("SELECT compte, id FROM membres WHERE projet=1"))
    pa, res, dis = P["Introduction"], P["Résultats"], P["Discussion"]; att = lambda c: v("SELECT id FROM relectures WHERE rendue IS NULL AND relecteur=?", M[c]); rd, rr = att("dominique"), att("alex"); br = v("SELECT id FROM commentaires WHERE relecture=?", rr)
    con.execute("INSERT INTO anciens(genre,objet,fichier,fiche,quand) SELECT 'images', id, fichier, json_object('fichier',fichier,'largeur',1,'hauteur',1), '2026-01-01T00:00:00' FROM images WHERE cle='deroule'"); con.execute("INSERT INTO anciens(genre,objet,fichier,fiche,quand) SELECT 'donnees', id, copie, json_object('copie',copie,'lieu',lieu,'taille',1,'sha','x'), '2026-01-01T00:00:00' FROM donnees WHERE nom LIKE 'Accord%'"); aim, ado = (v("SELECT id FROM anciens WHERE genre=?", x) for x in ("images", "donnees"))
    con.execute("INSERT INTO commentaires(relecture,bloc,texte) VALUES(?,0,'brouillon')", (rd,)); bd_ = v("SELECT max(id) FROM commentaires"); ouvert = v("SELECT c.id FROM commentaires c JOIN relectures r ON r.id=c.relecture WHERE r.partie=? AND propose IS NOT NULL AND etat='ouvert' AND rendue IS NOT NULL", res)
    did = v("SELECT id FROM donnees WHERE projet=1 AND nom LIKE 'Accord%'"); con.execute("INSERT INTO donnees(projet,nom,nature,origine,lieu,copie,sha,quand,etat) VALUES(1,'Seule','traitée','fichier','s.csv','lui.csv','x','x','copie figée')"); seule = v("SELECT max(id) FROM donnees")
    un = lambda t: v(f"SELECT id FROM {t} WHERE projet=1"); regle = v("SELECT r.id FROM regles r JOIN guides g ON g.id=r.guide WHERE g.projet=1 AND r.champ='taille'"); lame = {f"o{i}": n for n, (i,) in enumerate(con.execute("SELECT id FROM images WHERE projet=1 AND cle LIKE 'dessin%'"), 1)}; con.commit()
    cas = v("SELECT id FROM donnees WHERE projet=1 AND nom LIKE 'Cas%'"); csv = lambda: (io.BytesIO(b"x;y\n1;2\n"), "neuf.csv"); image = lambda: (io.BytesIO(png("red")), "rouge.png"); md = lambda: (io.BytesIO("---\ntitle: \"x\"\n---\n\n# Introduction\n\nAutre.\n".encode()), "m.md")
    LUS, EQUIPE = "idrls", "idr"                # qui lit ; qui travaille
    # (méthode, adresse, corps, qui passe, réponse attendue si ce n'est pas la page ou une redirection)
    CAS = [("GET", f"/p/1{u}", None, LUS) for u in ("", "/calendrier", "/figures", "/donnees", "/sigles", "/references", "/mails", "/permis", "/permis.docx", "/ia", f"/partie/{pa}", f"/partie/{pa}/diff?de=1&a=2")] + [
        ("GET", "/p/1/figure/deroule", None, LUS + "v"), ("GET", "/p/1/figure/deroule?vignette=1", None, LUS + "v"), ("GET", "/p/1/export.docx", None, LUS + "v"), ("GET", "/p/1/export.pdf", None, LUS + "v"), ("GET", "/p/1/export.html", None, LUS + "v"), ("GET", "/p/1/export.zip", None, EQUIPE), ("GET", "/p/1/appuis", None, EQUIPE),
        ("GET", f"/p/1/donnees/{did}", None, EQUIPE), ("GET", f"/p/1/donnees/{did}/fichier", None, EQUIPE), ("GET", f"/p/1/relecture/{rd}", None, "d"), ("GET", f"/p/1/relecture/{rr}", None, "r"),
        *[("GET", f"/p/1/stats{x}", None, EQUIPE) for x in ("", "/1", "/1/figure")], ("GET", f"/p/1/donnees/{cas}/stats", None, "i"),
        ("GET", f"/p/1/partie/{pa}/ecrire", None, "i"), ("GET", "/p/1/planche", None, "i"), ("GET", "/p/1/retour", None, "i"), ("GET", "/p/1/proprietes", None, "id"), ("GET", "/p/1/envoyer", None, "id"),
        # écrire : l'interne seul
        ("POST", f"/p/1/partie/{pa}/ecrire", dict(base=2, texte="Neuf."), "i"), ("POST", f"/p/1/partie/{pa}/brouillon", dict(base=2, texte="Neuf."), "i", 200), ("POST", "/p/1/figures", lambda: dict(image=image()), "i"), ("POST", "/p/1/figures", dict(acte="retirer", cle="dessin-1"), "i"), ("POST", "/p/1/planche", lame, "i"),
        ("POST", "/p/1/donnees", lambda: dict(origine="fichier", nature="traitée", nom="Neuf", fichier=csv()), "i"), ("POST", "/p/1/donnees", dict(origine="nominatif", nature="brute", nom="N", lieu="/ailleurs/x"), "i"), ("POST", f"/p/1/donnees/{seule}", dict(acte="retirer"), "i"),
        ("POST", f"/p/1/donnees/{did}", lambda: dict(acte="remplacer", fichier=csv()), "i"), ("POST", f"/p/1/donnees/{did}", dict(acte="tableau", partie=dis, feuille="", colonne=[0, 1], titre="T"), "i"), ("POST", "/p/1/sigles", dict(s_HES="x"), "i"), ("POST", "/p/1/retour", lambda: dict(acte="lire", fichier=md()), "i", 200),
        *[("POST", "/p/1/references", f, "i") for f in (dict(acte="synchro", type="groups", id="12"), dict(acte="oublier"), dict(acte="retirer", ref=un("refs")), dict(acte="doi", doi="10.1/x"), dict(acte="zotero", json='[{"title":"Neuf"}]'))],
        *[("POST", f"/p/1/commentaire/{ouvert}", f, "i") for f in (dict(acte="accepter"), dict(acte="traiter"), dict(acte="refuser", texte="non"))], ("POST", "/p/1/permis", dict(acte="demander"), "i", 409),
        ("POST", f"/p/1/donnees/{cas}/stats", dict(question="comparer", unite="un", mesure=4, groupe=2), "i"), *[("POST", "/p/1/stats/1", dict(quoi=q_, partie=dis), "i") for q_ in ("resultat", "methode", "tableau", "figure")],
        # corriger un tableau, remplacer une image, reprendre ou effacer une version précédente
        ("GET", f"/p/1/donnees/{did}/modifier", None, "i"), ("GET", f"/p/1/partie/{res}/tableau/3", None, "i"), ("GET", f"/p/1/donnees/{did}/fichier?ancien={ado}", None, EQUIPE), ("GET", f"/p/1/figure/deroule?ancien={aim}", None, EQUIPE), ("GET", "/p/1/original/" + valeur(con, "SELECT fichier FROM images WHERE projet=1 AND cle='deroule'"), None, "i"),
        ("POST", f"/p/1/donnees/{did}/modifier", dict(sha=v("SELECT sha FROM donnees WHERE id=?", did), feuille="", h=["Lecteur 1", "Lecteur 2", "Lames"], o=["0", ""], c=["bas", "bas", "9", "x", "y", "1"]), "i"),
        ("POST", f"/p/1/partie/{res}/tableau/3", dict(avant=hashlib.sha256(A.blocs(v("SELECT texte FROM versions WHERE partie=? ORDER BY n DESC", res))[3].encode()).hexdigest()[:16], h=["", "b", "h", "T"], o=["0"], c=["x", "1", "2", "3"]), "i"),
        ("POST", "/p/1/figures", lambda: dict(remplace="dessin-1", image=image()), "i"), *[("POST", "/p/1/figures", dict(acte=x, cle="deroule", ancien=aim), "i") for x in ("revenir", "effacer")], *[("POST", f"/p/1/donnees/{did}", dict(acte=x, ancien=ado), "i") for x in ("revenir", "effacer")],
        # relire : chacun la sienne ; seul le directeur valide
        ("POST", f"/p/1/partie/{dis}/relecture", dict(relecteur=M["alex"]), EQUIPE), ("POST", f"/p/1/commentaire/{ouvert}", dict(texte="Je réponds."), EQUIPE),
        ("POST", f"/p/1/relecture/{rd}/commenter", dict(bloc=0, texte="x"), "d"), ("POST", f"/p/1/relecture/{rr}/commenter", dict(bloc=0, texte="x"), "r"), ("POST", f"/p/1/relecture/{rd}/retirer/{bd_}", {}, "d"), ("POST", f"/p/1/relecture/{rr}/retirer/{br}", {}, "r"),
        ("POST", f"/p/1/relecture/{rd}/rendre", dict(avis="valide"), "d"), ("POST", f"/p/1/relecture/{rr}/rendre", dict(avis="reprendre"), "r"), ("POST", f"/p/1/relecture/{rr}/rendre", dict(avis="valide"), ""),
        # mener le projet : interne et directeur
        *[("POST", "/p/1/calendrier", f, "id") for f in (dict(acte="dates", visee="2030-05-31", limite="2030-10-31"), dict(acte="fait", jalon=un("jalons")), dict(acte="mail"))], ("POST", "/p/1/tache", dict(texte="x"), "id"), ("POST", "/p/1/archiver", {}, "id"), ("POST", "/p/1/envoyer", dict(vers=1, fmt="html"), "id"),
        *[("POST", "/p/1/permis", f, "id") for f in (dict(acte="membre", nom="Pr X", qualite="PU-PH", role="membre"), dict(acte="retirer", membre=un("jury")), dict(acte="piece", piece="signe"))],
        *[("POST", "/p/1/proprietes", f, "id") for f in (dict(acte="titre", titre="T", langue="fr"), dict(acte="membre", nom="N", role="relecteur", compte="autre"), dict(acte="retirer", membre=M["lou"]), dict(acte="couper", lien=un("liens")))],
        *[("POST", "/p/1/plan", dict(partie=pa) | f, "id") for f in (dict(acte="descendre"), dict(acte="renommer", titre="T"), dict(acte="apres", titre="Annexe"))], *[("POST", "/p/1/plan", dict(partie=pa, n=v("SELECT max(n) FROM versions WHERE partie=?", pa)) | f, "i") for f in (dict(acte="dedans", titre="T"),)],
        *[("POST", "/p/1/plan", dict(partie=P["Matériel et méthodes"], n=v("SELECT max(n) FROM versions WHERE partie=?", P["Matériel et méthodes"]), rang=1) | f, "i") for f in (dict(acte="monter"), dict(acte="descendre"), dict(acte="renommer", titre="T"))], ("POST", "/p/1/proprietes", dict(acte="lien", nom="Pr", jours="15"), "id", 200),
        ("POST", "/p/1/ia", dict(acte="retenir", regle=regle), "id"), ("POST", "/p/1/ia", dict(A.FORME, acte="forme"), "id"), ("POST", "/p/1/ia", dict(acte="guide", texte="Arial 11"), "id", 409), ("POST", "/p/1/appuis", dict(acte="autoriser", hote="x"), "i", 409), ("POST", "/p/1/appuis", dict(acte="retirer"), "id"), ("POST", "/p/1/appuis", dict(appui=un("appuis"), decision="bonne"), "id"), ("POST", "/p/1/appuis", dict(acte="lire"), "id", 409),
        ("POST", "/p/1/stats", dict(critere="Le poids"), "id"),
        # sans rien écrire : aperçu, contrôle des références
        ("POST", "/p/1/apercu", dict(texte="x"), EQUIPE, 200), ("POST", "/p/1/references", dict(acte="verifier"), EQUIPE), ("POST", "/p/1/comme", dict(membre=M["dominique"]), ""), ("POST", "/p/1/remettre", {}, ""),
        # hors d'un manuscrit
        ("GET", "/", None, LUS + "xa"), ("GET", "/archives", None, LUS + "xa"), ("GET", "/parametres", None, LUS + "xa"), ("POST", "/parametres", dict(theme="terminal"), LUS + "xav"), ("GET", "/nouveautes", None, LUS + "xa"), ("GET", "/nouveau", None, LUS + "xa"), ("POST", "/nouveau", dict(genre="article", langue="fr", role="interne", titre="T", nom="N"), "idrlxa"),
        ("GET", "/comptes", None, "a", 302), ("POST", "/comptes", dict(acte="creer", nom="Neuf"), "a", 200), ("POST", "/parametres/ia", dict(acte="retirer"), "a"), ("POST", "/parametres/ia", dict(acte="garder", adresse="ftp://x", modele="m"), "a", 200), ("POST", "/parametres/ia", dict(acte="essayer"), "a", 409), ("POST", "/parametres/bases", dict(acte="retirer"), "a"), ("POST", "/parametres/bases", dict(acte="garder", nom="x", adresse="ftp://x"), "a", 200), ("POST", "/parametres/bases", dict(acte="essayer"), "a", 409), ("GET", "/p/1/livres", None, EQUIPE), ("POST", "/p/1/livres", dict(phrase="une phrase entière"), EQUIPE, 200), ("POST", "/parametres/mails", dict(acte="retirer"), "a"), ("POST", "/parametres/mails", dict(acte="garder", serveur=""), "a", 200), ("POST", "/parametres/mails", dict(acte="essayer"), "a", 409), ("POST", "/parametres/sauvegarde", {}, "a"), ("GET", "/destinations", None, "a", 302), ("POST", "/destinations", lambda: dict(nom="D", cible=str(d / "service")), "a"), ("GET", "/lire", None, "v")]
    AILLEURS = {"static", "connexion", "deconnexion", "invitation", "ouvrir_lien", "liaison", "passe", "sortie"}      # sans rôle : jetons et billets, éprouvés dans test_imprimatur.py
    ou = A.app.url_map.bind("localhost"); vus = {(m, ou.match(u.split("?")[0], m)[0]) for m, u, *_ in CAS}; routes = {(m, r.endpoint) for r in A.app.url_map.iter_rules() if r.endpoint not in AILLEURS for m in r.methods & {"GET", "POST"}}
    assert vus == routes, f"routes sans ligne dans cette table : {routes - vus}"

    refuse = lambda r: r.status_code in (400, 401, 403, 404) or r.status_code == 302 and (r.location in ("/", "/lire") or r.location.startswith("/connexion"))
    photo = sqlite3.connect(":memory:"); con.backup(photo); C = {q: Client(q) for q in "idrlsxav-"}; con.backup(photo); sauf = Path(tempfile.mkdtemp()) / "copie"; shutil.copytree(d, sauf, ignore=lambda *_: ["t.db"]); fautes, avant, ranges = [], tout(con), fichiers(d)

    def remettre():
        photo.backup(con)
        for f in fichiers(d).keys() - ranges.keys(): (d / f).unlink()
        for f in ranges.keys() - fichiers(d).keys(): shutil.copy(sauf / f, d / f)
    for m, u, f, passent, *code in CAS:
        for q, k in C.items():
            r = k.lire(u) if m == "GET" else k.poster(u, f() if callable(f) else f); ici = f"{m} {u} {f if not callable(f) else '…'} par « {q} » : {r.status_code} {r.location or ''}"
            if q in passent:
                if r.status_code != (code[0] if code else 200 if m == "GET" else 302) or not code and refuse(r) : fautes.append(ici + ", devait passer")
                if m == "POST" or tout(con) != avant: remettre()
            elif not refuse(r) or tout(con) != avant or fichiers(d) != ranges: fautes.append(ici + (", devait être refusé" if not refuse(r) else ", refusé mais quelque chose a changé")); remettre()
    assert not fautes, "\n".join(fautes)

    # un GET qui porte le corps d'un formulaire ne passe pour une lecture nulle part : refusé avant tout, rien ne change (un relecteur écrivait ainsi dans le texte)
    lectures = 0
    for m, u, f, *_ in CAS:
        if m == "POST" and f and (callable(f) or not any(isinstance(x, tuple) for x in f.values())):      # un fichier déjà lu plus haut ne se renvoie pas : les formulaires fabriqués à la demande suffisent
            for q in "idra":
                r = C[q].k.get(u.split("?")[0], data=f() if callable(f) else f, headers={"Accept": "text/html"}); lectures += 1; assert r.status_code == 400 and tout(con) == avant and fichiers(d) == ranges, (q, u, r.status_code)
    assert lectures > 200 and A.champ.__code__.co_names.count("method") == 1      # et champ() ne lit qu'un POST

    # avec un rôle ici, viser les objets d'un autre manuscrit ne donne rien et n'y change rien
    w = lambda t, plus="": v(f"SELECT max(id) FROM {t} WHERE projet=2{plus}"); pa2 = v("SELECT partie FROM versions v JOIN parties p ON p.id=v.partie WHERE p.projet=2"); r2 = v("SELECT id FROM relectures WHERE partie=? AND rendue IS NOT NULL", pa2); a2 = v("SELECT id FROM relectures WHERE partie=? AND rendue IS NULL", pa2)
    c2, b2 = (v("SELECT id FROM commentaires WHERE relecture=?", x) for x in (r2, a2)); g2 = v("SELECT r.id FROM regles r JOIN guides g ON g.id=r.guide WHERE g.projet=2")
    for q, m, u, f in [("i", "GET", f"/partie/{pa2}", 0), ("i", "GET", f"/partie/{pa2}/ecrire", 0), ("i", "GET", f"/partie/{pa2}/diff", 0), ("i", "GET", "/figure/a-lui", 0), ("i", "GET", "/original/" + valeur(con, "SELECT fichier FROM images WHERE cle='a-lui'"), 0), ("i", "GET", f"/donnees/{w('donnees')}", 0), ("i", "GET", f"/donnees/{w('donnees')}/fichier", 0), ("i", "GET", "/stats/7", 0), ("i", "GET", "/stats/7/figure", 0), ("i", "GET", f"/donnees/{w('donnees')}/stats", 0), ("i", "POST", f"/donnees/{w('donnees')}/stats", dict(question="decrire", unite="un", colonnes=0)), ("i", "POST", "/stats/7", dict(quoi="resultat", partie=dis)), ("i", "POST", "/stats/1", dict(quoi="resultat", partie=pa2)), ("d", "GET", f"/relecture/{a2}", 0),
                       ("i", "POST", f"/partie/{pa2}/ecrire", dict(base=1, texte="Volé")), ("i", "POST", f"/partie/{pa2}/brouillon", dict(base=1, texte="Volé")), ("i", "POST", f"/partie/{pa2}/relecture", dict(relecteur=M["alex"])), ("d", "POST", f"/partie/{pa2}/relecture", {}), ("i", "POST", f"/partie/{pa}/relecture", dict(relecteur=w("membres"))), ("i", "POST", f"/commentaire/{c2}", dict(acte="accepter")), ("d", "POST", f"/commentaire/{c2}", dict(texte="x")),
                       ("d", "POST", f"/relecture/{a2}/commenter", dict(bloc=0, texte="x")), ("d", "POST", f"/relecture/{a2}/rendre", dict(avis="valide")), ("d", "POST", f"/relecture/{rd}/retirer/{b2}", {}), ("i", "POST", f"/donnees/{w('donnees')}", dict(acte="retirer")), ("i", "POST", f"/donnees/{did}", dict(acte="tableau", partie=pa2, feuille="", colonne=[0], titre="T")),
                       ("i", "POST", "/donnees", dict(origine="nominatif", nature="brute", nom="N", lieu="x", issu=w("donnees"))), ("i", "POST", "/figures", dict(acte="retirer", cle="a-lui")), ("i", "POST", "/references", dict(acte="retirer", ref=w("refs"))), ("d", "POST", "/calendrier", dict(acte="fait", jalon=w("jalons"))), ("d", "POST", "/tache", dict(tache=w("taches"))),
                       ("d", "POST", "/permis", dict(acte="retirer", membre=w("jury"))), ("d", "POST", "/proprietes", dict(acte="retirer", membre=w("membres"))), ("d", "POST", "/proprietes", dict(acte="couper", lien=w("liens"))), ("d", "POST", "/ia", dict(acte="retenir", regle=g2)), ("d", "POST", "/appuis", dict(appui=w("appuis"), decision="bonne"))]:
        r = C[q].lire("/p/1" + u) if m == "GET" else C[q].poster("/p/1" + u, f)
        assert (r.status_code in (400, 404) or m == "POST" and r.status_code == 302) and tout(con) == avant and fichiers(d) == ranges, (q, m, u, f, r.status_code)
    assert Client("v", "jeton2").lire("/p/1/export.html").status_code == 404 and C["v"].lire("/p/2/export.html").status_code == 404      # un lien n'ouvre que son manuscrit
    remettre()

    # requête forgée par un autre site, ou sans origine : refusée partout, même à qui a tous les droits
    for r in A.app.url_map.iter_rules():
        if "POST" in r.methods and r.endpoint != "static":
            u = re.sub(r"<[^>]+>", "1", r.rule)
            for h in ({"Origin": "http://ailleurs"}, {}): assert C["i"].k.post(u, headers=h).status_code == 403 and C["a"].k.post(u, headers=h).status_code == 403, u
    assert tout(con) == avant
    # manuscrit archivé : on lit, on n'écrit plus, on peut le rouvrir
    con.execute("UPDATE projets SET archive='2026-01-01T00:00:00' WHERE id=1"); con.commit()
    for m, u, f, passent, *_ in CAS:
        if m == "POST" and u.startswith("/p/1") and u != "/p/1/archiver": assert all(C[q].poster(u, f() if callable(f) else f).status_code in (403, 404) for q in passent), u
    assert C["i"].lire("/p/1").status_code == 200 and C["i"].poster("/p/1/archiver").status_code == 302; remettre()
    # accès retiré, compte fermé : la session ouverte ne sert plus à rien
    C["d"].poster("/p/1/proprietes", acte="retirer", membre=M["alex"]); assert C["r"].lire("/p/1").status_code == 404 and valeur(con, "SELECT nom FROM membres WHERE id=?", M["alex"]) == "Dr Alex Témoin"
    con.execute("UPDATE comptes SET actif=0 WHERE cle='camille'"); con.commit(); assert C["i"].lire("/p/1").location.startswith("/connexion") and C["i"].poster("/p/1/tache", texte="x").status_code == 401
    return f"{len(CAS)} gestes × {len(C)} personnes, {lectures} lectures portant un formulaire refusées"


# ---------- concurrence
def ensemble(*gestes):
    """Lance les gestes au même instant. Chacun a lu la base avant qu'un seul écrive : rendez-vous à leur premier maintenant(), pris juste avant l'écriture ; si l'un attend déjà un verrou, l'autre n'insiste pas."""
    rdv, a_moi, vrai, out = threading.Barrier(len(gestes)), threading.local(), A.maintenant, [None] * len(gestes)

    def maintenant():
        if not getattr(a_moi, "vu", False):
            a_moi.vu = True
            try: rdv.wait(.4)
            except threading.BrokenBarrierError: pass
        return vrai()

    def lancer(i): out[i] = gestes[i]()
    A.maintenant = maintenant; T = [threading.Thread(target=lancer, args=(i,)) for i in range(len(gestes))]
    try: [t.start() for t in T]; [t.join() for t in T]
    finally: A.maintenant = vrai
    assert all(r is not None and r.status_code < 500 for r in out), [r and r.status_code for r in out]
    return out


def suites(con):
    """Les numéros de version se suivent sans trou, dans chaque partie."""
    for (pa,) in con.execute("SELECT DISTINCT partie FROM versions").fetchall(): N = [n for n, in con.execute("SELECT n FROM versions WHERE partie=? ORDER BY n", (pa,))]; assert N == list(range(1, len(N) + 1)), N


@famille
def concurrence():
    d, con = monde(); v = lambda s, *a: valeur(con, s, *a); P = dict(con.execute("SELECT titre, id FROM parties WHERE projet=1")); I = lambda: Client("i"); der = lambda p: tuple(con.execute("SELECT n, texte FROM versions WHERE partie=? ORDER BY n DESC", (p,)).fetchone())
    # le brouillon : gardé à la frappe, sans version, sans signal, vu de son seul auteur ; deux appareils ne s'écrasent pas ; la version l'emporte et l'efface
    pa = P["Introduction"]; n, t = der(pa); u = f"/p/1/partie/{pa}/"; b = lambda q="i", **k: Client(q).poster(u + "brouillon", **({"base": n, "texte": "Ébauche.", "jeton": ""} | k)); vu_ = lambda q, x="ecrire": Client(q).lire(u.rstrip("/") if x == "" else u + x).get_data(as_text=True); nb = lambda: v("SELECT count(*) FROM brouillons"); neufs = lambda q: Client(q).lire("/nouveautes").json
    avant_ = {q: neufs(q) for q in "drs"}; j = b().json["jeton"]; assert j and der(pa) == (n, t) and nb() == 1 and "Ébauche." in vu_("i") and "ton brouillon" in Client("i").lire("/p/1").get_data(as_text=True) and "Tu as un brouillon" in vu_("i", "") and "Introduction" in Client("i").lire("/p/1/envoyer").get_data(as_text=True).split("encore en brouillon")[1][:60]
    assert {q: neufs(q) for q in "drs"} == avant_ and not any("Ébauche" in (h := Client(q).lire(x).get_data(as_text=True)) or "brouillon, pas encore" in h or "Tu as un brouillon" in h for q in "dr" for x in ("/p/1", f"/p/1/partie/{pa}", "/p/1/export.html", "/p/1/envoyer")) and "Ébauche" not in Client("i").lire("/p/1/export.html").get_data(as_text=True)
    assert b(texte="D'un autre appareil.").status_code == 409 and "Ébauche." in vu_("i"); R = ensemble(*[lambda t_=t_: b(texte=t_, jeton=j) for t_ in ("Un.", "Deux.")]); assert sorted(r.status_code for r in R) == [200, 409] and nb() == 1; j = next(r for r in R if r.status_code == 200).json["jeton"]
    j = b(texte="A\r\nB & <b>", jeton=j, base=999).json["jeton"]; assert tuple(con.execute("SELECT texte, base FROM brouillons").fetchone()) == ("A\nB & <b>", n) and "B &amp; &lt;b&gt;" in vu_("i")
    con.execute("INSERT INTO versions(partie,n,texte,par,quand) VALUES(?,?,?,1,'2026-01-01T00:00:00')", (pa, n + 1, t + " Ailleurs.")); con.commit(); r = b(texte="Suite.", jeton=j); j = r.json["jeton"]; assert r.json["version"] == n + 1 and f"commencé sur la version {n}, alors qu’on en est à la {n + 1}" in vu_("i")      # une version est passée devant : dit, et rien n'est remplacé sans être montré
    assert I().poster(u + "ecrire", base=n, texte="Suite.").status_code == 409 and nb() == 1 and I().poster(u + "ecrire", base=n + 1, texte="Suite.").status_code == 302 and der(pa) == (n + 2, "Suite.") and nb() == 0; n += 2
    j = b(texte="Encore.").json["jeton"]; assert b(texte="Suite.", jeton=j).json["jeton"] == "" and nb() == 0; j = b(texte="Encore.").json["jeton"]; assert b(texte="Encore.", jeton=j, acte="jeter").status_code == 200 and nb() == 0 and der(pa) == (n, "Suite.")      # revenu au texte de la version, ou abandonné
    b(); con.execute("UPDATE projets SET demo=1 WHERE id=1"); con.commit(); maquette.semer(con); assert nb() == 0 and v("SELECT count(*) FROM parties WHERE projet=1") >= 5; P = dict(con.execute("SELECT titre, id FROM parties WHERE projet=1"))      # la thèse fictive se remet à zéro avec un brouillon dedans
    con.close(); d, con = monde(); P = dict(con.execute("SELECT titre, id FROM parties WHERE projet=1"))

    # deux enregistrements partis du même texte : un passe ; l'autre garde sa saisie à l'écran et peut la remettre
    pa = P["Introduction"]; n, _ = der(pa); u = f"/p/1/partie/{pa}/ecrire"; R = ensemble(*[lambda t=t: I().poster(u, base=n, texte=t) for t in ("Texte un.", "Texte deux.")]); assert sorted(r.status_code for r in R) == [302, 409]
    perdant = R[0] if R[0].status_code == 409 else R[1]; sien = "Texte un." if perdant is R[0] else "Texte deux."; h = perdant.get_data(as_text=True); assert der(pa)[0] == n + 1 and der(pa)[1] != sien and sien in h and f'name="base" value="{n + 1}"' in h
    I().poster(u, base=n + 1, texte=sien); assert der(pa) == (n + 2, sien)
    # huit onglets, dix fois : tout texte confirmé est là, une seule fois, et les numéros se suivent
    confirmes = []

    def onglet(k):
        c = I()
        for i in range(10):
            t = f"Onglet {k}, passage {i}."
            while True:
                r = c.poster(u, base=valeur(sqlite3.connect(d / "t.db"), "SELECT max(n) FROM versions WHERE partie=?", pa), texte=t); assert r.status_code in (302, 409), r.status_code
                if r.status_code == 302: confirmes.append(t); break
    T = [threading.Thread(target=onglet, args=(k,)) for k in range(8)]; [t.start() for t in T]; [t.join() for t in T]
    ecrits = [t for t, in con.execute("SELECT texte FROM versions WHERE partie=? AND texte LIKE 'Onglet%'", (pa,))]; assert len(confirmes) == 80 and sorted(ecrits) == sorted(confirmes); suites(con)

    # corrections proposées : double clic, deux corrections ensemble, correction pendant qu'un autre onglet enregistre
    res, dis, alex = P["Résultats"], P["Discussion"], v("SELECT id FROM membres WHERE compte='alex'")
    def proposer(p, bloc, texte): r = con.execute("INSERT INTO relectures(partie,n,relecteur,demandee,rendue,avis) VALUES(?,?,?,'2026-01-01T00:00:00','2026-01-02T00:00:00','avis')", (p, der(p)[0], alex)).lastrowid; c = con.execute("INSERT INTO commentaires(relecture,bloc,texte,propose) VALUES(?,?,'x',?)", (r, bloc, texte)).lastrowid; con.commit(); return c
    accepter = lambda c: lambda: I().poster(f"/p/1/commentaire/{c}", acte="accepter"); etat = lambda c: v("SELECT etat FROM commentaires WHERE id=?", c)
    c = proposer(dis, 0, "Correction A."); n = der(dis)[0]; ensemble(accepter(c), accepter(c)); assert der(dis)[0] == n + 1 and der(dis)[1].count("Correction A.") == 1 and etat(c) == "accepté"
    a, b = proposer(dis, 0, "Correction B."), proposer(dis, 1, "Correction C."); n = der(dis)[0]; ensemble(accepter(a), accepter(b)); assert der(dis)[0] == n + 2 and "Correction B." in der(dis)[1] and "Correction C." in der(dis)[1] and etat(a) == etat(b) == "accepté"
    c = proposer(dis, 0, "Correction D."); n, t = der(dis); r1, r2 = ensemble(accepter(c), lambda: I().poster(f"/p/1/partie/{dis}/ecrire", base=n, texte=t + "\n\nAjout."))
    textes = [t for t, in con.execute("SELECT texte FROM versions WHERE partie=? AND n>?", (dis, n))]; assert (etat(c) == "accepté") == any("Correction D." in t for t in textes) and (r2.status_code == 302) == any("Ajout." in t for t in textes) and 302 in (r1.status_code, r2.status_code); suites(con)

    # un tableau tiré des données, un manuscrit repris : jamais par-dessus ce qui vient d'être écrit
    did = v("SELECT id FROM donnees WHERE nom LIKE 'Accord%'"); n, t = der(res); r1, r2 = ensemble(lambda: I().poster(f"/p/1/donnees/{did}", acte="tableau", partie=res, feuille="", colonne=[0, 1], titre="T"), lambda: I().poster(f"/p/1/partie/{res}/ecrire", base=n, texte=t + "\n\nAjout."))
    assert sorted((r1.status_code, r2.status_code)) in ([302, 400], [302, 409]) and der(res)[0] == n + 1 and ("Ajout." in der(res)[1]) == (r2.status_code == 302) and (r1.status_code == 302 or "enregistrée ailleurs" in r1.get_data(as_text=True)) and v("SELECT count(*) FROM tirages") == int(r1.status_code == 302)
    n, t = der(dis); depot = lambda: re.search(r'name="retour" value="(\d+)"', I().poster("/p/1/retour", acte="lire", fichier=(io.BytesIO(f"---\ntitle: \"x\"\n---\n\n# Discussion\n\n{der(dis)[1]}\n\nRepris.\n".encode()), "m.md")).get_data(as_text=True))[1]
    rid = depot(); r1, r2 = ensemble(lambda: I().poster("/p/1/retour", {"acte": "reprendre", "retour": rid, f"partie{dis}": n}), lambda: I().poster(f"/p/1/partie/{dis}/ecrire", base=n, texte=t + "\n\nAilleurs.")); assert der(dis)[0] == n + 1 and ("Repris." in der(dis)[1]) == (r1.status_code == 302) != (r2.status_code == 302)
    n = der(dis)[0]; rid = depot(); deux = lambda: I().poster("/p/1/retour", {"acte": "reprendre", "retour": rid, f"partie{dis}": n}); ensemble(deux, deux); assert der(dis)[0] == n + 1 and der(dis)[1].count("Repris.") <= 2; suites(con)

    # statistiques : un double clic ne compte pas deux essais, deux essais ensemble ont chacun leur numéro, et un seul est le principal
    cas = v("SELECT id FROM donnees WHERE nom LIKE 'Cas%'"); con.execute("INSERT INTO criteres(projet,texte,quand) VALUES(1,'Le poids','x')"); con.commit(); calculer = lambda **k: lambda: I().poster(f"/p/1/donnees/{cas}/stats", {"question": "comparer", "unite": "un", "groupe": 2} | k); combien = lambda plus="": v("SELECT count(*) FROM analyses WHERE projet=1" + plus)
    r1, r2 = ensemble(calculer(mesure=4), calculer(mesure=4)); assert r1.location == r2.location and combien() == 2; r1, r2 = ensemble(calculer(mesure=3, principal=1), calculer(mesure=5, principal=1)); assert sorted((r1.status_code, r2.status_code)) == [302, 400] and combien() == 3 and combien(" AND critere=(SELECT max(id) FROM criteres)") == 1
    r1, r2 = ensemble(calculer(mesure=1), calculer(mesure=3, test="rangs")); assert r1.location != r2.location and combien() == 5
    for q_ in ("tableau", "figure"): n = der(dis)[0]; mettre = lambda: I().poster("/p/1/stats/1", quoi=q_, partie=dis); r1, r2 = ensemble(mettre, mettre); assert sorted((r1.status_code, r2.status_code)) == [302, 409] and der(dis)[0] == n + 1
    assert v("SELECT count(*) FROM images WHERE stat=1") == 1
    f = v("SELECT copie FROM donnees WHERE nom LIKE 'Grades%'"); I().poster(f"/p/1/donnees/{v("SELECT id FROM donnees WHERE nom LIKE 'Grades%'")}", acte="remplacer", fichier=(io.BytesIO((d / "donnees" / f).read_bytes().replace(b"bas;haut", b"bas;bas")), "g.csv")); n = der(dis)[0]
    refaire = lambda: I().poster("/p/1/stats/1", acte="refaire"); ensemble(refaire, refaire); assert v("SELECT max(tour) FROM analyses WHERE n=1") == combien(" AND n=1") == 2 and der(dis)[0] == n + 1 and v("SELECT count(*) FROM images WHERE stat=1") == 1; suites(con)

    # double clic : un seul mail, une seule relecture demandée, une seule image ou référence de chaque nom
    mails = lambda: v("SELECT count(*) FROM mails"); m = mails(); q = lambda: I().poster(f"/p/1/partie/{dis}/relecture", relecteur=alex); ensemble(q, q); r = [i for i, in con.execute("SELECT id FROM relectures WHERE partie=? AND rendue IS NULL AND relecteur=?", (dis, alex))]; assert len(r) == 1 and mails() == m + 1, (r, mails() - m)
    m = mails(); q = lambda: Client("r").poster(f"/p/1/relecture/{r[0]}/rendre", avis="reprendre"); ensemble(q, q); assert mails() == m + v("SELECT count(*) FROM membres WHERE projet=1 AND role='interne'")
    ensemble(*[lambda c=c: I().poster("/p/1/figures", image=(io.BytesIO(png(c)), "vue.png")) for c in ("red", "blue")]); assert v("SELECT count(DISTINCT fichier) FROM images WHERE cle LIKE 'vue%'") == 2
    ensemble(*[lambda: I().poster("/p/1/references", acte="zotero", json='[{"title":"Neuf","DOI":"10.1/neuf","issued":{"date-parts":[[2020]]}}]')] * 2); assert v("SELECT count(*) FROM refs WHERE csl LIKE '%10.1/neuf%'") == 1
    con.close(); d, con = monde(fin=True); v = lambda s, *a: valeur(con, s, *a); con.execute("UPDATE refs SET etat='concordante'"); con.execute("UPDATE relectures SET rendue='2026-01-02T00:00:00', avis='avis' WHERE rendue IS NULL"); con.commit(); m = v("SELECT count(*) FROM mails")
    q = lambda: Client("i").poster("/p/1/permis", acte="demander"); R = ensemble(q, q); assert v("SELECT count(*) FROM mails") == m + 1 and v("SELECT permis FROM projets WHERE id=1"), [r.status_code for r in R]
    return "80 versions par 8 onglets, 11 rencontres provoquées"


# ---------- interruption
ECRIT = re.compile(r"\s*(INSERT|UPDATE|DELETE|REPLACE|ALTER|CREATE|DROP|COMMIT|PRAGMA user_version *=)", re.I)


def enfant(travail, tuer=0, taille=0):
    """Fait le travail dans un processus à part ; rend True s'il a fini. tuer=k : SIGKILL juste avant sa k-ième écriture ; taille : le système l'arrête quand un fichier dépasse tant d'octets."""
    sys.stdout.flush(); sys.stderr.flush(); pid = os.fork()
    if not pid:
        code = 1
        try:
            if tuer:
                vrai, reste = sqlite3.connect, [tuer]

                def trace(sql):
                    if ECRIT.match(sql):
                        reste[0] -= 1
                        if not reste[0]: os.kill(os.getpid(), signal.SIGKILL)

                def connect(*a, **k): c = vrai(*a, **k); c.set_trace_callback(trace); return c
                sqlite3.connect = connect
            if taille: signal.signal(signal.SIGXFSZ, signal.SIG_DFL); resource.setrlimit(resource.RLIMIT_FSIZE, (taille, taille)); resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            travail(); code = 0
        except BaseException as e: print("enfant :", type(e).__name__, e, file=sys.stderr)
        finally: os._exit(code)
    _, etat = os.waitpid(pid, 0); assert not os.WIFEXITED(etat) or os.WEXITSTATUS(etat) == 0; return os.WIFEXITED(etat)


def saine(base):
    con = sqlite3.connect(base); assert valeur(con, "PRAGMA integrity_check") == "ok" and not con.execute("PRAGMA foreign_key_check").fetchall(); suites(con)
    images = Path(base).with_name("figures")
    for pid, cle, f in con.execute("SELECT projet, cle, fichier FROM images"): o = (images / f).read_bytes(); assert not re.match(r"[0-9a-f]{24}\.", f) or f.startswith(hashlib.sha256(o).hexdigest()[:24]), f"image abîmée : {f}"
    for f, s in con.execute("SELECT copie, sha FROM donnees WHERE copie IS NOT NULL AND length(sha)=64"): assert hashlib.sha256((images.with_name("donnees") / f).read_bytes()).hexdigest() == s, f
    for genre, f in con.execute("SELECT genre, fichier FROM anciens") if valeur(con, "PRAGMA user_version") > 10 else (): assert (images.with_name("donnees" if genre == "donnees" else "figures") / f).is_file(), f"version précédente perdue : {f}"
    out = re.sub(r"\d{4}-\d\d-\d\dT[\d:.]+", "T", tout(con)); con.close(); return out


@famille
def interruption():
    d, con = monde(); v = lambda s, *a: valeur(con, s, *a); P = dict(con.execute("SELECT titre, id FROM parties WHERE projet=1")); alex = v("SELECT id FROM membres WHERE compte='alex'"); res, dis = P["Résultats"], P["Discussion"]
    ouvert = v("SELECT c.id FROM commentaires c JOIN relectures r ON r.id=c.relecture WHERE r.partie=? AND propose IS NOT NULL", res); att = v("SELECT id FROM relectures WHERE relecteur=? AND rendue IS NULL", alex); did = v("SELECT id FROM donnees WHERE nom LIKE 'Accord%'"); T = lambda p: v("SELECT texte FROM versions WHERE partie=? ORDER BY n DESC", p)
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z: z.writestr("m/manuscrit.md", "---\ntitle: \"Repris\"\n---\n\n" + "\n\n".join(f"# {t}\n\nRepris, {t}.\n\n![Vue](figures/neuve.png){{#fig:neuve}}" for t in ("Introduction", "Discussion", "Annexe"))); z.writestr("m/figures/neuve.png", png("green")); z.writestr("m/donnees/calcul.csv", "a;b\n1;2\n"); z.writestr("m/references.json", '[{"id":"neuf2020","title":"Neuf"}]')
    dossier = b.getvalue(); con.execute("INSERT INTO retours(id,projet,nom,contenu,quand) VALUES(50,1,'m.zip',?,?)", (dossier, A.maintenant())); con.commit(); n = lambda p: v("SELECT max(n) FROM versions WHERE partie=?", p)
    # les titres disent ce qui serait à moitié fait
    con.execute("INSERT INTO brouillons VALUES(?,?,'Neuf.',1,'j','2026-01-01T00:00:00')", (dis, v("SELECT compte FROM membres WHERE projet=1 AND role='interne'"))); con.commit()      # la version part et le brouillon s'efface, ou aucun des deux
    GESTES = {"enregistrer une partie": ("i", f"/p/1/partie/{dis}/ecrire", lambda: dict(base=n(dis), texte="Neuf.")), "accepter une correction en répondant": ("i", f"/p/1/commentaire/{ouvert}", lambda: dict(acte="accepter", texte="Merci.")),
              "rendre une relecture": ("r", f"/p/1/relecture/{att}/rendre", lambda: dict(avis="reprendre", resume="À revoir.")), "demander une relecture": ("i", f"/p/1/partie/{dis}/relecture", lambda: dict(relecteur=alex)), "tirer un tableau": ("i", f"/p/1/donnees/{did}", lambda: dict(acte="tableau", partie=res, feuille="", colonne=[0, 1], titre="T")),
              "reprendre un manuscrit entier": ("i", "/p/1/retour", lambda: {"acte": "reprendre", "retour": 50, "refs": 1, "donnee:calcul.csv": 1, f"partie{P['Introduction']}": n(P["Introduction"]), f"partie{dis}": n(dis), "neuve2": 0}),
              "verser un manuscrit neuf": ("i", "/nouveau", lambda: dict(genre="these", langue="fr", role="interne", nom="Camille", limite="2030-10-31", visee="2030-05-31", fichier=(io.BytesIO(dossier), "m.zip"))), "déposer une image": ("i", "/p/1/figures", lambda: dict(image=(io.BytesIO(png("pink")), "rose.png"))),
              "ajouter une partie au milieu": ("i", "/p/1/plan", lambda: dict(acte="apres", partie=P["Introduction"], titre="Au milieu")), "passer un titre dans la partie d'avant": ("i", "/p/1/plan", lambda: dict(acte="monter", partie=res, rang=0, n=n(res)))}
    # un calcul déjà dans le texte, puis ses données qui changent
    lames = v("SELECT id FROM donnees WHERE nom LIKE 'Grades%'"); cas = v("SELECT id FROM donnees WHERE nom LIKE 'Cas%'"); grades = (d / "donnees" / v("SELECT copie FROM donnees WHERE id=?", lames)).read_bytes().replace(b"bas;haut", b"bas;bas", 5); I = Client("i")
    for q_ in ("resultat", "tableau", "figure"): assert I.poster("/p/1/stats/1", quoi=q_, partie=P["Introduction"]).status_code == 302
    assert I.poster(f"/p/1/donnees/{lames}", acte="remplacer", fichier=(io.BytesIO(grades), "g.csv")).status_code == 302; GESTES |= {"refaire un calcul": ("i", "/p/1/stats/1", lambda: dict(acte="refaire")), "calculer": ("i", f"/p/1/donnees/{cas}/stats", lambda: dict(question="comparer", unite="un", mesure=4, groupe=2)), "mettre une figure calculée": ("i", "/p/1/stats/2", lambda: dict(quoi="figure", partie=dis))}
    assert I.poster(f"/p/1/donnees/{cas}/stats", question="accord", unite="un", a=1, b=2).location == "/p/1/stats/2"
    # corriger un tableau, remplacer une image, revenir en arrière
    assert I.poster("/p/1/figures", remplace="dessin-2", image=(io.BytesIO(png("red")), "x.png")).location.endswith("remplacee=1"); a2 = v("SELECT id FROM anciens WHERE genre='images'"); grille = Formulaire(I.lire(f"/p/1/donnees/{cas}/modifier").get_data(as_text=True), "grille").corps(retire="1"); grille["c"][1] = "bas"
    GESTES |= {"enregistrer une grille": ("i", f"/p/1/donnees/{cas}/modifier", lambda: grille), "remplacer une image": ("i", "/p/1/figures", lambda: dict(remplace="dessin-1", image=(io.BytesIO(png("pink")), "rose.png"))), "reprendre une image": ("i", "/p/1/figures", lambda: dict(acte="revenir", cle="dessin-2", ancien=a2)), "effacer une version": ("i", "/p/1/figures", lambda: dict(acte="effacer", cle="dessin-2", ancien=a2))}
    photo = Path(tempfile.mkdtemp()) / "photo"; con.close(); avant = saine(d / "t.db"); shutil.copytree(d, photo); points = 0

    def repartir(): shutil.rmtree(d); shutil.copytree(photo, d)
    con = sqlite3.connect(photo / "t.db")
    for titre, (qui, u, corps) in GESTES.items():
        corps_ = corps(); geste = lambda: (lambda r: r.status_code == 302 or sys.exit(f"{titre} : {r.status_code}"))(Client(qui).poster(u, corps()))
        repartir(); enfant(geste); apres = saine(d / "t.db"); assert apres != avant, titre; k = 0
        while True:
            k += 1; repartir()
            if enfant(geste, tuer=k): break
            etat = saine(d / "t.db"); points += 1; assert etat in (avant, apres), f"{titre}, arrêt avant l'écriture {k} : à moitié fait\n" + "\n".join(x for x in difflib.unified_diff(avant.split("\n"), etat.split("\n"), lineterm="", n=0) if len(x) < 400)
            if etat == avant: enfant(geste); assert saine(d / "t.db") == apres, f"{titre} : ne se refait pas après l'arrêt {k}"
        assert k > 1, titre

    # arrêté au milieu d'un fichier : l'image que partage un autre manuscrit reste entière, et le dépôt se refait
    repartir(); grosse = io.BytesIO(); Image.frombytes("RGB", (1200, 900), random.Random(1).randbytes(1200 * 900 * 3)).save(grosse, "PNG"); poser = lambda q, p: lambda: Client(q).poster(f"/p/{p}/figures", image=(io.BytesIO(grosse.getvalue()), "bruit.png")).status_code == 302 or sys.exit("refusée")

    def ranger():                               # sans passer par l'envoi, qui a son propre fichier provisoire et mourrait avant
        with A.app.test_request_context(): A.ajouter_image(2, grosse.getvalue(), "bruit.png")
    enfant(poser("i", 1)); assert not enfant(ranger, taille=2_000_000); saine(d / "t.db"); enfant(poser("x", 2)); saine(d / "t.db"); points += 1

    # changement de version de la base : arrêté n'importe où, il se termine au démarrage suivant, sans rien perdre
    vieille = Path(tempfile.mkdtemp()) / "t.db"; c = sqlite3.connect(vieille); c.executescript(A.SCHEMA); c.execute("INSERT INTO projets(titre,limite,visee) VALUES('Ancien','2030-10-31','2030-05-31')"); c.execute("INSERT INTO membres(projet,nom,role,compte) VALUES(1,'C','interne','camille')"); c.execute("INSERT INTO parties(projet,ordre,titre) VALUES(1,0,'Introduction')")
    c.executemany("INSERT INTO versions(partie,n,texte,par,quand) VALUES(1,?,?,1,'2026-01-01T00:00:00')", [(i, f"Version {i}.") for i in (1, 2, 3)]); c.commit(); c.close(); essai = vieille.with_name("essai.db"); migrer = lambda: A.ouvrir(essai).close()
    shutil.copy(vieille, essai); enfant(migrer); neuve = saine(essai); assert "um_px" in neuve and "Version 3." in neuve; k = 0
    while True:
        k += 1; shutil.copy(vieille, essai)
        if enfant(migrer, tuer=k): break
        assert "Version 3." in saine(essai); enfant(migrer); assert saine(essai) == neuve, k; points += 1
    assert k > 5

    # le vrai serveur, tué en plein travail : tout ce qui a été confirmé à l'écran est là au redémarrage. Et une sauvegarde prise pendant ce temps se rouvre ailleurs
    repartir(); con.close(); con = sqlite3.connect(d / "t.db"); con.execute("INSERT INTO guides(projet,nom,quand,etat) VALUES(1,'g','x','lecture en cours')"); con.commit(); con.close(); confirmes, pa = {}, P["Introduction"]

    def tuer(p): os.killpg(p.pid, signal.SIGKILL); p.wait()      # le maître et le processus qui sert, d'un coup

    def servir():
        with socket.socket() as s: s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
        p = subprocess.Popen([sys.executable, str(ICI / "app.py"), "--db", str(d / "t.db"), "--port", str(port), "--sans-totp"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True); u = f"http://127.0.0.1:{port}"
        for _ in range(100):
            try: urllib.request.urlopen(u + "/connexion", timeout=2).read(); return p, u
            except OSError: time.sleep(.1)
        tuer(p); raise SystemExit("le serveur n'a pas redémarré")

    def navigateur(u):
        o = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())); poster = lambda ou, f: o.open(urllib.request.Request(u + ou, urllib.parse.urlencode(f).encode(), {"Origin": u, "Accept": "text/html"}), timeout=10)
        r = poster("/connexion", dict(identifiant="camille", mdp="mot de passe")); assert not r.url.endswith("/connexion"), r.url; return poster

    def marteler(u, tour, qui):
        poster = navigateur(u); i = 0
        while True:
            t = f"Tour {tour}, onglet {qui}, texte {i}."; i += 1
            try: poster(f"/p/1/partie/{pa}/ecrire", dict(base=valeur(sqlite3.connect(d / "t.db"), "SELECT max(n) FROM versions WHERE partie=?", pa), texte=t)); confirmes[t] = 1
            except urllib.error.HTTPError as e: assert e.code == 409, e.code
            except (OSError, http.client.HTTPException): return      # serveur coupé
    for tour in range(4):
        p, u = servir(); F = [threading.Thread(target=marteler, args=(u, tour, q)) for q in range(3)]; [f.start() for f in F]; avant_ = len(confirmes); fin = time.time() + 20
        while len(confirmes) < avant_ + 10 and time.time() < fin: time.sleep(.02)
        if tour == 1: copie = Path(tempfile.mkdtemp()) / "t.db"; s, c = sqlite3.connect(d / "t.db"), sqlite3.connect(copie); s.backup(c); s.close(); c.close(); promis = dict(confirmes)
        time.sleep(random.random() / 5); tuer(p); [f.join() for f in F]; saine(d / "t.db"); con = sqlite3.connect(d / "t.db"); la = {t for t, in con.execute("SELECT texte FROM versions")}; con.close(); assert len(confirmes) >= avant_ + 10 and confirmes.keys() <= la, confirmes.keys() - la
    p, u = servir(); assert "Tour 3" in navigateur(u)("/p/1/apercu", dict(texte="Tour 3")).read().decode()
    port = int(u.rsplit(":", 1)[1]); muets = [socket.create_connection(("127.0.0.1", port)) for _ in range(40)]      # la moitié n'achève pas sa demande, l'autre ne raccroche jamais : personne n'attend pour autant
    for k, s in enumerate(muets): s.sendall(b"GET /connexion HTTP/1.1\r\nHost: x\r\n" + (b"X-a: " if k % 2 else b"\r\n"))
    time.sleep(1); assert urllib.request.urlopen(u + "/connexion", timeout=5).status == 200
    h = http.client.HTTPConnection("127.0.0.1", port, timeout=20); h.request("POST", "/connexion", b"0" * (41 << 20), {"Origin": u, "Content-Type": "application/x-www-form-urlencoded"}); r = h.getresponse(); assert r.status == 413 and "trop gros" in r.read().decode()      # l'explication arrive, pas une coupure
    [s.close() for s in muets]; tuer(p); con = sqlite3.connect(d / "t.db"); assert "redémarrage" in valeur(con, "SELECT etat FROM guides WHERE nom='g'")
    for x in ("figures", "donnees"): shutil.copytree(d / x, copie.with_name(x))
    saine(copie); c = A.ouvrir(copie); A.app.config["DB"] = str(copie); assert "Tour 0" in "".join(t for t, in c.execute("SELECT texte FROM versions")) and Client("i").lire("/p/1/export.html").status_code == 200
    return f"{points} points d'arrêt, serveur tué 4 fois, {len(confirmes)} enregistrements confirmés et retrouvés"



# ---------- word
NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main", "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships", "m": "http://schemas.openxmlformats.org/officeDocument/2006/math", "a": "http://schemas.openxmlformats.org/drawingml/2006/main", "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
      "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006", "wps": "http://schemas.microsoft.com/office/word/2010/wordprocessingShape", "v": "urn:schemas-microsoft-com:vml", "o": "urn:schemas-microsoft-com:office:office"}
RACINE = " ".join(f'xmlns:{k}="{u}"' for k, u in NS.items())
def r_(t, pr=""): return f'<w:r><w:rPr>{pr}</w:rPr><w:t xml:space="preserve">{t}</w:t></w:r>'
def p_(x, pr=""): return f"<w:p><w:pPr>{pr}</w:pPr>{x}</w:p>"
def tc(x): return f"<w:tc><w:tcPr/>{x}</w:tc>"
def sdt(x): return f"<w:sdt><w:sdtPr/><w:sdtContent>{x}</w:sdtContent></w:sdt>"
def boite(t): return f'<w:r><mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><a:graphic><a:graphicData><wps:wsp><wps:txbx><w:txbxContent>{p_(r_(t))}</w:txbxContent></wps:txbx></wps:wsp></a:graphicData></a:graphic></w:drawing></mc:Choice><mc:Fallback><w:pict><v:shape><v:textbox><w:txbxContent>{p_(r_(t))}</w:txbxContent></v:textbox></v:shape></w:pict></mc:Fallback></mc:AlternateContent></w:r>'
def rezip(octets, **parts):
    """Le même docx, avec des morceaux remplacés ou ajoutés ; dans les noms, « __ » vaut « / »."""
    b, s = io.BytesIO(), zipfile.ZipFile(io.BytesIO(octets)); parts = {k.replace("__", "/"): x if isinstance(x, bytes) else x.encode() for k, x in parts.items()}
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for n in s.namelist():
            if n not in parts: z.writestr(n, s.read(n))
        for n, x in parts.items(): z.writestr(n, x)
    return b.getvalue()


def zipfile_de(parts):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z: [z.writestr(n, o) for n, o in parts.items()]
    return b.getvalue()


# (où Word range ce texte, ce qu'il écrit, le mot à suivre, ce qu'il devient : « repris » dans le texte, « dit » dans les avertissements, « ôté » parce que la personne l'a supprimé)
ENDROITS = [
    ("mot coupé en morceaux", p_(r_("mor") + "<w:proofErr w:type='spellStart'/>" + r_("celé")), "morcelé", "repris"), ("ajout suivi", p_(f"<w:ins w:id='1' w:author='B'>{r_('ajoutsuivi')}</w:ins>"), "ajoutsuivi", "repris"),
    ("suppression suivie", p_(r_("reste") + "<w:del w:id='2' w:author='B'><w:r><w:delText>supprimé</w:delText></w:r></w:del>"), "supprimé", "ôté"), ("déplacement, arrivée", p_(f"<w:moveTo w:id='3' w:author='B'>{r_('déplacéici')}</w:moveTo>"), "déplacéici", "repris"),
    ("déplacement, départ", p_(r_("reste") + f"<w:moveFrom w:id='4' w:author='B'>{r_('déplacédelà')}</w:moveFrom>"), "déplacédelà", "ôté"), ("lien interne", p_(f"<w:hyperlink w:anchor='x'>{r_('lieninterne')}</w:hyperlink>"), "lieninterne", "repris"),
    ("champ simple", p_(f"<w:fldSimple w:instr='REF x'>{r_('champsimple')}</w:fldSimple>"), "champsimple", "repris"), ("champ", p_('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText>REF codechamp</w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r>' + r_("résultatchamp") + '<w:r><w:fldChar w:fldCharType="end"/></w:r>'), "résultatchamp", "repris"),
    ("contrôle de contenu dans la ligne", p_(sdt(r_("contrôleligne"))), "contrôleligne", "repris"), ("contrôle de contenu autour d'un paragraphe", sdt(p_(r_("contrôlebloc"))), "contrôlebloc", "repris"), ("balise", p_(f"<w:smartTag w:element='x'>{r_('balisée')}</w:smartTag>"), "balisée", "repris"),
    ("cellule dans un contrôle", f"<w:tbl><w:tr>{tc(p_(r_('avant')))}{sdt(tc(p_(r_('cellulecontrôle'))))}{tc(p_(r_('après')))}</w:tr></w:tbl>", "avant | cellulecontrôle | après", "repris"), ("ligne dans un contrôle", f"<w:tbl><w:tr>{tc(p_(r_('tête')))}</w:tr>{sdt('<w:tr>' + tc(p_(r_('lignecontrôle'))) + '</w:tr>')}</w:tbl>", "lignecontrôle", "repris"),
    ("tableau dans un tableau", f"<w:tbl><w:tr>{tc(p_(r_('dehors')) + '<w:tbl><w:tr>' + tc(p_(r_('dedans'))) + '</w:tr></w:tbl>' + p_(''))}</w:tr></w:tbl>", "dedans", "repris"),
    ("lettre grecque par Insertion > Symbole", p_(r_("TNF-") + "<w:r><w:sym w:font='Symbol' w:char='F061'/></w:r>" + r_(" et 5 ") + "<w:r><w:sym w:font='Symbol' w:char='F06D'/></w:r>" + r_("m, p ") + "<w:r><w:sym w:font='Symbol' w:char='F0A3'/></w:r>" + r_(" 0,05")), "TNF-α et 5 μm, p ≤ 0,05", "repris"),
    ("lettre grecque en police Symbol", p_(r_("interféron ") + r_("\uf067", "<w:rFonts w:ascii='Symbol' w:hAnsi='Symbol'/>") + r_(" libre")), "interféron γ libre", "repris"), ("symbole Unicode", p_(r_("degré ") + "<w:r><w:sym w:font='Cambria Math' w:char='2103'/></w:r>"), "degré ℃", "repris"),
    ("pictogramme", p_(r_("coche ") + "<w:r><w:sym w:font='Wingdings' w:char='F0FC'/></w:r>"), "Wingdings", "dit"),
    ("note de bas de page", p_(r_("Une phrase") + "<w:r><w:footnoteReference w:id='7'/></w:r>" + r_(" annotée.")), "textedelanote", "dit"), ("note de fin", p_(r_("Une autre") + "<w:r><w:endnoteReference w:id='8'/></w:r>"), "textedefin", "dit"),
    ("équation dans la ligne", p_(r_("soit ") + "<m:oMath><m:r><m:t>équationligne</m:t></m:r></m:oMath>"), "équationligne", "dit"), ("équation seule", p_("<m:oMathPara><m:oMath><m:r><m:t>équationbloc</m:t></m:r></m:oMath></m:oMathPara>"), "équationbloc", "dit"),
    ("zone de texte", p_(r_("autour") + boite("textedelazone")), "textedelazone", "dit"), ("graphique", p_("<w:r><w:drawing><a:graphic><a:graphicData><c:chart r:id='rId901'/></a:graphicData></a:graphic></w:drawing></w:r>"), "Graphique", "dit"), ("objet incorporé", p_("<w:r><w:object><v:shape><v:imagedata r:id='rId902'/></v:shape><o:OLEObject ProgID='Excel.Sheet.12'/></w:object></w:r>"), "Objet incorporé", "dit"),
    ("document incorporé", "<w:altChunk r:id='rId903'/>", "Document incorporé", "dit"), ("souligné", p_(r_("soulignée", "<w:u w:val='single'/>")), "souligné", "dit"), ("surligné", p_(r_("jaune", "<w:highlight w:val='yellow'/>")), "surligné", "dit"), ("barré", p_(r_("rayée", "<w:strike/>")), "barré", "dit"), ("couleur", p_(r_("rouge", "<w:color w:val='FF0000'/>")), "couleur", "dit"),
    ("en-tête", "", "En-tête", "dit"), ("commentaire", p_("<w:commentRangeStart w:id='9'/>" + r_("commentée") + "<w:commentRangeEnd w:id='9'/><w:r><w:commentReference w:id='9'/></w:r>"), "textedubillet", "dit")]
NOTES = {"word__footnotes.xml": f"<w:footnotes {RACINE}><w:footnote w:id='7'>{p_(r_('textede') + r_('lanote'))}</w:footnote></w:footnotes>", "word__endnotes.xml": f"<w:endnotes {RACINE}><w:endnote w:id='8'>{p_(r_('textedefin'))}</w:endnote></w:endnotes>",
         "word__comments.xml": f"<w:comments {RACINE}><w:comment w:id='9' w:author='B'>{p_(r_('textedubillet'))}</w:comment></w:comments>", "word__header1.xml": f"<w:hdr {RACINE}>{p_(r_('titre courant'))}</w:hdr>"}
RETORS = ["Un paragraphe simple, avec une espace insécable\u00a0: «\u00a0oui\u00a0».", "Du **gras**, de l'*italique*, du ***gras italique***, du `code_a_tirets` et un [lien](https://exemple.org/a_b?c=d&e=f).", "p < 0,05 ; 5 > 3 ; a_b_c ; R² = 0,9 ; 10⁻³ ; H₂O ; α, β, μm ; 50 % ; a\\*b ; 3 \\* 4 \\* 5 ; # dièse.",
          "Une référence [@landis1977], deux [@landis1977; @khong2016], la [@fig:deroule].", "Une ligne\\\nsuivie d'une autre.", "- un\n- deux, *penché*\n- trois", "- un\n  - un et demi\n- deux", "3. trois\n4. quatre", "> Une citation.", "### Un sous-titre", "1\\. n'est pas une liste, \\# n'est pas un titre.",
          "| Groupe | n | p |\n|:---|---:|:---:|\n| A\\|B | 12 | **0,03** |\n| C | *x* | [@landis1977] |", "---", "<b>balise</b> écrite telle quelle, esperluette &, [crochets], {accolades}, $x^2$, ~tilde~, [^1].", "![Une vue du *seuil*](fig:dessin-1)", "Table: Un titre {#tbl:retors}", "| x |\n|---|\n| 1 |", "Le même paragraphe.", "Le même paragraphe.", "Fin."]


def en_cache(convertir):                        # le même HTML donne le même Word : LibreOffice ne sert qu'une fois
    C = {}

    def f(html, fmt, *a, **k):
        if (cle := (html, fmt, str(a), str(k))) not in C: C[cle] = convertir(html, fmt, *a, **k).getvalue()
        return io.BytesIO(C[cle])
    return f


@famille
def word():
    d, con = monde(); A.document.convertir = en_cache(document.convertir); v = lambda s, *a: valeur(con, s, *a); P = dict(con.execute("SELECT titre, id FROM parties WHERE projet=1")); I, dis = Client("i"), P["Discussion"]; der = lambda p: tuple(con.execute("SELECT n, texte FROM versions WHERE partie=? ORDER BY n DESC", (p,)).fetchone())
    con.execute("INSERT INTO versions(partie,n,texte,par,quand) VALUES(?,?,?,1,'2026-01-01T00:00:00')", (dis, der(dis)[0] + 1, "\n\n".join(RETORS))); con.commit(); n = der(dis)[0]
    w = zipfile.ZipFile(io.BytesIO(I.lire("/p/1/export.zip").data)).read("manuscrit.docx"); x = zipfile.ZipFile(io.BytesIO(w)).read("word/document.xml").decode(); lire = lambda o, nom="m.docx": I.poster("/p/1/retour", acte="lire", fichier=(io.BytesIO(o), nom)).get_data(as_text=True)
    alertes = lambda h: re.findall(r"<li>(.*?)</li>", h.split('<ul class="alertes">')[1].split("</ul>")[0]) if '<ul class="alertes">' in h else []
    # rien touché, puis réenregistré par LibreOffice : aucun changement, aucun avertissement
    assert "pas changé" in (h := lire(w)) and not alertes(h), alertes(h)
    with tempfile.TemporaryDirectory() as t: (Path(t) / "m.docx").write_bytes(w); os.mkdir(t + "/o"); subprocess.run(["soffice", f"-env:UserInstallation=file://{t}/profil", "--headless", "--convert-to", "docx", "--outdir", t + "/o", t + "/m.docx"], check=True, capture_output=True, timeout=120); assert "pas changé" in (h := lire((Path(t) / "o" / "m.docx").read_bytes())) and not alertes(h), h[-3000:]

    # chaque paragraphe retouché seul : les autres reviennent au caractère près, et lui ne perd rien d'autre
    photo = sqlite3.connect(":memory:"); con.backup(photo); L = [m for m in re.finditer(r"<w:p>(?:(?!</w:p>).)*</w:p>", x, re.S)]; i0 = next(i for i, m in enumerate(L) if ">Discussion<" in m[0]) + 1; fin = next(i for i, m in enumerate(L) if i > i0 and (">Résumé<" in m[0] or retour.MEMOIRE.split(",")[0] in m[0] and "Heading1" in m[0])); origine = A.blocs(der(dis)[1]); touches, plat = 0, lambda b: re.sub(r"\s+", " ", A.md.render(b).replace(' style="text-align:left"', ""))
    for m in L[i0:fin]:
        if "<w:t" not in m[0]: continue
        k = m[0].rindex("</w:t>"); lu = re.search(r'name="retour" value="(\d+)"', h := lire(rezip(w, **{"word/document.xml": x[:m.start()] + m[0][:k] + " zébulon" + m[0][k:] + x[m.end():]}))); assert not alertes(h), (m[0][-300:], alertes(h))
        assert I.poster("/p/1/retour", {"acte": "reprendre", "retour": lu[1], f"partie{dis}": n}).status_code == 302; rendu = A.blocs(der(dis)[1]); assert der(dis)[0] == n + 1 and len(rendu) == len(origine), rendu
        autres = [(a, b) for a, b in zip(origine, rendu) if a != b]; assert len(autres) == 1 and "zébulon" in autres[0][1], autres; a, b = autres[0]; assert plat(b).replace(" zébulon", "") == plat(a), (a, b); touches += 1; photo.backup(con)
    assert touches >= 25, touches

    # un Word commencé ailleurs devient un manuscrit : références des champs Zotero (texte et notes), légendes, renvois ; ce qui ne suit pas est dans « À faire »
    ref = lambda n, **k: {"id": n, "uris": [f"http://zotero.org/users/1/items/{n}"], "itemData": {"id": n, "type": "article-journal", "title": f"Titre {n}", "author": [{"family": n, "given": "A"}], "issued": {"date-parts": [["2020"]]}}} | k
    bout = lambda t: f'<w:r><w:fldChar w:fldCharType="{t}"/></w:r>'; ins = lambda t: f"<w:r><w:instrText xml:space='preserve'>{A.escape(t)}</w:instrText></w:r>"; champ_ = lambda i, vu_: bout("begin") + ins(i[:30]) + ins(i[30:]) + bout("separate") + r_(vu_) + bout("end"); zot = lambda vu_, *R: champ_(" ADDIN ZOTERO_ITEM CSL_CITATION " + json.dumps({"citationItems": R}), vu_)
    st = lambda n: f"<w:pStyle w:val='{n}'/>"; photo_ = lambda i, plus="": f'<w:r><w:drawing><a:graphic><a:graphicData><pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:blipFill><a:blip r:embed="{i}"/>{plus}</pic:blipFill></pic:pic></a:graphicData></a:graphic></w:drawing></w:r>'; note = lambda i: f"<w:r><w:footnoteReference w:id='{i}'/></w:r>"; tab = f"<w:tbl><w:tr>{tc(p_(r_('x')))}{tc(p_(r_('1')))}</w:tr></w:tbl>"
    corps = [p_(r_("Remerciements à tous")), p_(bout("begin") + ins(" TOC ") + bout("separate") + r_("Introduction 3"), st("toc1")), p_(r_("Résultats 5") + bout("end"), st("toc1")), p_(r_("1. Introduction\u00a0:"), st("Heading1")), p_(r_("Un fait") + zot("(1)", ref("Durand"), ref("Petit", locator="12")) + r_(",") + zot("(3)", ref("Zola")) + r_(".")), p_(r_("Un autre") + note(7) + r_(" et un dernier") + note(8) + r_(".")),
             p_(photo_("rI", '<a:srcRect l="50000"/>')), p_(r_("Figure 4\u00a0: Une vue") + zot("(3)", ref("Zola")), st("Caption")), p_(r_("Voir la Figure 4, le tableau 2 et les figures 4 à 6.")), p_(r_("Résultats"), st("Heading1")), p_(r_("Tableau 2. Des nombres"), st("Caption")), tab, p_(photo_("rI")), p_(r_("Bibliographie"), st("Heading1")), p_(champ_(" ADDIN ZOTERO_BIBL {} CSL_BIBLIOGRAPHY ", "Vieille bibliographie"))]
    styles_ = f"<w:styles {RACINE}>" + "".join(f"<w:style w:styleId='{i}'><w:name w:val='{n}'/></w:style>" for i, n in (("Heading1", "heading 1"), ("Caption", "caption"), ("toc1", "toc 1"))) + "</w:styles>"; im_ = Image.new("RGB", (40, 20), "red"); im_.paste("blue", (20, 0, 40, 20)); s_ = io.BytesIO(); im_.save(s_, "PNG")
    mot_ = lambda C_, **k: rezip(zipfile_de({}), **{"word/document.xml": f"<w:document {RACINE}><w:body>{''.join(C_)}</w:body></w:document>", "word/styles.xml": styles_, "word/media/i.png": s_.getvalue(), "word/_rels/document.xml.rels": '<Relationships><Relationship Id="rI" Target="media/i.png"/></Relationships>',
                                                            "word/footnotes.xml": f"<w:footnotes {RACINE}><w:footnote w:id='7'>{p_(r_('Voir ') + zot('Durand, 2020', ref('Durand')))}</w:footnote><w:footnote w:id='8'>{p_(r_('une remarque libre'))}</w:footnote></w:footnotes>"} | k)
    def neuf_(o, nomf="these.docx", code=302):
        r = I.poster("/nouveau", genre="article", langue="fr", role="interne", titre="Venu de Word", nom="Camille", fichier=(io.BytesIO(o), nomf)); assert r.status_code == code, r.get_data(as_text=True)[:2000]
        if code != 302: return r.get_data(as_text=True)
        q_ = int(r.location.split("/")[-1]); T_ = dict(con.execute("SELECT pa.titre, (SELECT texte FROM versions WHERE partie=pa.id) FROM parties pa WHERE projet=? ORDER BY ordre", (q_,))); return q_, T_, [t for t, in con.execute("SELECT texte FROM taches WHERE projet=? ORDER BY id", (q_,))], [r[0] for r in con.execute("SELECT cle FROM refs WHERE projet=? ORDER BY id", (q_,))]
    q_, T_, F_, R_ = neuf_(mot_(corps)); assert R_ == ["durand2020", "petit2020", "zola2020"] and list(T_) == ["Pages de début", "Introduction", "Résultats"], (R_, list(T_))
    assert T_["Pages de début"] == "Remerciements à tous" and T_["Introduction"] == "Un fait [@durand2020; @petit2020; @zola2020].\n\nUn autre [@durand2020] et un dernier.\n\n![Une vue [@zola2020]](fig:une-vue)\n\nVoir la [@fig:une-vue], le [@tbl:t1] et les figures 4 à 6.", T_
    assert T_["Résultats"] == "Table: Des nombres {#tbl:t1}\n\n| x | 1 |\n|---|---|\n\n![](fig:image)", T_["Résultats"]
    for dit_ in ("3 parties, 3 références, 2 images", "Figure 4 : rognée", "[@petit2020], « 12 »", "une remarque libre", "Sans légende dans ce Word : 1 image.", "« Pages de début »"): assert any(dit_ in t for t in F_), (dit_, F_)
    with Image.open(d / "figures" / v("SELECT fichier FROM images WHERE projet=? AND cle='une-vue'", q_)) as im_: assert im_.size == (20, 20) and im_.convert("RGB").getcolors() == [(400, (0, 0, 255))]      # ce que Word cachait reste dehors
    h = I.lire(f"/p/{q_}/export.html").get_data(as_text=True); assert "clé inconnue" not in h and "Vieille bibliographie" not in h and "absente" not in h; pa_ = v("SELECT id FROM parties WHERE projet=? AND titre='Pages de début'", q_); I.poster(f"/p/{q_}/partie/{pa_}/ecrire", base=1, texte=""); assert "Pages de début" in h and "Pages de début" not in I.lire(f"/p/{q_}/export.html").get_data(as_text=True)      # une partie vidée sort du document
    gras = [c.replace(st("Heading1"), "").replace("<w:rPr></w:rPr>", "<w:rPr><w:b/></w:rPr>") if "Heading1" in c else c for c in corps]; assert list(neuf_(mot_(gras))[1]) == ["Pages de début", "Introduction", "Résultats"]      # titres mis en gras à la main
    _, T_, F_, R_ = neuf_(mot_([p_(r_("Introduction"), st("Heading1")), p_(r_("Un fait ") + champ_(" ADDIN EN.CITE x", "[1]")), p_(r_("Références"), st("Heading1")), p_(r_("1. Durand A. Un titre. J Pathol. 2020;1:2."))])); assert T_ == {"Introduction": f"Un fait [@{R_[0]}]"} and len(R_) == 1 and any("EndNote" in t for t in F_), (T_, F_)
    assert neuf_(mot_(corps, **{"word/media/lourd.png": os.urandom(41 << 20)}))[3] == ["durand2020", "petit2020", "zola2020"]; assert ".docx, sans mot de passe" in neuf_(bytes.fromhex("d0cf11e0a1b11ae1") + bytes(2000), "vieux.doc", 400) and "Fichier illisible" in neuf_(mot_(corps)[:900], code=400); photo.backup(con)

    # rien ne disparaît en silence
    neuf = lambda *E, **parts: rezip(w, **{"word/document.xml": re.sub(r"<w:document [^>]*>", lambda m: "<w:document " + " ".join(dict.fromkeys(re.findall(r'[\w:]+="[^"]*"', m[0]) + RACINE.split())) + ">", x, count=1).replace(L[fin].group(), "".join(E) + L[fin].group(), 1)}, **parts); fautes = []
    for ou, xml, mot, sort in ENDROITS:
        lu = retour.lire(neuf(xml, **(NOTES if "note" in ou or ou == "commentaire" else {k: NOTES[k] for k in ["word__header1.xml"] if ou == "en-tête"}))); texte, dit = "\n".join(b for t, B in lu["parties"] if t == "Discussion" for b in B), " ".join(lu["notes"])
        if sort == "repris" and (mot not in texte or texte.count(mot) > 1) or sort == "dit" and (mot not in dit or "textede" in mot and mot in texte) or sort == "ôté" and mot in texte + dit or sort != "dit" and [x for x in lu["notes"] if "Suivi" not in x]: fautes.append(f"{ou} : « {mot} » devait être {sort} ; texte : {texte[-60:]!r} ; dit : {dit!r}")
    assert not fautes, "\n".join(fautes)
    h = lire(neuf(*(e[1] for e in ENDROITS), **NOTES)); assert all(mot in " ".join(alertes(h)) for _, _, mot, sort in ENDROITS if sort == "dit"), alertes(h)      # et la page le montre

    # fichier abîmé, piégé ou d'un autre genre : refusé en clair, vite, sans rien toucher
    photo.backup(con); avant = tout(con); vide = b"<w:document xmlns:w='%s'><w:body>%s</w:body></w:document>" % (NS["w"].encode(), b" " * (200 << 20)); abime, trou = bytearray(w), zipfile.ZipFile(io.BytesIO(w)).getinfo("word/document.xml").header_offset + 300; abime[trou:trou + 400] = bytes(400)
    for nomf, o in {"coupé.docx": w[:len(w) // 2], "troué.docx": bytes(abime), "vide.docx": b"", "énorme.docx": rezip(w, **{"word/document.xml": vide}), "entité.docx": rezip(w, **{"word/document.xml": b'<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'}), "mal formé.docx": rezip(w, **{"word/document.xml": x[:5000]}),
                    "chiffré.docx": bytes.fromhex("d0cf11e0a1b11ae1") + bytes(2000), "ancien.doc": bytes.fromhex("d0cf11e0a1b11ae1") + bytes(2000), "sans titre.docx": rezip(w, **{"word/document.xml": x.replace("Heading1", "BodyText")}), "tableur.docx": zipfile_de({"xl/workbook.xml": "<x/>"}), "manuscrit.pdf": b"%PDF-1.7"}.items():
        t0 = time.time(); r = I.poster("/p/1/retour", acte="lire", fichier=(io.BytesIO(o), nomf)); assert r.status_code == 400 and 'class="alerte ko"' in r.get_data(as_text=True) and time.time() - t0 < 5, (nomf, r.status_code, time.time() - t0)
    assert tout(con) == avant
    # une partie supprimée, une partie renommée : dites, jamais appliquées d'office
    debut, suite = next(m.start() for m in L if ">Matériel et méthodes<" in m[0]), next(m.start() for m in L if ">Résultats<" in m[0]); h = lire(rezip(w, **{"word/document.xml": x[:debut] + x[suite:]})); assert "Absent du fichier, laissé tel quel : Matériel et méthodes." in " ".join(alertes(h))
    h = lire(rezip(w, **{"word/document.xml": x.replace(">Matériel et méthodes<", ">Méthodes<")})); assert "Aucune partie ne porte ce titre" in h and "Matériel et méthodes" in " ".join(alertes(h)) and not re.search(r'name="neuve\d+" value="0" checked', h)
    return f"{touches} paragraphes retouchés un par un, {len(ENDROITS)} endroits où Word range du texte"



# ---------- exports
REFERENCE = ICI / "test_exports.json"


def plan_docx(o):
    """Ce qu'un lecteur voit dans le Word, une ligne par paragraphe ou rangée de tableau : style, alignement, marques, champs, images, sections. Lu sans passer par retour.py."""
    z = zipfile.ZipFile(io.BytesIO(o)); w, r, a = ("{%s}" % NS[k] for k in "wra"); wp = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"; g_ = lambda e, n, d="": d if e is None or (x := e.find(n)) is None else x.get(w + "val", "oui")
    X = lambda n: ET.fromstring(z.read(n)); styles = {s.get(w + "styleId"): s for s in X("word/styles.xml").iter(w + "style")}; rels = {x.get("Id"): x.get("Target") for x in X("word/_rels/document.xml.rels")}; cm = lambda v, u: round(int(v) / u, 1)
    x = X("word/numbering.xml") if "word/numbering.xml" in z.namelist() else (); listes = {(n.get(w + "numId"), l.get(w + "ilvl")): "•" if g_(l, w + "numFmt") in ("bullet", "none") else "n." for n in (x.iter(w + "num") if len(x) else ()) for a_ in x.iter(w + "abstractNum") if a_.get(w + "abstractNumId") == g_(n, w + "abstractNumId") for l in a_.iter(w + "lvl")}

    def morceaux(p):
        out, champ = [], False
        for e in p.iter():
            if e.tag == w + "instrText": out.append("{" + " ".join((e.text or "").split()[:2]) + "}")
            elif e.tag == w + "hyperlink" and e.get(r + "id"): out.append(f"[→ {rels[e.get(r + 'id')]}]")
            elif e.tag == w + "fldChar": champ = e.get(w + "fldCharType") == "separate"
            elif e.tag == w + "br" and e.get(w + "type") == "page": out.append("⤓")
            elif e.tag == wp + "inline" or e.tag == wp + "anchor":
                m = z.read("word/" + rels[next(e.iter(a + "blip")).get(r + "embed")]); t_ = e.find(wp + "extent"); im = Image.open(io.BytesIO(m)); out.append(f"[image {cm(t_.get('cx'), 360000)} × {cm(t_.get('cy'), 360000)} cm, {im.width} × {im.height} px, {hashlib.sha256(m).hexdigest()[:12]}]")
            elif e.tag == w + "r":
                pr = e.find(w + "rPr"); s = "".join("\n" if x.tag == w + "br" else "\t" if x.tag == w + "tab" else x.text or "" for x in e if x.tag in (w + "t", w + "tab") or x.tag == w + "br" and x.get(w + "type") != "page")
                if champ: s = "n" if s.strip() else ""      # un numéro de page dépend des polices : le PDF le vérifie
                haut = int(g_(pr, w + "position", "0")); marques = [m for m, v in (("g", g_(pr, w + "b", "0") not in ("0", "false")), ("i", g_(pr, w + "i", "0") not in ("0", "false")), ("haut", haut > 0 or g_(pr, w + "vertAlign") == "superscript"), ("bas", haut < 0 or g_(pr, w + "vertAlign") == "subscript"), ("code", "ource" in g_(pr, w + "rStyle"))) if v]
                if s: out.append((tuple(marques), s))
        L = []
        for m in out:
            if isinstance(m, tuple) and L and isinstance(L[-1], tuple) and L[-1][0] == m[0]: L[-1] = (m[0], L[-1][1] + m[1])
            else: L.append(m)
        return "".join(m if isinstance(m, str) else f"<{','.join(m[0])}>{m[1]}</>" if m[0] else m[1] for m in L)

    def ligne(p):
        pr = p.find(w + "pPr"); nom = lambda i: g_(styles.get(i), w + "name", i).lower(); jc = {"left": "", "start": "", "both": "justifié", "center": "centré", "right": "droite", "end": "droite"}.get(g_(pr, w + "jc"), ""); s = nom(g_(pr, w + "pStyle")); t_ = morceaux(p)
        saut = "⤒ " if pr is not None and pr.find(w + "pageBreakBefore") is not None else ""; return (saut + (s + " : " if re.search("heading|quot|block text", s) else "") + (f"({jc}) " if jc else "") + (f"{'  ' * int(i)}{listes[k, i]} " if (k := g_(pr, w + "numPr/" + w + "numId", "0")) != "0" and (i := g_(pr, w + "numPr/" + w + "ilvl", "0")) else "") + t_).rstrip() if t_ or saut else ""

    def section(s): p, m, n = s.find(w + "pgSz"), s.find(w + "pgMar"), s.find(w + "pgNumType"); return f"── section {g_(s, w + 'type')} : {cm(p.get(w + 'w'), 567)} × {cm(p.get(w + 'h'), 567)} cm, marges {' '.join(str(cm(m.get(w + k), 567)) for k in ('top', 'right', 'bottom', 'left'))}, début {n.get(w + 'start') if n is not None else '-'}, format {n.get(w + 'fmt') if n is not None else '-'}, pied {'oui' if s.find(w + 'footerReference') is not None else 'non'}"
    L = []
    for e in X("word/document.xml").find(w + "body"):
        if e.tag == w + "tbl": L += ["| " + " | ".join(" / ".join(x for p in c.iter(w + "p") if (x := ligne(p))) for c in l.iter(w + "tc")) + " |" for l in e.iter(w + "tr")]
        elif e.tag == w + "p":
            if x := ligne(e): L.append(x)
            if (s := e.find(f"{w}pPr/{w}sectPr")) is not None: L.append(section(s))
        elif e.tag == w + "sectPr": L.append(section(e))
    lignee, s = [], next(s for s in styles.values() if g_(s, w + "name").lower() == "body text")
    while s is not None: lignee.append(s); s = styles.get(g_(s, w + "basedOn"))
    trouver = lambda chemin, cle: next((v for s in lignee if (x := s.find("/".join(w + c for c in chemin.split("/")))) is not None and (v := x.get(w + cle))), None)
    return [f"── corps {trouver('rPr/rFonts', 'ascii')} {int(trouver('rPr/sz', 'val') or 0) / 2:g} pt, interligne {int(trouver('pPr/spacing', 'line') or 0) / 240:g}"] + L


def plan_pdf(o):
    """Le texte du PDF, mot à mot, sans les coupures de ligne et de page ; et, à part, ce que la page montre."""
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "e.pdf"; f.write_bytes(o); lancer = lambda *c: subprocess.run([*c, str(f), *(["-"] if c[0] == "pdftotext" else [])], check=True, capture_output=True, text=True).stdout
        pages = lancer("pdftotext", "-layout").split("\f")[:-1]; info = dict(l.split(":", 1) for l in lancer("pdfinfo").splitlines() if ":" in l); images = [x for x in (l.split() for l in lancer("pdfimages", "-list").splitlines()[2:]) if x[2] == "image"]; polices = [l.split() for l in lancer("pdffonts").splitlines()[2:]]
    numeros = [m[1] if (m := re.search(r"(?:^|\n) *(\d+|[ivxl]+)\s*$", p)) else "" for p in pages]; une = next((i for i, n in enumerate(numeros) if n), 0)
    corps = [re.sub(r"(?m)(^|\s{2,})\d+$", "", p) if i < une else re.sub(r"(?:^|\n) *(\d+|[ivxl]+)\s*$", "", p) for i, p in enumerate(pages)]      # les numéros du sommaire et des pieds de page se vérifient à part
    # lettres et chiffres comptés à part : selon sa version, pdftotext colle ou non un appel en exposant au mot
    return dict(mots=dict(sorted(collections.Counter(re.findall(r"[^\W\d_]+|\d+|[^\w\s]|_", " ".join(corps))).items())), format=info["Page size"].split("(")[-1].strip(" )"), titre=info["Title"].strip(), images=[f"{x[3]} × {x[4]} px" for x in images], polices=sorted({n for x in polices if (n := x[0].split("+")[-1]).startswith("Liberation")}), incorporees=all("yes" in x for x in polices)), numeros, pages


@famille
def audit():
    """Second audit, fait par un autre modèle le 26 décembre : chaque défaut confirmé garde ici son témoin."""
    d, con = monde(); v = lambda s, *a: valeur(con, s, *a); I, D, R, L, AD = (Client(x) for x in "idrla"); mid = lambda c: v("SELECT id FROM membres WHERE projet=1 AND compte=?", c); pa = v("SELECT id FROM parties WHERE projet=1 AND titre='Discussion'")
    # l'interne ne retire pas la personne qui valide son travail ; le directeur, lui, le peut encore
    # l'interne ne retire pas la personne qui a déjà relu son travail (et le refus ne défait rien) ; tant qu'elle n'a rien rendu, il peut corriger son choix
    attend = lambda c: v("SELECT count(*) FROM relectures WHERE relecteur=? AND rendue IS NULL", mid(c)); rendues = v("SELECT count(*) FROM relectures WHERE relecteur=? AND rendue IS NOT NULL", mid("dominique")); n = attend("dominique"); assert rendues and n, "le monde d'essai ne donne plus au directeur une relecture rendue et une en attente"
    assert I.poster("/p/1/proprietes", acte="retirer", membre=mid("dominique")).location.endswith("souci=valide") and mid("dominique") and attend("dominique") == n and "ce n’est plus à l’interne de la retirer" in I.lire("/p/1/proprietes?souci=valide").get_data(as_text=True)
    con.execute("INSERT INTO membres(projet,nom,role,compte) VALUES(1,'Dr Second','directeur','chef')"); con.commit(); assert I.poster("/p/1/proprietes", acte="retirer", membre=mid("chef")).location.endswith("/proprietes") and not mid("chef")
    # un compte déjà dans le manuscrit n'y entre pas une seconde fois : son premier rôle resterait le vrai
    assert I.poster("/p/1/proprietes", acte="membre", nom="Alex en lecteur", role="lecteur", compte="alex").location.endswith("souci=deja") and v("SELECT count(*) FROM membres WHERE projet=1 AND compte='alex'") == 1
    # pas de relecture demandée à qui n'a pas de compte ; et retirer un relecteur clôt sa relecture pas rendue
    con.execute("INSERT INTO membres(projet,nom,role) VALUES(1,'Pr Sans Compte','relecteur')"); con.commit(); sc = v("SELECT id FROM membres WHERE nom='Pr Sans Compte'")
    assert "Pr Sans Compte" not in I.lire(f"/p/1/partie/{pa}").get_data(as_text=True) and I.poster(f"/p/1/partie/{pa}/relecture", relecteur=sc).status_code == 400 and not v("SELECT count(*) FROM relectures WHERE relecteur=?", sc)
    en_attente = v("SELECT count(*) FROM relectures WHERE relecteur=? AND rendue IS NULL", mid("alex")); assert en_attente, "le monde d'essai n'a plus de relecture en attente chez le relecteur : ce témoin ne prouverait rien"
    assert D.poster("/p/1/proprietes", acte="retirer", membre=mid("alex")).status_code == 302 and not v("SELECT count(*) FROM relectures r JOIN membres m ON m.id=r.relecteur WHERE m.nom='Dr Alex Témoin' AND r.rendue IS NULL")
    # un titre en liste (format Crossref) ne casse pas l'éditeur ; un DOI qui n'est pas du texte est refusé sans erreur
    con.execute("INSERT INTO refs(projet,cle,csl) VALUES(1,'liste2020',?)", (json.dumps({"title": ["Un titre en liste"], "author": [{"family": "L"}], "issued": {"date-parts": [[2020]]}}),)); con.commit()
    t = I.lire(f"/p/1/partie/{pa}/ecrire"); assert t.status_code == 200 and "Un titre en liste" in t.get_data(as_text=True)
    r = I.k.post("/p/1/references", data=dict(acte="zotero", fichier=(io.BytesIO(json.dumps([{"id": "d", "title": "T", "DOI": 12345, "author": [{"family": "D"}], "issued": {"date-parts": [[2020]]}}]).encode()), "r.json")), headers=I.h); assert r.status_code == 302 and r.location.endswith("souci=json")
    # un fichier refusé ne reste pas sur le disque
    F = lambda: {str(p) for p in Path(d).rglob("*") if p.is_file() and "donnees" in p.parts}; avant = F()
    assert I.k.post("/p/1/donnees", data=dict(origine="fichier", nature="traitée", nom="Mesures", fichier=(io.BytesIO(b"a;b\n1;2\n"), "1850175123456.csv")), headers=I.h).status_code == 400
    assert I.k.post("/p/1/donnees", data=dict(origine="fichier", nature="traitée", nom="Mesures", issu="9999", fichier=(io.BytesIO(b"a;b\n1;3\n"), "m.csv")), headers=I.h).status_code == 404 and F() == avant
    assert I.k.post("/p/1/donnees", data=dict(origine="fichier", nature="traitée", nom="Mesures", fichier=(io.BytesIO(b"a;b\n1;3\n"), "m.csv")), headers=I.h).status_code == 302 and len(F()) == len(avant) + 1
    # le ralentissement de connexion compte par compte : la clé puis l'adresse ne donnent pas deux séries d'essais
    PO = A.app.config["PORTE"]; PO.oublier(); con.execute("UPDATE comptes SET mail='camille@chu.example' WHERE cle='camille'"); con.commit(); codes = []
    with A.app.test_client() as k:
        for n in range(8): codes.append(k.post("/connexion", data=dict(identifiant=("camille", "camille@chu.example")[n % 2], mdp="faux"), headers={"Origin": "http://localhost"}).status_code)
    PO.oublier(); assert codes[:5] == [401] * 5 and codes[5:] == [429] * 3, codes
    # les essais ratés et le dernier code servi vivent dans un fichier : ni un redémarrage ni un second processus ne les remettent à zéro
    import flask, multiprocessing, porte
    otp = porte.secret_neuf(); moi = {"cle": "x", "mdp": porte.hacher("le bon mot de passe"), "sel": "argon2", "totp": otp}; F = Path(d) / "essai-porte.db"; maintenant = lambda plus=0: porte.code_totp(otp, int(time.time() // 30) + plus)
    def service(etat):                          # un service qui démarre : sa mémoire est vide
        a = flask.Flask("porte"); return a, porte.Porte(a, lambda i: dict(moi) if i == "x" else None, "Essai", Path(d) / "essai-secret.key", etat=etat)
    def entre(a, mdp, code=""): return a.test_client().post("/connexion", data=dict(identifiant="x", mdp=mdp, code=code)).status_code
    a1, p1 = service(F); c0 = maintenant(-1); assert entre(a1, "le bon mot de passe", c0) == 303 and entre(a1, "le bon mot de passe", c0) == 401 and oct(F.stat().st_mode & 0o777) == "0o600"
    assert entre(service(F)[0], "le bon mot de passe", c0) == 401, "un code déjà servi repasse après un redémarrage"
    assert entre(service(None)[0], "le bon mot de passe", c0) == 303      # le témoin : en mémoire seulement, il repassait
    p1.oublier(); assert [entre(a1, "faux") for _ in range(6)] == [401] * 5 + [429] and entre(service(F)[0], "le bon mot de passe", maintenant()) == 429, "un redémarrage rend ses essais à qui force la porte"
    assert entre(service(None)[0], "faux") == 401       # le témoin
    p1.oublier(); ctx = multiprocessing.get_context("fork"); q, ensemble, c1 = ctx.Queue(), ctx.Barrier(4), maintenant(1)
    def assaut(etat): a, _ = service(etat); ensemble.wait(20); q.put(entre(a, "le bon mot de passe", c1))      # quatre processus, le même code au même instant
    for etat, attendu in ((None, [303] * 4), (F, [303, 401, 401, 401])):       # en mémoire, chacun ouvre (le témoin) ; avec le fichier, un seul
        L = [ctx.Process(target=assaut, args=(etat,)) for _ in range(4)]; [x.start() for x in L]; vus = sorted(q.get(timeout=40) for _ in L); [x.join(10) for x in L]
        assert vus == attendu, f"le même code, quatre processus, état {etat} : {vus}"
    # une adresse de données ne porte pas de paramètre : un jeton d'accès finirait dans le manifeste et la déclaration de disponibilité
    for lieu in ("https://depot.example/public/a.csv?token=SECRETX", "https://depot.example/public/a.csv#SECRETX", "depot.example/a.csv?X-Amz-Signature=SECRETX"):
        r = I.k.post("/p/1/donnees", data=dict(origine="adresse", nature="brute", nom="Par jeton", lieu=lieu), headers=I.h); assert r.status_code == 400 and "jeton d&#39;accès" in r.get_data(as_text=True) and not v("SELECT count(*) FROM donnees WHERE lieu LIKE '%SECRETX%'"), (lieu, r.status_code)
    assert I.k.post("/p/1/donnees", data=dict(origine="adresse", nature="brute", nom="Publique", lieu="https://depot.example/public/a.csv"), headers=I.h).status_code == 302      # le témoin : la même sans paramètre est notée
    con.execute("INSERT INTO donnees(projet,nom,nature,origine,lieu,quand,vu,etat) VALUES(1,'Ancienne','brute','adresse','https://depot.example/public/b.csv?sig=SECRETX#SECRETX','2026-01-01','2026-01-01','noté sans être ouvert')"); con.commit()      # une ligne d'avant ce refus
    Dn = [dict(x) for x in con.execute("SELECT * FROM donnees WHERE projet=1")]; sorties = A.manifeste(Dn, set()) + " ".join(A.disponibilite(Dn, la) for la in ("fr", "en")); assert "SECRETX" not in sorties and sorties.count("https://depot.example/public/b.csv") == 3, sorties[-400:]
    import zipfile; z = zipfile.ZipFile(io.BytesIO(I.lire("/p/1/export.zip").data)); lus = {n: z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith((".tsv", ".md", ".txt", ".json"))}
    assert any("depot.example/public/b.csv" in t for t in lus.values()), sorted(lus)      # l'archive emportée cite bien cette donnée…
    assert not any("SECRETX" in t for t in lus.values())      # … sans son jeton
    con.execute("DELETE FROM donnees WHERE nom IN ('Ancienne','Publique')"); con.commit()
    # ce qui est jugé interne est joint à une adresse interne, jugée au moment même de la connexion : un DNS qui change de réponse ne fait rien sortir
    import donnees as Dz, http.server, socket, threading, urllib.request
    assert [Dz.interne(x) for x in ("10.0.0.1", "127.0.0.1", "::1", "fe80::1%eth0", "::ffff:10.0.0.1", "8.8.8.8", "::ffff:8.8.8.8", "2001:4860:4860::8888")] == [True] * 5 + [False] * 3
    class Dit(http.server.BaseHTTPRequestHandler):
        def do_GET(self): self.send_response(200); self.end_headers(); self.wfile.write(b"ici " + self.headers["Host"].encode())
        def log_message(self, *a): pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), Dit); threading.Thread(target=srv.serve_forever, daemon=True).start(); port = srv.server_address[1]
    vrai_dns, vrai_lien, reponses, joints = socket.getaddrinfo, socket.create_connection, [], []
    def dns(h, p, *a, **k): return vrai_dns(reponses.pop(0) if len(reponses) > 1 else reponses[0], p, *a, **k) if h == "modele.interne.example" else vrai_dns(h, p, *a, **k)
    def lien(adr, *a, **k):
        ou = socket.getaddrinfo(adr[0], adr[1])[0][4][0]; joints.append(ou)      # où la connexion irait : pour un nom, c'est ici qu'il est résolu
        if ou == "8.8.8.8": raise OSError("dehors : pas de vraie connexion pendant l'essai")
        return vrai_lien((ou, adr[1]), *a, **k)
    socket.getaddrinfo, socket.create_connection = dns, lien; u = f"http://modele.interne.example:{port}/"
    try:
        reponses[:] = ["127.0.0.1"]; assert A.ia.dehors(u) is None and Dz.ouvreur(True).open(u, timeout=5).read() == f"ici modele.interne.example:{port}".encode() and joints == ["127.0.0.1"]      # un nom interne : joint, à l'adresse jugée
        reponses[:] = ["127.0.0.1", "8.8.8.8"]; joints.clear(); assert A.ia.dehors(u) is None      # jugé interne…
        try: Dz.ouvreur(True).open(u, timeout=5); raise AssertionError("joint malgré un DNS qui a changé de réponse")
        except OSError as e: assert "ne mène plus au réseau interne" in str(e) and joints == [], (e, joints)      # … puis le DNS répond autre chose : refusé, sans un seul paquet vers dehors
        reponses[:] = ["127.0.0.1", "8.8.8.8"]; joints.clear(); assert A.ia.dehors(u) is None      # le témoin : l'ancien ouvreur, lui, part vers l'adresse du dehors
        try: urllib.request.build_opener(Dz.SansDetour, urllib.request.ProxyHandler({})).open(u, timeout=5)
        except OSError: pass
        assert joints == ["8.8.8.8"], joints
        reponses[:] = ["8.8.8.8"]; assert A.ia.dehors(u) == "modele.interne.example"
        if shutil.which("openssl"):             # en HTTPS, joindre l'adresse jugée ne dispense pas du certificat : il reste jugé sur le nom
            import ssl, subprocess; cle, cert = str(Path(d) / "tls.key"), str(Path(d) / "tls.pem")
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-keyout", cle, "-out", cert, "-subj", "/CN=modele.interne.example", "-addext", "subjectAltName=DNS:modele.interne.example"], check=True, capture_output=True)
            tls = http.server.HTTPServer(("127.0.0.1", 0), Dit); c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); c.load_cert_chain(cert, cle); tls.socket = c.wrap_socket(tls.socket, server_side=True); threading.Thread(target=tls.serve_forever, daemon=True).start()
            avant_, os.environ["SSL_CERT_FILE"] = os.environ.get("SSL_CERT_FILE"), cert; reponses[:] = ["127.0.0.1"]; dns_ = socket.getaddrinfo
            socket.getaddrinfo = lambda h, p, *a, **k: dns_("modele.interne.example" if h == "autre.interne.example" else h, p, *a, **k)      # un second nom, même serveur
            try:
                assert Dz.ouvreur(True).open(f"https://modele.interne.example:{tls.server_address[1]}/", timeout=5).read().startswith(b"ici modele.interne.example")
                try: Dz.ouvreur(True).open(f"https://autre.interne.example:{tls.server_address[1]}/", timeout=5); raise AssertionError("un certificat fait pour un autre nom a été accepté")
                except OSError as e: assert "CERTIFICATE_VERIFY_FAILED" in str(e), e
            finally: socket.getaddrinfo = dns_; tls.shutdown(); os.environ.pop("SSL_CERT_FILE") if avant_ is None else os.environ.update(SSL_CERT_FILE=avant_)
    finally: socket.getaddrinfo, socket.create_connection = vrai_dns, vrai_lien; srv.shutdown()
    # la demande de permis dit que le courrier n'est pas parti, faute d'adresse
    con.execute("UPDATE projets SET demo=0 WHERE id=1"); con.execute("UPDATE jalons SET fait='2026-01-01' WHERE projet=1"); con.commit(); cond = A.conditions; A.conditions = lambda p: [(True, "tout est prêt", "", "/p/1")]; lc = A.lire_courrier; A.lire_courrier = lambda: {"mode": "smtp", "hote": "smtp.exemple", "mdp": ""}
    try: assert I.poster("/p/1/permis", acte="demander").status_code == 302 and "Le courrier à la scolarité n’est pas parti" in I.lire("/p/1/permis").get_data(as_text=True) and v("SELECT parti FROM mails ORDER BY id DESC").startswith("non envoyé")
    finally: A.conditions = cond; A.lire_courrier = lc
    # thèse fictive : qui joue le lecteur peut changer de rôle de nouveau
    con.execute("UPDATE projets SET demo=1 WHERE id=1"); con.commit(); AD.k.set_cookie("comme", str(mid("lou")))
    assert AD.poster("/p/1/archiver").status_code == 403 and AD.poster("/p/1/comme", membre=mid("camille")).status_code == 302 and I.poster("/p/1/comme", membre=mid("lou")).status_code == 403
    con.execute("UPDATE projets SET demo=0 WHERE id=1"); con.commit()
    # un invité par lien règle son affichage, et rien d'autre
    V = Client("v"); r = V.poster("/parametres", theme="malvoyant", ici="/lire"); assert r.status_code == 303 and r.location == "/lire" and "affichage=malvoyant" in r.headers["Set-Cookie"]
    t = V.lire("/lire").get_data(as_text=True); assert 'class="vite"' in t and "Tous les réglages" not in t and V.lire("/parametres").status_code == 302 and V.poster("/p/1/proprietes", acte="titre", titre="x", langue="fr").status_code == 403

    # ---- fichiers : chaque essai dans un processus bridé à 3 Go, pour qu'un retour du défaut casse l'essai et pas la machine
    import donnees as Do, document as Doc, importer, multiprocessing, zipfile
    def bride(f, *a):
        q = multiprocessing.get_context("fork").Queue()
        def enfant_():
            resource.setrlimit(resource.RLIMIT_AS, (3 << 30, 3 << 30))
            try: f(*a); q.put("lu")
            except MemoryError: q.put("mémoire épuisée")
            except Exception as e: q.put(f"{type(e).__name__} : {e}")
        p = multiprocessing.get_context("fork").Process(target=enfant_); t0 = time.time(); p.start(); p.join(30)
        if p.is_alive(): p.kill(); p.join(); return "bloqué"
        return q.get() if not q.empty() else f"mort ({p.exitcode})"
    mot = lambda corps, **autres: paquet({"[Content_Types].xml": "<Types/>", "word/document.xml": f'<w:document xmlns:w="{W_}"><w:body>{corps}</w:body></w:document>'} | {k.replace("__", "/"): v for k, v in autres.items()})
    def paquet(F, mode=zipfile.ZIP_DEFLATED):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w", mode) as z: [z.writestr(k, x) for k, x in F.items()]
        return b.getvalue()
    W_ = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    # un Word de quelques centaines d'octets : une case « large de 500 millions », une liste « au milliardième niveau »
    assert bride(retour.lire, mot('<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="500000000"/></w:tcPr><w:p><w:r><w:t>a</w:t></w:r></w:p></w:tc></w:tr></w:tbl>')) == "lu"
    assert bride(retour.lire, mot('<w:p><w:pPr><w:numPr><w:ilvl w:val="1000000000"/><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>a</w:t></w:r></w:p>', word__numbering_xml=f'<w:numbering xmlns:w="{W_}"><w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/></w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>')) == "lu"
    # 32 Mo de texte dans 32 ko d'archive : refusé avant d'être lu ; un Markdown écrit sous Windows se lit, un binaire non
    assert bride(importer.lire_zip, paquet({"manuscrit.md": b"a" * (32 << 20)}), A.cle_libre) == "ValueError : texte trop gros"
    assert importer.lire_zip(paquet({"manuscrit.md": "---\ntitle: Été\n---\n\n# Résumé\n\nUn été.".encode("cp1252")}), A.cle_libre)["titre"] == "Été" and importer.texte_de("\ufeffé".encode("utf-8")) == "é"
    try: importer.texte_de(b"\xff\x00\xfe"); raise SystemExit("un binaire passe pour un texte")
    except UnicodeDecodeError: pass
    r = I.k.post("/nouveau", data=dict(genre="article", langue="fr", role="interne", titre="", nom="Camille", fichier=(io.BytesIO("---\ntitle: Étude sous Windows\n---\n\n# Résumé\n\nUn été.\n".encode("cp1252")), "etude.md")), headers=I.h); assert r.status_code == 302 and v("SELECT titre FROM projets ORDER BY id DESC") == "Étude sous Windows"
    # adresses : « ; » ne fait pas sortir du dossier permis, un port qui n'en est pas un ne casse rien
    B = ["https://serveur.exemple/public/"]; ok = lambda u: Do.adresse_permise(u, B)
    assert ok("https://serveur.exemple/public/a.csv") and ok("https://serveur.exemple/public/a;x=1/b.csv") and not any(ok(u) for u in ("https://serveur.exemple/public;%2f..%2f..%2fprive", "https://serveur.exemple/public;..", "https://serveur.exemple/public/..;/prive", "https://serveur.exemple:99999/public/a.csv", "https://serveur.exemple:abc/public/a.csv", "https://serveur.exemple/publicx/a.csv"))
    # tableaux : le plafond de cases vaut pour tout le classeur, et pour un texte fait de séparateurs
    def classeur():
        import openpyxl
        wb = openpyxl.Workbook(write_only=True)
        for s in range(3):
            ws = wb.create_sheet(f"f{s}")
            for l in range(120): ws.append([None] * 16383 + [1])      # 1 966 080 cases par feuille : chacune passe, pas les trois
        b = io.BytesIO(); wb.save(b); return b.getvalue()
    assert "deux millions de cases" in bride(Do.lire, classeur(), "x.xlsx") and "deux millions de cases" in bride(Do.lire, (b";" * 4000 + b"\n") * 2000, "x.csv") and len(Do.lire(b"a;b\n1;2\n", "x.csv")[""][1]) == 1
    # données nominatives dans un JSON qui n'est pas une liste de fiches plates
    for x in ({"patients": [{"c1": "jean.dupont@chu.example", "c2": "1850175123456"}] * 3}, [{"patient": {"numero": "1850175123456"}, "v": 1}] * 3, {"contact": {"courriel": "x"}}):
        try: Do.sain(json.dumps(x).encode(), "x.json"); raise SystemExit(f"JSON nominatif accepté : {x}")
        except Do.Refus as e: assert "nominatives" in str(e), e
    assert Do.sain(json.dumps({"mesures": [{"poids": 1.5, "stade": "II"}] * 3, "unite": "kg"}).encode(), "x.json")
    assert [Doc.romain(n) for n in (-1, 0, 1, 4, 14)] == ["", "", "i", "iv", "xiv"]
    # synchro d'un manuscrit tenu ailleurs : sans « sections » déclarées, la liste des tâches d'Imprimatur n'est pas vidée ; « fig 1.png » est retrouvée sous sa clé
    import synchro
    (Path(d) / "art2").mkdir(); (Path(d) / "art2" / "m.md").write_text('---\ntitle: "Deux mots"\n---\n\n# Introduction\n\nUn texte.\n\n![La coupe](fig 1.png)\n\n**Figure 1.** La coupe.\n'); (Path(d) / "art2" / "fig 1.png").write_bytes(png("blue"))
    conf = {"membres": [{"nom": "A One", "role": "interne", "compte": "camille"}], "taches": str(Path(d) / "absente.md"), "manuscrits": [{"fichier": str(Path(d) / "art2" / "m.md")}]}; pid2, = synchro.synchro(conf)
    con.execute("INSERT INTO taches(projet,texte) VALUES(?,?)", (pid2, "Saisie à la main")); con.commit(); list(synchro.synchro(conf))
    assert v("SELECT count(*) FROM taches WHERE projet=? AND texte='Saisie à la main'", pid2) == 1 and "(fig:fig-1)" in v("SELECT v.texte FROM versions v JOIN parties p ON p.id=v.partie WHERE p.projet=? ORDER BY v.id DESC", pid2)
    # retour d'un manuscrit travaillé ailleurs : une version arrive pendant qu'on regarde ce qui change, la reprise le dit au lieu de laisser la partie de côté sans un mot
    d, con = monde(); v = lambda s, *a: valeur(con, s, *a); I = Client("i"); z = zipfile.ZipFile(io.BytesIO(I.lire("/p/1/export.zip").data)); nm = next(n for n in z.namelist() if n.endswith("manuscrit.md")); md = z.read(nm).decode(); assert "désaccords se concentrent" in md
    h = I.k.post("/p/1/retour", data=dict(fichier=(io.BytesIO(paquet({n: z.read(n) for n in z.namelist()} | {nm: md.replace("désaccords se concentrent", "désaccords, eux, se concentrent", 1)})), "m.zip")), headers=I.h).get_data(as_text=True)
    coche = dict(re.findall(r'name="(partie\d+)" value="(\d+)" checked', h)); rid = re.search(r'name="retour" value="(\d+)"', h)[1]; assert len(coche) == 1, coche
    (cle, n), = coche.items(); paid = int(cle[6:]); der = lambda: con.execute("SELECT n, texte, note FROM versions WHERE partie=? ORDER BY n DESC", (paid,)).fetchone(); assert I.poster(f"/p/1/partie/{paid}/ecrire", base=n, texte=der()[1] + "\n\nUne phrase écrite entre-temps.").status_code == 302
    r = I.poster("/p/1/retour", acte="reprendre", retour=rid, **coche); assert r.status_code == 400 and "enregistrée ailleurs" in r.get_data(as_text=True) and der()[0] == int(n) + 1 and "entre-temps" in der()[1] and v("SELECT count(*) FROM retours WHERE id=?", rid) == 1

    # ---- pages : qui ne peut pas écrire (lecteur, ou manuscrit archivé) ne voit aucun formulaire que le serveur refuserait
    def montres(qui, archive):
        d, con = monde()
        if archive: con.execute("UPDATE projets SET archive='2026-01-01' WHERE id=1"); con.commit()
        k = Client(qui); vus = 0; trop = []
        for pg in ["/p/1", "/p/1/calendrier", "/p/1/references", "/p/1/appuis", "/p/1/figures", "/p/1/donnees", "/p/1/stats", "/p/1/sigles", "/p/1/permis", "/p/1/ia", "/p/1/proprietes", "/p/1/mails", "/p/1/retour", "/p/1/export"] + [f"/p/1/partie/{i}" for (i,) in con.execute("SELECT id FROM parties WHERE projet=1")] + [f"/p/1/donnees/{i}" for (i,) in con.execute("SELECT id FROM donnees WHERE projet=1")] + [f"/p/1/relecture/{i}" for (i,) in con.execute("SELECT id FROM relectures")]:
            r = k.lire(pg)
            if r.status_code != 200: continue
            t = r.get_data(as_text=True); vus += 1
            for m in re.finditer(r'<form[^>]*method="post"[^>]*>(.*?)</form>', t[t.find("<main"):], re.S | re.I):
                act = (re.search(r'action="([^"]*)"', m[0][:m[0].find(">")]) or [0, pg])[1]
                if not re.search(r"/(archiver|comme)$|^/parametres", act): trop.append(f"{pg} → {act} « {re.sub(r'<[^>]+>', '', (re.search(r'<button[^>]*>(.*?)</button>', m[1], re.S) or [0, '?'])[1]).strip()[:30]} »")
        assert vus >= 12, f"{qui} ne lit plus que {vus} pages : ce témoin ne prouverait rien"
        return trop
    for qui, archive in (("i", True), ("d", True), ("r", True), ("l", False), ("l", True)):
        trop = montres(qui, archive); assert not trop, f"{qui}, {'archivé' if archive else 'ouvert'} : {len(trop)} formulaires montrés que le serveur refuse\n  " + "\n  ".join(trop)
    assert len(montres("i", False)) > 10      # le témoin : sur un manuscrit ouvert, l'interne en voit
    return "accès, fichiers, pages"


class Formulaire(html.parser.HTMLParser):
    """Un formulaire de la page, rendu comme un navigateur le renverrait : un champ d'une ligne perd ses sauts de ligne, les autres deviennent CR LF, une case non cochée ne part pas."""
    def __init__(self, page, ident):
        super().__init__(); self.ident, self.dedans, self.zone, self.L = ident, False, None, []; self.feed(page); assert self.L, "formulaire absent"
    def handle_starttag(self, t, a):
        a = dict(a)
        if t == "form": self.dedans = a.get("id") == self.ident
        elif self.dedans and t == "input" and a.get("name") and a.get("type") != "checkbox": self.L.append([a["name"], (a.get("value") or "") if a.get("type") == "hidden" else re.sub(r"[\r\n]", "", a.get("value") or "")])
        elif self.dedans and t == "textarea": self.zone = [a["name"], ""]
    def handle_data(self, x):
        if self.zone: self.zone[1] += x
    def handle_endtag(self, t):
        if t == "form": self.dedans = False
        if t == "textarea" and self.zone: self.zone[1] = self.zone[1].removeprefix("\n"); self.L.append(self.zone); self.zone = None
    def corps(self, **plus):
        d = collections.defaultdict(list)
        for k, v in self.L: d[k].append(re.sub(r"\r\n?|\n", "\r\n", v))
        return dict(d) | plus


@famille
def plan():
    # --- le moteur : rien ne se perd, un titre garde ce qu'il couvre, chaque geste a son inverse
    de = random.Random(4); essais = 0; corps = lambda X: sorted(b for t in X for b in A.blocs(t) if not b.startswith("#")); nus = lambda X: sorted(x[2] for t in X for x in A.titres_de(t))
    def couvre(X, i, k): T = A.titres_de(X[i]); fin = A.gestes([A.titres_de(t) for t in X], i, k)[0]; return [(n - T[k][1], b) for _, n, b in T[k:fin]], [b for b in A.blocs(A.trancher(X[i], k, fin)[1]) if not b.startswith("#")]
    for _ in range(300):
        c = iter(range(999)); X = [A.propre("\n\n".join(["Avant %d." % next(c)] * de.randint(0, 1) + [y for _ in range(de.randint(0, 6)) for n in [next(c)] for y in ["#" * de.randint(2, 4) + f" T{n}"] + [f"Texte {n}.{j}, déjà." for j in range(de.randint(0, 2))]])) for _ in range(3)]
        for i in range(3):
            for k in range(len(A.titres_de(X[i]))):
                fin, G = A.gestes([A.titres_de(t) for t in X], i, k)
                for acte in G:
                    N, (y, j) = A.retoucher(X, i, k, acte, "Neuf"); Y = [N.get(z, t) for z, t in enumerate(X)]; essais += 1; assert corps(Y) == corps(X), (acte, X, Y)
                    if acte in ("dedans", "apres"): assert nus(Y) == sorted(nus(X) + ["Neuf"]) and A.titres_de(Y[y])[j][2] == "Neuf"; continue
                    if acte == "renommer": assert A.titres_de(Y[y])[j][2] == "Neuf" and len(nus(Y)) == len(nus(X)); continue
                    assert nus(Y) == nus(X) and A.titres_de(Y[y])[j][2] == A.titres_de(X[i])[k][2]
                    if acte in ("monter", "descendre"):
                        assert couvre(Y, y, j) == couvre(X, i, k), (acte, X, Y); inverse = "descendre" if acte == "monter" else "monter"
                        R, ou = A.retoucher(Y, y, j, inverse); assert [R.get(z, t) for z, t in enumerate(Y)] == X and ou == (i, k), (acte, i, k, X, Y)
                    elif acte == "droite": R, _ = A.retoucher(Y, y, j, "gauche"); assert R[i] == X[i]
    assert essais > 5000 and A.retoucher(["## C# et F#\n\nx\n\n## B ##\ncollé"], 0, 1, "monter")[0][0] == "## B ##\ncollé\n\n## C# et F#\n\nx" and A.retoucher(["## A\n\n## C#"], 0, 1, "droite")[0][0] == "## A\n\n### C#"

    # --- la page : sans JavaScript, chaque geste revient sur sa ligne, ouverte
    d, con = monde(); I, D, R = Client("i"), Client("d"), Client("r"); v = lambda s, *a: valeur(con, s, *a); P = dict(con.execute("SELECT titre, id FROM parties WHERE projet=1")); mm, res, intro, dis = P["Matériel et méthodes"], P["Résultats"], P["Introduction"], P["Discussion"]
    lire = lambda k=I, u="/p/1": html.unescape(k.lire(u).get_data(as_text=True)); n = lambda p: v("SELECT max(n) FROM versions WHERE partie=?", p); T = lambda p: v("SELECT texte FROM versions WHERE partie=? ORDER BY n DESC", p); ordre = lambda: [t for t, in con.execute("SELECT titre FROM parties WHERE projet=1 ORDER BY ordre, id")]
    geste = lambda acte, p, k=None, qui=I, **f: qui.poster("/p/1/plan", acte=acte, partie=p, n=n(p) or 0, **({} if k is None else {"rang": k}), **f)
    con.execute("DELETE FROM brouillons"); con.commit(); o = ordre(); r = geste("descendre", intro, qui=D); assert r.location == f"/p/1?plan={intro}#plan-{intro}" and ordre() == [o[1], o[0], *o[2:]]; h = lire(D, r.location.split("#")[0]); assert f'id="plan-{intro}"' in h and re.search(rf'id="plan-{intro}">.*?<details name="gestes" open>', h) and h.count('name="gestes" open') == 1
    geste("monter", intro); assert ordre() == o and geste("monter", intro).location.endswith(f"souci=change#plan-{intro}") and "refais ton geste" in lire(u=f"/p/1?plan={intro}&souci=change")
    r = geste("apres", intro, titre="## Annexe  A"); a = v("SELECT id FROM parties WHERE titre='Annexe A'"); assert ordre() == [o[0], "Annexe A", *o[1:]] and f"plan={a}" in r.location and geste("renommer", a, titre="Objectifs").status_code == 302 and "Objectifs" in ordre()
    assert "souci=titre" in geste("renommer", a, titre="résultats").location and "souci=titre" in geste("apres", a, titre="Résultats").location and geste("renommer", a, titre="objectifs").location.endswith(f"plan={a}#plan-{a}") and geste("renommer", a, titre=" ## ").status_code == geste("exploser", a).status_code == 400
    con.execute("INSERT INTO brouillons VALUES(?,'autre','x',0,'j','2026-01-01T00:00:00')", (a,)); con.commit(); assert "souci=pleine" in geste("supprimer", a).location; con.execute("DELETE FROM brouillons"); con.commit(); lire(u=f"/p/1/partie/{a}")
    assert geste("supprimer", a).status_code == 302 and ordre() == o and "souci=change" in geste("supprimer", intro).location and ordre() == o      # une partie déjà écrite ne se supprime pas
    # les titres : l'interne seul, une version par texte touché, et la numérotation suit
    con.execute("INSERT INTO versions(partie,n,texte,par,quand) VALUES(?,?,?,1,'2026-01-02T00:00:00')", (mm, n(mm) + 1, "Chapeau.\n\n## Lames\n\nDes lames.\n\n### Tri [@a]\n\nLe tri, relu.\n\n## Mesures\n\nLes mesures.")); con.commit(); m = n(mm)
    alex = v("SELECT id FROM membres WHERE compte='alex'"); con.execute("INSERT INTO relectures(partie,n,relecteur,demandee,rendue,avis) VALUES(?,?,?,'2026-01-02T00:00:00','2026-01-02T01:00:00','avis')", (mm, m, alex)); con.execute("INSERT INTO commentaires(relecture,bloc,texte) VALUES((SELECT max(id) FROM relectures),4,'Remarque sur le tri')"); con.commit()
    assert geste("monter", mm, 2, qui=D).status_code == geste("dedans", mm, qui=D, titre="T").status_code == geste("descendre", mm, qui=R).status_code == 403 and "À gauche" not in lire(D) and "À gauche" in lire() and "/p/1/plan" not in lire(R)
    r = geste("monter", mm, 2); assert r.location == f"/p/1?plan={mm}-0&fait=1#plan-{mm}-0" and T(mm) == "Chapeau.\n\n## Mesures\n\nLes mesures.\n\n## Lames\n\nDes lames.\n\n### Tri [@a]\n\nLe tri, relu." and n(mm) == m + 1 and v("SELECT note FROM versions WHERE partie=? ORDER BY n DESC", mm) == "plan : « Mesures » monté" and f"Version {m + 1} de « Matériel et méthodes » enregistrée" in lire(u=r.location.split("#")[0])
    h = lire(u=f"/p/1/partie/{mm}"); assert "Sur un passage modifié depuis" not in h and h.index("Le tri, relu.") < h.index("Remarque sur le tri") and h.index("Les mesures.") < h.index("Le tri, relu.")      # déplacé tel quel, le paragraphe garde son commentaire
    assert "souci=change" in I.poster("/p/1/plan", acte="monter", partie=mm, rang=1, n=m).location and "souci=change" in geste("monter", mm, 9).location and "souci=change" in geste("droite", mm, 0).location and n(mm) == m + 1
    geste("droite", mm, 1); assert [x[1] for x in A.titres_de(T(mm))] == [2, 3, 4]; geste("gauche", mm, 1); geste("renommer", mm, 1, titre="Lames *HES*"); geste("dedans", mm, 1, titre="Colorations"); geste("apres", mm, 0, titre="Seuils"); assert [x[1:] for x in A.titres_de(T(mm))] == [(2, "Mesures"), (2, "Seuils"), (2, "Lames *HES*"), (3, "Tri [@a]"), (3, "Colorations")] and 'value="Lames *HES*"' in lire()
    # d'une partie à l'autre, avec son tableau tiré des données
    con.execute("INSERT INTO versions(partie,n,texte,par,quand) VALUES(?,?,?,1,'2026-01-03T00:00:00')", (res, n(res) + 1, "## Accord\n\nTable: Lecture {#tbl:lu}\n\n| a |\n|---|\n| 1 |\n\n## Fin\n\nBref.")); did = v("SELECT id FROM donnees WHERE nom LIKE 'Accord%'"); con.execute("INSERT INTO tirages(donnee,partie,cle,colonnes,sha) VALUES(?,?,'lu','[0]','x')", (did, res)); con.commit(); assert "↑ Passer dans « Matériel et méthodes »" in lire() and re.search(r'value="monter" disabled>↑ Monter', lire())
    x, y = n(mm), n(res); r = geste("monter", res, 0); assert r.location.endswith(f"#plan-{mm}-5") and (n(mm), n(res)) == (x + 1, y + 1) and T(res) == "## Fin\n\nBref." and T(mm).endswith("| 1 |") and v("SELECT partie FROM tirages WHERE cle='lu'") == mm and "venu de « Résultats »" in v("SELECT note FROM versions WHERE partie=? ORDER BY n DESC", mm)
    geste("descendre", mm, 5); assert T(res).startswith("## Accord") and v("SELECT partie FROM tirages WHERE cle='lu'") == res
    # un brouillon, d'un côté ou de l'autre, arrête tout ; archivé, plus de plan à régler
    qui = v("SELECT compte FROM membres WHERE projet=1 AND role='interne'"); con.execute("INSERT INTO brouillons VALUES(?,?,'x',1,'j','2026-01-01T00:00:00')", (mm, qui)); con.commit(); etat = tout(con); r = geste("monter", res, 0); assert f"souci=brouillon&ou={mm}" in r.location and tout(con) == etat and f"/p/1/partie/{mm}/ecrire" in lire(u=r.location.split("#")[0]) and "souci=brouillon" in geste("gauche", mm, 3).location
    con.execute("DELETE FROM brouillons"); con.commit(); assert I.lire("/p/1?plan=<x>&souci=brouillon&ou=99").status_code == 200
    # un manuscrit repris d'un fichier : ses parties changent d'ordre, son texte et ses titres restent ceux du fichier tant qu'on n'y écrit pas ici
    con.execute("UPDATE projets SET source='x' WHERE id=1"); con.execute("UPDATE versions SET note='importée' WHERE partie=? AND n=?", (res, n(res))); con.commit(); avant = T(res); assert "souci=change" in geste("gauche", res, 0).location and "souci=change" in geste("renommer", res, titre="R").location and "souci=change" in geste("descendre", mm, 4).location and T(res) == avant and geste("monter", dis).status_code == 302
    con.execute("UPDATE projets SET source=NULL, archive='2026-01-01T00:00:00' WHERE id=1"); con.commit(); assert geste("monter", mm).status_code == 403 and "/p/1/plan" not in lire(); return f"{essais} gestes tirés au sort, page, droits, brouillons"


@famille
def tableaux():
    # --- le fichier réécrit : rien d'autre que les cases voulues
    import datetime as dt, openpyxl; from openpyxl.comments import Comment; from openpyxl.styles import PatternFill
    D = A.donnees; rangees = lambda o, n, f="": list(enumerate(D.lire(o, n)[f][1]))

    def refus(f):
        try: f()
        except D.Refus as e: return str(e)
        raise AssertionError("aurait dû être refusé")
    for o, n in ((b"a;b\n1;x\n2;y\n", "a.csv"), ("\ufeffa,b\r\n1,é\r\n".encode(), "b.csv"), ("a;b\n1;é\n".encode("cp1252"), "c.csv"), (b"a\tb\n1\t2\n", "d.tsv")): assert D.recrire(o, n, "", rangees(o, n)) == o, n      # séparateur, marque, encodage et fins de ligne gardés
    o = b'a;b\n"x;y";"dit ""oui"""\n"l1\nl2";3\n'; assert D.lire(D.recrire(o, "e.csv", "", rangees(o, "e.csv")), "e.csv") == D.lire(o, "e.csv") and D.recrire(b"a;b\n1;x\n2;y\n", "a.csv", "", [(1, ["2", "z"]), (None, ["3", "t;u"])]) == b'a;b\n2;z\n3;"t;u"\n'
    x = D.recrire("a;b\n1;é\n".encode("cp1252"), "c.csv", "", [(0, ["1", "é"]), (None, ["2", "≥ 3"])]); assert D.lire(x, "c.csv")[""][1] == [["1", "é"], ["2", "≥ 3"]]      # un signe que l'ancien encodage n'a pas
    wb = openpyxl.Workbook(); w = wb.active; w.title = "Cas"; w.append(["code", "poids\n(g)", "date", "note"]); enr = lambda: (b := io.BytesIO(), wb.save(b))[0].getvalue()
    for i in range(1, 6): w.append([f"{i:03d}", 400.5 + i, dt.datetime(2026, 1, i), None if i % 2 else "deux\nlignes"])
    w["A4"].fill = PatternFill("solid", fgColor="FFFF00"); w["B4"].comment = Comment("pesé deux fois", "moi"); w["C6"].number_format = "DD/MM/YYYY"; w2 = wb.create_sheet("Autre"); w2.append(["x"]); w2.append([1]); xl = enr()
    L = rangees(xl, "x.xlsx", "Cas"); L[2][1][1] = "410,2"; del L[1]; L += [(None, ["007", "1,5", "09/01/2026", "=A1"]), (None, ["008", "abc", "", ""])]; n = D.recrire(xl, "x.xlsx", "Cas", L); r = openpyxl.load_workbook(io.BytesIO(n))["Cas"]
    assert [[c.value for c in l] for l in r.iter_rows()][1:] == [["001", 401.5, dt.datetime(2026, 1, 1), None], ["003", 410.2, dt.datetime(2026, 1, 3), None], ["004", 404.5, dt.datetime(2026, 1, 4), "deux\nlignes"], ["005", 405.5, dt.datetime(2026, 1, 5), None], ["007", 1.5, dt.datetime(2026, 1, 9), "=A1"], ["008", "abc", None, None]]
    assert r["A3"].fill.fgColor.rgb == "00FFFF00" and r["B3"].comment.text == "pesé deux fois" and r["C5"].number_format == r["C6"].number_format == "DD/MM/YYYY" and D.lire(n, "x.xlsx")["Autre"] == D.lire(xl, "x.xlsx")["Autre"]      # la couleur et la remarque suivent leur ligne
    w2["B7"] = "=1+1"; assert "formules" in refus(lambda: D.recrire(enr(), "x.xlsx", "Cas", [])); w2["B7"] = None; w.merge_cells("A2:A3"); assert "fusionnées" in refus(lambda: D.recrire(enr(), "x.xlsx", "Cas", []))
    assert D.cases_md("| a | b \\| c | |") == ["a", "b | c", ""] and D.cases_md(D.ligne_md(["a|b", " c\nd ", ""])) == ["a|b", "c d", ""] and D.cases_md("| a |", 3) == ["a", "", ""]

    # --- à l'écran : ajouter un cas
    d, con = monde(); v = lambda s, *a: valeur(con, s, *a); k = Client("i"); lire = lambda u: k.lire(u).get_data(as_text=True); did = v("SELECT id FROM donnees WHERE projet=1 AND nom LIKE 'Grades%'"); u = f"/p/1/donnees/{did}"; m = u + "/modifier"; copie = lambda i=did: v("SELECT copie FROM donnees WHERE id=?", i); octets = lambda i=did: (d / "donnees" / copie(i)).read_bytes()
    h = lire(m); f = Formulaire(h, "grille").corps(); vieux, o0 = copie(), octets(); assert len(f["o"]) == 123 and f["o"][-3:] == [""] * 3 and f["h"] == ["lame", "lecteur_1", "lecteur_2"] and "Modifier le tableau" in lire(u) and "Modifier les données" not in lire("/p/1/figures")
    assert k.poster(m, f).status_code == 302 and copie() == vieux and not v("SELECT count(*) FROM anciens") and "a changé." in lire(u)      # rien de touché : ni copie ni historique
    f["c"][-9:-6] = ["F121", "haut", "bas "]; f["c"][1] = {"bas": "haut", "haut": "bas"}[f["c"][1]]; r = k.poster(m, f, note="cas retrouvé"); assert r.status_code == 302 and r.location == u
    l0, l1 = o0.decode().split("\n"), octets().decode().split("\n"); assert l1[2:121] == l0[2:121] and l1[121] == "F121;haut;bas" and l1[1] != l0[1] and len(l1) == len(l0) + 1 and (d / "donnees" / vieux).read_bytes() == o0
    h = lire(u); a = con.execute("SELECT * FROM anciens").fetchone(); assert a["par"] == "Camille Exemple" and a["note"] == "1 ligne ajoutée, 1 case corrigée : cas retrouvé" and a["note"] in h and "Calcul n° 1</a> : fait avec une version antérieure" in h and v("SELECT sha FROM donnees WHERE id=?", did) == hashlib.sha256(octets()).hexdigest()
    assert k.lire(f"{u}/fichier?ancien={a['id']}").data == o0 != k.lire(u + "/fichier").data and k.poster("/p/1/stats/1", acte="refaire").status_code == 302 and json.loads(v("SELECT resultat FROM analyses WHERE projet=1 AND n=1 ORDER BY tour DESC"))["chiffres"]["n"] == "121"
    # un numéro d'examen tapé : une case suffit, là où la lecture du fichier entier n'en verrait pas assez
    f = Formulaire(lire(m), "grille").corps(); f["c"][-9:-6] = ["25P01234", "haut", "bas"]; avant = copie(); r = k.poster(m, f); assert r.status_code == 400 and "25P01234" in r.get_data(as_text=True) and copie() == avant; D.sain(octets() + b"25P01234;haut;bas\n", "x.csv")
    # retirer, vider : pas de trou ; tout retirer : refusé
    f = Formulaire(lire(m), "grille").corps(retire=["0", "5"]); n = len(f["h"]); f["c"][7 * n:8 * n] = [""] * n; k.poster(m, f); assert [l[:4] for l in octets().decode().split("\n")[1:7]] == ["F002", "F003", "F004", "F005", "F007", "F009"] and v("SELECT note FROM anciens ORDER BY id DESC") == "3 lignes retirées"
    f = Formulaire(lire(m), "grille").corps(); f["retire"] = f["o"][:-3]; avant = copie(); assert k.poster(m, f).status_code == 400 and copie() == avant
    # deux onglets, ou « Précédent » : la saisie revient, rien n'est écrasé sans le dire, puis l'accord passe
    A_, B_ = (Formulaire(lire(m), "grille").corps() for _ in range(2)); A_["c"][1] = "un"; B_["c"][2] = "deux"; assert k.poster(m, A_).status_code == 302; avant = copie(); r = k.poster(m, B_); h = r.get_data(as_text=True); assert r.status_code == 409 and copie() == avant and 'value="deux"' in h and "a changé pendant" in h
    assert k.poster(m, Formulaire(h, "grille").corps()).status_code == 302 and octets().decode().split("\n")[1].split(";")[2] == "deux"; f = Formulaire(lire(m), "grille").corps(); f["h"][1] = "autre"; assert k.poster(m, f).status_code == 400
    for faux in (dict(o=["1", "0"], c=["x"] * 6), dict(o=["0", "0"], c=["x"] * 6), dict(o=["", "0"], c=["x"] * 6), dict(o=["0"], c=["x"] * 2), dict(o=["999"], c=["x"] * 3), dict(o=["-1"], c=["x"] * 3)): assert k.poster(m, f | dict(h=["lame", "lecteur_1", "lecteur_2"]) | faux).status_code == 400, faux
    # l'historique : reprendre une version, en effacer une pour de bon
    a1 = v("SELECT min(id) FROM anciens"); assert k.poster(u, acte="revenir", ancien=a1).status_code == 302 and octets() == o0; F = {x for x, in con.execute("SELECT fichier FROM anciens")}
    for i, in con.execute("SELECT id FROM anciens").fetchall(): assert k.poster(u, acte="effacer", ancien=i).status_code == 302
    assert octets() == o0 and not any((d / "donnees" / x).exists() for x in F - {copie()}) and "Versions précédentes" not in lire(u) and k.poster(u, acte="effacer", ancien=a1).status_code == 404
    # Excel par la page : un titre et une case sur deux lignes, laissés tels quels ; une autre feuille ; puis la fiche retirée emporte son historique
    assert k.poster("/p/1/donnees", origine="fichier", nature="traitée", nom="Excel", fichier=(io.BytesIO(xl), "cas.xlsx")).status_code == 302; ex = v("SELECT max(id) FROM donnees"); e = f"/p/1/donnees/{ex}/modifier"; f = Formulaire(lire(e + "?feuille=Cas"), "grille").corps(); assert f["h"][1] == "poids\r\n(g)" and "deux\r\nlignes" in f["c"]
    f["c"][1] = "402"; assert k.poster(e, f).status_code == 302 and v("SELECT note FROM anciens WHERE objet=?", ex) == "1 case corrigée"; T, T0 = D.lire(octets(ex), "x.xlsx"), D.lire(xl, "x.xlsx"); T0["Cas"][1][0][1] = "402"; assert T == T0 and k.lire(e + "?feuille=Rien").status_code == 404 and lire(f"/p/1/donnees/{ex}").count("Modifier cette feuille") == 2
    F = {copie(ex), *(x for x, in con.execute("SELECT fichier FROM anciens WHERE objet=?", (ex,)))}; k.poster(f"/p/1/donnees/{ex}", acte="retirer"); assert len(F) == 2 and not v("SELECT count(*) FROM anciens WHERE objet=?", ex) and not any((d / "donnees" / x).exists() for x in F)      # sans quoi le jeu suivant, qui reprend son numéro, en hériterait
    gros = b"a;b\n" + b"1;2\n" * 4000; k.poster("/p/1/donnees", origine="fichier", nature="traitée", nom="Gros", fichier=(io.BytesIO(gros), "gros.csv")); g_ = f"/p/1/donnees/{v('SELECT max(id) FROM donnees')}"; assert k.lire(g_ + "/modifier").location == g_ and "trop grand" in lire(g_) and "Modifier le tableau" not in lire(g_)
    (d / "donnees" / copie(int(g_.split("/")[-1]))).unlink(); assert k.lire(g_).status_code == 200 and "sur le disque du serveur" in lire(g_) and k.lire(g_ + "/fichier").status_code == 404      # une copie perdue se dit, sans erreur 500

    # --- un tableau tapé dans le texte
    res, dis = (v("SELECT id FROM parties WHERE projet=1 AND titre=?", t) for t in ("Résultats", "Discussion")); texte = lambda: v("SELECT texte FROM versions WHERE partie=? ORDER BY n DESC", res); ecrire = lambda t: k.poster(f"/p/1/partie/{res}/ecrire", base=v("SELECT max(n) FROM versions WHERE partie=?", res), texte=t); assert f"/p/1/partie/{res}/tableau/3" in lire("/p/1/figures")
    t = f"/p/1/partie/{res}/tableau/3"; f = Formulaire(lire(t), "grille").corps(); assert f["h"] == ["", "Lecteur 2 : bas", "Lecteur 2 : haut", "Total"] and f["c"][0] == "**Lecteur 1 : bas**"; t0 = texte(); f["c"][12:16] = ["Exclues | illisibles", "1", "2", "3"]
    ecrire("Un paragraphe ajouté plus haut.\n\n" + t0); r = k.poster(t, f); assert r.status_code == 302 and texte() == "Un paragraphe ajouté plus haut.\n\n" + t0.replace("| **Total** | 64 | 56 | 120 |", "| **Total** | 64 | 56 | 120 |\n| Exclues \\| illisibles | 1 | 2 | 3 |") and v("SELECT note FROM versions WHERE partie=? ORDER BY n DESC", res) == "tableau : 1 ligne ajoutée"      # reconnu à son contenu
    n = v("SELECT count(*) FROM versions"); r = k.poster(t, f); h = r.get_data(as_text=True); assert r.status_code == 409 and v("SELECT count(*) FROM versions") == n and "Exclues | illisibles" in h and "recopie-la" in h; t = f"/p/1/partie/{res}/tableau/4"; f = Formulaire(lire(t), "grille").corps(); ecrire(texte().replace("| 54 |", "| 55 |")); f["c"][2] = "14"; r = k.poster(t, f); assert r.status_code == 409 and "| 14 |" not in texte()
    f = Formulaire(r.get_data(as_text=True), "grille").corps(); f["h"][3] = "Tout"; assert k.poster(t, f).status_code == 302 and "| 54 | 14 | 67 |" in texte() and "| Tout |" in texte() and "|---|---|---|---|" in texte() and k.lire(f"/p/1/partie/{res}/tableau/1").status_code == k.lire(f"/p/1/partie/{res}/tableau/99").status_code == 404
    # tiré d'un jeu ou d'un calcul : ses données d'abord
    assert k.poster(u, acte="tableau", partie=dis, feuille="", colonne=[0, 1], titre="Tiré").status_code in (302, 400); ac = v("SELECT id FROM donnees WHERE projet=1 AND nom LIKE 'Accord%'"); assert k.poster(f"/p/1/donnees/{ac}", acte="tableau", partie=dis, feuille="", colonne=[0, 1, 2], titre="Tiré").status_code == 302 and k.poster("/p/1/stats/1", quoi="tableau", partie=dis).status_code == 302
    B = A.blocs(v("SELECT texte FROM versions WHERE partie=? ORDER BY n DESC", dis)); ti, ts = (next(i for i, b in enumerate(B) if f"tbl:{x}" in b) + 1 for x in ("d-accord", "stat-1")); ou = f"/p/1/partie/{dis}/tableau/"; assert k.lire(ou + str(ti)).location == f"/p/1/donnees/{ac}/modifier" and k.lire(ou + str(ts)).location == m and lire("/p/1/figures").count("Modifier les données") == 2
    emp = lambda b: hashlib.sha256(b.encode()).hexdigest()[:16]; C_ = A.donnees.cases_md(B[ti].split("\n")[0]); assert k.poster(ou + str(ti), avant=emp(B[ti]), h=C_, o=["0"], c=["x"] * len(C_)).status_code == 409
    f = Formulaire(lire(f"/p/1/donnees/{ac}/modifier"), "grille").corps(); f["c"][2] = "60"; k.poster(f"/p/1/donnees/{ac}/modifier", f); assert "Refaire ce tableau" in lire(f"/p/1/donnees/{ac}") and "ont changé depuis" in A.Markup(lire("/p/1")).unescape()

    # --- une image change, sa clé et sa place restent
    ecrire(texte() + "\n\n![Ma légende](fig:dessin-1)"); im = lambda c: con.execute("SELECT * FROM images WHERE projet=1 AND cle=?", (c,)).fetchone(); v0 = im("dessin-1"); b0 = k.lire("/p/1/figure/dessin-1").data; n = v("SELECT count(*) FROM images"); r = k.poster("/p/1/figures", remplace="dessin-1", um="0,3", image=(io.BytesIO(png("green")), "x.png"), source="/voir/" + "a" * 20 + "?x=1&y=2&w=3&h=4&f=40.0,400.0&dessus=1.2")
    v1 = im("dessin-1"); assert r.location == "/p/1/figures?ajoutee=dessin-1&remplacee=1" and v("SELECT count(*) FROM images") == n and v1["id"] == v0["id"] and v1["um_px"] == .3 and v1["source"].endswith("dessus=1.2") and k.lire("/p/1/figure/dessin-1").data == png("green"); a = v("SELECT id FROM anciens WHERE genre='images'"); assert k.lire(f"/p/1/figure/dessin-1?ancien={a}").data == b0 and "refaite dans Ocularium" in lire("/p/1/figures")
    assert Client("l").lire(f"/p/1/figure/dessin-1?ancien={a}").status_code == 403 and Client("l").lire("/p/1/figure/dessin-1").status_code == 200 and k.lire(f"/p/1/figure/dessin-2?ancien={a}").status_code == 404; k.poster("/p/1/figures", acte="revenir", cle="dessin-1", ancien=a); assert k.lire("/p/1/figure/dessin-1").data == b0 and im("dessin-1")["um_px"] == v0["um_px"]
    k.poster("/p/1/stats/1", quoi="figure", partie=dis); assert k.poster("/p/1/figures", remplace="stat-1", image=(io.BytesIO(png("green")), "x.png")).location.endswith("souci=remplace") and k.poster("/p/1/figures", remplace="rien", image=(io.BytesIO(png("green")), "x.png")).location.endswith("souci=remplace") and k.poster("/p/1/figures", remplace="dessin-1", image=(io.BytesIO(b"non"), "x.png")).location.endswith("souci=image")
    o_ = {f"o{im(c)['id']}": i for i, c in enumerate(("dessin-1", "dessin-2"), 1)}; assert k.poster("/p/1/planche", o_ | dict(cle="pl")).status_code == 302; con.execute("UPDATE images SET quand='2026-01-01T00:00:00' WHERE cle='pl'"); con.commit(); assert "a changé depuis" in lire("/p/1/figures"); n = v("SELECT count(*) FROM images")
    assert k.poster("/p/1/planche", o_ | dict(refaire="pl", colonnes=1)).location == "/p/1/figures?ajoutee=pl&remplacee=1" and v("SELECT count(*) FROM images") == n and json.loads(im("pl")["recette"])["colonnes"] == 1 and "a changé depuis" not in lire("/p/1/figures")

    # vignettes : petites, sur fond blanc, droites, à jour après un remplacement ; illisible ou démesurée, il n'y en a pas et la page tient
    def deposer(x, nom, genre="PNG", **o): b = io.BytesIO(); x.save(b, genre, **o); assert k.poster("/p/1/figures", image=(io.BytesIO(b.getvalue()), nom)).status_code == 302; return v("SELECT cle FROM images ORDER BY id DESC")
    def vig(c, plus=""): r = k.lire(f"/p/1/figure/{c}?vignette=1{plus}"); assert r.status_code == 200 and r.mimetype == "image/jpeg"; return Image.open(io.BytesIO(r.data)).convert("RGB")
    ex = Image.Exif(); ex[274] = 6; pr = lambda a, b: max(abs(i - j) for i, j in zip(a, b)) < 12; grand = deposer(Image.new("RGB", (3000, 1500), "teal"), "g.png"); x = vig(grand); assert x.size == (480, 240) and pr(x.getpixel((9, 9)), (0, 128, 128))
    assert pr(vig(deposer(Image.new("RGBA", (90, 60), (255, 0, 0, 0)), "t.png")).getpixel((5, 5)), (255,) * 3) and vig(deposer(Image.new("RGB", (900, 300), "navy"), "r.jpg", "JPEG", exif=ex)).size == (160, 480) and pr(vig(deposer(Image.new("I;16", (90, 60), 32768), "m.png")).getpixel((5, 5)), (128,) * 3) and pr(vig(deposer(Image.new("P", (90, 60), 0), "p.png")).getpixel((5, 5)), (0, 0, 0))
    h = lire(f"/p/1/figures?ajoutee={grand}"); assert h.count(f"/figure/{grand}?vignette=") == 2 and "dessin-2?vignette=" in h and "?vignette=" in lire("/p/1/planche"); k.poster("/p/1/figures", remplace=grand, image=(io.BytesIO(png("orange")), "x.png")); assert pr(vig(grand).getpixel((5, 5)), (255, 165, 0)) and vig(grand, f"&ancien={v('SELECT max(id) FROM anciens')}").size == (480, 240)
    (d / "figures" / im(grand)["fichier"]).write_bytes(b"\x89PNG\r\n\x1a\nabime"); con.execute("UPDATE images SET largeur=99999, hauteur=99999 WHERE cle='dessin-2'"); con.commit(); assert k.lire(f"/p/1/figure/{grand}?vignette=1").status_code == k.lire("/p/1/figure/dessin-2?vignette=1").status_code == 404 and "dessin-2?vignette=" not in lire("/p/1/figures")

    # Ocularium ne propose de remplacer que ce qu'une région peut remplacer : ni la planche, ni la figure calculée ; et à qui peut écrire
    A.app.config.update(OCULARIUM="http://o", LIAISON="k" * 64); vue = lambda q_: next(p for p in A.app.test_client().get("/liaison", headers={"X-Liaison": "k" * 64, "X-Compte": GENS[q_], "X-Jeton": A.app.config["PORTE"].jeton(A.chercher(GENS[q_]))}).json["projets"] if p["id"] == 1); i_, d_ = vue("i"), vue("d"); A.app.config.update(OCULARIUM="", LIAISON="")
    assert "dessin-1" in i_["figures"] and not {"pl", "stat-1"} & set(i_["figures"]) and im("pl") and im("stat-1") and i_["langue"] == "fr" and i_["peut"] and d_["figures"] == [] and not d_["peut"]

    # --- annoter : Ocularium part de l'image du manuscrit, qui reste tant que ses marques en dépendent ; un calcul et une planche s'annotent en copie
    A.app.config.update(OCULARIUM="http://o", LIAISON="k" * 64); lie = lambda q_, u_, f=None: getattr(A.app.test_client(), "post" if f else "get")(u_, headers={"X-Liaison": "k" * 64, "X-Compte": GENS[q_], "X-Jeton": A.app.config["PORTE"].jeton(A.chercher(GENS[q_]))}, data=f)
    fi = lambda c: im(c)["fichier"]; la = lambda x: (d / "figures" / x).is_file(); f0, p0, s0 = fi("dessin-1"), fi("pl"), fi("stat-1"); h = A.Markup(lire("/p/1/figures")).unescape(); assert all(f'href="http://o/figure/{x}?pour=1&{y}"' in h for x, y in ((f0, "figure=dessin-1"), (p0, "copie=pl"), (s0, "copie=stat-1"))) and "=dessin-2" not in h.replace("figure/dessin-2", "") and "Annoter" not in Client("d").lire("/p/1/figures").get_data(as_text=True)
    O = next(p for p in lie("i", "/liaison").json["projets"] if p["id"] == 1)["originaux"]; assert {f0, p0, s0} < set(O) and O[f0]["nom"] == "dessin-1" and fi("dessin-2") not in O and not any(p["originaux"] for p in lie("d", "/liaison").json["projets"]); assert lie("i", f"/p/1/original/{f0}").data == b0 and [lie(*x).status_code for x in (("d", f"/p/1/original/{f0}"), ("i", "/p/1/original/" + "f" * 24 + ".png"), ("i", "/p/1/original/..%2Fsecret.key"), ("i", "/p/1"))] == [403, 404, 401, 401]
    def annotee(c, couleur, source, **o): r = lie("i", "/p/1/figures", dict(image=(io.BytesIO(png(couleur)), "x.png"), cle=c, source=source) | o); assert r.status_code == 302 and "souci" not in r.location, r.location; return im(re.search(r"ajoutee=([^&]+)", r.location)[1])
    x = annotee("", "gold", f"/figure/{f0}?x=0&y=0&w=9&h=9&dessus=1.2", remplace="dessin-1"); a = v("SELECT id FROM anciens WHERE genre='images' AND fichier=? ORDER BY id DESC", f0); assert x["source"].startswith(f"/figure/{f0}?") and la(f0) and f'href="http://o{x["source"]}&pour=1&figure=dessin-1"' in A.Markup(lire("/p/1/figures")).unescape() and "région d’origine" not in lire("/p/1/figures") and "gardée pour que tes marques" in lire("/p/1/figures")
    k.poster("/p/1/figures", acte="effacer", cle="dessin-1", ancien=a); assert "part de cette image" in A.Markup(lire("/p/1/figures")).unescape() and la(f0) and v("SELECT count(*) FROM anciens WHERE id=?", a); assert annotee("ailleurs", "pink", "/figure/" + "f" * 24 + ".png?x=0&y=0&w=9&h=9")["source"] is None and annotee("faux", "pink", f"/figure/{f0}?x=<b>")["source"] is None
    assert k.poster("/p/1/figures", remplace="dessin-1", image=(io.BytesIO(png("black")), "x.png")).status_code == 302 and im("dessin-1")["source"] is None and la(f0); [k.poster("/p/1/figures", acte="effacer", cle="dessin-1", ancien=y) for y, in con.execute("SELECT id FROM anciens WHERE fichier=?", (f0,)).fetchall()]; assert not la(f0)      # demandé, donc effacé, même si une version précédente en partait
    k.poster("/p/1/figures", acte="revenir", cle="dessin-1", ancien=v("SELECT id FROM anciens WHERE instr(fiche, ?)", f"/figure/{f0}?")); assert fi("dessin-1") == x["fichier"] and im("dessin-1")["source"] is None and f"http://o/figure/{x['fichier']}?pour=1&figure=dessin-1" in A.Markup(lire("/p/1/figures")).unescape()      # l'original n'est plus là : l'image annotée devient le point de départ
    co = annotee("stat-1-annotee", "red", f"/figure/{s0}?x=0&y=0&w=9&h=9&copie=stat-1&dessus=3"); assert "a changé depuis cette copie" not in lire("/p/1/figures"); assert k.poster("/p/1/stats/1", acte="refaire").status_code == 302 and fi("stat-1") != s0 and la(s0) and "a changé depuis cette copie" in lire("/p/1/figures") and not v("SELECT count(*) FROM anciens WHERE fichier=?", s0)
    import sauvegarde; assert ("figures", s0) in sauvegarde.attendus(d / "t.db")[0]; k.poster("/p/1/figures", acte="retirer", cle=co["cle"]); assert not im(co["cle"]) and not la(s0) and not la(co["fichier"]); A.app.config.update(OCULARIUM="", LIAISON=""); assert "Annoter" not in lire("/p/1/figures")

    # --- la sauvegarde emporte l'historique, une copie d'avant la version 11 se vérifie encore ; la thèse fictive remise à neuf n'en garde rien
    import sauvegarde; X = sauvegarde.attendus(d / "t.db")[0]; A_ = {(g_, x) for g_, x in con.execute("SELECT genre, fichier FROM anciens")}; assert {g_ for g_, _ in A_} == {"donnees", "images"} and {("donnees" if g_ == "donnees" else "figures", x) for g_, x in A_} <= X
    c2 = sqlite3.connect(d / "v10.db"); con.backup(c2); c2.execute("DROP TABLE anciens"); c2.commit(); c2.close(); assert sauvegarde.attendus(d / "v10.db")[0] < X; con.execute("UPDATE projets SET demo=1 WHERE id=1"); con.commit(); maquette.semer(con); assert not v("SELECT count(*) FROM anciens")
    return "fichiers, grille, texte, images, historique"


@famille
def exports():
    d, con = monde(fin=True); I = Client("i"); P = dict(con.execute("SELECT titre, id FROM parties WHERE projet=1")); con.execute("UPDATE images SET cle='trame' WHERE projet=1 AND cle='dessin-2'"); con.execute("INSERT INTO images(projet,cle,fichier,largeur,hauteur,quand) VALUES(1,'fine','fine.png',3200,2000,'x')")
    Image.linear_gradient("L").resize((3200, 2000)).convert("RGB").save(d / "figures" / "fine.png")
    retors = "\n\n".join(RETORS[:-1] + ["***Gras et italique*** ensemble, et H~2~O écrit H₂O.", "![Une figure de 3 200 pixels](fig:fine)", "Voir la [@fig:fine] et le [@tbl:retors].", "Fin."]); con.execute("INSERT INTO versions(partie,n,texte,par,quand) VALUES(?,(SELECT max(n)+1 FROM versions WHERE partie=?),?,1,'2026-01-01T00:00:00')", (P["Discussion"],) * 2 + (retors,)); con.commit()
    article = "---\ntitle: \"A small paper\"\nauthor: \"A One, B Two\"\naffiliations: \"Somewhere\"\n---\n\n# Introduction\n\nThe first [@one2020] and the last [@one2020; @two2021]. See [@fig:vue].\n\n![A view.](figures/vue.png){#fig:vue}\n\n# Methods\n\nNothing.\n"
    b = io.BytesIO(zipfile_de({"m/manuscrit.md": article, "m/figures/vue.png": png("teal", (640, 480)), "m/references.json": json.dumps([dict(id=k, title=f"Title {k}", author=[dict(family=k[:-4].title(), given="Ann")], issued={"date-parts": [[int(k[-4:])]]}, DOI=f"10.1/{k}", **{"container-title": "J Test", "volume": "1", "page": "2-3"}) for k in ("one2020", "two2021")])}))
    pid = int(I.poster("/nouveau", genre="article", langue="en", role="interne", titre="", nom="Ann One", fichier=(b, "m.zip")).location.split("/")[-1]); assert I.poster(f"/p/{pid}/ia", A.FORME | dict(police="Arial", taille="11", interligne="2", marge="2", justifie="non", pagination="romain", appel="[1]"), acte="forme").status_code == 302
    vu, pages = {}, {}
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(4) as E: R = {(n, f): E.submit(lambda n=n, f=f: Client("i").lire(f"/p/{n}/export.{f}").data) for n in (1, pid) for f in ("docx", "pdf")}; R = {k: x.result() for k, x in R.items()}
    for n, nom in ((1, "thèse"), (pid, "article")): vu[nom] = {"docx": plan_docx(R[n, "docx"])}; vu[nom]["pdf"], *pages[nom] = plan_pdf(R[n, "pdf"])
    if "--noter" in sys.argv: REFERENCE.write_text(json.dumps(vu, ensure_ascii=False, indent=0) + "\n"); return f"référence refaite : relis « git diff {REFERENCE.name} » avant de la garder"
    vu, ref = json.loads(json.dumps(vu)), json.loads(REFERENCE.read_text()); ecarts = []
    for nom in ref:
        ecarts += [f"{nom}, Word : {l}" for l in difflib.unified_diff(ref[nom]["docx"], vu[nom]["docx"], "avant", "maintenant", lineterm="", n=0)]
        for k, x in ref[nom]["pdf"].items():
            if x != (y := vu[nom]["pdf"][k]): ecarts.append(f"{nom}, PDF, {k} : " + ", ".join(f"{m} {x.get(m, 0)} → {y.get(m, 0)}" for m in x.keys() | y.keys() if x.get(m) != y.get(m)) if isinstance(x, dict) else f"{nom}, PDF, {k} : {x} → {y}")
    assert not ecarts, "\n".join(ecarts) + "\n\nSi ce changement est voulu : python test_solidite.py exports --noter"
    # ce qu'une référence figée ne dit pas : numéros de page qui se suivent, première partie sur un recto, images entières
    numeros, texte = pages["thèse"]; une = numeros.index("1"); assert une % 2 == 0 and not any(numeros[:une]) and numeros[une:] == [str(i) for i in range(1, len(numeros) - une + 1)] and "Introduction" in texte[une], numeros
    romains, _ = pages["article"]; suite = [x for x in romains if x]; assert suite == ["i", "ii", "iii", "iv", "v", "vi", "vii"][:len(suite)] and suite, romains
    return f"{sum(len(x['docx']) for x in vu.values())} lignes de Word, {sum(n for x in vu.values() for n in x['pdf']['mots'].values())} mots de PDF"


if __name__ == "__main__":
    voulues = [a for a in sys.argv[1:] if not a.startswith("--")] or [*FAMILLES]
    if inconnues := set(voulues) - FAMILLES.keys(): sys.exit(f"famille inconnue : {', '.join(inconnues)}")
    if len(voulues) > 1:                        # chacune son processus et sa base
        E = {f: subprocess.Popen([sys.executable, __file__, f, *(a for a in sys.argv[1:] if a.startswith("--"))]) for f in voulues}; sys.exit(max(p.wait() for p in E.values()))
    t = time.time(); print(f"OK, {voulues[0]} : {FAMILLES[voulues[0]]()} ({time.time() - t:.0f} s)")
