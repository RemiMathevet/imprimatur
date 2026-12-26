"""Prépare le compte de présentation de la démonstration : la thèse fictive et UN vrai manuscrit, derrière son propre mot de passe.

    python demo/presenter.py manuscrit.md "Prénom Nom" dossier_prive [--refs imprimatur.db]

Crée le dossier (base, figures, empreinte du mot de passe) à donner à demo/deployer.sh, et « mot_de_passe.txt » À CÔTÉ : il n'est jamais envoyé.
--refs : reprend le contrôle Crossref déjà fait dans une instance, la démonstration n'ayant pas internet. Le manuscrit n'entre jamais dans le dépôt ni dans l'image."""
import argparse, json, os, secrets, shutil, sqlite3, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import maquette, porte, synchro

CLE = "presentation"


def preparer(manuscrit, nom, sortie, refs=None):
    d = Path(sortie); mdp_f = d.with_name("mot_de_passe.txt"); d.parent.mkdir(exist_ok=True, mode=0o700); shutil.rmtree(d, ignore_errors=True); d.mkdir(mode=0o700); A = synchro.A
    A.app.config.update(DB=str(d / "demo.db")); con = A.ouvrir(d / "demo.db"); maquette.semer(con)
    pid, = synchro.synchro({"manuscrits": [{"fichier": str(Path(manuscrit).resolve()), "membres": [{"nom": nom, "role": "interne", "compte": CLE}]}]})
    if refs:
        s = sqlite3.connect(f"file:{refs}?mode=ro", uri=True)
        try: con.executemany("UPDATE refs SET etat=?, detail=?, verifie=? WHERE projet=? AND csl=?", [(e, x, v, pid, c) for e, x, v, c in s.execute("SELECT etat, detail, verifie, csl FROM refs WHERE verifie IS NOT NULL")])
        finally: s.close()
    con.execute("UPDATE projets SET source=NULL WHERE id=?", (pid,)); con.commit(); con.execute("PRAGMA wal_checkpoint(TRUNCATE)"); con.close()
    mdp = mdp_f.read_text().strip() if mdp_f.exists() else "-".join(secrets.token_hex(2) for _ in range(5))      # 80 bits ; gardé d'une préparation à l'autre
    with open(os.open(mdp_f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f: f.write(mdp + "\n")
    (d / "compte.json").write_text(json.dumps({"cle": CLE, "mdp": porte.hacher(mdp)})); return pid, mdp_f


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); [ap.add_argument(x) for x in ("manuscrit", "nom", "sortie")]; ap.add_argument("--refs"); a = ap.parse_args()
    print(f"Compte « {CLE} », mot de passe dans {preparer(a.manuscrit, a.nom, a.sortie, a.refs)[1]}")
