"""python synchro.py --db imprimatur.db publis.json [--controler]
Verse dans Imprimatur des articles tenus ailleurs en Markdown, et se relance quand ils changent. publis.json reste sur le serveur :
{"membres": [{"nom": "…", "role": "interne", "compte": "a b"}, …], "taches": "liste.md", "manuscrits": [{"fichier": "…/manuscript.md", "sections": ["Titre dans la liste"], "membres": […]}]}"""
import argparse, json, re, sys
from pathlib import Path

sys.modules["app"] = sys.modules.get("app") or __import__("app")
import app as A, importer


def a_faire(texte, sections):
    """Puces encore ouvertes des sections voulues : « - [ ] … » ou « - … »."""
    out, dedans = [], False
    for l in texte.splitlines():
        if l.startswith("## "): dedans = any(l[3:].lower().startswith(s.lower()) for s in sections)
        elif dedans and (m := re.match(r"- (?!\[x\])(?:\[ \] )?(.+)", l)): out.append(re.sub(r"[`*]", "", m[1]))
    return out


def synchro(conf):
    for m in conf["manuscrits"]:
        f = Path(m["fichier"]); I = {re.sub(r"\W+", "-", x.stem).strip("-"): x.read_bytes() for d in (f.parent, f.parent / "figures") if d.is_dir() for x in sorted(d.iterdir()) if x.suffix.lower() in (".png", ".jpg", ".jpeg")}
        with A.app.test_request_context():
            doc = importer.lire(f.read_text(encoding="utf-8"), I, None, A.cle_libre); M = m.get("membres") or conf["membres"]; p = A.un("SELECT id FROM projets WHERE source=?", str(f)); neuf = not p
            if neuf:
                with A.seul() as c:
                    pid, _ = A.creer(c, doc["titre"], "article", doc["langue"], M[0]["role"], M[0]["nom"], M[0].get("compte"), source=str(f), vide=False)
                    c.executemany("INSERT INTO membres(projet,nom,role,compte) VALUES(?,?,?,?)", [(pid, x["nom"], x["role"], x.get("compte")) for x in M[1:]])
            else: pid = p["id"]
            A.ecrire("UPDATE projets SET titre=?, auteurs=?, des=?, langue=? WHERE id=?", doc["titre"], doc["auteurs"], doc["affiliation"], doc["langue"], pid)
            bilan = A.verser(pid, A.un("SELECT id FROM membres WHERE projet=? ORDER BY id", pid)["id"], doc)
            with A.seul() as c:
                if m.get("sections"): c.execute("DELETE FROM taches WHERE projet=?", (pid,)); c.executemany("INSERT INTO taches(projet,texte) VALUES(?,?)", [(pid, t) for t in a_faire(Path(conf["taches"]).read_text(encoding="utf-8"), m["sections"])])      # sans sections déclarées, la liste d'Imprimatur reste ce qu'elle est
            print(f"{pid} {'créé' if neuf else 'à jour'} : {doc['titre'][:70]} | " + " ; ".join(doc["alertes"] + bilan)); yield pid


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--db", required=True); ap.add_argument("conf"); ap.add_argument("--controler", action="store_true", help="vérifie ensuite chez Crossref les références nouvelles ou changées"); a = ap.parse_args(); A.app.config["DB"] = a.db
    for pid in list(synchro(json.loads(Path(a.conf).read_text(encoding="utf-8")))):
        con = A.ouvrir(a.db); reste = con.execute("SELECT count(*) FROM refs WHERE projet=? AND etat='à vérifier'", (pid,)).fetchone()[0]; con.close()
        if a.controler and reste: A.verifier(a.db, pid)
