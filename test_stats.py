"""python test_stats.py : les calculs de stats.py contre ceux de R (test_stats.R, test_stats.json), puis les refus et les phrases."""
import json, math, re, statistics, sys
from pathlib import Path

import numpy as np

import stats as T
from donnees import Refus

J = json.loads(Path(__file__).with_name("test_stats.json").read_text()); D, R = J["donnees"], J["R"]; faits = 0


def pareil(nom, a, tol=1e-7):
    """Chaque valeur de R se retrouve ; tol est un écart absolu."""
    global faits
    for k, v in R[nom].items(): assert k in a and abs(a[k] - v) <= tol * max(1, abs(v)), (nom, k, a.get(k), v); faits += 1


def jeu(**C): return list(C), [["" if v is None else str(v) for v in l] for l in zip(*C.values())]
def calc(C, L, langue="fr", **D): return T.calculer(C, L, {"unite": "un"} | D, langue)
def brut(C, L, **D): return calc(C, L, **D)[0]["brut"]
def refuse(motif, f, *a, **k):
    try: f(*a, **k)
    except Refus as e: assert re.search(motif, str(e)), e; return
    raise AssertionError(f"aurait dû être refusé : {motif}")
def groupes(x, y): return jeu(mesure=x + y, groupe=["b"] * len(x) + ["a témoin"] * len(y))
def deplier(t, A, B): return zip(*[(a, b) for i, a in enumerate(A) for j, b in enumerate(B) for _ in range(t[i][j])])


# ---------- contre R. uniroot de R s'arrête à 1e-4 près : d'où la tolérance des intervalles approchés
ici = dict(question="comparer", mesure=0, groupe=1, ref="a témoin")
pareil("welch", brut(*groupes(D["x"], D["y"]), test="welch", **ici)); pareil("rangs", brut(*groupes(D["x"], D["y"]), test="rangs", **ici))
pareil("rangs_scores", brut(*groupes(D["sx"], D["sy"]), test="rangs", **ici), 2e-4); pareil("rangs_grands", brut(*groupes(D["gx"], D["gy"]), test="rangs", **ici), 2e-4)
ici = dict(question="apparier", a=0, b=1); av = jeu(avant=D["avant"], apres=D["apres"])
pareil("t", brut(*av, test="t", **ici)); pareil("wilcoxon", brut(*av, test="wilcoxon", **ici)); pareil("wilcoxon_scores", brut(*jeu(a=D["sa"], b=D["sb"]), test="wilcoxon", **ici), 2e-4)
b, c, n = D["change"]; A, B = deplier([[20, b], [c, n - 20 - b - c]], ["oui", "non"], ["oui", "non"]); pareil("mcnemar", brut(*jeu(a=A, b=B), valeur="oui", **ici))
ici = dict(question="comparer", mesure=0, groupe=1); g, y = deplier(D["deuxdeux"], ["cas", "témoin"], ["oui", "non"]); r = brut(*jeu(y=y, g=g), test="khi2", **ici); pareil("newcombe", r); pareil("khi2", r); pareil("fisher", brut(*jeu(y=y, g=g), test="fisher", **ici), 1e-5)
pareil("wilson", dict(zip(("bas", "haut"), T.wilson(D["deuxdeux"][0][0], sum(D["deuxdeux"][0])))))
g, y = deplier(D["niveaux"], "ab", "xyz"); pareil("khi2_niveaux", brut(*jeu(y=y, g=g), **ici)); g, y = deplier(D["petits"], "ab", "xyz"); r = calc(*jeu(y=y, g=g), **ici)[0]; assert r["test"] == "simule"; pareil("simule", r["brut"], .01)
ici = dict(question="accord", a=0, b=1); a, b = deplier(D["grades"], "1234", "1234"); pareil("kappa", brut(*jeu(a=a, b=b), test="kappa", **ici)); pareil("pondere", brut(*jeu(a=a, b=b), **ici))
a, b = deplier(D["these"], ["bas", "haut"], ["bas", "haut"]); pareil("kappa_these", brut(*jeu(a=a, b=b), **ici)); pareil("icc", brut(*jeu(a=D["l1"], b=D["l2"]), **ici))
ici = dict(question="diagnostic", reference=0, mesure=1); m, s = D["malade"], D["score"]
pareil("roc", brut(*jeu(v=m, s=s), malade="1", **ici)); r = brut(*jeu(v=m, s=[-x for x in s]), malade="1", sens="plutôt bas", **ici); pareil("roc", r); q = brut(*jeu(v=m, s=s), malade="1", **ici); assert q["youden"] == -r["youden"]
r = brut(*jeu(v=m, s=s), malade="1", seuil="0,5", **ici); vp, vn = sum(x >= .5 for x, z in zip(s, m) if z), sum(x < .5 for x, z in zip(s, m) if not z); assert r["sens"][0] == vp / 18 and r["vpn"][0] == vn / (vn + 18 - vp) and r["sens"][1:] == T.wilson(vp, 18)
C, L = jeu(x=D["x"]); p = calc(C, L, question="decrire", colonnes=[0])[0]; assert p["chiffres"]["l1"] == f"{statistics.mean(D['x']):.1f} ({statistics.stdev(D['x']):.1f})".replace(".", ","), p["chiffres"]
assert np.allclose(np.percentile(D["x"], [25, 50, 75]), R["quartiles"]); p = calc(*jeu(x=D["x"][:12]), question="decrire", colonnes=[0])[0]; assert "médiane [Q1 ; Q3]" in p["tableau"]

