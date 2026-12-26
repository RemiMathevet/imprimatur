"""python test_imprimatur.py — base, comptes et réponses de Crossref, de Zotero et du modèle fabriqués ; rien ne sort de la machine."""
import base64, hashlib, http.server, io, json, re, sqlite3, subprocess, sys, tempfile, threading, zipfile
from datetime import date, timedelta
from pathlib import Path

sys.modules["app"] = sys.modules.get("app") or __import__("app")
from PIL import Image
import app as A, ia, importer, maquette, planche, sigles, synchro

d = Path(tempfile.mkdtemp()); auth, base = d / "auth.db", d / "t.db"
c = sqlite3.connect(auth); c.execute("CREATE TABLE users(username, password, salt, role, active)")
c.executemany("INSERT INTO users VALUES(?,?,?,?,1)", [(u, hashlib.sha256(b"sel" + u.encode()).hexdigest(), "sel", r) for u, r in (("chef", "admin"), ("autre", "user"), ("camille", "user"))]); c.commit(); c.close()
A.app.config.update(DB=str(base), AUTH_DB=str(auth), TESTING=True); con = A.ouvrir(base); maquette.semer(con)
un = lambda s, *a: (con.execute(s, a).fetchone() or [None])[0]
P = {t: i for i, t in con.execute("SELECT id, titre FROM parties")}; M = {r: i for i, r in con.execute("SELECT id, role FROM membres")}


def client(compte, role=None):
    k = A.app.test_client(); h = {"Authorization": "Basic " + base64.b64encode(f"{compte}:{compte}".encode()).decode(), "Origin": "http://localhost"}
    if role: k.set_cookie("comme", str(un("SELECT id FROM membres WHERE projet=1 AND role=?", role)))
    k.lire = lambda u: k.get(u, headers=h); k.poster = lambda u, **f: k.post(u, data=f, headers=h); k.entetes = h
    return k


I, D, R = client("chef", "interne"), client("chef", "directeur"), client("chef", "relecteur"); X = client("autre")

# accès : sans compte, compte étranger au projet, POST venu d'un autre site
assert A.app.test_client().get("/").status_code == 401 and X.lire("/p/1").status_code == 404 and X.lire("/p/1/figure/deroule").status_code == 404 and b"villite" not in X.lire("/").data
assert I.post("/p/1/calendrier", data={"acte": "mail"}, headers=I.entetes | {"Origin": "http://ailleurs"}).status_code == 403
for k in (I, D, R):
    for u in ["/", "/p/1", "/p/1/calendrier", "/p/1/figures", "/p/1/references", "/p/1/permis", "/p/1/ia", "/p/1/mails"] + [f"/p/1/partie/{i}" for i in P.values()]: assert k.lire(u).status_code == 200, u

# rôles : le directeur n'écrit pas, l'interne ne valide pas, le relecteur ne valide pas
me, res, dis = P["Matériel et méthodes"], P["Résultats"], P["Discussion"]; rel = un("SELECT id FROM relectures WHERE rendue IS NULL")
assert D.lire(f"/p/1/partie/{me}/ecrire").status_code == 403 and I.lire(f"/p/1/relecture/{rel}").status_code == 403 and R.lire(f"/p/1/relecture/{rel}").status_code == 404
# un commentaire en brouillon reste invisible jusqu'à l'envoi ; un seul mail pour toute la relecture
D.poster(f"/p/1/relecture/{rel}/commenter", bloc=1, texte="Brouillon secret"); D.poster(f"/p/1/relecture/{rel}/commenter", bloc=3, texte="Second")
assert b"Brouillon secret" not in I.lire(f"/p/1/partie/{me}").data; avant = un("SELECT count(*) FROM mails")
D.poster(f"/p/1/relecture/{rel}/rendre", avis="valide"); assert b"Brouillon secret" in I.lire(f"/p/1/partie/{me}").data and un("SELECT count(*) FROM mails") == avant + 1
etat = lambda i: (lambda h: next(e for e in ("validée", "à relire", "à reprendre", "en relecture", "en cours", "à écrire") if f">{e}</span>" in h.split("</h1>")[1][:200]))(I.lire(f"/p/1/partie/{i}").get_data(as_text=True))
assert etat(me) == "validée"
# la validation tombe dès que le texte change ; un enregistrement sur une version dépassée est refusé, texte gardé
t = un("SELECT texte FROM versions WHERE partie=? ORDER BY n DESC", me); I.poster(f"/p/1/partie/{me}/ecrire", base=2, texte=t + "\n\nAjout."); assert etat(me) == "à relire"
r = I.poster(f"/p/1/partie/{me}/ecrire", base=2, texte="Mon texte à moi"); assert r.status_code == 409 and b"Mon texte" in r.data
# correction proposée : acceptée une fois ; refus sans motif ignoré
cid = un("SELECT id FROM commentaires WHERE propose IS NOT NULL AND etat='ouvert'"); assert D.poster(f"/p/1/commentaire/{cid}", acte="accepter").status_code == 403
I.poster(f"/p/1/commentaire/{cid}", acte="accepter"); t = un("SELECT texte FROM versions WHERE partie=? ORDER BY n DESC", res); assert "0,61" in t and "0,71" not in t and I.poster(f"/p/1/commentaire/{cid}", acte="accepter").status_code == 403
cid = un("SELECT id FROM commentaires WHERE etat='ouvert'"); I.poster(f"/p/1/commentaire/{cid}", acte="refuser"); assert un("SELECT etat FROM commentaires WHERE id=?", cid) == "ouvert"
# texte : le HTML saisi est neutralisé
h = I.poster("/p/1/apercu", texte="<script>x</script> [@khong2016] [@rien]", partie=dis).get_data(as_text=True); assert "<script>" not in h and '<sup class="cite">2</sup>' in h and "rien : clé inconnue" in h
assert "<img" not in I.poster("/p/1/apercu", texte="![x](http://127.0.0.1/a.png) ![y][z]\n\n[z]: http://127.0.0.1/b.png", partie=dis).get_data(as_text=True)

