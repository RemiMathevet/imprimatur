"""Thèse FICTIVE de la maquette : personnes, lames et résultats inventés. Les articles cités existent, sauf le DOI piège."""
import hashlib
import json
import random
import re
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path

from PIL import Image, ImageDraw

import donnees, stats
from app import JALONS

FIGURE = Path(__file__).with_name("static") / "deroule.png"

J = lambda n, h=10: (datetime.combine(date.today(), datetime.min.time()) - timedelta(days=n, hours=-h)).isoformat(timespec="seconds")

INTRO1 = """La villite chronique est l'infiltration des villosités placentaires par des lymphocytes T maternels. Quand aucun agent infectieux n'est retrouvé, on parle de villite d'étiologie indéterminée [@redline2007].

Le consensus d'Amsterdam la décrit en deux grades, bas et haut, selon le nombre de villosités contiguës atteintes [@khong2016].

Attribuer ce grade suppose de compter des villosités. Notre objectif était de savoir si deux pathologistes donnent le même grade à la même lame numérique."""
INTRO2 = INTRO1.replace("Notre objectif était de savoir", "Ce compte dépend de l'œil et de la coupe.\n\nNotre objectif était de savoir")

METHODES1 = """## Lames

Nous avons constitué une série fictive de 120 lames de placenta colorées à l'HES et numérisées.

## Lecture

Deux pathologistes ont lu toutes les lames, chacun de son côté. Le grade était bas ou haut, selon les définitions du consensus d'Amsterdam [@khong2016].

## Statistiques

L'accord a été mesuré par le kappa de Cohen [@cohen1960]."""
METHODES2 = METHODES1.replace("Nous avons constitué une série fictive de 120 lames de placenta colorées à l'HES et numérisées.",
                              "La série, fictive, compte 120 lames de placenta colorées à l'hématoxyline-éosine-safran (HES) et numérisées, une par cas. Toutes portaient une villite chronique au compte rendu.").replace(
                              "Deux pathologistes ont lu toutes les lames, chacun de son côté.", "Deux pathologistes ont lu toutes les lames, chacun de son côté, sans connaître le grade du compte rendu ([@fig:deroule]).").replace(
                              "\n\n## Statistiques", "\n\n![Déroulé de l'étude fictive : 120 lames, deux lectures indépendantes, un calcul d'accord.](fig:deroule)\n\n## Statistiques")

RESULTATS = """## Accord entre les deux lecteurs

Les deux lecteurs ont donné le même grade à 97 lames sur 120, soit 81 % ([@tbl:accord]).

Table: Grades donnés aux 120 lames par les deux lecteurs. {#tbl:accord}

| | Lecteur 2 : bas | Lecteur 2 : haut | Total |
|---|---|---|---|
| **Lecteur 1 : bas** | 54 | 13 | 67 |
| **Lecteur 1 : haut** | 10 | 43 | 53 |
| **Total** | 64 | 56 | 120 |

Le kappa était de 0,71, soit un accord fort selon l'échelle de Landis et Koch [@landis1977].

## Lames discordantes

Les 23 lames discordantes avaient presque toutes des foyers proches du seuil entre les deux grades."""

DISCUSSION = """Dans cette série fictive, deux pathologistes s'accordent sur le grade de la villite quatre fois sur cinq.

Les désaccords se concentrent autour du seuil entre bas et haut grade. Compter les villosités contiguës dépend du plan de coupe et de ce que chacun appelle un foyer.

*Paragraphe piège, mis exprès pour le contrôle des références :* un article rétracté [@wakefield1998], un DOI qui n'existe pas [@fictif2026] et une clé oubliée dans la liste [@oubli2020]."""

RESUME = """La villite chronique se classe en deux grades, bas et haut. Nous avons mesuré l'accord entre deux pathologistes sur une série fictive de 120 lames de placenta. Ils ont donné le même grade à 97 lames (81 %), avec un kappa de 0,61. Les désaccords portaient sur des foyers proches du seuil. Le grade paraît reproductible hors de cette zone.

Mots-clés : placenta, villite chronique, reproductibilité, lame numérique"""


def ref(cle, auteurs, annee, titre, revue, doi, **k):
    return cle, {"type": "article-journal", "title": titre, "container-title": revue, "DOI": doi, "issued": {"date-parts": [[annee]]}, "author": [dict(zip(("family", "given"), a.split(", "))) for a in auteurs.split("; ")]} | k


