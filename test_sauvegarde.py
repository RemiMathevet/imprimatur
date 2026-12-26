"""python test_sauvegarde.py — sauvegarde et retour (écritures en cours, arrêt brutal, disque plein, fichier abîmé), puis mails par un serveur SMTP fabriqué. Rien ne sort de la machine."""
import json, os, re, resource, shutil, signal, socketserver, sqlite3, ssl, subprocess, sys, tempfile, threading, time
from datetime import datetime, timedelta
from pathlib import Path

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.modules["app"] = sys.modules.get("app") or __import__("app")
import app as A, courrier, porte, sauvegarde as S
from test_solidite import Client, fichiers, monde, tout, valeur

ICI = Path(__file__).parent; d, con = monde(); base = d / "t.db"; D = Path(tempfile.mkdtemp()) / "svg"
for x in ("figures", "donnees"): (d / x).mkdir(exist_ok=True)
import hashlib
def poser(sorte, octets, ext): f = f"{hashlib.sha256(octets).hexdigest()[:24]}.{ext}"; (d / sorte / f).write_bytes(octets); return f
f1 = poser("figures", b"image" * 9000, "png"); con.execute("INSERT INTO images(projet,cle,fichier,largeur,hauteur,quand) VALUES(1,'essai',?,1,1,'x')", (f1,))
f2 = poser("donnees", b"a;b\n1;2\n", "csv"); con.execute("INSERT INTO donnees(projet,nom,nature,origine,lieu,copie,sha,quand,etat) VALUES(1,'T','traitée','fichier','t.csv',?,'x','x','copie figée')", (f2,)); con.commit()

# ---------- copie, vérification, retour
for f, in con.execute("SELECT DISTINCT copie FROM donnees WHERE copie IS NOT NULL").fetchall():
    if not (d / "donnees" / f).exists(): con.execute("DELETE FROM donnees WHERE copie=?", (f,))
con.commit(); e = S.faire(base, D); assert not e.get("echec") and not e["manque"] and e["manuscrits"] == valeur(con, "SELECT count(*) FROM projets") and e["fichiers"] >= 2, e
assert S.faire(base, D)["neufs"] == 0                                                   # rien n'est recopié deux fois
assert all((x.stat().st_mode & 0o077) == 0 for x in D.rglob("*") if x.is_dir()), "dossiers ouverts à d'autres"
assert not [x for x in D.rglob("*") if x.name.endswith((".key", ".json")) and x.name != "etat.json"], "un secret est parti dans la sauvegarde"
avant, photo = tout(con), {k: v for k, v in fichiers(d).items() if k.startswith(("figures", "donnees"))}
con.execute("UPDATE projets SET titre='après la copie'"); con.commit(); con.close(); shutil.rmtree(d / "figures"); (d / "donnees" / f2).unlink()
nom, n, manque, vieux = S.revenir(D, base); assert not manque and vieux.exists()
con = A.ouvrir(base); assert tout(con) == avant and {k: v for k, v in fichiers(d).items() if k.startswith(("figures", "donnees")) and "avant_retour" not in k} == photo
c = sqlite3.connect(vieux); assert valeur(c, "SELECT titre FROM projets") == "après la copie"; c.close()          # la base remplacée n'est pas perdue
# un fichier abîmé ou absent se voit, une copie de base abîmée s'arrête
(D / "figures" / f1).write_bytes(b"imagE" * 9000); assert S.verifier(D)[2] == [f"figures/{f1}"]; (D / "figures" / f1).unlink(); assert S.verifier(D)[2] == [f"figures/{f1}"]; assert S.faire(base, D)["neufs"] == 1 and not S.verifier(D)[2]
(d / "figures" / f1).rename(d / "cache"); (D / "figures" / f1).unlink(); assert S.faire(base, D)["manque"] == [f"figures/{f1}"]; (d / "cache").rename(d / "figures" / f1); S.faire(base, D)
x = S.copies(D)[-1]; bon = x.read_bytes(); x.write_bytes(bon[:4096] + os.urandom(8192) + bon[12288:])
try: S.verifier(D); raise SystemExit("une base abîmée passe")
except (ValueError, sqlite3.DatabaseError): pass
x.write_bytes(bon)
for mauvais in ("2020-01-01_00h00", "../t"):
    try: S.revenir(D, base, mauvais); raise SystemExit("copie inconnue acceptée")
    except FileNotFoundError: pass