# figures et tableaux : numéros dans l'ordre du manuscrit, appels, légende, images
n = A.numeroter(["![a](fig:deux)\n\nTable: t {#tbl:x}\n\n| a |\n|---|", "[@fig:un; @k] ![pas un bloc](fig:non)\n\n![b [@k]](fig:un)"], {"k"}); assert n == {"k": 1, "fig:deux": 1, "tbl:x": 1, "fig:un": 2}, n
h = I.poster("/p/1/apercu", texte="Voir [@fig:deroule].\n\n![Un <b>titre</b>](fig:deroule)\n\n![](fig:absente)", partie=me).get_data(as_text=True)
assert "Voir figure\u00a01" in h and "/p/1/figure/deroule" in h and "<b>titre" not in h and "« absente » absente" in h and "légende à écrire" in h
png = (Path(A.__file__).with_name("static") / "deroule.png").read_bytes()
r = I.poster("/p/1/figures", image=(io.BytesIO(png), "Ma Coupe.png")); assert r.location.endswith("ajoutee=ma-coupe") and I.lire("/p/1/figure/ma-coupe").data == png
assert "souci=image" in I.poster("/p/1/figures", image=(io.BytesIO(b"<svg onload=x>"), "x.png")).location and D.poster("/p/1/figures", acte="retirer", cle="ma-coupe").status_code == 403
assert I.poster("/p/1/figures", acte="retirer", cle="deroule").status_code == 409 and I.poster("/p/1/figures", acte="retirer", cle="ma-coupe").status_code == 302 and I.lire("/p/1/figure/ma-coupe").status_code == 404

# calendrier : la limite un dimanche recule au vendredi ; la date visée après la limite sonne
assert A.ouvre(date(2027, 10, 31)) == date(2027, 10, 29)
lim = un("SELECT limite FROM projets"); vis = un("SELECT visee FROM projets"); I.poster("/p/1/calendrier", acte="dates", limite=lim, visee=(date.fromisoformat(lim) + timedelta(20)).isoformat())
assert "dépasse la date limite" in I.lire("/p/1").get_data(as_text=True); I.poster("/p/1/calendrier", acte="dates", limite=lim, visee=vis); assert I.poster("/p/1/calendrier", acte="dates", limite="x", visee=vis).status_code == 400

# références : une panne n'est jamais « introuvable »
ref = {"title": "Un titre exact", "DOI": "10.1/x", "author": [{"family": "Martin"}], "issued": {"date-parts": [[2020]]}}; ok = {"message": {"title": ["Un titre exact"], "author": [{"family": "Martin"}], "issued": {"date-parts": [[2020]]}}}
ctl = lambda *rep, c=ref: (lambda it: A.controler(c, lambda u: next(it))[0])(iter(rep))
assert ctl((200, ok)) == "concordante" and ctl((429, None)) == ctl((None, None)) == ctl((404, None), (None, None)) == ctl((404, None), (200, {})) == "à vérifier" and ctl((404, None), (404, None)) == "introuvable"
assert ctl((200, {"message": ok["message"] | {"updated-by": [{"type": "retraction"}]}})) == ctl((200, {"message": ok["message"] | {"title": ["RETRACTED: Un titre exact"]}})) == "rétractée"
assert ctl((200, ok), c=ref | {"issued": {"date-parts": [[2019]]}}) == "écart" and A.controler({"title": "x"})[0] == "sans DOI"

