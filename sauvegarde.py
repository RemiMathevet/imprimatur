"""Sauvegarder la base, les figures et les données, vérifier la copie, y revenir. Sans danger pendant que le service tourne, sauf « revenir » : l'arrêter avant.

    python sauvegarde.py faire    BASE.db DOSSIER
    python sauvegarde.py verifier DOSSIER
    python sauvegarde.py revenir  DOSSIER BASE.db [2026-12-26_02h30]

DOSSIER : base/ (une copie datée par jour), figures/ et donnees/ (chaque fichier une seule fois), etat.json (ce qu'il s'est passé en dernier).
N'y vont pas : la clé d'IA, les jetons des bases de livres, le mot de passe des mails, les clés de session. Après un retour, on les redonne et chacun se reconnecte."""
import fcntl, hashlib, json, os, re, shutil, sqlite3, sys, time
from datetime import datetime
from pathlib import Path

GARDER, MOIS = 14, 12                           # les 14 dernières copies, puis la première de chaque mois pendant un an. ponytail: une figure retirée reste dans le dossier ; à trier si la place manque


def ecrire(chemin, texte): t = chemin.with_name(chemin.name + ".neuf"); t.write_text(texte, encoding="utf-8"); os.replace(t, chemin)


def sain(f):
    """Un fichier déposé porte le début de son empreinte : on la refait. Les dessins livrés avec la thèse fictive n'en ont pas."""
    if not f.is_file() or not re.fullmatch("[0-9a-f]{24}", f.stem): return f.is_file() and f.stat().st_size > 0
    with open(f, "rb") as x: return hashlib.file_digest(x, "sha256").hexdigest().startswith(f.stem)


def copier(a, b):
    """Entier ou pas du tout, et sur le disque avant de porter son nom."""
    t = b.with_name("." + b.name + ".neuf")
    with open(a, "rb") as x, open(t, "wb") as y: shutil.copyfileobj(x, y, 1 << 20); y.flush(); os.fsync(y.fileno())
    os.replace(t, b)


def attendus(base):
    """Les fichiers dont cette copie de la base a besoin."""
    c = sqlite3.connect(f"file:{base}?mode=ro", uri=True)
    try:
        if (x := c.execute("PRAGMA integrity_check").fetchone()[0]) != "ok": raise ValueError("copie de la base abîmée : " + x[:80])
        A = {("donnees" if g == "donnees" else "figures", f) for g, f in c.execute("SELECT DISTINCT genre, fichier FROM anciens")} if c.execute("SELECT 1 FROM sqlite_master WHERE name='anciens'").fetchone() else set()      # une copie d'avant la version 11 n'a pas d'historique
        for f, s in c.execute(f"SELECT fichier, {'source' if c.execute("SELECT 1 FROM pragma_table_info('images') WHERE name='source'").fetchone() else 'NULL'} FROM images"):
            A |= {("figures", f)} | ({("figures", m[1])} if (m := re.match(r"/figure/([\w-]+\.\w+)\?", s or "")) else set())      # et l'image d'où part une figure annotée
        return A | {("donnees", f) for f, in c.execute("SELECT DISTINCT copie FROM donnees WHERE copie IS NOT NULL")}, c.execute("SELECT count(*) FROM projets").fetchone()[0]
    finally: c.close()


def copies(dossier): return sorted(p for p in (Path(dossier) / "base").glob("*.db") if re.fullmatch(r"\d{4}-\d\d-\d\d_\d\dh\d\d", p.stem))