# le fichier du service est tronqué : il ne remplace pas la bonne copie, la sauvegarde le dit, et le retour le répare
S.faire(base, D); f_ = d / "figures" / f1; bon_ = f_.read_bytes(); f_.write_bytes(bon_[:100]); e = S.faire(base, D)
assert e["manque"] == [f"figures/{f1}"] and (D / "figures" / f1).read_bytes() == bon_ and not S.verifier(D)[2] and S.etat(D)["manque"] == [f"figures/{f1}"], e
con.close(); S.revenir(D, base); con = A.ouvrir(base); assert f_.read_bytes() == bon_ and not S.faire(base, D)["manque"]
(D / "figures" / f1).write_bytes(bon_[:100]); assert S.faire(base, D)["neufs"] == 1 and (D / "figures" / f1).read_bytes() == bon_      # à l'inverse, une copie abîmée est refaite depuis le bon fichier
# abîmé sans changer de taille (un octet retourné) : c'est l'empreinte qui juge, des deux côtés
tordu_ = bytes([bon_[0] ^ 1]) + bon_[1:]; assert len(tordu_) == len(bon_) and S.sain(f_)
f_.write_bytes(tordu_); e = S.faire(base, D); assert e["manque"] == [f"figures/{f1}"] and (D / "figures" / f1).read_bytes() == bon_, e
f_.write_bytes(bon_); (D / "figures" / f1).write_bytes(tordu_); e = S.faire(base, D); assert e["neufs"] == 1 and not e["manque"] and (D / "figures" / f1).read_bytes() == bon_, e
# la base a été retirée à la main, ses journaux sont restés : ils ne se rejouent pas sur la copie remise
con.close(); base.rename(base.with_name("retiree.db")); Path(f"{base}-wal").write_bytes(b"journal d'une autre base"); nom, n, manque, vieux = S.revenir(D, base)
assert vieux is None and not Path(f"{base}-wal").exists() and any(x.read_bytes() == b"journal d'une autre base" for x in base.parent.glob("*_avant_retour_*.db-wal")) and S.sqlite3.connect(base).execute("PRAGMA integrity_check").fetchone()[0] == "ok"; con = A.ouvrir(base)

# ---------- tri : les 14 dernières, puis la première de chaque mois pendant un an
T = Path(tempfile.mkdtemp()); (T / "base").mkdir(); j = datetime.now()
for i in range(1, 800): shutil.copy(x, T / "base" / f"{j - timedelta(i):%Y-%m-%d}_02h30.db") if i < 40 or (j - timedelta(i)).day < 3 else None
S.faire(base, T); L = [p.stem for p in S.copies(T)]; assert len({p[:10] for p in L[-14:]}) == 14 and 12 <= len(L) <= 26 and len({p[:7] for p in L}) >= 12 and all(p[8:10] == "01" for p in L[:-15]), L

# ---------- échecs : notés, sans effacer la dernière réussite
r = S.faire(d / "absente.db", D); assert r["echec"] and r["quand"] and S.etat(D)["raison"] and not S.faire(base, D).get("echec")
plein = subprocess.run([sys.executable, "-c", f"import resource, signal, sauvegarde as S; signal.signal(signal.SIGXFSZ, signal.SIG_IGN); resource.setrlimit(resource.RLIMIT_FSIZE, (20000, 20000)); print(S.faire({str(base)!r}, {str(T / 'plein')!r}))"], cwd=ICI, capture_output=True, text=True); assert "echec" in plein.stdout and not S.copies(T / "plein"), plein

# ---------- pendant qu'on écrit, et coupé net : toute copie qui porte son nom est bonne
stop, tours = threading.Event(), [0]
def ecrivain():
    k = A.ouvrir(base)
    while not stop.is_set():
        o = os.urandom(3000); f = poser("figures", o, "png")
        with k: k.execute("INSERT INTO images(projet,cle,fichier,largeur,hauteur,quand) VALUES(1,?,?,1,1,'x')", (f, f)); k.execute("UPDATE projets SET titre=?", (f,))
        tours[0] += 1; time.sleep(.002)
    k.close()