# Landis : année fausse, exprès (1979 au lieu de 1977), pour voir l'écart signalé
REFS = [ref("redline2007", "Redline, Raymond W.", 2007, "Villitis of unknown etiology: noninfectious chronic villitis in the placenta", "Human Pathology", "10.1016/j.humpath.2007.05.025"),
        ref("khong2016", "Khong, T. Yee", 2016, "Sampling and Definitions of Placental Lesions: Amsterdam Placental Workshop Group Consensus Statement", "Archives of Pathology & Laboratory Medicine", "10.5858/arpa.2015-0225-CC"),
        ref("cohen1960", "Cohen, Jacob", 1960, "A Coefficient of Agreement for Nominal Scales", "Educational and Psychological Measurement", "10.1177/001316446002000104"),
        ref("landis1977", "Landis, J. Richard; Koch, Gary G.", 1979, "The Measurement of Observer Agreement for Categorical Data", "Biometrics", "10.2307/2529310"),
        ref("wakefield1998", "Wakefield, AJ", 1998, "Ileal-lymphoid-nodular hyperplasia, non-specific colitis, and pervasive developmental disorder in children", "The Lancet", "10.1016/S0140-6736(97)11096-0"),
        ref("fictif2026", "Exemple, Camille", 2026, "Article inventé pour la maquette", "Revue fictive", "10.9999/imprimatur.fictif.2026")]


def dessin(graine):
    """Villosités dessinées : des ronds roses, avec de plus en plus de points sombres."""
    r = random.Random(graine); im = Image.new("RGB", (800, 600), "#fbf4f6"); d = ImageDraw.Draw(im)
    for _ in range(26):
        x, y, k = r.randrange(800), r.randrange(600), r.randrange(35, 80); d.ellipse((x - k, y - k, x + k, y + k), fill="#e6a9bd", outline="#8d4f78", width=5)
        for _ in range(graine * graine * 4): a, b = x + r.gauss(0, k / 3), y + r.gauss(0, k / 3); d.ellipse((a - 4, b - 4, a + 4, b + 4), fill="#4b2a6b")
    return im