# ---------- plusieurs lames par patient : quatre copies de chaque lame n'apportent rien, l'intervalle doit rester celui de 120 cas
a, b = map(list, deplier(D["these"], ["bas", "haut"], ["bas", "haut"])); qui = [f"P{i}" for i in range(120)]; ici = dict(question="accord", a=1, b=2); L4 = jeu(patient=qui * 4, a=a * 4, b=b * 4); large = lambda r: r["haut"] - r["bas"]
refuse("se répète : 480 lignes pour 120 patients", brut, *L4, **ici); honnete = brut(*L4, **ici | dict(unite="plusieurs", patient=0)); naif = brut(*jeu(a=a * 4, b=b * 4), question="accord", a=0, b=1); vrai = R["kappa_these"]
assert abs(large(honnete) / large(vrai) - 1) < .12 and large(naif) < .55 * large(vrai) and honnete["effet"] == naif["effet"], (large(honnete), large(naif), large(vrai))
# … et c'est dit : le chiffre porte sur les lames, chacune comptant pour une ; seul l'intervalle tient compte des patients
dit = {la: calc(*L4, langue=la, **ici | dict(unite="plusieurs", patient=0))[0] for la in ("fr", "en")}
assert "portent sur les prélèvements, chacun comptant pour un" in dit["fr"]["methode"] and "estimates are per sample, each counting once" in dit["en"]["methode"] and any("un patient qui a plus de lignes pèse plus" in x for x in dit["fr"]["notes"])
assert "comptant pour un" not in calc(*jeu(a=a, b=b), question="accord", a=0, b=1)[0]["methode"]      # une ligne par patient : rien à préciser
C, L = jeu(cas=["A", "A", "B", "B"] + [f"C{i}" for i in range(16)], poids=[1, 3, 5, 7] + list(range(10, 26)), g=["x"] * 10 + ["y"] * 10); ici = dict(question="comparer", mesure=1, groupe=2, unite="plusieurs", patient=0, ref="x")
r = calc(C, L, resume="moyenne", **ici)[0]; assert (r["chiffres"]["na"], r["chiffres"]["nb"]) == ("10", "8") and "leur moyenne" in r["methode"]; assert brut(C, L, resume="max", test="welch", **ici)["effet"] != brut(C, L, resume="moyenne", test="welch", **ici)["effet"]
refuse("Dis comment résumer", calc, C, L, **ici); L[1][2] = "y"; refuse("change d’une ligne à l’autre chez 1 patient[.]", calc, C, L, resume="moyenne", **ici)
# un groupe codé par des nombres (stade 1, 2, 3) reste un groupe : pas de « stade 1,5 » pour qui a deux lignes, et rien à résumer quand tout ce qu'on décrit est qualitatif
C, L = jeu(cas=["A", "A", "B", "B", "C", "C", "D", "E", "F"], sexe=["F", "F", "M", "M", "F", "F", "M", "F", "M"], stade=[1, 1, 2, 2, 3, 3, 1, 2, 3]); ici = dict(question="decrire", colonnes=[1], groupe=2, unite="plusieurs", patient=0)
t = calc(C, L, **ici)[0]; assert "1,5" not in str(t) and "1.5" not in str(t), t
L[1][2] = "2"; refuse("« stade » change d’une ligne à l’autre chez 1 patient[.]", calc, C, L, resume="moyenne", **ici)