assert [A.initiales(x) for x in ("AJ", "J. Richard", "T. Yee", "Marie-Claude", "J.R.")] == ["AJ", "JR", "TY", "MC", "JR"]

# Zotero : reconnaît par DOI, ajoute, met à jour, ne supprime jamais ; la clé ne ressort pas
z = lambda k, doi, ti: {"key": k, "data": {"itemType": "journalArticle"}, "csljson": {"id": "1/" + k, "DOI": doi, "title": ti, "issued": {"date-parts": [[2016]]}, "author": [{"family": "Neuf"}]}}
page = lambda *X: A.zotero_lire({"type": "groups", "id": "1"}, lambda u: (list(X), len(X))); total = un("SELECT count(*) FROM refs")
b = A.zotero_fusion(con, 1, page(z("AAAAAAAA", "10.5858/arpa.2015-0225-CC", "Amsterdam"), z("BBBBBBBB", "", "Un article neuf"), {"key": "N", "data": {"itemType": "note"}, "csljson": {"title": "note"}}))
assert (b["ajoutées"], b["mises à jour"]) == (1, 1) and un("SELECT zkey FROM refs WHERE cle='khong2016'") == "AAAAAAAA" and un("SELECT count(*) FROM refs") == total + 1
b = A.zotero_fusion(con, 1, page(z("AAAAAAAA", "10.5858/arpa.2015-0225-CC", "Amsterdam"))); assert (b["inchangées"], b["absentes de Zotero"]) == (1, 1) and un("SELECT count(*) FROM refs") == total + 1
con.execute("UPDATE projets SET zotero=?", (json.dumps({"type": "groups", "id": "1", "cle": "CLESECRETE", "bilan": {}}),)); con.commit(); assert b"CLESECRETE" not in I.lire("/p/1/references").data

# guide lu par l'IA : citation absente du guide ou valeur absente de la citation = écartée ; les jours sont calculés ici, pas par le modèle
guide = "Au plus tard 4 semaines avant la soutenance, réunir les\npièces suivantes.\n\nInterligne de 1,5. La pagination est en chiffres arabes."
brut = {"delais": [dict(libelle="Pièces", avant_soutenance=True, citation="Au plus tard 4 semaines avant la soutenance, réunir les pièces suivantes."), dict(libelle="Inventé", avant_soutenance=True, citation="Déposer 10 jours avant la soutenance.")],
        "forme": [dict(champ="interligne", valeur="1,5", libelle="i", citation="Interligne de 1,5"), dict(champ="interligne", valeur="2", libelle="i", citation="Interligne de 1,5"), dict(champ="pagination", valeur="arabes", libelle="p", citation="La pagination est en chiffres arabes.")]}
G, ecartees = ia.lire_guide(guide, "", "", lambda *a: brut); assert ecartees == 2 and [(x["champ"], x["valeur"], x["jours"]) for x in G] == [(None, "", 28), ("interligne", "1.5", None), ("pagination", "arabe", None)], G
assert ia.jours("un mois avant") == 30 and ia.jours("15 jours, puis 3 semaines") is None and ia.valide('bla {"delais": [{"libelle": 3}], "forme": [{"champ": "x"}]}') == {"delais": [], "forme": []}

# permis : bouton fermé tant qu'il manque quelque chose, une seule demande ensuite, réservé à l'interne
assert I.poster("/p/1/permis", acte="demander").status_code == 409; maquette.semer(con, fin=True); I, D = client("chef", "interne"), client("chef", "directeur")
assert D.poster("/p/1/permis", acte="demander").status_code == 400
if "disabled" in (h := I.lire("/p/1/permis").get_data(as_text=True)): sys.exit("permis fermé alors que tout est fait : " + " | ".join(x.split("</a>")[0] for x in h.split('class="manque"')[1:]))
assert I.poster("/p/1/permis", acte="demander").status_code == 302 and un("SELECT a FROM mails ORDER BY id DESC") == "Scolarité du 3e cycle" and I.poster("/p/1/permis", acte="demander").status_code == 409