def semer(con, fin=False):
    """Efface les seuls projets de démonstration, puis recrée la thèse fictive (projet 1) ; fin=True : tout est validé, prêt pour le permis."""
    if con.execute("SELECT 1 FROM projets WHERE id=1 AND demo=0").fetchone(): raise SystemExit("Le manuscrit n° 1 de cette base est un vrai manuscrit : la thèse fictive s'y écrirait par-dessus. Rien n'est fait.")
    with con:
        # le guide déjà lu et ses règles restent : les relire prend une minute de modèle
        for (pid,) in con.execute("SELECT id FROM projets WHERE demo=1").fetchall():
            pa = f"(SELECT id FROM parties WHERE projet={pid})"; re = f"(SELECT id FROM relectures WHERE partie IN {pa})"; co = f"(SELECT id FROM commentaires WHERE relecture IN {re})"
            con.execute(f"UPDATE donnees SET issu=NULL WHERE projet={pid} AND origine='chemin'")      # un jeu donné par un chemin tient à ce serveur : il reste
            for s in (*(f"anciens WHERE genre='{x}' AND objet IN (SELECT id FROM {x} WHERE projet={pid})" for x in ("donnees", "images")), f"analyses WHERE projet={pid}", f"criteres WHERE projet={pid}", f"tirages WHERE donnee IN (SELECT id FROM donnees WHERE projet={pid})", f"donnees WHERE projet={pid} AND origine!='chemin'", f"reponses WHERE commentaire IN {co}", f"commentaires WHERE relecture IN {re}", f"relectures WHERE partie IN {pa}", f"versions WHERE partie IN {pa}", f"lectures WHERE partie IN {pa}", f"brouillons WHERE partie IN {pa}", *(f"{x} WHERE projet={pid}" for x in ("parties", "appuis", "refs", "jalons", "mails", "jury", "images", "sigles", "taches", "envois", "membres"))):
                con.execute("DELETE FROM " + s)
        limite = next(d for a in (0, 1) if (d := date(date.today().year + a, 10, 31)) - date.today() > timedelta(240)); visee = limite - timedelta(156)
        while visee.weekday() > 4: visee -= timedelta(1)
        con.execute("INSERT INTO projets(id,titre,type,des,phase2_debut,limite,visee,demo,forme,pieces,permis) VALUES(1,?,?,?,?,?,?,1,'{}',?,NULL) ON CONFLICT(id) DO UPDATE SET titre=excluded.titre, limite=excluded.limite, visee=excluded.visee, forme='{}', pieces=excluded.pieces, permis=NULL, archive=NULL, ia_hors=NULL",
                    ("Reproductibilité du grade de la villite chronique sur lames numériques", "Thèse d'exercice", "Anatomie et cytologie pathologiques", date(limite.year - 3, 11, 1).isoformat(), limite.isoformat(), visee.isoformat(), json.dumps({"signe": J(1), "rapport": J(1)} if fin else {})))
        con.execute("UPDATE regles SET etat='proposée' WHERE guide IN (SELECT id FROM guides WHERE projet=1)")
        camille, modele, temoin = (con.execute("INSERT INTO membres(projet,nom,role) VALUES(1,?,?)", x).lastrowid for x in (("Camille Exemple", "interne"), ("Dr Dominique Modèle", "directeur"), ("Dr Alex Témoin", "relecteur")))
        P = {t: con.execute("INSERT INTO parties(projet,ordre,titre) VALUES(1,?,?)", (i, t)).lastrowid for i, t in enumerate(("Introduction", "Matériel et méthodes", "Résultats", "Discussion", "Résumé"))}

        def version(t, n, texte, quand, note=""): con.execute("INSERT INTO versions(partie,n,texte,par,quand,note) VALUES(?,?,?,?,?,?)", (P[t], n, texte, camille, quand, note))
        def relecture(t, n, qui, demandee, rendue=None, avis=None, resume="", C=()):
            r = con.execute("INSERT INTO relectures(partie,n,relecteur,demandee,rendue,avis,resume) VALUES(?,?,?,?,?,?,?)", (P[t], n, qui, demandee, rendue, avis, resume)).lastrowid
            return [con.execute("INSERT INTO commentaires(relecture,bloc,texte,propose,etat) VALUES(?,?,?,?,?)", (r, b, x, pr, e)).lastrowid for b, x, pr, e in C]

        version("Introduction", 1, INTRO1, J(60)); version("Introduction", 2, INTRO2, J(41), "phrase ajoutée sur le compte des villosités")
        relecture("Introduction", 1, modele, J(59), J(50), "reprendre", "Bon plan. Annonce pourquoi le grade est difficile avant de donner l'objectif.", [(2, "Dis en une phrase d'où vient la difficulté.", None, "traité")])
        relecture("Introduction", 2, modele, J(40), J(36), "valide", "C'est clair, on n'y touche plus.")
        version("Matériel et méthodes", 1, METHODES1, J(38)); version("Matériel et méthodes", 2, METHODES2, J(17), "lecture en aveugle précisée, une lame par cas")
        relecture("Matériel et méthodes", 1, modele, J(37), J(30), "reprendre", "Il manque deux précisions sur la série et la lecture.", [(1, "Une lame par cas ? Dis-le ici.", None, "traité"), (3, "Les lecteurs connaissaient-ils le premier grade ?", None, "traité")])
        relecture("Matériel et méthodes", 2, modele, J(16))
        version("Résultats", 1, RESULTATS, J(12))
        a, b, c = relecture("Résultats", 1, modele, J(11), J(4), "reprendre", "Le tableau est bon. Un chiffre du texte ne lui correspond pas.",
                            [(4, "Avec ce tableau, je trouve 0,61 et non 0,71. L'accord reste fort, mais de justesse.", "Le kappa était de 0,61, soit un accord fort, de justesse, selon l'échelle de Landis et Koch [@landis1977].", "ouvert"),
                             (4, "Ajoute l'intervalle de confiance.", None, "ouvert"), (6, "« Presque toutes » : combien ?", None, "ouvert")])
        con.execute("INSERT INTO reponses(commentaire,par,texte,quand) VALUES(?,?,?,?)", (c, camille, "Je recompte et je mets le chiffre exact.", J(3)))
        version("Discussion", 1, DISCUSSION, J(6), "premier jet")
        for i, (cle, lib, jours, nature, source) in enumerate(JALONS):
            fixe = (date(limite.year - 2, 10, 31)).isoformat() if cle == "sujet" else None
            con.execute("INSERT INTO jalons(projet,cle,libelle,jours,fixe,nature,source,fait) VALUES(1,?,?,?,?,?,?,?)", (cle, lib, jours, fixe, nature, source, J(420) if cle == "sujet" else J(30) if cle == "donnees" or fin and cle in ("resultats", "jury", "salle") else None))
        base = Path(next(r[2] for r in con.execute("PRAGMA database_list") if r[1] == "main")).with_name("figures"); base.mkdir(exist_ok=True); shutil.copy(FIGURE, base / "deroule.png")
        con.execute("INSERT INTO images(projet,cle,fichier,largeur,hauteur,quand) VALUES(1,'deroule','deroule.png',1600,520,?)", (J(18),))
        for i in range(1, 5):                   # quatre dessins sans valeur médicale, pour essayer la planche tout de suite
            dessin(i).save(base / f"dessin{i}.png"); con.execute("INSERT INTO images(projet,cle,fichier,largeur,hauteur,quand,um_px) VALUES(1,?,?,800,600,?,?)", (f"dessin-{i}", f"dessin{i}.png", J(10), .5 if i % 2 else 1.))
        # les mêmes 120 lames fictives que le tableau du texte : le kappa se recalcule
        L = [x for (a_, b_), n in ((("bas", "bas"), 54), (("bas", "haut"), 13), (("haut", "bas"), 10), (("haut", "haut"), 43)) for x in [(a_, b_)] * n]; random.Random(1).shuffle(L); ici = base.with_name("donnees"); ici.mkdir(exist_ok=True); precedent = None
        for nom, fichier, nature, script, texte in (("Grades des deux lecteurs", "grades.csv", "brute", None, "lame;lecteur_1;lecteur_2\n" + "".join(f"F{i:03d};{a_};{b_}\n" for i, (a_, b_) in enumerate(L, 1))),
                                                    ("Accord entre les lecteurs", "accord.csv", "traitée", "comptage des paires de grades", "Lecteur 1;Lecteur 2;Lames\n" + "".join(f"{a_};{b_};{L.count((a_, b_))}\n" for a_ in ("bas", "haut") for b_ in ("bas", "haut")))):
            o = texte.encode(); s = hashlib.sha256(o).hexdigest(); (ici / f"{s[:24]}.csv").write_bytes(o)
            precedent = con.execute("INSERT INTO donnees(projet,nom,nature,origine,lieu,copie,taille,sha,issu,script,quand,vu,etat) VALUES(1,?,?,'fichier',?,?,?,?,?,?,?,?,'copie figée')", (nom, nature, fichier, f"{s[:24]}.csv", len(o), s, precedent, script, J(30), J(30))).lastrowid
        r = random.Random(2); N = [(f"F{i:03d}", a_, x := r.random() < (.42 if a_ == "haut" else .16), round(r.gauss(37.2 if x else 38.9, 1.3), 1)) for i, (a_, _) in enumerate(L, 1)]      # une série de cas inventés, pour essayer les autres questions
        o = ("cas;grade;rciu;terme;poids_placenta;score_modele\n" + "".join(f"{c};{a_};{'oui' if x else 'non'};{t};{round(r.gauss(395 if x else 465, 62) + 14 * (t - 38))};{min(.99, max(.01, r.gauss(.62 if a_ == 'haut' else .38, .17))):.2f}\n" for c, a_, x, t in N)).encode(); s = hashlib.sha256(o).hexdigest(); (ici / f"{s[:24]}.csv").write_bytes(o)
        con.execute("INSERT INTO donnees(projet,nom,nature,origine,lieu,copie,taille,sha,quand,vu,etat) VALUES(1,'Cas de la série','traitée','fichier','cas.csv',?,?,?,?,?,'copie figée')", (f"{s[:24]}.csv", len(o), s, J(30), J(30)))
        # le critère d'abord, puis son calcul : 0,61 et son intervalle, que le directeur réclame dans les Résultats
        did, sha, copie = con.execute("SELECT id, sha, copie FROM donnees WHERE projet=1 AND nom='Grades des deux lecteurs'").fetchone(); D = dict(question="accord", feuille="", unite="un", a=1, b=2); R, fig = stats.calculer(*donnees.lire((ici / copie).read_bytes(), "x.csv")[""], D)
        k = con.execute("INSERT INTO criteres(projet,texte,par,quand) VALUES(1,'Accord entre les deux lecteurs sur le grade, mesuré par le kappa de Cohen','Camille Exemple',?)", (J(35),)).lastrowid
        con.execute("INSERT INTO analyses(projet,n,tour,donnee,sha,reglages,resultat,figure,critere,par,quand) VALUES(1,1,1,?,?,?,?,?,?,'Camille Exemple',?)", (did, sha, json.dumps(D | R.pop("options") | {"test": R["test"], "entetes": {"a": "lecteur_1", "b": "lecteur_2"}}), json.dumps(R, ensure_ascii=False), fig, k, J(2)))
        con.execute("INSERT INTO donnees(projet,nom,nature,origine,lieu,quand,vu,etat) VALUES(1,'Correspondance lames et patientes','brute','nominatif','/poste-du-labo/these/correspondance.xlsx',?,?,'jamais ouvert')", (J(30), J(30)))
        refs = [(k, dict(c)) for k, c in REFS]
        if fin:
            refs = refs[:4]; refs[3][1]["issued"] = {"date-parts": [[1977]]}
            version("Résultats", 2, RESULTATS.replace("Le kappa était de 0,71, soit un accord fort", "Le kappa était de 0,61, soit un accord fort, de justesse,").replace("presque toutes", "le plus souvent"), J(3), "corrections du directeur")
            con.execute("UPDATE commentaires SET etat='traité' WHERE id IN (?,?,?)", (a, b, c)); version("Discussion", 2, DISCUSSION.split("\n\n*Paragraphe")[0], J(3), "paragraphe piège retiré"); version("Résumé", 1, RESUME, J(3))
            con.execute("UPDATE relectures SET rendue=?, avis='valide', resume='' WHERE partie=? AND n=2", (J(2), P["Matériel et méthodes"]))
            for t, n in (("Résultats", 2), ("Discussion", 2), ("Résumé", 1)): relecture(t, n, modele, J(3, 12), J(1), "valide", "Validé.")
            for x in (("Pr Claude Fictif", "PU-PH", "président"), ("Dr Dominique Modèle", "Praticien hospitalier", "directeur de thèse"), ("Pr Sacha Imaginaire", "PU-PH", "membre"), ("Dr Lou Inventé", "MCU-PH", "membre")):
                con.execute("INSERT INTO jury(projet,nom,qualite,role,mail) VALUES(1,?,?,?,'')", x)
        for cle, c in refs:
            con.execute("INSERT INTO refs(projet,cle,csl,etat) VALUES(1,?,?,?)", (cle, json.dumps(c, ensure_ascii=False), "concordante" if fin else "à vérifier"))