# ---------- ce qui doit être refusé plutôt que calculé de travers
ici = dict(question="comparer", mesure=0, groupe=1); x = [str(i) for i in range(20)]; g = ["a", "b"] * 10
refuse("mêle des nombres et « <5 »", calc, *jeu(m=["<5"] + x[1:], g=g), **ici); refuse("deux groupes, il y en a 3", calc, *jeu(m=x, g=["c"] + g[1:]), **ici); refuse("ne diffèrent que par l’écriture", calc, *jeu(m=x, g=["A"] + g[1:19] + ["b"]), **ici)
refuse("trop peu", calc, *jeu(m=x[:4], g=g[:4]), **ici); refuse("moins de trois cas", calc, *jeu(m=x, g=["a"] * 18 + ["b"] * 2), **ici); refuse("est vide", calc, *jeu(m=["na"] * 20, g=g), **ici); refuse("Dis ce qu’est une ligne", calc, *jeu(m=x, g=g), **ici | {"unite": ""})
refuse("pas deux fois la même", calc, *jeu(m=x, g=g), question="accord", a=0, b=0); refuse("Choisis les colonnes", calc, *jeu(m=x, g=g), question="accord", a=0, b=9); refuse("ne convient pas", calc, *jeu(m=x, g=g), test="kappa", **ici); refuse("choix inconnu", calc, *jeu(m=x, g=g), ref="zz", **ici)
refuse("seule et même catégorie", calc, *jeu(a=["n"] * 10, b=["n"] * 9 + [""]), question="accord", a=0, b=1) if False else refuse("de deux à dix", calc, *jeu(a=["n"] * 10, b=["n"] * 10), question="accord", a=0, b=1); refuse("exactement ces catégories", calc, *jeu(a=list("xyz") * 4, b=list("xyz") * 4), question="accord", a=0, b=1, ordre="x < y")

assert "<5" in calc(*jeu(m=["<5", "≥5"] * 10, g=g), valeur="<5", **ici)[0]["tableau"] and T.net("a|b[x]_*") == "a/b(x) ∗"
# ---------- lecture des cases, écriture des nombres
assert [T.nombre(v) for v in ("3,5", "1 200", "−2", "1e3", "12 lames", "0.5", "1,2,3", "1e999")] == [3.5, 1200, -2, 1000, None, .5, None, None]
f, e = T.Plume("fr"), T.Plume("en"); n_ = lambda s: s.replace("\u00a0", " "); assert [n_(f.p(x)) for x in (.0004, .0496, .034, .2, .999)] == ["p < 0,001", "p = 0,0496", "p = 0,034", "p = 0,20", "p > 0,99"] and n_(e.ic(.471, .755)) == "95% CI 0.47 to 0.76" and f.n(-.001) == "0,00" and f.n(-1.5, 1) == "−1,5"
r = calc(*jeu(m=[None, None] + x[2:], g=g), test="welch", **ici)[0]; assert r["ecartes"] == 2 and "⟦ecartes⟧ cas incomplets ont été écartés" in r["resultat"] and r["chiffres"]["n"] == "18"
r = calc(*jeu(m=["+", "-"] * 10, g=["a"] * 10 + ["b"] * 10), **ici)[0]; assert r["chiffres"]["a"].startswith("5/10")      # un marquage « - » n'est pas une valeur manquante
r = calc(*jeu(a=["o", "n"] * 10, b=["o", "n"] * 10), question="accord", a=0, b=1)[0]; assert r["brut"]["effet"] == 1 and "non calculable" in r["chiffres"]["ic"]

# ---------- chaque question, dans les deux langues : phrases complètes, tableau carré, figure lisible
r_ = np.random.default_rng(3); N = 60; CAS = jeu(cas=[f"F{i}" for i in range(N)], groupe=["témoin", "RCIU"] * 30, poids=[round(float(v), 1) for v in r_.normal(400, 60, N)], score=[int(v) for v in r_.integers(0, 4, N)], stade=[*"ABC"] * 20, fume=["oui", "non", "non"] * 20, avant=[round(float(v), 1) for v in r_.normal(10, 2, N)], apres=[round(float(v), 1) for v in r_.normal(9, 2, N)], f2=["non", "oui", "non", "non"] * 15)
TOUT = [dict(question="decrire", colonnes=[2, 3, 4, 5], groupe=1), dict(question="decrire", colonnes=[2, 4]), *(dict(question="comparer", mesure=m, groupe=1, test=t) for m, t in ((2, "welch"), (2, "rangs"), (3, "khi2"), (4, "khi2"), (5, "khi2"), (5, "fisher"))), *(dict(question="apparier", a=6, b=7, test=t) for t in ("t", "wilcoxon")), dict(question="apparier", a=5, b=8),
        dict(question="accord", a=6, b=7), dict(question="accord", a=5, b=8), dict(question="diagnostic", reference=1, malade="RCIU", mesure=2), dict(question="diagnostic", reference=1, malade="RCIU", mesure=2, seuil="380", sens="plutôt bas"), dict(question="diagnostic", reference=1, malade="RCIU", mesure=5)]
