"""python test_imprimatur.py — base, comptes et réponses de Crossref, de Zotero et du modèle fabriqués ; rien ne sort de la machine."""
import hashlib, http.server, io, json, re, sqlite3, subprocess, sys, tempfile, threading, time, zipfile
from datetime import date, timedelta
from pathlib import Path

sys.modules["app"] = sys.modules.get("app") or __import__("app")
from PIL import Image
import app as A, ia, importer, maquette, planche, porte, sigles, synchro

d = Path(tempfile.mkdtemp()); auth, base = d / "auth.db", d / "t.db"
c = sqlite3.connect(auth); c.execute("CREATE TABLE users(username, password, salt, role, active, totp_secret)"); OTP = porte.secret_neuf()
c.executemany("INSERT INTO users VALUES(?,?,?,?,1,?)", [(u, hashlib.sha256(b"sel" + u.encode()).hexdigest(), "sel", r, s) for u, r, s in (("chef", "admin", OTP), ("sanscode", "admin", ""), ("simple", "user", OTP))]); c.commit(); c.close()
A.app.config.update(DB=str(base), AUTH_DB=str(auth), TESTING=True); con = A.ouvrir(base); maquette.semer(con); A.installer()
with con:
    for u in ("autre", "camille", "lecteur"): con.execute("INSERT INTO comptes(cle,nom,mdp,totp,lecture,active) VALUES(?,?,?,?,?,'x')", (u, u.title(), porte.hacher(u), OTP, int(u == "lecteur")))
un = lambda s, *a: (con.execute(s, a).fetchone() or [None])[0]
P = {t: i for i, t in con.execute("SELECT id, titre FROM parties")}; M = {r: i for i, r in con.execute("SELECT id, role FROM membres")}


def client(compte, role=None):
    k = A.app.test_client(); h = {"Origin": "http://localhost", "Accept": "text/html"}
    with k.session_transaction() as s: s.update(c=compte, j=A.app.config["PORTE"].jeton(A.chercher(compte)))
    if role: k.set_cookie("comme", str(un("SELECT id FROM membres WHERE projet=1 AND role=?", role)))
    k.lire = lambda u: k.get(u, headers=h); k.poster = lambda u, **f: k.post(u, data=f, headers=h); k.entetes = h
    return k


I, D, R = client("chef", "interne"), client("chef", "directeur"), client("chef", "relecteur"); X = client("autre")

# accès : sans compte, compte étranger au projet, POST venu d'un autre site
nu = A.app.test_client(); assert nu.get("/").status_code == 401 and nu.get("/p/1", headers={"Accept": "text/html"}).location == "/connexion?suite=/p/1" and nu.post("/p/1/tache", headers={"Origin": "http://localhost"}).status_code == 401
# la thèse fictive se lit avec tout compte, sans rien pouvoir y faire
assert X.lire("/p/1").status_code == 200 and X.poster("/p/1/tache", texte="x").status_code == X.poster(f"/p/1/partie/{un('SELECT id FROM parties')}/relecture").status_code == X.lire("/comptes").status_code == 403 and "Commencer une relecture" not in X.lire(f"/p/1/partie/{un('SELECT id FROM parties')}").get_data(as_text=True)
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
# deux articles de même titre et de même année, aux DOI différents, ne s'échangent pas : le DOI d'abord, parmi toutes
for k_, doi_ in (("reply1", "10.1/un"), ("reply2", "10.1/deux")): con.execute("INSERT INTO refs(projet,cle,csl) VALUES(1,?,?)", (k_, json.dumps({k__: v for k__, v in z("x", doi_, "Reply")["csljson"].items() if k__ != "id"})))
con.commit(); A.zotero_fusion(con, 1, page(z("AAAAAAAA", "10.5858/arpa.2015-0225-CC", "Amsterdam"), z("RRRRRRR2", "10.1/deux", "Reply"), z("RRRRRRR1", "10.1/un", "Reply")))
assert [un("SELECT zkey FROM refs WHERE cle=?", k_) for k_ in ("reply1", "reply2")] == ["RRRRRRR1", "RRRRRRR2"] and "10.1/un" in un("SELECT csl FROM refs WHERE cle='reply1'"); con.execute("DELETE FROM refs WHERE cle LIKE 'reply%'"); con.commit()
con.execute("UPDATE projets SET zotero=?", (json.dumps({"type": "groups", "id": "1", "cle": "CLESECRETE", "bilan": {}}),)); con.commit(); assert b"CLESECRETE" not in I.lire("/p/1/references").data

# guide lu par l'IA : citation absente du guide ou valeur absente de la citation = écartée ; les jours sont calculés ici, pas par le modèle
guide = "Au plus tard 4 semaines avant la soutenance, réunir les\npièces suivantes.\n\nInterligne de 1,5. La pagination est en chiffres arabes."
brut = {"delais": [dict(libelle="Pièces", avant_soutenance=True, citation="Au plus tard 4 semaines avant la soutenance, réunir les pièces suivantes."), dict(libelle="Inventé", avant_soutenance=True, citation="Déposer 10 jours avant la soutenance.")],
        "forme": [dict(champ="interligne", valeur="1,5", libelle="i", citation="Interligne de 1,5"), dict(champ="interligne", valeur="2", libelle="i", citation="Interligne de 1,5"), dict(champ="pagination", valeur="arabes", libelle="p", citation="La pagination est en chiffres arabes.")]}
G, ecartees = ia.lire_guide(guide, None, lambda *a: brut); assert ecartees == 2 and [(x["champ"], x["valeur"], x["jours"]) for x in G] == [(None, "", 28), ("interligne", "1.5", None), ("pagination", "arabe", None)], G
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