def dossiers(con, racines):
    """Démonstration publique : chaque dossier d'images du serveur devient un jeu de la thèse, donné par son chemin."""
    for d in sorted(d for r in racines for d in Path(r).iterdir() if d.is_dir()):
        if con.execute("SELECT 1 FROM donnees WHERE projet=1 AND origine='chemin' AND lieu=?", (str(d),)).fetchone(): continue      # déjà déclaré à un démarrage précédent
        taille, *_ = donnees.mesurer(d); q = datetime.now().isoformat(timespec="seconds"); c = d / "credits.txt"
        con.execute("INSERT INTO donnees(projet,nom,nature,origine,lieu,licence,taille,quand,vu,etat) VALUES(1,?,'brute','chemin',?,?,?,?,?,'lu')", (f"{d.name.replace('_', ' ')} : images publiques", str(d), ", ".join(dict.fromkeys(re.findall(r"CC0|CC BY[A-Z-]* \d\.\d", c.read_text()))) if c.is_file() else None, taille, q, q))
    con.commit()


def guide(con):
    """Démonstration sans internet ni modèle : la lecture du guide de Besançon, le contrôle Crossref et celle des articles cités du 26/12/2026, enregistrés."""
    d = json.loads(Path(__file__).with_name("demo.json").read_text())
    with con:
        for cle, (etat, detail) in d["refs"].items(): con.execute("UPDATE refs SET etat=?, detail=?, verifie=? WHERE projet=1 AND cle=?", (etat, detail, d["quand"], cle))
        con.executemany("INSERT OR IGNORE INTO appuis(projet,cle,doi,phrase,verdict,passage,raison,lu,modele,quand) VALUES(1,?,?,?,?,?,?,?,?,?)", [(*(a[k] for k in ("cle", "doi", "phrase", "verdict", "passage", "raison", "lu", "modele")), d["quand"]) for a in d["appuis"]])
        if con.execute("SELECT 1 FROM guides WHERE projet=1").fetchone(): return
        i = con.execute("INSERT INTO guides(projet,nom,texte,quand,etat,modele,ecartees) VALUES(1,?,'',?,'lu',?,0)", (d["nom"], d["quand"], d["modele"])).lastrowid
        con.executemany("INSERT INTO regles(guide,genre,champ,valeur,libelle,jours,citation,etat) VALUES(?,?,?,?,?,?,?,'proposée')", [(i, *(r[k] for k in ("genre", "champ", "valeur", "libelle", "jours", "citation"))) for r in d["regles"]])