for d in TOUT:
    for la in ("fr", "en"):
        r, fig = calc(*CAS, langue=la, **d); t = " ".join(r[k] for k in ("resultat", "methode", "legende", "legende_figure")); assert not (perdus := {k for k in re.findall(r"⟦(\w+)⟧", t)} - r["chiffres"].keys()), (d, perdus)
        assert len({l.replace("\\|", "").count("|") for l in r["tableau"].split("\n")}) == 1 and "nan" not in r["tableau"] + t and "None" not in t and (fig is None) == (d["question"] == "decrire"), (d, la, r["tableau"])
        assert la == "fr" or not re.search(r"[éèàç]|\bdes\b|\ble\b| ; ", re.sub(r"témoin|Cramér|⟦\w+⟧", "", t + r["tableau"])), (d, t, r["tableau"]); json.dumps(r)
# des classes qui portent un « < » : seul un « < » entre deux espaces sépare l'ordre ; apparié sans borne : refusé avant de remplir la mémoire ; ex æquo comptés sur les valeurs absolues
cl_ = ["<5", "5-10", ">10"]; k_ = lambda o=None: calc(*jeu(a=cl_ * 10, b=cl_ * 9 + ["<5", "<5", ">10"]), question="accord", a=0, b=1, test="pondere", **({"ordre": o} if o else {}))[0]["brut"]["effet"]
assert abs(k_("<5 < 5-10 < >10") - k_(">10 < 5-10 < <5")) < 1e-9 and abs(k_("<5 < 5-10 < >10") - k_()) > 1e-4 and k_() > .9      # l'ordre écrit est celui qui sert ; sans lui, l'ordre alphabétique range « 5-10 » avant « <5 »
try: T.decalage(np.arange(1., 7200.)); raise SystemExit("apparié sans borne")
except T.Refus: pass
x_ = np.array([1., -1, 2, -2, 3, 4, 5, 6, 7, 8] * 6); lo_, hi_ = T.decalage(x_)[1:3]; s_ = math.sqrt(60 * 61 * 121 / 24 - T.liens_(abs(x_)) / 48); assert T.liens_(abs(x_)) > T.liens_(x_) and lo_ <= hi_ and s_ > 0
# ---------- cas limites : notation scientifique, trop peu de différences non nulles, lectures opposées
assert T.decimales([1e-5, 2e-5]) == 4 and T.decimales([1e20, 2e20]) == 1 and f.p(math.nan) == "–"
r = calc(*jeu(m=[1e-5 * i for i in range(1, 21)], g=["a"] * 10 + ["b"] * 10), question="comparer", mesure=0, groupe=1)[0]; assert "nan" not in r["tableau"]
r = calc(*jeu(a=list(range(1, 11)), b=list(range(1, 10)) + [11]), question="apparier", a=0, b=1, test="wilcoxon")[0]; assert math.isnan(r["brut"]["bas"]) and "non calculable" in r["chiffres"]["ic"] and "(–)" in r["tableau"] and "nan" not in r["tableau"]
r_icc, bas_icc, haut_icc = T.icc([1.0, 2.0, 3.0, 4.0, 5.0], [5.0, 4.0, 3.0, 2.0, 1.0]); assert math.isfinite(r_icc) and math.isnan(bas_icc) and math.isnan(haut_icc)

if len(sys.argv) > 1:                                          # python test_stats.py dossier : pose les figures et les textes, pour les regarder
    for i, d in enumerate(TOUT):
        r, fig = calc(*CAS, **d); print(f"\n--- {i} {d}\n{re.sub('⟦(.*?)⟧', lambda m: r['chiffres'][m[1]], r['resultat'])}\n{r['methode']}\n{r['tableau']}\n{r['notes']}"); fig and Path(sys.argv[1], f"fig{i:02d}.png").write_bytes(fig)
print(f"OK, stats : {faits} valeurs comme R, {len(TOUT)} analyses dans deux langues")
