"""python test_imprimatur.py — base, comptes et réponses de Crossref, de Zotero et du modèle fabriqués ; rien ne sort de la machine."""
import base64, hashlib, io, json, sqlite3, sys, tempfile, zipfile
from datetime import date, timedelta
from pathlib import Path

sys.modules["app"] = sys.modules.get("app") or __import__("app")
import app as A, ia, maquette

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
z = zipfile.ZipFile(io.BytesIO(I.lire("/p/1/export.zip").data)); assert {"manuscrit.md", "references.json", "figures/deroule.png"} == set(z.namelist()) and "](figures/deroule.png){#fig:deroule}" in z.read("manuscrit.md").decode()
if "--sans-soffice" not in sys.argv:
    z = zipfile.ZipFile(io.BytesIO(I.lire("/p/1/export.docx").data)); x = z.read("word/document.xml").decode(); s = x.split("<w:sectPr>")
    assert len(s) == 3 and "footerReference" not in s[1].split("</w:sectPr>")[0] and "oddPage" in s[2] and 'w:start="1"' in s[2] and "PAGE" in z.read("word/footer1.xml").decode() and any(f.startswith("word/media/") for f in z.namelist())
    assert I.lire("/p/1/permis.docx").status_code == 200
print("OK")