# exports : numéros de page (couverture sans, page 1 au recto), image incluse, dossier lisible hors de l'outil
z = zipfile.ZipFile(io.BytesIO(I.lire("/p/1/export.zip").data)); assert {"manuscrit.md", "references.json", "figures/deroule.png"} <= set(z.namelist()) and "](figures/deroule.png){#fig:deroule}" in z.read("manuscrit.md").decode()
if "--sans-soffice" not in sys.argv:
    z = zipfile.ZipFile(io.BytesIO(I.lire("/p/1/export.docx").data)); x = z.read("word/document.xml").decode(); s = x.split("<w:sectPr>")
    assert len(s) == 3 and "PAGEREF t0" in x and "§" not in x and "Liste des abréviations" in x and "Membres du jury" in x and "footerReference" not in s[1].split("</w:sectPr>")[0] and "oddPage" in s[2] and 'w:start="1"' in s[2] and "PAGE" in z.read("word/footer1.xml").decode() and any(f.startswith("word/media/") for f in z.namelist())
    assert I.lire("/p/1/permis.docx").status_code == 200
    # sommaire et tables : chaque numéro imprimé est bien la page où se trouve la cible
    pdf = d / "t.pdf"; pdf.write_bytes(I.lire("/p/1/export.pdf").data); pages = subprocess.run(["pdftotext", "-layout", pdf, "-"], capture_output=True, text=True).stdout.split("\f"); une = next(i for i, x in enumerate(pages) if "infiltration des villosités" in x); assert une % 2 == 0
    for lib, cible in (("Discussion", "deux pathologistes s'accordent"), ("Accord entre les deux lecteurs", "97 lames"), ("Figure 1. Déroulé", "Méthodes"), ("Tableau 1. Grades", "Lecteur 1")):
        n = next(int(m[1]) for x in pages[:une] for m in [re.search(re.escape(lib) + r".{0,250}?\s{2,}(\d+)$", x, re.M | re.S)] if m); assert cible.lower() in pages[une + n - 1].lower() or lib.split(".")[0] + "." in pages[une + n - 1], (lib, n)