def etat(dossier):
    try: return json.loads((Path(dossier) / "etat.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): return {}


def faire(db, dossier):
    """Rend l'état écrit dans etat.json. Un échec y est noté aussi, à côté de la dernière réussite."""
    db, D = Path(db), Path(dossier)
    try:
        for x in ("base", "figures", "donnees"): (D / x).mkdir(parents=True, exist_ok=True); os.chmod(D / x, 0o700)
        with open(D / ".verrou", "w") as v:
            fcntl.flock(v, fcntl.LOCK_EX); nom = f"{datetime.now():%Y-%m-%d_%Hh%M}"; t = D / "base" / ".en-cours"
            for x in (t, *D.glob("*/.*.neuf")): x.unlink(missing_ok=True)      # restes d'une copie coupée net
            a, b = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=60), sqlite3.connect(t)
            try: a.backup(b)                    # la base d'abord : tout ce qu'elle nomme est déjà sur le disque
            finally: a.close(); b.close()
            besoin, n = attendus(t); neufs = 0; abimes = set()
            for x in ("figures", "donnees"):
                for f in (db.with_name(x).iterdir() if db.with_name(x).is_dir() else ()):
                    try:
                        if not f.is_file() or f.name[0] == ".": continue
                        bon = sain(f); g = D / x / f.name      # l'empreinte, pas la taille : un fichier abîmé garde souvent la sienne
                        if not bon: abimes.add(f"{x}/{f.name}")      # le fichier du service est abîmé : il ne remplace pas la bonne copie, et il est signalé
                        if bon and not sain(g): copier(f, g); neufs += 1      # copie absente, ou abîmée à son tour : refaite
                    except FileNotFoundError: pass      # retiré du manuscrit entre-temps
            manque = sorted({f"{x}/{f}" for x, f in besoin if not (D / x / f).is_file()} | abimes)
            with open(t, "rb") as f: os.fsync(f.fileno())
            os.replace(t, D / "base" / f"{nom}.db"); L = copies(D); mois = {p.stem[:7]: p for p in reversed(L)}
            for p in set(L[:-GARDER]) - set([mois[m] for m in sorted(mois)][-MOIS:]): p.unlink()
            e = dict(quand=f"{datetime.now():%Y-%m-%dT%H:%M:%S}", copie=nom, manuscrits=n, fichiers=len(besoin), neufs=neufs, manque=manque, octets=sum(f.stat().st_size for f in D.rglob("*") if f.is_file()), meme_disque=os.stat(db).st_dev == os.stat(D).st_dev)
            ecrire(D / "etat.json", json.dumps(e, ensure_ascii=False)); return e
    except Exception as x:
        e = etat(D) | {"echec": f"{datetime.now():%Y-%m-%dT%H:%M:%S}", "raison": "dossier absent ou fermé" if isinstance(x, (PermissionError, FileNotFoundError, NotADirectoryError)) else "plus de place" if getattr(x, "errno", 0) == 28 else "base illisible ou occupée" if isinstance(x, sqlite3.Error) else f"{type(x).__name__}"}
        try: ecrire(D / "etat.json", json.dumps(e, ensure_ascii=False))
        except OSError: pass
        return e


def verifier(dossier, copie=None):
    """(copie, nombre de manuscrits, fichiers manquants ou abîmés) ; s'arrête si la base ne s'ouvre pas. Un fichier déposé porte le début de son empreinte : on la refait."""
    L = copies(dossier); p = next((x for x in L if x.stem == copie), None) if copie else L[-1] if L else None
    if not p: raise FileNotFoundError("aucune copie" + (f" du {copie}" if copie else "") + f" dans {dossier}")
    besoin, n = attendus(p); return p, n, sorted(f"{x}/{f}" for x, f in besoin if not sain(Path(dossier) / x / f))


def revenir(dossier, db, copie=None):
    """Remet une copie en place. La base présente n'est pas effacée : elle change de nom."""
    with open(Path(dossier) / ".verrou", "w") as v:
        fcntl.flock(v, fcntl.LOCK_EX)           # pas pendant qu'une copie tourne : son ménage pourrait effacer celle qu'on remet
        p, n, manque = verifier(dossier, copie); db = Path(db); vieux = db.with_name(f"{db.stem}_avant_retour_{int(time.time())}.db"); avait = db.exists()
        for x in ("figures", "donnees"):
            db.with_name(x).mkdir(exist_ok=True)
            for f in (Path(dossier) / x).iterdir():
                if f.name[0] != "." and sain(f) and not sain(db.with_name(x) / f.name): copier(f, db.with_name(x) / f.name)      # absent ou abîmé ici : remis depuis la copie, si elle est bonne
        for s in ("", "-journal", "-wal", "-shm"):      # les journaux partent même si la base n'est plus là : laissés à côté de la copie remise, SQLite les rejouerait dessus
            if (j := Path(f"{db}{s}")).exists(): os.replace(j, f"{vieux}{s}")
        copier(p, db); return p.stem, n, manque, vieux if avait else None


if __name__ == "__main__":
    try: quoi, *a = sys.argv[1:]; f = {"faire": faire, "verifier": verifier, "revenir": revenir}[quoi]
    except (ValueError, KeyError): sys.exit(__doc__)
    os.umask(0o077)
    try: r = f(*a)
    except (OSError, ValueError, TypeError, sqlite3.Error) as x: sys.exit(f"Impossible : {x}")
    if quoi == "faire":
        if r.get("echec"): sys.exit(f"Échec : {r['raison']}")
        manque, dit = r["manque"], f"Copie {r['copie']}. Manuscrits : {r['manuscrits']} ; fichiers : {r['fichiers']} ; recopiés cette fois : {r['neufs']}." + (" Attention, même disque que la base." if r["meme_disque"] else "")
    elif quoi == "verifier": manque, dit = r[2], f"Copie {r[0].stem} : la base s'ouvre. Manuscrits : {r[1]}."
    else: manque, dit = r[2], f"Revenu à la copie {r[0]}. Manuscrits : {r[1]}." + (f" L'ancienne base est gardée : {r[3].name}." if r[3] else "")
    print(dit); sys.exit("Fichiers manquants ou abîmés : " + ", ".join(manque[:20]) if manque else 0)