t = threading.Thread(target=ecrivain); t.start(); coupes = milieu = 0
for i in range(25):
    if i % 5 == 0: e = S.faire(base, D); assert not e.get("echec") and not e["manque"], e
    gros = poser("figures", os.urandom(1 << 24), "png")      # de quoi être coupé au milieu d'un fichier
    p = subprocess.Popen([sys.executable, str(ICI / "sauvegarde.py"), "faire", str(base), str(D)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); time.sleep(.02 + i * .003); coupes += p.poll() is None; p.kill(); p.wait(); milieu += bool([*D.glob("*/.*.neuf"), *D.glob("base/.en-cours")]); assert not S.verifier(D)[2], i; (d / "figures" / gros).unlink()
stop.set(); t.join(); assert tours[0] > 20 and milieu > 3, (tours, coupes, milieu); e = S.faire(base, D); assert not e.get("echec") and not S.verifier(D)[2] and not [*D.glob("*/.*")]

# ---------- dans la page : l'administrateur seul, et l'accueil prévient
con.execute("UPDATE comptes SET mail='chef@exemple.fr' WHERE cle='chef'"); con.commit()
C, K = Client("a"), Client("i"); lit = lambda k, u: k.lire(u).get_data(as_text=True)
assert "ne copie rien lui-même" in lit(C, "/parametres"); A.app.config["SAUVEGARDE"] = str(D); h = lit(C, "/parametres"); assert "Dernière copie réussie" in h and str(D) in h and str(D) not in lit(K, "/parametres") and K.poster("/parametres/sauvegarde").status_code == 403
q = S.etat(D)["quand"]; time.sleep(1.1); assert C.poster("/parametres/sauvegarde").status_code == 302 and S.etat(D)["quand"] > q and "sauvegarde récente" not in lit(C, "/")
S.ecrire(D / "etat.json", json.dumps(S.etat(D) | {"quand": "2026-01-01T00:00:00"})); assert "sauvegarde récente" in lit(C, "/") and "sauvegarde récente" not in lit(K, "/")
A.app.config["SAUVEGARDE"] = "/proc/nulle-part"; C.poster("/parametres/sauvegarde"); assert "a échoué" in lit(C, "/parametres") and "a échoué" in lit(C, "/"); A.app.config["SAUVEGARDE"] = None; A.ETAT_SAUVE.clear()


# ---------- mails : un serveur SMTP fabriqué, en clair ou en STARTTLS
RECU, SESSIONS, MDP = [], [], "s3cret-du-service"
class Poste(socketserver.StreamRequestHandler):
    tls, refuse = None, ""
    def dire(self, x): self.wfile.write(x.encode() + b"\r\n"); self.wfile.flush()
    def handle(self):
        ch = False; a = compte = None; self.dire("220 essai"); SESSIONS.append(1)
        while (l := self.rfile.readline().decode().strip()):
            v = l.upper()
            if v.startswith("EHLO"): self.dire("250-essai"); self.dire("250-AUTH PLAIN" if ch or not self.tls else "250-STARTTLS"); self.dire("250 OK")
            elif v == "STARTTLS":
                self.dire("220 vas-y")
                try: self.request = self.tls.wrap_socket(self.request, server_side=True)
                except (ssl.SSLError, OSError): return
                self.rfile, self.wfile, ch = self.request.makefile("rb"), self.request.makefile("wb"), True
            elif v.startswith("AUTH"): import base64; compte = base64.b64decode(l.split()[-1]).decode().split("\0")[1:]; self.dire("235 ok" if compte[1] == MDP else "535 non : mot de passe s3cret attendu")
            elif v.startswith("RCPT"): a = re.search("<(.*)>", l)[1]; self.dire("550 inconnu" if a == Poste.refuse else "250 ok")
            elif v == "DATA":
                self.dire("354 va"); m = b""
                while (x := self.rfile.readline()) != b".\r\n": m += x
                RECU.append((a, compte, ch, m.decode())); self.dire("250 pris")
            elif v == "QUIT": self.dire("221 au revoir"); return
            else: self.dire("250 ok")
def poste(tls=None): s = socketserver.ThreadingTCPServer(("127.0.0.1", 0), type("P", (Poste,), {"tls": tls})); s.daemon_threads = True; threading.Thread(target=s.serve_forever, daemon=True).start(); return str(s.server_address[1])

secret = A.reglage("courrier"); A.app.config["MAIL_SCRIPT"] = None
def regle(k=C, **f): r = k.poster("/parametres/mails", {"acte": "garder", "serveur": "127.0.0.1", "mode": "clair", "compte": "", "mdp": "", "expediteur": "imprimatur@exemple.fr", "essai": "chef@exemple.fr"} | f); return r.status_code, r.get_data(as_text=True)
clair = poste(); assert regle(K, port=clair)[0] == 403 and not secret.exists()
for f, dit in ((dict(serveur=""), "nom du serveur"), (dict(serveur="a b"), "nom du serveur"), (dict(port="x"), "port est un nombre"), (dict(mode="rien"), "chiffrement"), (dict(expediteur="x"), "expédition"), (dict(expediteur="a@b.fr\nBcc: c@d.fr"), "expédition"), (dict(compte="moi", mdp="m"), "circulerait en clair"), (dict(serveur="8.8.8.8"), "extérieur demande un chiffrement")):
    s, h = regle(**{"port": clair} | f); assert s == 200 and dit in h.replace("&#39;", "'") and not secret.exists(), (f, s)
s, h = regle(port=clair); assert s == 200 and "a pris le mail" in h and RECU[-1][0] == "chef@exemple.fr" and (secret.stat().st_mode & 0o777) == 0o600
Poste.refuse = "chef@exemple.fr"; assert "refuse l&#39;adresse du destinataire" in regle(port=clair)[1]; Poste.refuse = ""
assert "ne répond pas" in regle(port="1")[1]
# STARTTLS : certificat inconnu refusé avant le mot de passe ; reconnu, tout passe
cle = d / "s.pem"; subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", cle, "-out", d / "c.pem", "-days", "2", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"], check=True, capture_output=True)
x = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); x.load_cert_chain(d / "c.pem", cle); sur = poste(x); f = dict(port=sur, serveur="localhost", mode="starttls", compte="moi", mdp=MDP); n = len(RECU)
assert "certificat du serveur n&#39;est pas reconnu" in regle(**f)[1] and len(RECU) == n
os.environ["SSL_CERT_FILE"] = str(d / "c.pem"); s, h = regle(**f); assert "a pris le mail" in h and RECU[-1][1:3] == (["moi", MDP], True), h[:300]
assert "Compte ou mot de passe refusé" in regle(**f | {"mdp": "faux"})[1]; regle(**f)
assert "a pris le mail" in regle(**f | {"mdp": ""})[1] and json.loads(secret.read_text())["mdp"] == MDP                 # vide : on garde l'actuel
assert json.loads(secret.read_text())["mdp"] and regle(**f | {"mdp": "", "serveur": "127.0.0.1"}) and json.loads(secret.read_text())["mdp"] == ""      # autre serveur : le mot de passe ne suit pas
assert "ne propose pas ce chiffrement" in regle(**f | {"port": clair})[1]; regle(**f)
for k, u in ((C, "/parametres"), (C, "/p/1/mails"), (K, "/parametres")): assert MDP not in lit(k, u) and "s3cret" not in lit(k, u)
assert MDP not in tout(con)