# planche : panneaux côte à côte, aucune image réduite, barre exacte, limite de taille, recette gardée
im = lambda w, h, c: (lambda b: (Image.new("RGB", (w, h), c).save(b, "PNG"), b.getvalue())[1])(io.BytesIO())
o, w, h = planche.composer([(im(400, 300, "red"), 1.), (im(800, 600, "blue"), .5)], 2, "", 100); pl = Image.open(io.BytesIO(o)); assert w >= 1600 and h >= 600 and pl.getpixel((10, 300)) == (255, 0, 0) and pl.getpixel((w - 10, 10)) == (0, 0, 255)
for a, b in ((0, w // 2), (w // 2, w)): assert max(len(r) for y in range(h // 2, h) for r in "".join("n" if pl.getpixel((x, y)) == (0, 0, 0) else " " for x in range(a, b)).split()) in (round(200 * h / 600), round(200 * h / 600) + 1, round(200 * h / 600) - 1)
try: planche.composer([(im(4000, 3000, "red"), None)] * 2, 2, "A", None, 10_000_000); sys.exit("planche trop grande acceptée")
except planche.Trop: pass
ids = {c: i for i, c in con.execute("SELECT id, cle FROM images")}; r = I.poster("/p/1/planche", **{f"o{ids['dessin-1']}": 2, f"o{ids['dessin-2']}": 1}, colonnes=2, lettres="A", barre="100", cle="Ma planche")
assert r.location.endswith("ajoutee=ma-planche") and json.loads(un("SELECT recette FROM images WHERE cle='ma-planche'"))["images"] == ["dessin-2", "dessin-1"] and D.lire("/p/1/planche").status_code == 403 and I.lire("/p/1/planche?refaire=ma-planche").status_code == 200

# sigles : développé avant, après, jamais ; chiffres romains ignorés ; correction de l'interne gardée
S = {x["sigle"]: x for x in sigles.relever(["La coloration hématoxyline-éosine-safran (HES). VEI d'abord, puis villite d'étiologie indéterminée (VEI). Une IRM. Grade II. Clé [@ABC2020]."])}
assert set(S) == {"HES", "VEI", "IRM"} and S["HES"]["sens"] == "hématoxyline-éosine-safran" and not S["HES"]["souci"] and "après" in S["VEI"]["souci"] and "jamais" in S["IRM"]["souci"]
I.poster("/p/1/sigles", s_HES="hématoxyline, éosine et safran"); assert b"osine et safran" in I.lire("/p/1/sigles").data and D.poster("/p/1/sigles", s_HES="x").status_code == 403

# article importé : numéros, figures et tableaux rendus à l'identique ; relancer ne change rien, n'écrase pas une retouche
md = """---\ntitle: "A small paper"\nauthor: "A One, B Two"\n---\n\n# Introduction\n\nThe first [1,2] and the last [1-3] of [0.1, 0.2]. See Table 1 and Figure 1.\n\n**Table 1. The table.**\n\n| a |\n|---|\n| 1 |\n\n<img src="fig1.png" width="60%">\n\n**Figure 1.** The figure.\n\n# References\n\n1. One A, Two B. First title. J Test. 2020;1:2. doi:10.1/a.\n2. One A. Second title. arXiv:2003.10778 [Preprint]. 2020.\n3. Three C, et al. Third title? *J Test.* 2019.\n"""
doc = importer.lire(md, {"fig1": im(20, 20, "red")}, None, A.cle_libre); assert [k for k, _ in doc["refs"]] == ["one2020", "one2020a", "three2019"] and doc["refs"][1][1]["issued"]["date-parts"] == [[2020]] and not doc["alertes"] and doc["langue"] == "en", doc
(d / "art").mkdir(); (d / "art" / "m.md").write_text(md); (d / "art" / "fig1.png").write_bytes(im(20, 20, "red")); (d / "liste.md").write_text("## Papier\n- [x] fait\n- [ ] reste\n## Autre\n- [ ] non\n")
conf = {"membres": [{"nom": "A One", "role": "interne", "compte": "camille chef"}, {"nom": "B Two", "role": "directeur"}], "taches": str(d / "liste.md"), "manuscrits": [{"fichier": str(d / "art" / "m.md"), "sections": ["Papier"]}]}
pid, = synchro.synchro(conf); C = client("camille"); h = C.lire(f"/p/{pid}/export.html").get_data(as_text=True)
assert "first [1,2] and the last [1–3] of [0.1, 0.2]. See Table\u00a01 and Figure\u00a01." in h and "Second title. arXiv" in h and "Annexe" not in h and X.lire(f"/p/{pid}").status_code == 404 and "reste" in C.lire(f"/p/{pid}").get_data(as_text=True) and C.lire(f"/p/{pid}/calendrier").status_code == 404
nv = lambda: un("SELECT count(*) FROM versions v JOIN parties p ON p.id=v.partie WHERE p.projet=?", pid); n = nv(); list(synchro.synchro(conf)); assert nv() == n; (d / "art" / "m.md").write_text(md.replace("The first", "A first")); list(synchro.synchro(conf)); assert nv() == n + 1
pa = un("SELECT id FROM parties WHERE projet=?", pid); C.poster(f"/p/{pid}/partie/{pa}/ecrire", base=2, texte="Ma retouche"); list(synchro.synchro(conf)); assert un("SELECT texte FROM versions WHERE partie=? ORDER BY n DESC", pa) == "Ma retouche"
# le zip exporté se relit, sans perte
z = C.lire(f"/p/{pid}/export.zip").data; doc = importer.lire_zip(I.lire("/p/1/export.zip").data, A.cle_libre); assert [t for t, _ in doc["parties"]] == ["Introduction", "Matériel et méthodes", "Résultats", "Discussion", "Résumé"] and "![Déroulé de l'étude fictive : 120 lames, deux lectures indépendantes, un calcul d'accord.](fig:deroule)" in doc["parties"][1][1] and "[@tbl:accord]" in doc["parties"][2][1] and len(doc["refs"]) == 4
r = X.post("/nouveau", data=dict(genre="article", langue="fr", role="interne", nom="Autre", fichier=(io.BytesIO(z), "m.zip")), headers=X.entetes); neuf = int(r.location.split("/")[-1]); assert X.lire(f"/p/{neuf}").status_code == 200 and C.lire(f"/p/{neuf}").status_code == 404

# gestion : thèse sans limite refusée, accès, archive en lecture seule, réservée à ceux du projet
assert X.poster("/nouveau", genre="these", langue="fr", role="interne", nom="x", titre="t").status_code == 400; r = X.poster("/nouveau", genre="these", langue="fr", role="interne", nom="x", titre="t", limite="2027-10-31"); assert X.lire(r.location).status_code == X.lire(r.location + "/calendrier").status_code == 200
X.poster(f"/p/{neuf}/proprietes", acte="membre", nom="D1", role="directeur", compte="camille"); assert C.lire(f"/p/{neuf}").status_code == 200 and "souci" in X.poster(f"/p/{neuf}/proprietes", acte="membre", nom="D2", role="directeur").location
X.poster(f"/p/{neuf}/proprietes", acte="retirer", membre=un("SELECT id FROM membres WHERE projet=? AND nom='D1'", neuf)); assert C.lire(f"/p/{neuf}").status_code == C.poster(f"/p/{neuf}/archiver").status_code == 404
X.poster(f"/p/{neuf}/archiver"); assert X.poster(f"/p/{neuf}/tache", texte="x").status_code == 403 and f"/p/{neuf}".encode() not in X.lire("/").data and f"/p/{neuf}".encode() in X.lire("/archives").data and X.lire(f"/p/{neuf}/export.html").status_code == 200; X.poster(f"/p/{neuf}/archiver"); assert X.poster(f"/p/{neuf}/tache", texte="x").status_code == 302

# envoi au service : réglé par l'admin seul, dossier dans les racines permises, adresse par PUT, échec dit
rac = d / "partage"; rac.mkdir(); A.app.config["RACINES"] = [str(rac)]; recu = {}
class Depot(http.server.BaseHTTPRequestHandler):
    def do_PUT(s): recu[s.path] = s.rfile.read(int(s.headers["Content-Length"])); s.send_response(201 if s.path.startswith("/ok") else 507); s.end_headers()
    def log_message(*_): pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Depot); threading.Thread(target=srv.serve_forever, daemon=True).start()
assert X.lire("/destinations").status_code == 403; mauvais = [I.poster("/destinations", nom="x", cible=c).status_code for c in ("/etc", str(rac / "../auth"), "http://u:p@h/", str(rac / "absent"))]; assert mauvais == [200] * 4 and not un("SELECT count(*) FROM destinations")
for n_, c in (("dossier", str(rac)), ("adresse", f"http://127.0.0.1:{srv.server_port}/ok/"), ("panne", f"http://127.0.0.1:{srv.server_port}/non")): I.poster("/destinations", nom=n_, cible=c); C.poster(f"/p/{pid}/envoyer", vers=un("SELECT id FROM destinations WHERE nom=?", n_), fmt="html")
assert [e for e, in con.execute("SELECT etat FROM envois ORDER BY id")] == ["déposé", "déposé", "échec (507)"] and len(list(rac.iterdir())) == 1 and b"small paper" in next(v for k, v in recu.items() if k.startswith("/ok/")), recu.keys()

# migration : une base de la première version s'ouvre et garde son contenu
v1 = d / "v1.db"; m = sqlite3.connect(v1); m.executescript(A.SCHEMA); m.execute("INSERT INTO projets(id,titre,type,des,limite,visee) VALUES(7,'ancien','t','d','2027-10-31','2027-05-28')"); m.commit(); m.close(); m = A.ouvrir(v1); assert m.execute("SELECT titre, genre, langue FROM projets").fetchone()[:] == ("ancien", "these", "fr"); m.close()

# démonstration publique : une copie par visiteur, rien ne sort
dd = d / "demo"; (dd / "visites").mkdir(parents=True); m = A.ouvrir(dd / "demo.db"); maquette.semer(m); maquette.guide(m); m.close(); A.app.config.update(DB=str(dd / "demo.db"), VISITES=str(dd / "visites"), MAGOS=None)
V, W = client("chef"), client("chef"); V.lire("/"); W.lire("/"); V.poster("/p/1/proprietes", acte="titre", titre="Titre de V", langue="fr"); assert b"Titre de V" in V.lire("/").data and b"Titre de V" not in W.lire("/").data and len(list((dd / "visites").iterdir())) == 2
assert V.poster("/p/1/references", acte="verifier").status_code == 403 and V.lire("/destinations").status_code == 403 and "rétractée" in V.lire("/p/1/references").get_data(as_text=True) and "Interligne de 1,5" in V.lire("/p/1/ia").get_data(as_text=True)
for u in ("/", "/nouveau", "/archives", "/p/1", "/p/1/figures", "/p/1/planche", "/p/1/sigles", "/p/1/permis", "/p/1/mails", "/p/1/envoyer", "/p/1/proprietes"): assert V.lire(u).status_code == 200, u
print("OK")