# connexion : mot de passe ET code, code à usage unique, appareil reconnu, essais limités, comptes sans TOTP refusés
def entrer(k, i, m, c="", **h): return k.post("/connexion", data=dict(identifiant=i, mdp=m, code=c, suite="/p/1"), headers={"Origin": "http://localhost", "CF-Connecting-IP": h.get("ip", "1.1.1.1")})
code = lambda s, d=0: porte.code_totp(s, int(time.time() // 30) + d); k = A.app.test_client()
assert entrer(k, "chef", "chef").status_code == entrer(k, "chef", "chef", "000000" if code(OTP) != "000000" else "000001").status_code == entrer(k, "chef", "faux", code(OTP)).status_code == 401 and k.get("/").status_code == 401
bonc = code(OTP); r = entrer(k, "chef", "chef", bonc); assert r.status_code == 303 and r.location == "/p/1" and k.get("/").status_code == 200 and entrer(A.app.test_client(), "chef", "chef", bonc).status_code == 401
k.post("/deconnexion", headers={"Origin": "http://localhost"}); assert k.get("/").status_code == 401 and entrer(k, "chef", "chef").status_code == 303      # même appareil : pas de code
assert entrer(A.app.test_client(), "sanscode", "sanscode", ip="2").status_code == entrer(A.app.test_client(), "simple", "simple", code(OTP), ip="2").status_code == 401
z = A.app.test_client(); assert [entrer(z, "camille", "non", ip="3").status_code for _ in range(6)] == [401] * 5 + [429] and entrer(z, "camille", "camille", code(OTP), ip="3").status_code == 429
for mauvais in ("//ailleurs", "https://ailleurs", "/\\ailleurs", "/\t/ailleurs", "/ /ailleurs", "/\n/ailleurs"): assert porte.Porte and k.post("/connexion", data=dict(identifiant="chef", mdp="chef", suite=mauvais), headers={"Origin": "http://localhost", "CF-Connecting-IP": "4"}).location == "/"
# compte créé par lien : usage unique, codes de secours, coupure immédiate ; compte partagé en lecture seule
lien = lambda h: re.search(r"/invitation/[\w-]+", h)[0]; chemin = lien(I.poster("/comptes", acte="creer", nom="Zoé Essai", genre="personnel").get_data(as_text=True)); n = A.app.test_client(); h = n.get(chemin).get_data(as_text=True); sec = re.search(r"secret=(\w+)", h)[1]
act = lambda k, u, **f: k.post(u, data=f, headers={"Origin": "http://localhost", "CF-Connecting-IP": "5"}); mdp = "phrase assez longue"
assert act(n, chemin, mail="zoe@exemple.fr", mdp="court", encore="court", code=code(sec)).status_code == act(n, chemin, mail="zoe@exemple.fr", mdp=mdp, encore=mdp, code="abc").status_code == 400
r = act(n, chemin, mail="Zoe@exemple.fr", mdp=mdp, encore=mdp, code=code(sec)); codes = re.findall(r"[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}", r.get_data(as_text=True)); assert r.status_code == 200 and len(codes) == 8 and n.get("/").status_code == 200 and n.get("/comptes").status_code == 403 and A.app.test_client().get(chemin).status_code == 404
w = A.app.test_client(); assert entrer(w, "zoe@exemple.fr", mdp, codes[0], ip="6").status_code == 303 and entrer(A.app.test_client(), "zoe-essai", mdp, codes[0], ip="6").status_code == 401 and codes[1] not in json.dumps(un("SELECT secours FROM comptes WHERE cle='zoe-essai'"))
I.poster("/comptes", acte="actif", id=un("SELECT id FROM comptes WHERE cle='zoe-essai'")); assert w.get("/").status_code == n.get("/").status_code == 401
chemin = lien(I.poster("/comptes", acte="creer", nom="Interne", genre="partage").get_data(as_text=True)); s_ = A.app.test_client(); act(s_, chemin, mdp=mdp, encore=mdp); assert s_.get("/p/1").status_code == 200 and act(s_, "/nouveau", nom="x").status_code == 403 and entrer(A.app.test_client(), "interne", mdp, ip="7").status_code == 303
# lecteur d'un vrai manuscrit : il lit, n'écrit rien, même avec un compte personnel
C.poster(f"/p/{pid}/proprietes", acte="membre", nom="Lec", role="lecteur", compte="autre"); assert X.lire(f"/p/{pid}").status_code == 200 and "reste" not in X.lire(f"/p/{pid}").get_data(as_text=True) and X.poster(f"/p/{pid}/partie/{pa}/relecture").status_code == 403
# manuscrit neuf : toutes ses pages s'ouvrent, quel que soit le genre et le rôle de qui le crée
for ge in ("these", "article"):
    for ro in ("interne", "directeur"):
        n_ = re.search(r"\d+", C.poster("/nouveau", genre=ge, langue="fr", role=ro, titre="Neuf", nom="C", limite="2030-10-31").location)[0]; p_ = str(un("SELECT id FROM parties WHERE projet=?", n_))
        for x in A.app.url_map.iter_rules():
            if "GET" in x.methods and "<int:pid>" in x.rule and not re.search(r"<(?!int:pid|int:paid)|docx", x.rule): assert C.lire(x.rule.replace("<int:pid>", n_).replace("<int:paid>", p_)).status_code in ((200, 404) if ro == "interne" else (200, 403, 404)), (ge, ro, x.rule)
        assert ("Personne n’écrit encore" in C.lire(f"/p/{n_}").get_data(as_text=True)) == (ro == "directeur") and (ge == "article" or C.poster(f"/p/{n_}/calendrier", acte="mail").status_code == 302)
# sigles proposés : liste courante et autres manuscrits, sans rien appliquer
con.execute("INSERT INTO versions(partie,n,texte,quand,note) VALUES((SELECT id FROM parties WHERE projet=1 AND titre='Discussion'),90,'Une IHC et une VEI.','2026-01-01','')"); con.commit(); h = I.lire("/p/1/sigles").get_data(as_text=True); assert "immunohistochimie</button>" in h and "immunohistochimie" not in I.lire("/p/1/export.html").get_data(as_text=True)

# consignes tapées à la main, même très courtes
assert ia.morceaux("Arial 11") == ["Arial 11"] and ia.morceaux("  ") == [] and [(r["champ"], r["valeur"]) for r in ia.lire_guide("Arial taille 11", None, lambda *_: {"delais": [], "forme": [dict(champ="police", valeur="Arial", libelle="", citation="Arial"), dict(champ="taille", valeur="11", libelle="", citation="taille 11"), dict(champ="marge", valeur="3", libelle="", citation="taille 11")]})[0]] == [("police", "Arial"), ("taille", "11")]

# données : tableaux lus et figés, nominatif refusé, rien d'ouvert hors des dossiers déclarés, tableau du manuscrit tiré et surveillé
import donnees as DN, openpyxl
def xl(**F):
    w = openpyxl.Workbook(); w.remove(w.active)
    for k, L in F.items(): f = w.create_sheet(k); [f.append(l) for l in L]; f.sheet_state = "hidden" if k == "cachee" else "visible"
    o = io.BytesIO(); w.save(o); return o.getvalue()
def refuse(o, n):
    try: DN.sain(o, n)
    except DN.Refus as e: return str(e)
assert DN.lire("a;b\n1;é\n".encode("cp1252"), "x.csv") == {"": (["a", "b"], [["1", "é"]])} and DN.lire(xl(f=[["a", "n"], ["x", 3.0]]), "x.xlsx") == {"f": (["a", "n"], [["x", "3"]])} and DN.lire(b'[{"a":1},{"b":[2]}]', "x.json")[""][1] == [["1", ""], ["", "[2]"]]
for c in ("Nom", "PRÉNOM", "Date de naissance", "n° de cas", "IPP", "nom_patiente", "E-mail", "Numéro de sécurité sociale", "birth_date", "last name"): assert "nominatives" in (refuse(f"{c},x\nv,1\n".encode(), "x.csv") or ""), c
for c in ("lame", "gene name", "nombre", "grade", "nom du gène", "case_control", "age", "terme"): assert refuse(f"{c},x\nv,1\n".encode(), "x.csv") is None, c
assert refuse(b"id,x\n24P01234,1\n24P01235,2\n", "x.csv") and refuse(b"id,x\nGTEX-1117F-0003,1\nENSG00000139618,2\n", "x.csv") is None and refuse(xl(f=[["a"], [1]], cachee=[["Nom"], ["x"]]), "x.xlsx") and refuse(b'{"p":[{"prenom":"x"}]}', "x.json") and refuse(b"PK", "x.xlsx") == "Fichier illisible (BadZipFile)."
u = f"/p/{pid}/donnees"; vus = lambda: un("SELECT count(*) FROM donnees WHERE projet=?", pid)
def ajoute(k, **f): return k.poster(u, **({"nature": "brute"} | f))
assert ajoute(X, nom="x", origine="chemin", lieu="/x").status_code == 403 and X.lire(u).status_code == 200
r = ajoute(C, nom="Grades", origine="fichier", fichier=(io.BytesIO(b"lame;grade\n1;bas\n2;haut\n"), "../g.csv")); assert r.status_code == 302 and un("SELECT lieu FROM donnees WHERE nom='Grades'") == "g.csv"
for f in (dict(fichier=(io.BytesIO(b"Nom;x\na;1\n"), "n.csv")), dict(fichier=(io.BytesIO(b"x"), "n.sav")), {}): assert ajoute(C, nom="Non", origine="fichier", **f).status_code == 400 and vus() == 1
d1 = un("SELECT id FROM donnees WHERE nom='Grades'"); L_ = {f.name for f in A.Path(base).with_name("donnees").iterdir()}; assert un("SELECT copie FROM donnees WHERE id=?", d1) in L_ and C.lire(f"{u}/{d1}/fichier").data == b"lame;grade\n1;bas\n2;haut\n" and X.lire(f"{u}/{d1}/fichier").status_code == X.lire(f"{u}/{d1}").status_code == 403
# chemins : seulement dans un dossier déclaré par l'administrateur, lui-même dans une racine du lancement
ouvert, ferme = d / "ouvert", d / "ferme"; [x.mkdir() for x in (ouvert, ferme)]; (ouvert / "a.csv").write_text("a,b\n1,2\n"); (ferme / "s.csv").write_text("secret,b\n1,2\n"); (ouvert / "lien.csv").symlink_to(ferme / "s.csv"); (ouvert / "nom.csv").write_text("Nom,b\nx,2\n"); (ouvert / ".cle").write_text("x")
A.app.config["RACINES_DONNEES"] = [str(ouvert)]; assert I.poster("/destinations", nom="f", cible=str(ferme), sens="lecture").status_code == 200 and not un("SELECT count(*) FROM destinations WHERE nom='f'") and I.poster("/destinations", nom="o", cible=str(ouvert), sens="lecture").status_code == 302
for n_, l_ in (("ok", ouvert / "a.csv"), ("lien", ouvert / "lien.csv"), ("dehors", ferme / "s.csv"), ("remonte", f"{ouvert}/../ferme/s.csv"), ("cache", ouvert / ".cle")): assert ajoute(C, nom=n_, origine="chemin", lieu=str(l_)).status_code == 302
etats = {r[0]: (r[1], r[2], r[3]) for r in con.execute("SELECT nom, etat, sha, id FROM donnees WHERE projet=?", (pid,))}; assert etats["ok"][0] == "lu" and all(etats[n_][:2] == ("noté sans être ouvert", None) for n_ in ("lien", "dehors", "remonte", "cache")) and all("secret" not in C.lire(f"{u}/{etats[n_][2]}").get_data(as_text=True) for n_ in ("lien", "dehors", "remonte"))
assert ajoute(C, nom="n", origine="chemin", lieu=str(ouvert / "nom.csv")).status_code == ajoute(C, nom="n", origine="chemin", lieu="/x/24P01234.svs").status_code == ajoute(C, nom="n", origine="adresse", lieu="http://a:b@c/x").status_code == 400
# nominatif : le chemin seul, jamais ouvert même dans un dossier déclaré, caché aux autres, absent des exports
ajoute(C, nom="Patientes", origine="nominatif", lieu=str(ouvert / "nom.csv")); dn = un("SELECT id FROM donnees WHERE nom='Patientes'"); assert un("SELECT etat FROM donnees WHERE id=?", dn) == "jamais ouvert" and un("SELECT sha FROM donnees WHERE id=?", dn) is None
assert "nom.csv" in C.lire(f"{u}/{dn}").get_data(as_text=True) and C.lire(f"{u}/{dn}/fichier").status_code == 404 and "Vérifier" not in C.lire(f"{u}/{dn}").get_data(as_text=True)
z = zipfile.ZipFile(io.BytesIO(C.lire(f"/p/{pid}/export.zip").data)); m_ = z.read("donnees/MANIFEST.tsv").decode(); assert str(d) not in m_ and "nom.csv" not in m_ and "non diffusées" in m_ and {re.sub(r"^donnees/\d+_", "", n_) for n_ in z.namelist() if re.match(r"donnees/\d", n_)} == {x for x, in con.execute("SELECT lieu FROM donnees WHERE projet=? AND nature='traitée' AND origine='fichier'", (pid,))} and m_.count("dans cette archive") == sum(n_.startswith("donnees/") for n_ in z.namelist()) - 1 and len({l.count("\t") for l in m_.splitlines()}) == 1
# adresses : seulement sous l'adresse déclarée, sans redirection
assert DN.adresse_permise("http://h:1/a/x.csv", ["http://h:1/a"]) and not any(DN.adresse_permise(x, ["http://h:1/a"]) for x in ("http://h:1/ab", "http://h:2/a/x", "https://h:1/a/x", "http://h:1/a/../b", "http://h:1/a/%2e%2e/b", "http://u@h:1/a/x", "file:///a"))
class Web(http.server.BaseHTTPRequestHandler):
    def do_GET(s): s.send_response(302 if "saut" in s.path else 200); s.send_header("Location", "/a/x.csv"); s.end_headers(); s.wfile.write(b"a,b\n1,2\n")
    def log_message(*_): pass
w = http.server.HTTPServer(("127.0.0.1", 0), Web); threading.Thread(target=w.serve_forever, daemon=True).start(); wb = f"http://127.0.0.1:{w.server_port}/a"; ajoute(C, nom="avant", origine="adresse", lieu=wb + "/x.csv"); assert un("SELECT etat FROM donnees WHERE nom='avant'") == "noté sans être ouvert"
I.poster("/destinations", nom="w", cible=wb, sens="lecture"); assert ajoute(C, nom="web", origine="adresse", lieu=wb + "/x.csv").status_code == 302 and un("SELECT etat FROM donnees WHERE nom='web'") == "lu" and ajoute(C, nom="saut", origine="adresse", lieu=wb + "/saut.csv").status_code == 400; w.shutdown()
# tableau : ajouté au texte, signalé quand les données changent, refait sur demande
ok = etats["ok"][2]; assert C.poster(f"{u}/{ok}", acte="tableau", partie=pa, feuille="", colonne=["0", "1"], titre="Un {titre}").status_code == 302; T_ = lambda: un("SELECT texte FROM versions WHERE partie=? ORDER BY n DESC LIMIT 1", pa); assert T_().endswith("Table: Un titre {#tbl:d-ok}\n\n| a | b |\n| --- | --- |\n| 1 | 2 |") and "ont changé" not in C.lire(f"/p/{pid}").get_data(as_text=True)
(ouvert / "a.csv").write_text("a,b\n1,9\n"); C.poster(f"{u}/{ok}", acte="verifier"); assert un("SELECT etat FROM donnees WHERE id=?", ok) == "changé" and C.poster(f"{u}/{ok}", acte="tableau", partie=pa, feuille="", colonne="0", titre="x").status_code == 400
C.poster(f"{u}/{ok}", acte="adopter"); assert "ont changé" in C.lire(f"/p/{pid}").get_data(as_text=True); C.poster(f"{u}/{ok}", acte="refaire", tirage=un("SELECT id FROM tirages WHERE donnee=?", ok)); assert T_().endswith("| 1 | 9 |") and "ont changé" not in C.lire(f"/p/{pid}").get_data(as_text=True) and C.poster(f"{u}/{ok}", acte="retirer").status_code == 400
cp = A.Path(base).with_name("donnees") / un("SELECT copie FROM donnees WHERE id=?", d1); assert cp.exists() and C.poster(f"{u}/{d1}", acte="retirer").status_code == 302 and not cp.exists() and C.lire(f"{u}/{d1}").status_code == 404
# les 120 lames fictives donnent bien le kappa du tableau
g_ = [l.split(";")[1:] for l in next(f for f in A.Path(base).with_name("donnees").glob("*.csv") if f.read_text().startswith("lame;lecteur_1")).read_text().split()[1:]]; po = sum(a == b for a, b in g_) / 120; p1, p2 = (sum(x[i] == "bas" for x in g_) / 120 for i in (0, 1)); pe = p1 * p2 + (1 - p1) * (1 - p2); assert len(g_) == 120 and round((po - pe) / (1 - pe), 2) == .61

# Ocularium : une seule connexion, données vues en direct selon le rôle, figure reçue avec sa région d'origine
img = io.BytesIO(); Image.new("RGB", (40, 30), "red").save(img, "PNG"); img = img.getvalue(); (ouvert / "lame").mkdir(); (ouvert / "lame" / "a.png").write_bytes(img)
ajoute(C, nom="Lames", origine="chemin", lieu=str(ouvert / "lame")); assert ajoute(C, nom="Photo", origine="fichier", fichier=(io.BytesIO(img), "p.png")).status_code == 302 and ajoute(C, nom="Faux", origine="fichier", fichier=(io.BytesIO(b"x"), "p.png")).status_code == 400 and C.lire(f"{u}/{un("SELECT id FROM donnees WHERE nom='Photo'")}").status_code == 200
assert "Ocularium" not in C.lire(u).get_data(as_text=True) and C.lire("/passe?etat=" + "a" * 32).status_code == C.lire("/liaison").status_code == A.app.test_client().get("/sortie?billet=x").status_code == 404      # non relié : rien n'existe
A.app.config.update(OCULARIUM="http://ocu", LIAISON="k" * 64); A.app.config["PORTE"].apres = "http://ocu/sortie"; J_ = lambda c_: A.app.config["PORTE"].jeton(A.chercher(c_)); N_ = A.app.test_client()
def liee(c_, chemin="/liaison", cle="k" * 64, jeton=None, methode="get", **k): return getattr(N_, methode)(chemin, headers={"X-Liaison": cle, "X-Compte": c_, "X-Jeton": jeton or J_(c_)} | k.pop("h", {}), **k)
vues = lambda c_: {p["id"]: (p["peut"], {x["nom"]: x["chemin"] for x in p["donnees"]}) for p in liee(c_).json["projets"]}; v = vues("camille")[pid]; assert v[0] and set(v[1]) == {"Lames", "Photo"} and v[1]["Lames"] == str((ouvert / "lame").resolve()) and "nom.csv" not in liee("camille").get_data(as_text=True)
assert vues("autre")[pid] == (False, {}) and vues("lecteur") == {k_: (False, {}) for k_ in vues("lecteur")} and liee("lecteur").json["lecture"] and 3 in vues("autre") and 3 not in vues("camille") and vues("chef")[1][0]
assert [liee("camille", **k).status_code for k in (dict(cle="z"), dict(cle="é"), dict(jeton="z"), dict(h={"CF-Connecting-IP": "1.1.1.1"}))] == [401] * 4 and liee("inconnu", jeton="x").status_code == 401 and liee("camille", f"/p/{pid}").status_code == 401 and C.lire("/liaison").status_code == 404
f_ = lambda c_, s, **k: liee(c_, f"/p/{pid}/figures", methode="post", data={"image": (io.BytesIO(img), "r.png"), "cle": "cadre", "um": "0.5", "source": s}, **k); so = "/voir/" + "a" * 20 + "?x=1&y=2&w=3&h=4"; r = f_("camille", so); assert r.location == f"/p/{pid}/figures?ajoutee=cadre" and tuple(con.execute("SELECT um_px, source FROM images WHERE cle='cadre'").fetchone()) == (.5, so) and f'href="http://ocu{so.replace("&", "&amp;")}"' in C.lire(f"/p/{pid}/figures").get_data(as_text=True)
f_("camille", "//mal.fr"); assert un("SELECT source FROM images WHERE cle='cadre-2'") is None and [f_(c_, so).status_code for c_ in ("autre", "lecteur")] == [403, 403] and liee("camille", "/p/3/figures", methode="post", data={}).status_code == 404 and f_("camille", so, cle="z").status_code == 401
r = C.lire("/passe?etat=" + "a" * 32); assert r.location.startswith("http://ocu/entrer?billet=") and C.lire("/passe?etat=http://x").status_code == 404 and N_.get("/passe?etat=" + "a" * 32, headers={"Accept": "text/html"}).location.startswith("/connexion?suite=/passe") and "form-action 'self' http://ocu" in r.headers["Content-Security-Policy"]
with A.app.test_request_context(): b_ = {x: A.signe(s_).dumps(x) for x, s_ in (("camille", "sortie"), ("autre", "sortie"), ("chef", "passe"))}
Z = client("camille"); assert Z.lire("/sortie?billet=" + b_["chef"]).status_code == 404 and Z.lire("/sortie?billet=" + b_["autre"]).status_code == 302 and Z.get("/").status_code == 200 and Z.lire("/sortie?billet=" + b_["camille"]).location == "/connexion" and Z.get("/").status_code == 401 and client("camille").poster("/deconnexion").location == "http://ocu/sortie"
maquette.semer(con); A.app.config.update(OCULARIUM="", LIAISON=""); A.app.config["PORTE"].apres = "/connexion"

# emporter et reprendre : le Word modifié ailleurs revient partie par partie, l'intact au caractère près
import retour
maquette.semer(con); P = {t: i for i, t in con.execute("SELECT id, titre FROM parties WHERE projet=1")}; I, D, R = client("chef", "interne"), client("chef", "directeur"), client("chef", "relecteur"); der = lambda t: tuple(con.execute("SELECT n, texte, note FROM versions WHERE partie=? ORDER BY n DESC", (P[t],)).fetchone())
z = zipfile.ZipFile(io.BytesIO(C.lire(f"/p/{pid}/export.zip").data)); m_ = z.read("LISEZMOI.txt").decode(); assert "Restées au service" in m_ and not [n for n in z.namelist() if n.startswith("donnees/") and any(f"/{i}_" in n for i, in con.execute("SELECT id FROM donnees WHERE nature='brute'"))] and str(d) not in m_ and client("lecteur").lire("/p/1/export.zip").status_code == 403
zo = I.lire("/p/1/export.zip").data; z = zipfile.ZipFile(io.BytesIO(zo)); dep = lambda k, n, o: k.post("/p/1/retour", data={"acte": "lire", "fichier": (io.BytesIO(o), n)}, headers=k.entetes)
def rezip(o, **ch):
    b = io.BytesIO(); s_ = zipfile.ZipFile(io.BytesIO(o)); ch = {k.replace("__", "/"): v for k, v in ch.items()}
    with zipfile.ZipFile(b, "w") as t_:
        for n in s_.namelist():
            if n not in ch: t_.writestr(n, s_.read(n))
        for n, v in ch.items(): t_.writestr(n, v)
    return b.getvalue()
assert D.lire("/p/1/retour").status_code == 403 and dep(I, "a.pdf", b"%PDF").status_code == 400 and dep(I, "a.docx", b"PK rien").status_code == 400 and dep(I, "a.docx", rezip(zo, **{"word/document.xml": b'<!DOCTYPE x [<!ENTITY a "b">]><x/>'})).status_code == 400
if "--sans-soffice" not in sys.argv:
    w = z.read("manuscrit.docx"); assert "pas changé" in dep(I, "m.docx", w).get_data(as_text=True) and "pas changé" in dep(I, "m.zip", zo).get_data(as_text=True)
    x = zipfile.ZipFile(io.BytesIO(w)).read("word/document.xml").decode(); W_ = lambda s: f"<w:r w:rsidR='00A1'><w:rPr><w:lang w:val='fr-FR'/></w:rPr><w:t xml:space='preserve'>{s}</w:t></w:r>"
    # comme Word l'écrit : morceaux coupés, ajout et suppression suivis, gras, exposant, liste et tableau retouchés, paragraphe ajouté
    lig = [m[0] for m in re.finditer(r"<w:p>(?:(?!</w:p>).)*</w:p>", x)]; intro = next(l for l in lig if "infiltration" in l); cel = next(m[0] for m in re.finditer(r"<w:t[^>]*>54</w:t>", x))
    neuf_ = "<w:p>" + W_("Une phrase ") + "<w:proofErr w:type='spellStart'/><w:ins w:id='1' w:author='B'>" + W_("ajoutée [@khong2016], p") + "</w:ins><w:del w:id='2' w:author='B'><w:r><w:delText>SUPPRIMÉ</w:delText></w:r></w:del>" + "<w:r><w:rPr><w:b/></w:rPr><w:t>gr</w:t></w:r><w:r><w:rPr><w:b/><w:i w:val='0'/></w:rPr><w:t xml:space='preserve'>as </w:t></w:r><w:r><w:t>10</w:t></w:r><w:r><w:rPr><w:vertAlign w:val='superscript'/></w:rPr><w:t>-3</w:t></w:r>" + W_(" a*b") + "</w:p>"
    x2 = x.replace(intro, neuf_ + intro, 1).replace(cel, "<w:t>55</w:t>", 1); r = dep(I, "m.docx", rezip(w, **{"word/document.xml": x2.encode()})); h = r.get_data(as_text=True); assert h.count('type="checkbox" name="partie') == 2 and "suppressions appliquées" in h and "SUPPRIM" not in h, re.findall("<h2>.*", h)
    n0, t0, _ = der("Introduction"); rid = re.search(r'name="retour" value="(\d+)"', h)[1]; choix = dict(re.findall(r'name="(partie\d+)" value="(\d+)" checked', h)); assert set(choix) == {f"partie{P['Introduction']}", f"partie{P['Résultats']}"}
    r = I.poster("/p/1/retour", acte="reprendre", retour=rid, **choix); n1, t1, note = der("Introduction"); assert n1 == n0 + 1 and note == "Reprise de « m.docx »" and t1.replace("Une phrase ajoutée [@khong2016], p**gras** 10⁻³ a\\*b\n\n", "") == t0 and "ce qui change" in I.lire(r.location).get_data(as_text=True), t1[:300]
    t2 = der("Résultats")[1]; assert "| 55 |" in t2 and "{#tbl:" in t2 and I.poster("/p/1/retour", acte="reprendre", retour=rid, **choix).location == "/p/1/retour" and der("Introduction")[0] == n1      # un fichier ne se reprend qu'une fois
    # la partie a changé ici depuis l'export : signalée, pas cochée d'office
    h = dep(I, "m.docx", rezip(w, **{"word/document.xml": x.replace(intro, neuf_ + intro, 1).encode()})).get_data(as_text=True); assert "pas changé" in h
    h = dep(I, "m.docx", rezip(w, **{"word/document.xml": x.replace(intro, intro + neuf_, 1).encode()})).get_data(as_text=True); assert "a aussi changé ici" in h and not re.search(r'name="partie\d+" value="\d+" checked', h)
    # image collée dans Word, avec sa légende
    img2 = im(30, 20, "green"); dr = "<w:p><w:r><w:drawing><a:blip xmlns:a='http://schemas.openxmlformats.org/drawingml/2006/main' xmlns:r='http://schemas.openxmlformats.org/officeDocument/2006/relationships' r:embed='rId900'/></w:drawing></w:r></w:p><w:p><w:pPr><w:pStyle w:val='Caption'/></w:pPr>" + W_("Figure 7. Une plage verte") + "</w:p>"
    rel = zipfile.ZipFile(io.BytesIO(w)).read("word/_rels/document.xml.rels").decode().replace("</Relationships>", "<Relationship Id='rId900' Type='image' Target='media/vert.png'/></Relationships>"); dis_ = next(l for l in lig if "désaccords se concentrent" in l)
    h = dep(I, "m.docx", rezip(w, **{"word/document.xml": x.replace(dis_, dis_ + dr, 1).encode(), "word/_rels/document.xml.rels": rel.encode(), "word/media/vert.png": img2})).get_data(as_text=True); assert "1 image nouvelle sera rangée" in h, h[-1500:]
    I.poster("/p/1/retour", acte="reprendre", retour=re.search(r'name="retour" value="(\d+)"', h)[1], **dict(re.findall(r'name="(partie\d+)" value="(\d+)" checked', h))); t_ = der("Discussion")[1]; k_ = (re.search(r"!\[Une plage verte\]\(fig:([\w-]+)\)", t_) or sys.exit("image collée absente"))[1]; assert I.lire(f"/p/1/figure/{k_}").data == img2
# le Markdown et les données : zip recompressé avec un étage de plus, donnée traitée changée, nouvelle, nominative
maquette.semer(con); P = {t: i for i, t in con.execute("SELECT id, titre FROM parties WHERE projet=1")}; zo = I.lire("/p/1/export.zip").data; z = zipfile.ZipFile(io.BytesIO(zo)); dn = [n for n in z.namelist() if re.match(r"donnees/\d+_", n)]; assert dn, z.namelist()
b = io.BytesIO(); t_ = zipfile.ZipFile(b, "w")
for n in z.namelist():
    if n != "manuscrit.docx": t_.writestr("dossier/" + n, z.read(n).replace("# Discussion\n\n".encode(), "# Discussion\n\nEn tête.\n\n".encode()) if n == "manuscrit.md" else z.read(n) + b"\n" if n == dn[0] else z.read(n))
t_.writestr("dossier/donnees/calcul.csv", "a;b\n1;2\n"); t_.writestr("dossier/donnees/noms.csv", "nom;b\nX;2\n"); t_.close(); h = dep(I, "d.zip", b.getvalue()).get_data(as_text=True)
assert h.count('type="checkbox" name="partie') == 1 and f'name="donnee:{dn[0][8:]}"' in h and 'name="donnee:calcul.csv"' in h and "Colonnes nominatives" in h and 'name="donnee:noms.csv"' not in h, h[1500:5000]
I.poster("/p/1/retour", **{"acte": "reprendre", "retour": re.search(r'name="retour" value="(\d+)"', h)[1], f"partie{P['Discussion']}": re.search(r'name="partie\d+" value="(\d+)"', h)[1], "donnee:calcul.csv": "1"}); assert der("Discussion")[1].startswith("En tête.") and un("SELECT nature FROM donnees WHERE projet=1 AND lieu='calcul.csv'") == "traitée" and un("SELECT count(*) FROM retours") == 0

# lien de lecture : une page, un manuscrit, jusqu'à sa date ; coupé, il ferme aussitôt
maquette.semer(con); A.app.config.update(OCULARIUM="http://ocu", LIAISON="k" * 64); lien = lambda **f: re.search(r'value="(http[^"]+/lire/([\w-]+))"', D.poster("/p/1/proprietes", acte="lien", nom="Pr Jury", jours="15", **f).get_data(as_text=True))[2]; j1, j2 = lien(), lien(lames="1"); assert un("SELECT count(*) FROM liens WHERE sha IN (?,?)", j1, j2) == 0 and R.lire("/p/1/proprietes").status_code == 403
def invite(j): k = A.app.test_client(); k.lire = lambda u: k.get(u, headers={"Accept": "text/html"}); assert k.lire("/lire/" + j).location == "/lire"; return k
K = invite(j1); h = K.lire("/lire").get_data(as_text=True); assert "Pr Jury" in h and "infiltration" in h and "<nav" not in h and "Fichier" not in h and "Commentaire" not in h and "/figure/deroule" in h and K.lire("/p/1/figure/deroule").status_code == 200 and K.lire("/p/1/export.html").status_code == 200
assert all(K.lire(u).location == "/lire" for u in ("/", "/p/1", "/p/1/donnees", "/p/1/mails", "/comptes", "/nouveautes", f"/p/1/partie/{P['Discussion']}")) and K.lire("/p/1/export.zip").status_code == 403 and K.lire(f"/p/{pid}/export.html").status_code == 404 and K.post("/p/1/tache", data={"texte": "x"}, headers={"Origin": "http://localhost"}).status_code == 403 and A.app.test_client().get("/lire/faux").status_code == 404
ids_ = [i for i, in con.execute("SELECT id FROM liens ORDER BY id")]; con.execute("INSERT INTO donnees(projet,nom,nature,origine,lieu,copie,quand,etat) VALUES(1,'Vue','brute','fichier','v.png','v.png','x','x')"); con.commit()
with A.app.test_request_context(): nb = [len(x["donnees"]) for i in ids_ for x in liee(f"lien:{i}").json["projets"]]
assert not any(x["figures"] for i in ids_ for x in liee(f"lien:{i}").json["projets"]) and nb[0] == 0 and nb[1] >= 1 and len(liee(f"lien:{ids_[1]}").json["projets"]) == 1 and entrer(A.app.test_client(), f"lien:{ids_[0]}", j1, ip="77").status_code == 401 and I.lire("/lire/" + j1).location == "/lire"
D.poster("/p/1/proprietes", acte="couper", lien=ids_[0]); assert K.lire("/lire").location.startswith("/connexion"); K = invite(j2); con.execute("UPDATE liens SET fin='2000-01-01'"); con.commit(); assert K.lire("/lire").status_code == 302 and "/connexion" in K.lire("/lire").location and "périmé" in K.lire("/lire/" + j2).get_data(as_text=True); A.app.config.update(OCULARIUM="", LIAISON="")

# nouveautés : à qui relit, la demande ; à qui écrit, la relecture rendue et les réponses ; ouvrir la partie les éteint
maquette.semer(con); P = {t: i for i, t in con.execute("SELECT id, titre FROM parties WHERE projet=1")}; I, D, R = client("chef", "interne"), client("chef", "directeur"), client("chef", "relecteur"); dit = lambda k: [x["dit"] for x in k.lire("/nouveautes").json]; time.sleep(1.1)
for k in (I, D, R): [k.lire(f"/p/1/partie/{i}") for i in P.values()]
time.sleep(1.1); mr = un("SELECT id FROM membres WHERE projet=1 AND role='relecteur'"); assert not dit(I) and not dit(R); I.poster(f"/p/1/partie/{P['Introduction']}/relecture", relecteur=mr); assert dit(R) == ["Relecture demandée"] and not dit(I) and not dit(X); rid = un("SELECT max(id) FROM relectures")
h = R.lire("/p/1").get_data(as_text=True); assert "À voir" in h and f"/p/1/relecture/{rid}" in h; time.sleep(1.1); R.lire(f"/p/1/relecture/{rid}"); assert not dit(R) and f"/p/1/relecture/{rid}" in R.lire("/p/1").get_data(as_text=True)      # vue, mais encore à rendre
R.poster(f"/p/1/relecture/{rid}/commenter", bloc=0, texte="Préciser."); assert not dit(I); R.poster(f"/p/1/relecture/{rid}/rendre", avis="avis"); assert dit(I) == ["Dr Alex Témoin a relu : simple avis, 1 remarque"] and not dit(R)
time.sleep(1.1); I.lire(f"/p/1/partie/{P['Introduction']}"); R.lire(f"/p/1/partie/{P['Introduction']}"); assert not dit(I); time.sleep(1.1); I.poster(f"/p/1/commentaire/{un('SELECT max(id) FROM commentaires')}", acte="repondre", texte="Fait."); assert dit(R) == ["Camille Exemple a répondu à une remarque"] and not dit(I), (dit(R), dit(I))

# sans TOTP : le mot de passe suffit, l'activation n'en demande pas ; avec, un compte sans code reste dehors
A.app.config["SANS_TOTP"] = True; A.app.config["PORTE"].oublier(); assert entrer(A.app.test_client(), "camille", "camille").status_code == 303 and entrer(A.app.test_client(), "chef", "chef").status_code == 303 and entrer(A.app.test_client(), "camille", "faux").status_code == 401
with con: j = A.inviter(con, A.nouveau_compte(con, "Sans Code")).split("/")[-1]
k = A.app.test_client(); h = k.get("/invitation/" + j).get_data(as_text=True); assert "otpauth" not in h and 'name="code"' not in h and k.post("/invitation/" + j, data=dict(mail="s@x.fr", mdp="mot de passe long", encore="mot de passe long"), headers={"Origin": "http://localhost"}).status_code == 200 and k.get("/", headers={"Accept": "text/html"}).status_code == 200
A.app.config["SANS_TOTP"] = False; assert k.get("/").status_code == 401 and entrer(A.app.test_client(), "sans-code", "mot de passe long").status_code == 401 and entrer(A.app.test_client(), "camille", "camille").status_code == 401; A.app.config["PORTE"].oublier()

# démonstration publique : une copie par visiteur, rien ne sort
sys.path.insert(0, str(A.Path(A.__file__).with_name("demo"))); import presenter
(d / "pr").mkdir(); (d / "pr" / "m.md").write_text("---\ntitle: Secret paper\nauthor: X\n---\n\n# Introduction\n\nA hidden result.\n"); garde_ = dict(A.app.config); _, mf = presenter.preparer(d / "pr" / "m.md", "X", d / "priv" / "base"); mp = mf.read_text().strip(); A.app.config.update(garde_); assert mf.parent != d / "priv" / "base" and mp not in (d / "priv" / "base" / "compte.json").read_text() and oct(mf.stat().st_mode)[-2:] == "00"
# Figures : l'image, le tableau entier sous son titre, les tableaux sans titre, et le lien vers le bon paragraphe
r = P["Résumé"]; con.execute("INSERT INTO versions(partie,n,texte,quand) VALUES(?,(SELECT coalesce(max(n),0)+1 FROM versions WHERE partie=?),'Un.\n\n| nu | x |\n|---|---|\n| sans titre | 7 |','2026-01-01T00:00:00')", (r, r)); con.commit(); h = I.lire("/p/1/figures").get_data(as_text=True)
assert 'src="/p/1/figure/deroule"' in h and 'href="/p/1/figure/deroule">voir en grand' in h and h.count("<table>") == 2 and "<td>54</td>" in h and "Tableaux sans titre" in h and f'/partie/{r}#p1"' in h and 'id="p1"' in I.lire(f"/p/1/partie/{r}").get_data(as_text=True)
con.execute("DELETE FROM versions WHERE partie=? AND quand='2026-01-01T00:00:00'", (r,)); con.commit()

# Statistiques : de la question au texte, puis des données qui changent
photo_ = sqlite3.connect(":memory:"); con.backup(photo_); dg, dc = (un("SELECT id FROM donnees WHERE projet=1 AND nom LIKE ?", x) for x in ("Grades%", "Cas%")); vu = lambda k, u: k.lire(u).get_data(as_text=True); res = P["Résultats"]; combien = lambda: un("SELECT count(*) FROM analyses WHERE projet=1")
h = vu(I, "/p/1/stats"); assert "0,61" in h and "critère principal" in h and "avant tout calcul" in h; h = vu(I, "/p/1/stats/1"); assert "<b>0,61</b>" in h and "IC\u00a095\u00a0% 0,47 à 0,76" in h and "97 cas sur 120" in h and "[@stat:1.effet]" in h and I.lire("/p/1/stats/1/figure").data[:4] == b"\x89PNG"
u = f"/p/1/donnees/{dc}/stats"; assert "Ta question" in vu(I, u); h = vu(I, u + "?question=comparer&mesure=4&groupe=2&unite=un"); assert "Test t de Welch" in h and "conseillé" in h and "p\u00a0" not in h and combien() == 1      # proposer ne dit rien du résultat
r = I.poster(u, question="comparer", mesure=4, groupe=2, unite="un"); assert r.location == "/p/1/stats/2" and I.poster(u, question="comparer", mesure=4, groupe=2, unite="un").location == "/p/1/stats/2" and combien() == 2 and "différence des moyennes" in vu(I, "/p/1/stats/2")
for f in (dict(question="comparer", mesure=4, groupe=2), dict(question="comparer", mesure=4, groupe=0, unite="un"), dict(question="accord", a=1, b=1, unite="un"), dict(question="decrire", unite="un"), dict(question="comparer", mesure=99, groupe=2, unite="un")): assert I.poster(u, **f).status_code == 400 and combien() == 2, f
assert I.poster(u, question="rien", unite="un").status_code == 400; dn_ = un("SELECT id FROM donnees WHERE projet=1 AND origine='nominatif'"); assert "sait lire" in vu(I, f"/p/1/donnees/{dn_}/stats"); h = I.poster(f"/p/1/donnees/{dg}", acte="retirer"); assert un("SELECT 1 FROM donnees WHERE id=?", dg) and "un calcul" in h.get_data(as_text=True), h.status_code
for q_ in ("resultat", "tableau", "figure"): r = I.poster("/p/1/stats/1", quoi=q_, partie=res); assert r.status_code == 302 and r.location.startswith(f"/p/1/partie/{res}#p")
assert I.poster("/p/1/stats/1", quoi="tableau", partie=res).status_code == 409; texte = lambda: un("SELECT texte FROM versions WHERE partie=? ORDER BY n DESC", res); assert "[@stat:1.effet]" in texte() and "0,61" not in texte().split("discordantes")[-1]
h = vu(I, f"/p/1/partie/{res}"); assert 'href="/p/1/stats/1"' in h and ">0,61</a>" in h and "clé inconnue" not in h; e = vu(I, "/p/1/export.html"); assert "était de 0,61 (IC" in e and "/p/1/stats" not in e and "@stat" not in e; assert "stat:" not in vu(I, "/p/1/references") and "stat:1.effet" in vu(I, f"/p/1/partie/{res}/ecrire")
z = zipfile.ZipFile(io.BytesIO(I.lire("/p/1/export.zip").data)); assert "[@stat:1.effet]" in z.read("manuscrit.md").decode() and "Accord entre « lecteur 1 » et « lecteur 2 » (120 cas)" in vu(I, "/p/1/figures") and e.count("(120 cas)") >= 2 and "⟦" not in e + h
r = I.poster("/nouveau", genre="these", langue="fr", role="interne", nom="Camille", limite="2030-10-31", visee="2030-05-31", fichier=(io.BytesIO(I.lire("/p/1/export.zip").data), "m.zip")); assert r.status_code == 302; e = vu(I, r.location + "/export.html"); assert "était de 0,61 (IC" in e and "stat:" not in e and "stat:1" not in vu(I, r.location + "/figures")      # ailleurs, les calculs ne suivent pas : leurs chiffres deviennent du texte
neuf_ = (A.Path(base).with_name("donnees") / un("SELECT copie FROM donnees WHERE id=?", dg)).read_bytes().replace(b"bas;haut", b"bas;bas"); I.poster(f"/p/1/donnees/{dg}", acte="remplacer", fichier=(io.BytesIO(neuf_), "g.csv")); im1 = un("SELECT fichier FROM images WHERE stat=1")
assert "Calcul n° 1" in vu(I, "/p/1") and 'class="chiffre att"' in vu(I, f"/p/1/partie/{res}") and "données changées" in vu(I, "/p/1/stats"); assert I.poster("/p/1/stats/1", acte="refaire").status_code == 302; k_ = json.loads(un("SELECT resultat FROM analyses WHERE projet=1 AND n=1 ORDER BY tour DESC"))["chiffres"]["effet"]
h = vu(I, f"/p/1/partie/{res}"); assert k_ != "0,61" and f">{k_}</a>" in h and "chiffre att" not in h and "| 67 | 0 | 67 |" in texte() and un("SELECT fichier FROM images WHERE stat=1") != im1 and I.lire("/p/1/figure/stat-1").status_code == 200 and "Calcul n° 1" not in vu(I, "/p/1") and "Passages précédents" in vu(I, "/p/1/stats/1") and combien() == 3
# un fichier neuf dont les colonnes ont bougé : retrouvées par leur nom, ou refus ; jamais une autre à la place
def verser(o): assert I.poster(f"/p/1/donnees/{dc}", acte="remplacer", fichier=(io.BytesIO(o), "cas.csv")).status_code == 302
cas_ = (A.Path(base).with_name("donnees") / un("SELECT copie FROM donnees WHERE id=?", dc)).read_bytes(); dernier = lambda: json.loads(un("SELECT resultat FROM analyses WHERE projet=1 AND n=2 ORDER BY tour DESC")); r0 = dernier(); assert r0["colonnes"] == ["poids placenta", "rciu"]
verser(b"\n".join(b"numero;" + l if i == 0 else b"%d;" % i + l for i, l in enumerate(cas_.strip().split(b"\n")))); assert I.poster("/p/1/stats/2", acte="refaire").status_code == 302 and dernier() == r0 and un("SELECT max(tour) FROM analyses WHERE projet=1 AND n=2") == 2
verser(cas_.replace(b"poids_placenta", b"poids")); r = I.poster("/p/1/stats/2", acte="refaire"); assert r.status_code == 409 and "« poids_placenta » n’est plus" in r.get_data(as_text=True) and un("SELECT max(tour) FROM analyses WHERE projet=1 AND n=2") == 2
assert I.poster("/p/1/stats", critere="Autre chose").status_code == 302 and "après 2 calculs" in vu(I, "/p/1/stats"); con.execute("INSERT INTO versions(partie,n,texte,quand) VALUES(?,99,'Un [@stat:9.effet] et [@stat:1.rien].','2026-01-01T00:00:00')", (res,)); con.commit(); assert vu(I, f"/p/1/partie/{res}").count("clé inconnue") == 2
photo_.backup(con); con.commit()

# Paramètres : l'affichage tient dans un cookie, chacun règle le sien ; seul l'administrateur voit le serveur
# titres d'une partie : le plan y mène, depuis la partie et depuis le manuscrit
assert A.plan("Avant.\n\n## Un *titre* [@a2020]\n\ntexte\n### Sous ##\n\n#### Sous-sous\n\n# Trop haut\n\n####### rien\n\n##Collé\n\n## <b>x</b> & y") == [(0, "Un titre", 1), (1, "Sous", 2), (2, "Sous-sous", 3), (0, "Trop haut", 4), (0, "<b>x</b> & y", 7)]
mm_ = P["Matériel et méthodes"]; h = vu(X, f"/p/1/partie/{mm_}"); assert "Plan de la partie" in h and re.search(r'<li class="r0"><a href="#p\d+">Lecture</a>', h) and "Plan de la partie" not in vu(X, f"/p/1/partie/{P['Introduction']}")
h = vu(X, "/p/1"); assert "Plan détaillé" in h and "/p/1/plan" not in h and re.search(rf'<li class="r1" id="plan-{mm_}-\d+"><a href="/p/1/partie/{mm_}#p\d+">Statistiques</a>', h)
assert 'data-niveau' in vu(X, f"/p/1/partie/{mm_}/ecrire") or X.lire(f"/p/1/partie/{mm_}/ecrire").status_code == 403
tete = lambda k, u="/": vu(k, u).split(">")[1]; assert "data-" not in tete(X); assert X.poster("/parametres", theme="terminal", de="/p/1/stats").location == "/parametres?de=/p/1/stats" and 'data-theme="terminal"' in tete(X, "/p/1") and "data-" not in tete(C)
X.poster("/parametres", taille="grande"); assert 'data-theme="terminal" data-taille="grande"' in tete(X) and "data-largeur" not in tete(X); assert X.poster("/parametres", theme="<x>").status_code == X.poster("/parametres").status_code == 400 and 'data-theme="terminal"' in tete(X); X.poster("/parametres", theme="auto", taille="normale"); assert "data-" not in tete(X)
# depuis le menu du bandeau, on reste sur sa page ; un retour qui n'est pas un chemin d'ici est ignoré ; l'ancien « contraste » d'un cookie retombe sur l'appareil
assert X.poster("/parametres", theme="malvoyant", ici="/p/1/stats").location == "/p/1/stats" and 'data-theme="malvoyant"' in tete(X, "/p/1")
for faux in ("//ailleurs.exemple", "https://ailleurs.exemple", "/\t/ailleurs.exemple", "/\\ailleurs.exemple", "/p/1?x=//y"): assert X.poster("/parametres", theme="auto", ici=faux).location == "/parametres", faux
with A.app.test_request_context(headers={"Cookie": "affichage=contraste.grande"}): assert A.affichage() == {"theme": "auto", "taille": "grande", "largeur": "normale"}
h = vu(X, "/parametres"); assert h.index("Malvoyant, fond noir") < h.index("Pour le plaisir") < h.index("Synthwave") and all(f'value="{k}"' in h for k in A.AFFICHAGE["theme"]) and set(A.FANTAISIE) < set(A.AFFICHAGE["theme"])
def seuil_(v): k = A.app.test_client(); k.set_cookie("affichage", v); return k.get("/connexion").get_data(as_text=True)      # le client d'essai jette un en-tête Cookie posé à la main : passer par son bocal
assert '<html lang="fr" data-theme="sombre" data-taille="grande">' in seuil_("sombre.grande") and "/static/style.css" in seuil_("")      # témoin : le cookie est bien lu par la page de connexion
for faux in ('"><script>.grande', "lumi", "....", ""): assert "<script>" not in seuil_(faux) and '<html lang="fr"' + (' data-taille="grande"' if "grande" in faux else "") + ">" in seuil_(faux), faux
with A.app.test_request_context(headers={"Cookie": "affichage=x.grande.large.y"}): assert A.affichage() == {"theme": "auto", "taille": "grande", "largeur": "large"}
for faux in ("//ailleurs.exemple", "https://ailleurs.exemple", "/p/1?x=//y", "javascript:x"): assert X.poster("/parametres", theme="auto", de=faux).location == "/parametres" and "Revenir au manuscrit" not in vu(X, "/parametres?de=" + faux)
assert I.lire("/comptes").location == "/parametres#comptes" and I.lire("/destinations").location == "/parametres#dossiers" and "Zoé Essai" in vu(I, "/parametres") and "/invitation/" not in vu(I, "/parametres")
h = I.poster("/comptes", acte="creer", nom="Passage", de="/p/1").get_data(as_text=True); i_ = un("SELECT id FROM comptes WHERE nom='Passage'"); assert "/invitation/" in h and "Lien pour Passage" in h and 'href="/p/1"' in h and I.poster("/comptes", acte="actif", id=i_, de="/p/1").location == "/parametres?de=/p/1#comptes" and I.poster("/comptes", acte="rien").status_code == 400
h = I.poster("/destinations", nom="Essai", cible="/etc").get_data(as_text=True); assert "pas dans ceux que le serveur autorise" in h and 'value="/etc"' in h and "<details open>" in h
h = vu(I, "/parametres"); assert "Ce serveur" in h and "/destinations" in h and "accessible" in h and all(x not in vu(X, "/parametres") for x in ("Ce serveur", "/destinations", "/comptes", str(d)))
# chaque thème reste lisible : 4,5 pour 1 au moins, sur chaque fond ; et le sombre choisi est celui de l'appareil
css = "".join((A.Path(A.__file__).with_name("static") / f).read_text() for f in ("style.css", "themes.css")); bloc_ = lambda s: dict(re.findall(r"--(\w+):(#\w+)", re.search(re.escape(s) + r"\{([^}]*)\}", css)[1]))
def clarte(c): c = c[1:] if len(c) == 7 else "".join(x * 2 for x in c[1:]); L_ = [int(c[i:i + 2], 16) / 255 for i in (0, 2, 4)]; return sum(p_ * (x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4) for p_, x in zip((.2126, .7152, .0722), L_))
contraste = lambda a, b: (max(clarte(a), clarte(b)) + .05) / (min(clarte(a), clarte(b)) + .05); assert bloc_(":root:not([data-theme])") == bloc_("[data-theme=sombre]")
for t_ in list(A.AFFICHAGE["theme"])[1:]:
    V_ = bloc_(f"[data-theme={t_}]"); bandeau = [("surbande", "bande")]; assert len(V_) == 17, (t_, len(V_))      # seize couleurs et celle du texte du bandeau : « :root » en donne une à tous, autant la dire
    paires = [(a, b) for a in ("texte", "doux", "ok", "ko", "att", "lien") for b in ("fond", "carte")] + [("texte", "ins"), ("texte", "del"), ("texte", "neuf"), ("sur", "plein")] + bandeau; bas_ = [(t_, a, b, round(contraste(V_[a], V_[b]), 1)) for a, b in paires if contraste(V_[a], V_[b]) < (7 if t_.startswith("malvoyant") else 4.5)]; assert not bas_, bas_      # malvoyant : 7 pour 1
r = X.lire("/static/polices/dm-sans-latin.woff2"); assert r.status_code == 200 and "max-age" in r.headers["Cache-Control"] and "no-store" in X.lire("/static/style.css").headers["Cache-Control"] and "http" not in css.replace("https://github", "")

# l'article cité soutient-il la phrase ? Découpe en phrases, garde-fous du code, pannes, reprise, avis d'une personne
assert [s for s, _ in A.phrases("# T\n\nVu par Khong et al. [@k] et p. ex.\n**ici**. « Oui » dit-il. [@a; @b] Fin [@c].\n\n- puce [@e].\n- autre [@f; @fig:x]\n\n| 12 % [@g] | non |")] == ["Vu par Khong et al. [@k] et p. ex. **ici**.", "« Oui » dit-il [@a; @b].", "Fin [@c].", "- puce [@e].", "- autre [@f; @fig:x]", "| 12 % [@g] | non |"]
assert [ia.couvert(x) for x in ("A 1 ⟦ICI⟧ et 2.", "Un tiers ⟦autre⟧⟦ICI⟧, et 624 ⟦autre⟧.", "Un 5 ⟦autre⟧, un 6 ⟦ICI⟧.")] == ["A 1 ⟦ICI⟧ et 2.", "Un tiers ", ", un 6 "]
assert A.designer("**Le** taux [@a; @b] monte [@c].", "a") == "Le taux ⟦ICI⟧⟦autre⟧ monte ⟦autre⟧." and ia.nombres_absents("1 234 cas, p53, IL-6, 12,5 % (n = 40), p < 0,05", "1,234 cases, 12.5%, p<0.05, n=41") == ["40"]
SOURCE = "Placental lesions were common. The low grade was found in 54 of 120 slides, and agreement was strong."; juge = lambda phrase="Le bas grade est fréquent ⟦ICI⟧.", **r: ia.juger(phrase, "", SOURCE, None, lambda c, t, *a: json.dumps(dict(passage="", raison="r", verdict="soutient") | r))
bon = "the low grade was found in 54 of 120 slides"; assert juge(passage=bon)["verdict"] == "soutient" and juge(passage=bon, verdict="ne soutient pas")["passage"] == bon
assert juge(passage="The low grade was found in 90 of 120 slides") == dict(verdict="non vérifiable", passage="", raison="Le modèle n'a pas montré de passage exact de l'article.") and juge(verdict="ne soutient pas")["verdict"] == juge(passage="the low grade")["verdict"] == juge(verdict="peut-être")["verdict"] == juge(passage=None)["verdict"] == "non vérifiable"
assert juge("Il est vu 55 fois sur 120 ⟦ICI⟧.", passage=bon)["raison"].startswith("Nombre absent du texte lu : 55.") and juge("Il est vu 54 fois ⟦ICI⟧.", passage=bon)["verdict"] == "soutient" == juge("Un tiers ⟦autre⟧⟦ICI⟧, et 624 ⟦autre⟧.", passage=bon)["verdict"] and ia.juger("x", "", SOURCE, None, lambda *a: "désolé")["verdict"] == "non vérifiable"
epmc = lambda doi="10.1/X", **k: lambda u: (200, {"resultList": {"result": [dict(doi="10.1/autre", abstractText="Autre article."), dict(doi=doi, title="Un titre", abstractText="<h4>But</h4>Un r&amp;d.") | k]}}); jats = b'<a><article><body><sec><title>R</title><p>Vu<xref ref-type="bibr">12</xref> ici.</p></sec></body></article></a>'; con.commit()
def panne(u): raise OSError
assert A.article(con, "10.1/x", lambda u: (503, None)) is None and A.article(con, "10.1/x", lambda u: (200, {})) is None and A.article(con, "10.1/z", epmc()) == ("", "") and un("SELECT count(*) FROM articles") == 0      # une panne n'est jamais un verdict
libre = epmc(isOpenAccess="Y", pmcid="PMC12"); assert A.article(con, "10.1/x", libre, panne) == ("résumé", "Un titre\n\nBut Un r&d.") and un("SELECT count(*) FROM articles") == 0 and A.article(con, "10.1/x", libre, lambda u: jats) == ("article entier", "Un titre\n\nBut Un r&d.\n\nR\n\nVu ici.") and A.article(con, "10.1/X", panne)[0] == "article entier"
assert I.poster("/p/1/appuis", acte="lire").status_code == 409; juger, lire_json, dors = ia.juger, A.lire_json, time.sleep; A.app.config.update(MAGOS="x", MODELE="modele-essai"); vus = []; A.lire_json = lambda u: (503, None) if "2529310" in u else (200, {"resultList": {"result": [dict(doi=A.urllib.parse.unquote(u).split('"')[1], title="T", abstractText=SOURCE)]}})
def reponse(consigne, texte, *a): vus.append(texte); return json.dumps(dict(passage=bon, raison="Le passage le dit.", verdict="soutient"))
ia.juger = lambda *a: juger(*a, envoyer=reponse)
def lire():
    assert I.poster("/p/1/appuis", acte="lire").status_code == 302
    while A.EN_LECTURE: dors(.02)
    return I.lire("/p/1/appuis").get_data(as_text=True)
A.time.sleep = lambda s: None; h = lire(); n = un("SELECT count(*) FROM appuis"); assert n == len(vus) > 3 and "Europe PMC ne répond pas" in h and "Faire lire la citation" in h and "<b>[" in h and "L’article soutient la phrase" in h and not un("SELECT 1 FROM appuis WHERE cle='landis1977'"), (n, len(vus))
assert all(t.startswith("TEXTE LU :\nT\n\n" + SOURCE) and "⟦ICI⟧" in t for t in vus); A.lire_json = lambda u: (404, None); vus.clear(); lire(); assert not vus and un("SELECT count(*) FROM appuis") == n      # déjà lu : rien n'est redemandé
a = un("SELECT id FROM appuis WHERE cle='redline2007'"); I.poster("/p/1/appuis", appui=a, decision="à revoir"); h = D.lire("/p/1/appuis").get_data(as_text=True); assert "Déjà tranchées" in h and "Le modèle disait : soutient" in h and I.poster("/p/1/appuis", appui=a, decision="oui").status_code == 400 and R.poster("/p/1/appuis", appui=a, decision="bonne").status_code == 403
assert f"{n} citations comparées" in I.lire("/p/1/ia").get_data(as_text=True); ia.juger = panne; con.execute("DELETE FROM appuis WHERE id=?", (a,)); con.commit(); assert "ne répond plus" in lire() and un("SELECT count(*) FROM appuis") == n - 1 and not A.EN_LECTURE
vieux = un("SELECT phrase FROM appuis WHERE cle='khong2016' LIMIT 1"); con.execute("UPDATE versions SET texte=replace(texte,?,?)", (vieux[:20], "Autrement dit, " + vieux[:20])); con.commit(); h = I.lire("/p/1/appuis").get_data(as_text=True); assert f", {n - 2} lue" in h, h[:900]      # une phrase changée n'emprunte pas l'ancien verdict
con.execute("UPDATE versions SET texte=replace(texte,'Autrement dit, ','')"); con.commit()
ia.juger = juger; A.app.config.update(MAGOS=None, MODELE=None)

# un autre modèle, réglé dans Paramètres : un vrai petit serveur au format OpenAI, qui note ce qu'il reçoit
CLE, recu, faux = "sk-essai-0123456789abcdef", [], {"mode": "bon"}
class Faux(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def rendre(self, code, corps, **e): self.send_response(code); [self.send_header(k.replace("_", "-"), v) for k, v in e.items()]; self.send_header("Content-Length", str(len(corps))); self.end_headers(); self.wfile.write(corps)
    def do_POST(self):
        d = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); recu.append((self.path, self.headers.get("Authorization"), d)); f = faux["mode"]; t = d["messages"][1]["content"]; dit = lambda x, **u: self.rendre(200, json.dumps({"choices": [{"message": {"content": x}}]} | u).encode())
        p = "le poids moyen du placenta était de 471 grammes" if "471" in t else bon; r = json.dumps(dict(passage=p, raison="Il le dit.", verdict="soutient"))
        if f == "bon": return dit("<think>{hum}</think>" + r, usage={"prompt_tokens": sum(len(x["content"]) for x in d["messages"]) // 4})
        if f == "morceaux": return dit([{"type": "thinking", "thinking": "x"}, {"type": "text", "text": r}])
        if f == "tiede": return self.rendre(400, b"{}") if "temperature" in d or "max_tokens" in d else dit(r)
        if f == "coupe": return dit(r, usage={"prompt_tokens": 4096})
        if f == "sourd": return dit(json.dumps(dict(passage="", raison="Rien.", verdict="non vérifiable")))
        if f == "vide": return dit("")
        if f == "boucle": return self.rendre(200, json.dumps({"choices": [{"finish_reason": "length", "message": {"content": ""}}]}).encode())
        if f == "page": return self.rendre(200, b"<html>")
        if f == "ailleurs": return self.rendre(302, b"", Location=f"http://127.0.0.1:{srv_.server_port}/vol/chat/completions")
        if f == "presse" and len(recu) < 3: return self.rendre(429, b"{}", Retry_After="1")
        if f == "presse": return dit(r)
        self.rendre(f, json.dumps({"error": {"message": "Incorrect API key provided: " + CLE}}).encode())
srv_ = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Faux); threading.Thread(target=srv_.serve_forever, daemon=True).start(); base_ = f"http://127.0.0.1:{srv_.server_port}"; secret = A.reglage("ia")
def regle(**k): recu.clear(); return (r := I.poster("/parametres/ia", **({"acte": "garder", "adresse": base_, "modele": "grand", "cle": ""} | k))).status_code, r.get_data(as_text=True)
cd_, h = regle(cle=CLE); assert cd_ == 200 and "retrouve la bonne phrase" in h and CLE not in h and "…cdef" in h and "dans le service" in h and recu[0][:2] == ("/v1/chat/completions", "Bearer " + CLE) and recu[0][2]["model"] == "grand" and len(recu) == 1, h[-3000:]
assert secret.stat().st_mode & 0o777 == 0o600 and CLE not in "\n".join(con.iterdump()) and not any(CLE.encode() in I.lire(f"/p/1{u}").data for u in ("", "/ia", "/appuis", "/export.zip")) and CLE not in I.lire("/parametres").get_data(as_text=True)
for mode, mot in dict(morceaux="retrouve la bonne phrase", tiede="retrouve la bonne phrase", coupe="4096 jetons", sourd="trop petit", boucle="à force de raisonner", vide="aucun texte", page="format OpenAI", ailleurs="renvoie ailleurs").items() | {401: "clé est refusée", 402: "crédit", 404: "introuvable", 422: "réglage", 429: "Trop de demandes", 500: "en panne (500)"}.items():
    faux["mode"] = mode; cd_, h = regle(); assert cd_ == 200 and mot in h and CLE not in h and all(p == "/v1/chat/completions" for p, *_ in recu), (mode, h[-2500:])
faux["mode"] = "presse"; recu.clear(); assert ia.envoyer("c", "t", A.modele_ia())[0] == "{" and len(recu) == 3; faux["mode"] = "bon"      # trop pressé : il attend, puis recommence
for k, mot in ((dict(adresse="http://192.0.2.1.exemple.invalid/v1"), "mène nulle part"), (dict(adresse="ftp://x"), "Adresse à écrire"), (dict(adresse="http://a:b@127.0.0.1/v1"), "Adresse à écrire"), (dict(adresse="http://8.8.8.8/v1"), "https://"), (dict(modele=""), "nom du modèle"), (dict(cle="une clé"), "accents")): cd_, h = regle(**k); assert mot in h and "Rien n’a changé" in h and not recu and A.modele_ia()["cle"] == CLE, (k, h[-2500:])
srv_2 = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Faux); threading.Thread(target=srv_2.serve_forever, daemon=True).start(); cd_, h = regle(adresse=f"http://127.0.0.1:{srv_2.server_port}/v1/chat/completions"); assert "n’a pas suivi" in h and recu[0][:2] == ("/v1/chat/completions", None) and not A.modele_ia()["cle"]      # la clé reste attachée à son adresse
# dehors : les phrases ne partent qu'avec l'accord de la personne qui écrit, pour cet hôte-là
vrai_dehors = ia.dehors; ia.dehors = lambda u: "modele.exemple"; con.execute("DELETE FROM appuis WHERE projet=1"); con.commit(); assert regle(cle=CLE)[0] == 200 and "https://" in regle()[1]      # http:// vers l'extérieur : refusé
A.garder_modele(A.modele_ia() | {"url": base_ + "/v1", "cle": CLE, "hors": "modele.exemple"}); A.lire_json = lambda u: (200, {"resultList": {"result": [dict(doi=A.urllib.parse.unquote(u).split('"')[1], title="T", abstractText=SOURCE)]}}); recu.clear()
h = I.lire("/p/1/appuis").get_data(as_text=True); assert "Autoriser l’envoi à modele.exemple" in h and "Faire lire" not in h and "Autoriser l’envoi" not in D.lire("/p/1/appuis").get_data(as_text=True) and I.poster("/p/1/appuis", acte="lire").status_code == 409 and not recu
assert D.poster("/p/1/appuis", acte="autoriser", hote="modele.exemple").status_code == 403 and I.poster("/p/1/appuis", acte="autoriser", hote="autre.exemple").status_code == 409 and I.poster("/p/1/appuis", acte="autoriser", hote="modele.exemple").status_code == 302; h = I.lire("/p/1/appuis").get_data(as_text=True); assert "Faire lire" in h and "jetons envoyés à modele.exemple" in h and "autorisé par" in h
h = lire(); n = un("SELECT count(*) FROM appuis WHERE projet=1"); assert n == len(recu) > 3 and un("SELECT modele FROM appuis WHERE projet=1 LIMIT 1") == "grand (chez modele.exemple)" and "chez modele.exemple" in h and (h := I.lire("/p/1/ia").get_data(as_text=True)) and "par grand (chez modele.exemple)." in h and "Ce texte partira chez modele.exemple" in h
con.execute("DELETE FROM appuis WHERE projet=1"); con.commit(); recu.clear(); vraie = ia.juger; coupe_ = lambda: (k := A.ouvrir(A.app.config["DB"])).execute("UPDATE projets SET ia_hors=NULL WHERE id=1") and k.commit(); ia.juger = lambda *a: (vraie(*a), coupe_())[0]; assert "autorisation d’envoi a été retirée" in lire() and len(recu) == 1; ia.juger = vraie      # retirée en route : rien de plus ne part
assert I.poster("/p/1/ia", acte="guide", texte="Arial taille 11").location.endswith("souci=dehors") and len(recu) == 1; ia.dehors = lambda u: "x.exemple"; A.garder_modele(A.modele_ia() | {"hors": None})
try: ia.envoyer("c", "t", A.modele_ia()); raise SystemExit("une adresse interne passée dehors ne doit rien recevoir")
except ia.Panne: assert len(recu) == 1
secret.write_text("{abîmé"); assert A.modele_ia() is None and I.lire("/parametres").status_code == I.lire("/p/1/ia").status_code == 200 and I.poster("/parametres/ia", acte="retirer").status_code == 302 and not secret.exists() and "Aucun modèle" in I.lire("/parametres").get_data(as_text=True)
ia.dehors = vrai_dehors; srv_.shutdown(); srv_2.shutdown(); A.lire_json, A.time.sleep = lire_json, dors

# ---------- audit du 26 décembre : chaque correctif garde son témoin
import document, donnees, os, shutil, urllib.request
# un lien ou un billet ne reste pas dans le journal d'accès ; un titre de tableau fait de blancs ne coûte rien ; un tableau troué ne remplit pas la mémoire
assert A.masquer("GET /lire/Zk3v_Q8-x HTTP/1.1") == "GET /lire/… HTTP/1.1" and A.masquer("/invitation/ab.c?x=1") == "/invitation/…?x=1" and A.masquer("/sortie?billet=a.b-c&z=1") == "/sortie?billet=…&z=1" and A.masquer("/p/1/partie/3") == "/p/1/partie/3"
t0 = time.time(); A.OBJET.search("Table:" + " " * 20000); A.mots("a " * 4000, "b " * 4000); assert time.time() - t0 < 5, "une expression lente est revenue"
try: [*donnees.bornees([[""]] * 3, large=donnees.CASES_MAX)]; raise SystemExit("tableau sans borne")
except donnees.Refus: pass
# une clé de compte n'est jamais celle d'un compte du hub ; un compte d'ici, coupé, ne retombe pas sur son homonyme du hub
I.poster("/comptes", acte="creer", nom="Chef", genre="personnel"); assert un("SELECT cle FROM comptes WHERE nom='Chef'") == "chef-2" and A.chercher("chef")
con.execute("INSERT INTO comptes(cle,nom,actif) VALUES('chef','Homonyme',0)"); con.commit(); assert A.chercher("chef") is None; con.execute("DELETE FROM comptes WHERE nom IN ('Homonyme','Chef')"); con.commit(); assert A.chercher("chef")
# un lien d'activation redonné à quelqu'un qui a déjà son compte ne lui ferme rien
kc_ = client("camille"); con.execute("INSERT INTO membres(projet,nom,role,compte) VALUES(1,'Camille bis','relecteur','camille')"); con.commit(); assert kc_.lire("/p/1").status_code == 200
I.poster("/comptes", acte="lien", id=un("SELECT id FROM comptes WHERE cle='camille'")); assert un("SELECT lien FROM comptes WHERE cle='camille'") and kc_.lire("/p/1").status_code == 200 and kc_.lire("/").status_code == 200
con.execute("DELETE FROM membres WHERE nom='Camille bis'"); con.execute("UPDATE comptes SET lien=NULL, lien_fin=NULL, attente=NULL WHERE cle='camille'"); con.commit()
# le brouillon du navigateur porte le compte, et ne s'efface qu'après un vrai enregistrement ; l'enregistrement se dit
pa_ = P["Discussion"]; n_v = un("SELECT max(n) FROM versions WHERE partie=?", pa_); t_v = un("SELECT texte FROM versions WHERE partie=? AND n=?", pa_, n_v); assert f'data-cle="chef-1-{pa_}"' in vu(I, f"/p/1/partie/{pa_}/ecrire") and "data-enregistre" not in vu(I, f"/p/1/partie/{pa_}?enregistre=1")
r_ = I.poster(f"/p/1/partie/{pa_}/ecrire", base=n_v, texte=t_v + "\n\nUne phrase de plus."); assert r_.status_code == 302, r_.status_code; h_ = vu(I, r_.location); assert f'data-enregistre="chef-1-{pa_}"' in h_ and f"Version {n_v + 1} enregistrée." in h_ and "data-enregistre" not in vu(I, r_.location)
# l'accueil montre l'échéance d'une thèse
assert "Prochaine échéance" in vu(I, "/")
# une case du manifeste n'est jamais une formule ; ce qui est interne ne passe pas par le proxy de l'environnement
m_ = A.manifeste([dict(id=1, nom="=1+1", origine="nominatif", lieu="x", quand="q", taille=None, sha=None, nature="brute", licence="+2", issu=None, script="@SUM(A1)")], {}).split("\n")[1].split("\t"); assert m_[0] == "'=1+1" and m_[6] == "'+2" and m_[8] == "'@SUM(A1)"
os.environ["http_proxy"] = "http://127.0.0.1:9"; pr_ = lambda o: [h for h in o.handlers if isinstance(h, urllib.request.ProxyHandler)]; assert pr_(donnees.ouvreur()) and not pr_(donnees.ouvreur(True)) and A.du_reseau("http://127.0.0.1:1/x") and not A.du_reseau("http://8.8.8.8/x"); del os.environ["http_proxy"]
# une troisième conversion attend, puis rend la main avec un message
document.PLACES.acquire(); document.PLACES.acquire()
try:
    with document.place(.05): raise SystemExit("une troisième conversion est passée")
except document.Occupe: assert A.occupe(None)[1] == 503
finally: document.PLACES.release(); document.PLACES.release()
# des références mal formées dans un zip : laissées de côté, et dites
zb_ = io.BytesIO()
with zipfile.ZipFile(zb_, "w") as z_: z_.writestr("manuscrit.md", "# Titre\n\n## Introduction\n\nUn texte [@a2020].\n"); z_.writestr("references.json", json.dumps([{"id": "a2020", "title": "Bon", "author": [{"family": "A"}], "issued": {"date-parts": [[2020]]}}, {"id": "b", "title": "T", "author": "Main B"}, {"id": "c", "title": "T", "DOI": 12}, {"id": "e", "title": "T", "issued": {"date-parts": [2021]}}, "pas une fiche", {"title": "sans clé"}]))
doc_ = importer.lire_zip(zb_.getvalue(), A.cle_libre, saine=A.ref_saine); assert [k for k, _ in doc_["refs"]] == ["a2020"] and any("5 références mal formées" in a for a in doc_["alertes"]), (doc_["refs"], doc_["alertes"])
# le texte d'un PDF est borné
if shutil.which("pdftotext"):
    pdf_ = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 300]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n4 0 obj<</Length 48>>stream\nBT /F1 12 Tf 20 200 Td (Bonjour le guide) Tj ET\nendstream endobj\n5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
    assert "Bonjour le guide" in ia.texte_pdf(pdf_) and ia.texte_pdf(pdf_, 7) == "Bonjour"
    try: ia.texte_pdf(b"%PDF-1.4 rien"); raise SystemExit("un PDF illisible passe")
    except subprocess.CalledProcessError: pass
dd = d / "demo"; (dd / "visites").mkdir(parents=True); m = A.ouvrir(dd / "demo.db"); maquette.semer(m); maquette.guide(m); m.close(); A.app.config.update(DB=str(dd / "demo.db"), VISITES=str(dd / "visites"), MAGOS=None); A.app.config["PORTE"].oublier()
z = A.app.test_client(); assert entrer(z, "soffoet", "soffoet").status_code == 303 and z.get("/").status_code == 200 and entrer(A.app.test_client(), "chef", "chef", code(OTP, 1)).status_code == 401
V, W = client("soffoet"), client("soffoet"); V.lire("/"); W.lire("/"); V.poster("/p/1/proprietes", acte="titre", titre="Titre de V", langue="fr"); assert b"Titre de V" in V.lire("/").data and b"Titre de V" not in W.lire("/").data and len(list((dd / "visites").iterdir())) == 3
assert V.poster("/p/1/references", acte="verifier").status_code == 403 and V.lire("/destinations").status_code == 403 and "rétractée" in V.lire("/p/1/references").get_data(as_text=True) and "7 lues." in V.lire("/p/1/appuis").get_data(as_text=True) and V.poster("/p/1/appuis", acte="lire").status_code == 409 and "Interligne de 1,5" in V.lire("/p/1/ia").get_data(as_text=True)
# la visionneuse de démonstration : les jeux donnés par un chemin déclaré, dans la copie du visiteur
im_ = d / "im"; (im_ / "Lames").mkdir(parents=True); (im_ / "Lames" / "a.png").write_bytes(b"x"); (d / "ailleurs").mkdir(); (im_ / "Lames" / "credits.txt").write_text("Une autrice, CC BY 4.0. Un auteur, CC0. Les deux, CC BY 4.0."); A.app.config.update(OCULARIUM="https://ocu.exemple", LIAISON="k" * 64, RACINES_DONNEES=[str(im_)])
m = A.ouvrir(dd / "demo.db"); maquette.dossiers(m, [str(im_)]); m.close(); X_ = client("soffoet"); X_.lire("/"); Y_ = client("soffoet"); Y_.lire("/"); h_ = X_.lire("/p/1/donnees").get_data(as_text=True); assert "Lames : images publiques" in h_ and "licence : CC BY 4.0, CC0<" in h_ and "https://ocu.exemple/m/1/" in h_
def billet_(v): return A.URLSafeTimedSerializer("k" * 64, salt="passe").loads(A.urllib.parse.unquote(v.lire("/passe?etat=" + "a" * 32).headers["Location"].split("billet=")[1]))
def vues_(b_, **k): return A.app.test_client().get("/liaison", headers={"X-Liaison": "k" * 64, "X-Compte": b_["c"], "X-Jeton": b_["j"]} | k)
bx, by = billet_(X_), billet_(Y_); assert bx["c"] == by["c"] == "soffoet" and bx["j"] != by["j"]
for lieu_ in (im_ / "Lames" / "a.png", d / "ailleurs"): r_ = X_.poster("/p/1/donnees", nom="Chez X", nature="brute", origine="chemin", lieu=str(lieu_)); assert r_.status_code in (302, 303), (r_.status_code, r_.get_data(as_text=True)[:3000])
rx, ry = vues_(bx).get_json(), vues_(by).get_json(); assert not rx["lecture"] and rx["projets"][0]["peut"] and rx["espace"] != ry["espace"] and rx["espace"] in bx["j"] and [x["chemin"] for x in rx["projets"][0]["donnees"]] == [str(im_ / "Lames"), str(im_ / "Lames" / "a.png")] and [x["chemin"] for x in ry["projets"][0]["donnees"]] == [str(im_ / "Lames")], (rx, ry)
n_ = len(list((dd / "visites").iterdir())); assert [vues_(bx | {"j": bx["j"].split(".")[0] + x}).status_code for x in ("", ".", "." + "0" * 32, "./../..")] == [401] * 4 and vues_(bx, **{"CF-Connecting-IP": "1.1.1.1"}).status_code == 401 and len(list((dd / "visites").iterdir())) == n_ and not list((dd / "visites").glob("*/liaison.key"))
def orig_(b_): return next(p for p in vues_(b_).json["projets"] if p["id"] == 1)["originaux"]
def lie_(b_, u_, **f): return getattr(A.app.test_client(), "post" if f else "get")(u_, headers={"X-Liaison": "k" * 64, "X-Compte": b_["c"], "X-Jeton": b_["j"]}, data=f or None)
f0_ = next(iter(orig_(bx))); n0_ = orig_(bx)[f0_]["nom"]; assert lie_(bx, f"/p/1/original/{f0_}").status_code == 200; gros_ = io.BytesIO(); Image.effect_noise((1100, 1100), 90).save(gros_, "PNG"); assert len(gros_.getvalue()) > 1 << 20
def pose_(b_, o_, **f): return re.search(r"ajoutee=([^&]+)", lie_(b_, "/p/1/figures", image=(io.BytesIO(o_), "x.png"), cle="gros", **f).location)[1]
c_ = pose_(bx, gros_.getvalue()); f1_ = next(k_ for k_, x_ in orig_(bx).items() if x_["nom"] == c_); pose_(bx, img, remplace=c_, source=f"/figure/{f1_}?x=0&y=0&w=9&h=9"); assert f1_ in orig_(bx) and lie_(bx, f"/p/1/original/{f1_}").status_code == 200      # la démonstration ne garde pas un gros ancien, sauf s'il porte les marques
pose_(bx, img, remplace=c_); assert f1_ not in orig_(bx) and lie_(bx, f"/p/1/original/{f1_}").status_code == 404 and not list((dd / "visites").glob(f"*/figures/{f1_}"))
A.app.config.update(OCULARIUM="", LIAISON="", RACINES_DONNEES=[]); assert "Ocularium" not in V.lire("/p/1/donnees").get_data(as_text=True)
for u in ("/", "/nouveau", "/archives", "/p/1", "/p/1/figures", "/p/1/planche", "/p/1/sigles", "/p/1/permis", "/p/1/mails", "/p/1/envoyer", "/p/1/proprietes"): assert V.lire(u).status_code == 200, u
# dans la démonstration, on joue aussi les rôles de son propre manuscrit
n_ = re.search(r"\d+", V.poster("/nouveau", genre="article", langue="fr", role="directeur", titre="Mien", nom="Moi").location)[0]; V.poster(f"/p/{n_}/proprietes", acte="membre", nom="Plume", role="interne"); i_ = re.search(r'value="(\d+)"[^>]*>rédaction · Plume', V.lire(f"/p/{n_}").get_data(as_text=True))[1]; V.poster(f"/p/{n_}/comme", membre=i_); assert V.lire(f"/p/{n_}/partie/{re.search(r'/partie/(\d+)', V.lire(f'/p/{n_}').get_data(as_text=True))[1]}/ecrire").status_code == 200
# compte de présentation : seul à voir le vrai manuscrit, même dans un navigateur qui passe d'un compte à l'autre
(d / "priv" / "base" / "visites").mkdir(); A.app.config["PRIVE"] = json.loads((d / "priv" / "base" / "compte.json").read_text()) | {"db": str(d / "priv" / "base" / "demo.db")}; k = A.app.test_client(); vu = lambda k: "Secret paper" in k.get("/").get_data(as_text=True)
assert entrer(k, "presentation", "soffoet", ip="8").status_code == 401 and entrer(k, "presentation", mp, ip="8").status_code == 303 and vu(k) and k.get("/p/2").status_code == 200 and "presentation" not in A.app.test_client().get("/connexion").get_data(as_text=True)
k.post("/deconnexion", headers={"Origin": "http://localhost"}); entrer(k, "soffoet", "soffoet", ip="8"); assert not vu(k) and k.get("/p/2").status_code == 404 and k.get("/p/1").status_code == 200

# régressions audit : plages géantes, IA sans JSON, URL sans utilisateur mais avec mot de passe, remplacement + nettoyage, multi-hôtes, IP hors boucle locale, permis.docx sur article
assert importer.lire("# Intro\n\nVoir [1-999999999].\n\n# References\n\n1. A. T. 2020.", cle_libre=lambda c, p: "r1")["parties"] == [("Intro", "Voir [1-999999999].")]
try: ia.lire_guide("Règle. " * 9, None, lambda m, *_: ia.valide("Aucune règle trouvée.")); raise SystemExit("un passage du guide non lu doit se voir")
except ValueError: pass      # la fiche affiche « échec de la lecture » : jamais « lu » avec un trou dedans
import donnees as DN_
assert not any(DN_.adresse_permise(u, ["http://h:1/a"]) for u in ("http://:secret@h:1/a/x.csv", "http://h:1/a/%25252e%25252e/b", "http://h:1/a/..\\b"))
with A.app.test_request_context("/connexion", headers={"CF-Connecting-IP": "1.2.3.4"}, environ_base={"REMOTE_ADDR": "198.51.100.7"}): assert A.app.config["PORTE"].ip() == "198.51.100.7"
with A.app.test_request_context("/connexion", headers={"CF-Connecting-IP": "1.2.3.4"}, environ_base={"REMOTE_ADDR": "127.0.0.1"}): assert A.app.config["PORTE"].ip() == "1.2.3.4"
with A.app.test_request_context("/connexion", headers={"CF-Connecting-IP": "1.2.3.4"}, environ_base={"REMOTE_ADDR": "<local>"}): assert A.app.config["PORTE"].ip() == "1.2.3.4"      # prise Unix de la démo, vue par Werkzeug : sinon tous les visiteurs partagent une adresse
# remplacement d'un CSV par un XLSX : extension mise à jour, fiche lisible, ancien fichier supprimé, nom suspect refusé
import openpyxl
wb = openpyxl.Workbook(); ws = wb.active; ws.append(["groupe", "score"]); ws.append(["a", 1]); ws.append(["b", 2]); xb = io.BytesIO(); wb.save(xb)
assert V.poster("/p/1/donnees", nom="Rempl", nature="traitée", origine="fichier", fichier=(io.BytesIO(b"a;b\n1;2\n"), "orig.csv")).status_code == 302
dv = A.Path(dd / "visites"); r_v = V.lire("/p/1/donnees").get_data(as_text=True); did_ = int(re.findall(r'/p/1/donnees/(\d+)"><b>Rempl</b>', r_v)[-1])
assert V.poster(f"/p/1/donnees/{did_}", acte="remplacer", fichier=(io.BytesIO(b"a;b\n1;2\n"), "26P1234.csv")).status_code == 400
anc_ = list(dv.glob("*/donnees/*.csv")); assert V.poster(f"/p/1/donnees/{did_}", acte="remplacer", fichier=(io.BytesIO(xb.getvalue()), "neuf.xlsx")).status_code == 302
assert "neuf.xlsx" in V.lire(f"/p/1/donnees/{did_}").get_data(as_text=True) and "score" in V.lire(f"/p/1/donnees/{did_}").get_data(as_text=True) and len(list(dv.glob("*/donnees/*.csv"))) == len(anc_) and "Versions précédentes" in V.lire(f"/p/1/donnees/{did_}").get_data(as_text=True)      # en démonstration, une petite version précédente se garde, une grosse non
for x_ in (b"a;b\n" + b"1;2\n" * 300_000, b"a;b\n3;4\n"): assert V.poster(f"/p/1/donnees/{did_}", acte="remplacer", fichier=(io.BytesIO(x_), "gros.csv")).status_code == 302
assert not [f for f in dv.glob("*/donnees/*.csv") if f.stat().st_size > 1 << 20]
assert V.poster("/p/1/references", acte="retirer", ref="pas-un-entier").status_code == 302
assert V.lire(f"/p/{n_}/permis.docx").status_code == 404
# multi-hôtes : cookies Secure, Origin accepté et lien d'invitation sans espace
hote0 = A.app.config["HOTE"]; A.app.config["HOTE"] = "un.exemple deux.exemple"; A.app.config["PORTE"].hotes = A.app.config["HOTE"].split()
r_p = V.post("/parametres", base_url="https://deux.exemple", data={"theme": "clair"}, headers={"Origin": "https://deux.exemple"})
assert r_p.status_code == 401
with A.app.test_client() as km:
    with km.session_transaction(base_url="https://deux.exemple") as s: s.update(c="soffoet", j=A.app.config["PORTE"].jeton(A.chercher("soffoet")))
    r_p = km.post("/parametres", base_url="https://deux.exemple", data={"theme": "clair"}, headers={"Origin": "https://deux.exemple"})
    assert r_p.status_code == 302 and any("affichage=" in h and "Secure" in h for h in r_p.headers.getlist("Set-Cookie"))
assert A.inviter(con, un("SELECT id FROM comptes LIMIT 1")).startswith("https://un.exemple/invitation/")
A.app.config["HOTE"] = hote0; A.app.config["PORTE"].hotes = hote0.split()
print("OK")