# ---------- à chaque personne, à son adresse, avec un plafond ; la thèse fictive n'écrit à personne
def attendre(sql, fin=5):
    t = time.time() + fin
    while valeur(con, sql) and time.time() < t: time.sleep(.02)
con.execute("UPDATE projets SET demo=1 WHERE id=1"); pid = 2; con.execute("INSERT INTO membres(projet,nom,role,compte) VALUES(?,'Dr Essai','directeur','dominique')", (pid,)); con.execute("UPDATE comptes SET mail='dominique@exemple.fr' WHERE cle='dominique'"); con.commit()
def ecrire_a(p, qui):
    with A.app.test_request_context("/"): A.mail(A.un("SELECT * FROM projets WHERE id=?", p), {"nom": qui[0], "role": "directeur", "compte": qui[1], "mail": None}, "Objet é", "Corps", "/p/1")
    attendre("SELECT count(*) FROM mails WHERE parti='envoi en cours'"); return valeur(con, "SELECT parti FROM mails ORDER BY id DESC LIMIT 1")
RECU.clear(); assert ecrire_a(pid, ("Dr Essai", "dominique")) == "envoyé" and RECU[-1][0] == "dominique@exemple.fr" and "Maquette" not in RECU[-1][3]
assert "fictive" in ecrire_a(1, ("Dr Essai", "dominique")) and "pas d'adresse" in ecrire_a(pid, ("Sans", None)) and len(RECU) == 1
con.execute("UPDATE comptes SET actif=0 WHERE cle='dominique'"); con.commit(); assert "pas d'adresse" in ecrire_a(pid, ("Dr Essai", "dominique")); con.execute("UPDATE comptes SET actif=1 WHERE cle='dominique'"); con.commit()
for i in range(A.MAILS_JOUR - 1): assert ecrire_a(pid, ("Dr Essai", "dominique")) == "envoyé"
assert "plafond" in ecrire_a(pid, ("Dr Essai", "dominique")) and len(RECU) == A.MAILS_JOUR and ecrire_a(pid, ("Une autre", "chef")) == "envoyé"      # le plafond est par personne
Poste.refuse = "chef@exemple.fr"; assert "échec de l'envoi" in ecrire_a(pid, ("Une troisième", "chef")); Poste.refuse = ""
secret.write_text("{abîmé"); assert A.lire_courrier() is None and "coupé" in ecrire_a(pid, ("Dr Essai", "dominique")) and C.poster("/parametres/mails", acte="retirer").status_code == 302 and not secret.exists()
print(f"OK : {tours[0]} écritures pendant les copies, {coupes} copies coupées net dont {milieu} au milieu d'un fichier")
