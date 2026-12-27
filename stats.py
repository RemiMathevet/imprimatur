"""Statistiques : du calcul classique, jamais un modèle. Rien ici ne connaît la base ni le site.

proposer() dit quel test convient et pourquoi, sans donner de résultat ; calculer() rend l'effet, son intervalle, les effectifs, les phrases, le tableau et la figure.
Dans les phrases, ⟦effet⟧ marque un chiffre : le site en fait un lien. Valeurs contrôlées contre R : test_stats.R, test_stats.json."""
import io, math, os, re, unicodedata
from collections import Counter

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")      # sinon un fil par cœur de la machine, pour des tableaux de quelques centaines de lignes
import numpy as np

from donnees import Refus, case, simple

LIGNES, NIVEAUX, Z, TIRAGES = 20_000, 20, 1.959963984540054, 1000
MANQUES = {"", "na", "n/a", "nan", "nd", "nr", "?", ".", "manquant", "missing"}      # « - » n'en est pas : c'est aussi un marquage négatif
IDENTIFIANT = re.compile(r"(id|identifiant|code|numero|num|no|n)? ?(patiente?s?|cas|sujets?|participante?s?|foetus|enfants?|meres?|subjects?|cases?|participants?)( (id|identifiant|code|numero|num|no|n|anonyme))?|id|identifiant")
POSITIF, TEMOIN = re.compile(r"oui|yes|o|y|1|\+|pos(itif|itive)?|presente?|malade|vrai|true|haut|high|atteinte?", re.I), re.compile(r"t[ée]moins?|contr[ôo]les?|controls?|non?|0|-|n[ée]g(atif|ative)?|absente?|normale?|sains?|faux|false|bas|low", re.I)
QUESTIONS = {"decrire": ("Décrire ma population", "le premier tableau de la thèse"), "comparer": ("Comparer deux groupes", "une mesure ou une fréquence, dans deux groupes de patients différents"),
             "apparier": ("Comparer deux mesures chez les mêmes patients", "avant et après, ou deux méthodes : une colonne chacune"), "accord": ("Deux lecteurs sont-ils d’accord ?", "deux lectures des mêmes cas : une colonne chacune"),
             "diagnostic": ("Ce test est-il bon ?", "un test, un score ou un modèle, face à la vérité")}
ROLES = {"decrire": (), "comparer": ("mesure", "groupe"), "apparier": ("a", "b"), "accord": ("a", "b"), "diagnostic": ("reference", "mesure")}
LIBELLES = {"decrire": "Description", "welch": "Test t de Welch", "rangs": "Test de Mann-Whitney", "khi2": "Khi-deux", "fisher": "Test exact de Fisher", "simule": "Khi-deux simulé", "t": "Test t apparié", "wilcoxon": "Test de Wilcoxon apparié",
            "mcnemar": "Test exact de McNemar", "kappa": "Kappa de Cohen", "pondere": "Kappa pondéré", "icc": "Coefficient ICC et Bland-Altman", "indices": "Sensibilité et spécificité", "roc": "Courbe ROC"}


# ---------- lire les colonnes
def nombre(v):
    v = re.sub(r"[\u202f\xa0 ](?=\d{3}(\D|$))", "", v).replace("−", "-").replace(",", ".")
    return x if re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", v) and math.isfinite(x := float(v)) else None


def net(c): return re.sub(r"\s+", " ", str(c).translate(str.maketrans("[]{}⟦⟧|\\`*_", "()()()//'∗ "))).strip()[:80] or "sans nom"      # ce que Markdown lirait autrement ; « <5 » reste « <5 »


def ecrit(x): return "".join(c for c in unicodedata.normalize("NFKD", " ".join(x.split())) if not unicodedata.combining(c)).casefold()      # sans casse ni accents, mais « <5 » n'est pas « >5 »


class Colonne:
    """v : une valeur par ligne (nombre, mot, ou None si elle manque) ; niveaux : les valeurs différentes."""
    def __init__(self, C, L, i):
        if not isinstance(i, int) or not 0 <= i < len(C): raise Refus("Choisis les colonnes.")
        self.brut, self.nom = C[i], net(C[i]); V = [None if l[i].strip().lower() in MANQUES else l[i].strip() for l in L]; P = [v for v in V if v is not None]; faux = [v for v in P if nombre(v) is None]
        if not P: raise Refus(f"« {self.nom} » est vide.")
        if faux and len(faux) < len(P) / 2: raise Refus(f"« {self.nom} » mêle des nombres et {', '.join(f'« {net(x)} »' for x in list(dict.fromkeys(faux))[:5])}. Corrige le fichier, ou laisse la case vide si la valeur manque.")
        self.num = not faux; self.poser([nombre(v) if self.num and v is not None else v for v in V])
        proches = Counter(ecrit(x) for x in self.niveaux if not self.num)
        if d := [x for x in self.niveaux if not self.num and proches[ecrit(x)] > 1]: raise Refus(f"« {self.nom} » : {' et '.join(f'« {net(x)} »' for x in d[:3])} ne diffèrent que par l’écriture. Harmonise-les dans le fichier.")

    def poser(self, V): self.v = V; self.niveaux = sorted({x for x in V if x is not None})
    def mots(self): return [None if x is None else case(x) for x in self.v]
    @property
    def entier(self): return self.num and len(self.niveaux) <= 10 and all(x.is_integer() for x in self.niveaux)      # un grade, un score
    @property
    def mesure(self): return self.num and len(self.niveaux) > 2


def charger(C, L, D):
    """Colonnes utiles, une ligne par patient quand la question l'exige. Rend (colonnes, patient de chaque ligne ou None, lignes écartées car incomplètes)."""
    q = D.get("question")
    if q not in QUESTIONS: raise Refus("Choisis une question.")
    if len(L) > LIGNES: raise Refus(f"{len(L)} lignes : ce module en lit {LIGNES} au plus.")
    I = D.get("colonnes", []) + [x for x in [D.get("groupe")] if x is not None] if q == "decrire" else [D.get(r) for r in ROLES[q]]
    if not I or len(set(I)) < len(I): raise Refus("Choisis au moins une colonne, et pas deux fois la même.")
    K = [Colonne(C, L, i) for i in I]; G = None
    if D.get("unite") == "un":
        for j, c in enumerate(C):
            V = [x for l in L if (x := l[j].strip())]
            if IDENTIFIANT.fullmatch(simple(c)) and len(set(V)) < len(V): raise Refus(f"« {net(c)} » se répète : {len(V)} lignes pour {len(set(V))} patients. Choisis « plusieurs lignes par patient » : les compter comme des patients différents fausserait tout.")
    elif D.get("unite") == "plusieurs":
        if not isinstance(D.get("patient"), int) or not 0 <= D["patient"] < len(C) or D["patient"] in I: raise Refus("Dis quelle colonne désigne le patient (un code anonyme).")
        G = [l[D["patient"]].strip() for l in L]
        if not all(G): raise Refus(f"« {net(C[D['patient']])} » a des cases vides : chaque ligne doit dire de quel patient elle vient.")
        if len(set(G)) == len(G): G = None
        elif q not in ("accord", "diagnostic"):                    # une seule valeur par patient
            ou = {}
            for i, x in enumerate(G): ou.setdefault(x, []).append(i)
            groupe = K[-1] if q == "decrire" and D.get("groupe") is not None else K[1] if q == "comparer" else None      # un groupe codé 1, 2, 3 reste un groupe : on n'en fait pas la moyenne
            for k in K:
                V = [[k.v[i] for i in R if k.v[i] is not None] for R in ou.values()]
                if k is groupe and (n := sum(len(set(x)) > 1 for x in V)): raise Refus(f"« {k.nom} » change d’une ligne à l’autre chez {n} patient{'s' * (n > 1)}. Ajoute au fichier une colonne avec une seule valeur par patient.")
                elif k is groupe: k.poser([x[0] if x else None for x in V])
                elif k.mesure and D.get("resume") in ("moyenne", "max"): k.poser([None if not x else max(x) if D["resume"] == "max" else math.fsum(x) / len(x) for x in V])
                elif k.mesure: raise Refus("Dis comment résumer les lignes d’un patient : leur moyenne, ou la plus haute.")
                elif n := sum(len(set(x)) > 1 for x in V): raise Refus(f"« {k.nom} » change d’une ligne à l’autre chez {n} patient{'s' * (n > 1)}. Ajoute au fichier une colonne avec une seule valeur par patient.")
                else: k.poser([x[0] if x else None for x in V])
            G = None
    else: raise Refus("Dis ce qu’est une ligne : un patient, ou plusieurs lignes par patient.")
    n = len(K[0].v); garde = [i for i in range(n) if q == "decrire" or all(k.v[i] is not None for k in K)]
    for k in K: k.poser([k.v[i] for i in garde])
    if len(garde) < 5: raise Refus(f"{len(garde)} cas complets : trop peu pour un calcul.")
    return K, G and [G[i] for i in garde], n - len(garde)


def categories(k):
    if len(k.niveaux) > NIVEAUX: raise Refus(f"« {k.nom} » a {len(k.niveaux)} valeurs différentes : ce ne sont pas des catégories.")
    return [case(x) for x in k.niveaux]


def deux(k, quoi):
    N = categories(k)
    if len(N) != 2: raise Refus(f"« {k.nom} » : il faut deux {quoi}, il y en a {len(N)} ({', '.join(net(x) for x in N[:6])}). Au-delà de deux, vois un biostatisticien.")
    return N


def biais(x):
    x = np.asarray(x, float); s = x.std(); return 0. if not s else float(((x - x.mean()) ** 3).mean() / s ** 3)


# ---------- quel test, et pourquoi ; aucun résultat ici
def proposer(C, L, D):
    """{"tests": [(clé, pourquoi)], le conseillé d'abord, "champs": [(nom, libellé, choix ou None, défaut)], "ecartes": n}"""
    K, G, ecartes = charger(C, L, D); q = D["question"]; T, F = [], []; choisir = lambda N, motif, sinon: next((x for x in N if motif.fullmatch(x)), N[sinon])
    if q == "decrire":
        for k in K: k.mesure or categories(k)
        if D.get("groupe") is not None and not 2 <= len(categories(K[-1])) <= 4: raise Refus(f"« {K[-1].nom} » : de deux à quatre groupes.")
        T = [("decrire", "Moyenne et écart-type si les valeurs sont à peu près symétriques, sinon médiane et quartiles ; nombre et pourcentage pour les catégories. Sans test : ce tableau décrit, il ne compare pas.")]
    elif q == "comparer":
        y, g = K; N = deux(g, "groupes"); M = [[v for v, w in zip(y.v, g.mots()) if w == x] for x in N]; F.append(("ref", "Groupe de référence", N, choisir(N, TEMOIN, 0)))
        if min(map(len, M)) < 3: raise Refus("Un groupe compte moins de trois cas.")
        if y.mesure:
            rangs, welch = "On compare les rangs : ni la forme des valeurs ni un cas extrême ne pèse.", "On compare les moyennes, sans supposer que les deux groupes varient autant."
            if y.entier: T = [("rangs", f"« {y.nom} » est un score à {len(y.niveaux)} niveaux. {rangs}"), ("welch", welch), ("khi2" if attendu(croiser(g.mots(), y.mots(), N, categories(y))) >= 5 else "simule", "Chaque niveau est pris comme une catégorie, sans ordre.")]
            elif min(map(len, M)) < 15: T = [("rangs", f"Un groupe compte moins de 15 cas. {rangs}"), ("welch", welch)]
            elif max(abs(biais(x)) for x in M) > 1: T = [("rangs", f"Les valeurs sont très asymétriques. {rangs}"), ("welch", welch)]
            else: T = [("welch", f"Groupes d’au moins 15 cas, valeurs à peu près symétriques. {welch}"), ("rangs", rangs)]
        else:
            H = categories(y); assez = attendu(croiser(g.mots(), y.mots(), N, H)) >= 5
            if len(H) < 2: raise Refus(f"« {y.nom} » a la même valeur partout.")
            if len(H) == 2: F.append(("valeur", f"Ce qu’on compte dans « {y.nom} »", H, choisir(H, POSITIF, 1))); T = [("khi2", "Deux fréquences, et assez de cas dans chaque case du tableau."), ("fisher", "Exact, un peu plus prudent.")] if assez else [("fisher", "Une case du tableau attend moins de 5 cas : il faut un test exact.")]
            else: T = [("khi2", "Plus de deux catégories, et assez de cas dans chaque case du tableau.")] if assez else [("simule", "Une case du tableau attend moins de 5 cas : le p vient de 20 000 tableaux tirés au hasard, aux mêmes totaux.")]
    elif q == "apparier":
        a, b = K
        if a.num and b.num and len({*a.niveaux, *b.niveaux}) > 2:
            d = np.subtract(a.v, b.v); rangs, t = "On compare les rangs des différences.", "On regarde la moyenne des différences, patient par patient."
            if not d.any(): raise Refus("Les deux colonnes sont identiques.")
            raison = "Ce sont des scores. " if a.entier and b.entier else "Moins de 15 patients. " if len(d) < 15 else "Les différences sont très asymétriques. " if abs(biais(d)) > 1 else ""
            T = [("wilcoxon", raison + rangs), ("t", t)] if raison else [("t", t), ("wilcoxon", rangs)]
        else:
            H = sorted({*categories(a), *categories(b)})
            if len(H) != 2: raise Refus("Il faut deux colonnes de nombres, ou deux colonnes avec les deux mêmes catégories.")
            F.append(("valeur", "Ce qu’on compte", H, choisir(H, POSITIF, 1))); T = [("mcnemar", "Deux fréquences chez les mêmes patients : seuls ceux qui changent renseignent.")]
    elif q == "accord":
        a, b = K; tous = sorted({*a.niveaux, *b.niveaux}) if a.num and b.num else None; icc = "Des mesures : l’ICC dit la part de la variation qui vient des cas et non des lecteurs, Bland-Altman de combien ils s’écartent."
        if tous and (len(tous) > 10 or not all(x.is_integer() for x in tous)): T = [("icc", icc)]
        else:
            H = [case(x) for x in tous] if tous else sorted({*categories(a), *categories(b)})
            if not 2 <= len(H) <= 10: raise Refus(f"{len(H)} catégories en tout : il en faut de deux à dix.")
            simple_, pond = "L’accord au-delà du hasard. Tout désaccord compte autant.", "Pour des grades dans un ordre : un désaccord d’un cran compte moins que deux. Vérifie l’ordre ci-dessous."
            T = [("kappa", simple_)] if len(H) == 2 else [("pondere", pond), ("kappa", simple_), ("icc", icc)] if tous else [("kappa", simple_), ("pondere", pond)]
            if len(H) > 2: F.append(("ordre", "Catégories, de la plus basse à la plus haute", None, " < ".join(H)))
    else:
        r, t = K; N = deux(r, "réponses"); F.append(("malade", f"Dans « {r.nom} », la maladie est", N, choisir(N, POSITIF, 1)))
        if min(Counter(r.mots()).values()) < 3: raise Refus("Moins de trois cas d’un côté : impossible de juger un test.")
        if t.mesure:
            F += [("sens", f"Les malades ont un « {t.nom} »", ["plutôt haut", "plutôt bas"], "plutôt haut"), ("seuil", "Seuil fixé avant de voir les données (facultatif)", None, "")]
            T = [("roc", "Un score : la courbe ROC montre tous les seuils, et son aire résume.")]
        else: P = deux(t, "résultats"); F.append(("positif", f"Dans « {t.nom} », un test positif est", P, choisir(P, POSITIF, 1))); T = [("indices", "Un test positif ou négatif, face à la vérité.")]
    return dict(tests=T, champs=F, ecartes=ecartes)


# ---------- les calculs ; chacun a sa valeur de référence dans test_stats.json
def croiser(a, b, A, B):
    t = np.zeros((len(A), len(B)), int); np.add.at(t, ([A.index(x) for x in a], [B.index(x) for x in b]), 1); return t


def attendu(t): return (t.sum(1, keepdims=True) * t.sum(0) / t.sum()).min()


def wilson(k, n):
    p, d = k / n, 1 + Z * Z / n; c, h = p + Z * Z / 2 / n, Z * math.sqrt(p * (1 - p) / n + Z * Z / 4 / n / n); return max(0., (c - h) / d), min(1., (c + h) / d)


def newcombe(a, m, b, n):
    """Différence de deux proportions indépendantes, et son intervalle (Newcombe 1998, à partir de Wilson)."""
    (l1, u1), (l2, u2), p, q = wilson(a, m), wilson(b, n), a / m, b / n; return p - q, p - q - math.hypot(p - l1, u2 - q), p - q + math.hypot(u1 - p, q - l2)


def agresti_min(b, c, n):
    """Différence de deux proportions chez les mêmes patients ; b et c : ceux qui changent dans un sens et dans l'autre."""
    e, m = (b - c) / (n + 2), n + 2; s = math.sqrt((b + c + 1) / m - e * e) / math.sqrt(m); return (b - c) / n, max(-1., e - Z * s), min(1., e + Z * s)


def rang_exact(n, m=None):
    """Rang de la borne à 95 % dans les différences triées : loi exacte de U (n, m), ou des rangs signés (n seul), ou None si aucun intervalle exact à 95 % n'existe."""
    f = [1]                                                       # nombre de façons d'obtenir chaque valeur de la statistique
    if m is None:
        for i in range(1, n + 1): f = [(f[k] if k < len(f) else 0) + (f[k - i] if 0 <= k - i < len(f) else 0) for k in range(len(f) + i)]
    else:
        f = [1] + [0] * (n * m)
        for i in range(1, n + 1):
            for k in range(n * m, m + i - 1, -1): f[k] -= f[k - m - i]
            for k in range(i, n * m + 1): f[k] += f[k - i]
    total, cumul = sum(f), 0
    for k, x in enumerate(f):
        cumul += x
        if 40 * cumul >= total: return k or None


def liens_(x): _, c = np.unique(x, return_counts=True); return float((c ** 3 - c).sum())


def decalage(x, y=None):
    """Décalage de Hodges-Lehmann et son intervalle à 95 % : entre deux groupes, ou entre deux mesures (x : les différences)."""
    x = np.asarray(x, float)
    if y is None:
        x = x[x != 0]; n = len(x)
        if n * (n + 1) / 2 > 25_000_000: raise Refus("Trop de cas pour l’intervalle de ce test : prends le test de Student apparié.")      # une moyenne par paire de différences
        i, j = np.triu_indices(n); d = np.sort((x[i] + x[j]) / 2); exact = n < 50 and not liens_(abs(x)); s = math.sqrt(n * (n + 1) * (2 * n + 1) / 24 - liens_(abs(x)) / 48); r = rang_exact(n) if exact else None
    else:
        y = np.asarray(y, float); n, m = len(x), len(y); N = n + m
        if n * m > 25_000_000: raise Refus("Trop de cas pour l’intervalle de ce test : prends le test de Welch.")
        d = np.sort((x[:, None] - y).ravel()); exact = max(n, m) < 50 and not liens_(np.r_[x, y]); s = math.sqrt(n * m / 12 * (N + 1 - (liens_(x) + liens_(y)) / N / (N - 1))); r = rang_exact(n, m) if exact else None
    if exact and r is None: return float(np.median(d)), math.nan, math.nan, exact
    if r is None: r = len(d) - math.ceil(len(d) / 2 + .5 + Z * s) + 1
    if r < 1: return float(np.median(d)), math.nan, math.nan, exact
    r = min(r, len(d)); return float(np.median(d)), float(d[r - 1]), float(d[-r]), exact


def kappa(t, pondere=False):
    """Kappa et son erreur-type (Fleiss, Cohen et Everitt 1969)."""
    n, k = t.sum(), len(t); p = t / n; i = np.arange(k); w = 1 - ((i[:, None] - i) / (k - 1)) ** 2 if pondere else np.eye(k); r, c = p.sum(1), p.sum(0); pe = float(r @ w @ c)
    if pe > 1 - 1e-12: return math.nan, math.nan
    K = (float((w * p).sum()) - pe) / (1 - pe); v = (p * (w - ((w @ c)[:, None] + r @ w) * (1 - K)) ** 2).sum() - (K - pe * (1 - K)) ** 2
    return K, math.sqrt(max(v, 0) / n) / (1 - pe)


def icc(a, b):
    """ICC(A,1) : deux lecteurs tirés au hasard, accord absolu, une seule lecture ; intervalle de McGraw et Wong (1996)."""
    from scipy.stats import f
    X = np.c_[a, b].astype(float); n, k = X.shape; m = X.mean(); L, C = X.mean(1), X.mean(0); R, J = k * ((L - m) ** 2).sum() / (n - 1), n * ((C - m) ** 2).sum() / (k - 1); E = ((X - L[:, None] - C + m) ** 2).sum() / (n - 1) / (k - 1)
    den_r = R + (k - 1) * E + k / n * (J - E)
    if not R + E or not den_r: return math.nan, math.nan, math.nan
    r = (R - E) / den_r
    if r > 1 - 1e-12: return 1., math.nan, math.nan
    u = k * r / n / (1 - r); w = 1 + k * r * (n - 1) / n / (1 - r); den_v = (u * J) ** 2 / (k - 1) + (w * E) ** 2 / (n - 1) / (k - 1)
    if den_v <= 0 or not math.isfinite(den_v): return float(r), math.nan, math.nan
    v = (u * J + w * E) ** 2 / den_v
    if v <= 0 or not math.isfinite(v): return float(r), math.nan, math.nan
    bas, haut = f.ppf(.975, n - 1, v), f.ppf(.975, v, n - 1); z = k * J + (k * n - k - n) * E
    return float(r), float(n * (R - bas * E) / (bas * z + n * R)), float(n * (haut * R - E) / (z + n * haut * R))


def aire(m, s):
    """Aire sous la courbe ROC et son erreur-type (DeLong 1988). m : scores des malades, s : des autres."""
    from scipy.stats import rankdata
    m, s = np.asarray(m, float), np.asarray(s, float); r = rankdata(np.r_[m, s]); a, b = (r[:len(m)] - rankdata(m)) / len(s), 1 - (r[len(m):] - rankdata(s)) / len(m)
    return float(a.mean()), math.sqrt(a.var(ddof=1) / len(m) + b.var(ddof=1) / len(s))


def par_grappes(calcul, G):
    """Intervalle à 95 % quand un patient donne plusieurs lignes : on retire au sort des patients, jamais des lignes. calcul(lignes) rend un ou plusieurs nombres."""
    P = {x: i for i, x in enumerate(dict.fromkeys(G))}; g = np.array([P[x] for x in G]); r = np.random.default_rng(0); lignes = np.arange(len(g))
    V = np.array([calcul(np.repeat(lignes, np.bincount(r.integers(len(P), size=len(P)), minlength=len(P))[g])) for _ in range(TIRAGES)], float)
    if np.isnan(V).any(0).mean() and np.isnan(V).mean(0).max() > .05: raise Refus("Trop peu de patients pour un intervalle honnête.")
    return np.nanpercentile(V, [2.5, 97.5], axis=0)


# ---------- écrire : nombres, phrases et tableaux dans la langue du manuscrit
class Plume:
    def __init__(self, langue): self.fr = langue != "en"
    def __call__(self, fr, en): return fr if self.fr else en
    def n(self, x, d=2, court=False):
        if x is None or math.isnan(x): return "–"
        s = f"{x:.{d}f}"; s = s.rstrip("0").rstrip(".") if court and "." in s else s; s = s.lstrip("-") if not float(s) else s.replace("-", "−"); return s.replace(".", ",") if self.fr else s
    def pc(self, x, n): return self.n(100 * x, 0 if n < 200 else 1) + ("\u00a0%" if self.fr else "%")
    def ic(self, a, b, d=2, court=False, pc=0): f = (lambda x: self.pc(x, pc)) if pc else lambda x: self.n(x, d, court); return ("IC\u00a095\u00a0% " if self.fr else "95% CI ") + f(a) + self(" à ", " to ") + f(b)
    def p(self, p):
        if p is None or math.isnan(p): return "–"
        if p < .001: return "p\u00a0<\u00a0" + self.n(.001, 3)
        if p > .99: return "p\u00a0>\u00a0" + self.n(.99, 2)
        return "p\u00a0=\u00a0" + self.n(p, 2 if p >= .1 else 4 if p < .05 and round(p, 3) == .05 else 3)
    def points(self, x, n): s = self.n(100 * x, 0 if n < 200 else 1); return s + " point" + "s" * (abs(float(s.replace(",", ".").replace("−", "-"))) >= 2 if self.fr else s not in ("1", "−1"))
    def part(self, k, n): return f"{k}/{n} ({self.pc(k / n, n)})"


def decimales(*X):
    def d(x):
        s = f"{float(x):.10f}".rstrip("0")
        return len(s.split(".")[1]) if "." in s else 0
    return min(3, max((d(x) for V in X for x in V), default=0)) + 1


def precision(s, *X): return max(0, min(decimales(*X), 2 - math.floor(math.log10(s)))) if s > 0 else decimales(*X)      # trois chiffres significatifs de l'écart-type suffisent


def md_table(T): net_ = lambda v: re.sub(r"\s+", " ", str(v)).replace("|", "\\|"); L = [[net_(v) for v in l] for l in T]; return "\n".join("| " + " | ".join(l) + " |" for l in [L[0], ["---"] * len(L[0]), *L[1:]])


def logiciel(e):
    import platform, scipy
    return e(f" Calculs : Python {platform.python_version()}, SciPy {scipy.__version__}, logiciel Imprimatur.", f" Computations used Python {platform.python_version()} and SciPy {scipy.__version__}, through the Imprimatur software.")


GRAPPES = lambda e: e(f" Un même patient pouvant donner plusieurs prélèvements, les estimations portent sur les prélèvements, chacun comptant pour un, et les intervalles ont été obtenus en rééchantillonnant les patients (bootstrap, {TIRAGES} tirages).", f" Because a patient could contribute several samples, estimates are per sample, each counting once, and intervals were obtained by resampling patients (bootstrap, {TIRAGES} draws).")
TRAIT = lambda e: e(" Trait : intervalle de confiance à 95 %.", " Line: 95% confidence interval.")
BILATERAL = lambda e: e(" Le test était bilatéral, au seuil de 5 %.", " The test was two-sided, with a 5% threshold.")


def calculer(C, L, D, langue="fr"):
    """{"test", "chiffres": {nom: texte}, "resultat", "methode", "legende", "tableau", "legende_figure", "notes": [...], "brut": {...}}, et la figure en PNG ou None."""
    prop = proposer(C, L, D); cles = [k for k, _ in prop["tests"]]; test = D.get("test") or cles[0]
    if test not in cles: raise Refus("Ce test ne convient pas à ces colonnes.")
    O = {}
    for nom, lib, choix, defaut in prop["champs"]:
        O[nom] = str(D.get(nom) if D.get(nom) is not None else defaut).strip()
        if choix and O[nom] not in choix: raise Refus(f"{lib} : choix inconnu.")
    K, G, ecartes = charger(C, L, D); e = Plume(langue); R = dict(test=test, conseille=cles[0], notes=[], chiffres={}, brut={}, legende_figure="", ecartes=ecartes, colonnes=[k.nom for k in K], options=O); f = globals()["_" + D["question"]](K, G, D, O, test, e, R)
    n = len(K[0].v); R["chiffres"] = {"n": str(n)} | R["chiffres"]
    if R["brut"].get("p", 0) >= .05: R["notes"].append("Cela ne montre pas que c’est pareil des deux côtés : l’intervalle dit jusqu’où l’écart pourrait aller.")
    if D.get("resume") and D.get("unite") == "plusieurs" and D["question"] in ("decrire", "comparer", "apparier"): R["methode"] += e(" Quand un patient avait plusieurs prélèvements, une seule valeur a été gardée : " + ("la plus haute." if D["resume"] == "max" else "leur moyenne."), " When a patient had several samples, a single value was kept: " + ("the highest." if D["resume"] == "max" else "their mean."))
    if G:
        R["methode"] += GRAPPES(e); R["notes"].append(f"{n} lignes pour {len(set(G))} patients : l’intervalle en tient compte. Le chiffre lui-même compte chaque ligne pour une : un patient qui a plus de lignes pèse plus. Pour que chaque patient pèse autant, garde une ligne par patient dans le fichier.")
        if len(set(G)) < 20: R["notes"].append("Moins de 20 patients : cet intervalle est fragile.")
    if ecartes: R["chiffres"]["ecartes"] = str(ecartes); R["resultat"] += e(f" ⟦ecartes⟧ cas incomplet{'s' * (ecartes > 1)} {'ont été écartés' if ecartes > 1 else 'a été écarté'}.", f" ⟦ecartes⟧ incomplete case{'s were' if ecartes > 1 else ' was'} excluded.")
    for k in ("resultat", "legende", "legende_figure"):
        if re.match(r"[a-zà-ÿ][^A-Z]", R[k]): R[k] = R[k][0].upper() + R[k][1:]      # « pH » reste « pH »
    R["methode"] += logiciel(e); return R, f


def _decrire(K, G, D, O, test, e, R):
    g = K[-1] if D.get("groupe") is not None else None; Y = K[:-1] if g else K; n = len(K[0].v); W = g.mots() if g else []; N = categories(g) if g else []; parts = [range(n)] + [[i for i in range(n) if W[i] == x] for x in N]
    T = [[""] + [f"{t} (n = {len(p)})" for t, p in zip([e("Ensemble", "All")] + [net(x) for x in N], parts)]]; c = R["chiffres"]

    def ligne(lib, X): T.append([lib] + X); c[f"l{len(T) - 1}"] = X[0]
    for k in Y:
        absents = sum(v is None for v in k.v); lib = k.nom + (e(f" ({absents} manquant{'s' * (absents > 1)})", f" ({absents} missing)") if absents else ""); V = [[k.v[i] for i in p if k.v[i] is not None] for p in parts]
        if k.mesure:
            fin, d = precision(float(np.std([x for x in k.v if x is not None])), k.niveaux[:2000]), decimales(k.niveaux[:2000]); moy = not k.entier and all(len(v) >= 15 and abs(biais(v)) <= 1 for v in V)
            ligne(lib + (e(", moyenne (écart-type)", ", mean (SD)") if moy else e(", médiane [Q1 ; Q3]", ", median [Q1; Q3]")),
                  ["–" if len(v) < 2 else f"{e.n(np.mean(v), fin)} ({e.n(np.std(v, ddof=1), fin)})" if moy else "{} [{}{}{}]".format(*(e.n(float(x), d, True) if isinstance(x, float) else x for x in (float(np.median(v)), float(np.percentile(v, 25)), e(" ; ", "; "), float(np.percentile(v, 75))))) for v in V])
        else:
            H = categories(k); V = [[case(x) for x in v] for v in V]; H = [next((x for x in H if POSITIF.fullmatch(x)), H[-1])] if len(H) == 2 else H
            if len(H) > 1: T.append([lib + e(", n (%)", ", n (%)")] + [""] * len(parts))
            for h in H: ligne(net(h) if len(H) > 1 else f"{lib} : {net(h)}, n (%)" if e.fr else f"{lib}: {net(h)}, n (%)", [f"{v.count(h)} ({e.pc(v.count(h) / len(v), len(v))})" if v else "–" for v in V])
    R.update(tableau=md_table(T), legende=e("Description de la population.", "Characteristics of the population.") if not g else e(f"Description de la population, selon « {g.nom} ».", f"Characteristics of the population, by {g.nom}."), resultat=e("La population comptait ⟦n⟧ cas.", "The population included ⟦n⟧ cases."),
             methode=e("Les variables continues sont décrites par la moyenne et l'écart-type, ou par la médiane et les quartiles quand leur distribution était asymétrique ; les variables qualitatives, par l'effectif et le pourcentage.", "Continuous variables are described by mean and standard deviation, or by median and quartiles when skewed; categorical variables by count and percentage."))


def _comparer(K, G, D, O, test, e, R):
    from scipy import stats as S
    y, g = K; W = g.mots(); a = next(x for x in categories(g) if x != O["ref"]); b = O["ref"]; na, nb = net(a), net(b)
    if test in ("welch", "rangs"):
        X, Y = ([v for v, w in zip(y.v, W) if w == x] for x in (a, b)); return _deux_series(X, Y, y.nom, na, nb, test, e, R)
    H = [case(x) for x in y.niveaux]; t = croiser(W, y.mots(), [a, b], H); m, n = t.sum(1); R["brut"]["table"] = t.tolist()
    if len(H) == 2 and test in ("khi2", "fisher"):
        h = O["valeur"]; i = H.index(h); k, l = int(t[0, i]), int(t[1, i]); q = np.array([[k, m - k], [l, n - l]]); p = float(S.fisher_exact(q).pvalue if test == "fisher" else S.chi2_contingency(q, correction=False).pvalue); d, bas, haut = newcombe(k, m, l, n)
        o = S.contingency.odds_ratio(q); oi = o.confidence_interval(.95); R["brut"] |= dict(p=p, effet=d, bas=bas, haut=haut, rc=float(o.statistic), rc_bas=float(oi.low), rc_haut=float(oi.high)); N = m + n
        fini = math.isfinite(o.statistic) and o.statistic > 0; rc = f"{e.n(float(o.statistic))} ({e.ic(float(oi.low), float(oi.high))})" if fini else "–"
        R["chiffres"] |= dict(effet=e.points(d, N), ic=e.ic(100 * bas, 100 * haut, 0 if N < 200 else 1), p=e.p(p), a=e.part(k, m), b=e.part(l, n), rc=rc)
        R["resultat"] = e(f"« {y.nom} : {net(h)} » : ⟦a⟧ dans le groupe « {na} » et ⟦b⟧ dans le groupe « {nb} », soit un écart de ⟦effet⟧ (⟦ic⟧ ; ⟦p⟧).", f"{y.nom}: {net(h)} was found in ⟦a⟧ in the {na} group and ⟦b⟧ in the {nb} group, a difference of ⟦effet⟧ (⟦ic⟧; ⟦p⟧).")
        if fini: R["notes"].append(f"Rapport de cotes : {rc}. Dans une phrase, préfère l’écart en points, plus facile à lire ; la clé « rc » donne ce rapport.")
        R["tableau"] = md_table([["", na, nb, e("Écart (IC 95 %)", "Difference (95% CI)"), "p"], [f"{y.nom} : {net(h)}" if e.fr else f"{y.nom}: {net(h)}", e.part(k, m), e.part(l, n), f"{R['chiffres']['effet']} ({R['chiffres']['ic'].split(chr(160) + '% ' if e.fr else 'CI ')[-1]})", R["chiffres"]["p"][2:].replace("=\u00a0", "")]])
        R["methode"] = (e("Les deux fréquences ont été comparées par le test exact de Fisher", "The two frequencies were compared with Fisher's exact test") if test == "fisher" else e("Les deux fréquences ont été comparées par le test du khi-deux, sans correction de continuité", "The two frequencies were compared with the chi-squared test, without continuity correction")) + e(", avec l'intervalle de confiance à 95 % de leur différence (méthode de Newcombe).", ", with the 95% confidence interval of their difference (Newcombe's method).") + BILATERAL(e)
        fig = _barres([na, nb], [(k, m), (l, n)], f"{y.nom} : {net(h)}" if e.fr else f"{y.nom}: {net(h)}", e)
    else:
        t = t[:, t.sum(0) > 0]; p = float(S.chi2_contingency(t, correction=False, method=S.MonteCarloMethod(n_resamples=19_999, rng=np.random.default_rng(0))).pvalue if test == "simule" else S.chi2_contingency(t, correction=False).pvalue); x = float(S.chi2_contingency(t, correction=False).statistic)
        R["brut"] |= dict(p=p, khi2=x); R["chiffres"] |= dict(effet=e.n(math.sqrt(x / t.sum())), p=e.p(p)); R["resultat"] = e(f"La répartition de « {y.nom} » dans les groupes « {na} » et « {nb} » figure au tableau (⟦p⟧ ; V de Cramér ⟦effet⟧).", f"The distribution of {y.nom} in the {na} and {nb} groups is shown in the table (⟦p⟧; Cramér's V ⟦effet⟧).")
        if p < .05: R["notes"].append("Ce p dit que les répartitions diffèrent, pas où. Regarde le tableau, et n’enchaîne pas un test par catégorie.")
        R["tableau"] = md_table([[y.nom, f"{na} (n = {m})", f"{nb} (n = {n})"], *([net(h), e.part(int(t[0, i]), m), e.part(int(t[1, i]), n)] for i, h in enumerate(H))])
        R["methode"] = e("Les répartitions ont été comparées par le test du khi-deux", "Distributions were compared with the chi-squared test") + (e(", dont la valeur p a été obtenue par simulation (20 000 tableaux) en raison de petits effectifs.", ", with a p-value obtained by simulation (20,000 tables) because of small counts.") if test == "simule" else ".") + BILATERAL(e)
        fig = _niveaux([na, nb], [t[0] / m, t[1] / n], [net(h) for h in H], y.nom, e)
    R["legende"] = e(f"« {y.nom} » selon le groupe.", f"{y.nom} by group."); R["legende_figure"] = R["legende"] + (TRAIT(e) if "rc" in R["chiffres"] else ""); return fig


def _deux_series(X, Y, nom, na, nb, test, e, R, apparie=False):
    from scipy import stats as S
    X, Y = np.asarray(X, float), np.asarray(Y, float); d = decimales(X[:2000], Y[:2000]); m, n = len(X), len(Y); c = R["chiffres"]
    if test in ("welch", "t"):
        d = precision(max(float(X.std()), float(Y.std())), X[:2000], Y[:2000])
        r = S.ttest_rel(X, Y) if apparie else S.ttest_ind(X, Y, equal_var=False); i = r.confidence_interval(); ef, bas, haut, p = float(X.mean() - Y.mean()), float(i.low), float(i.high), float(r.pvalue); u = [(e.n(x.mean(), d), e.n(x.std(ddof=1), d)) for x in (X, Y)]; dit = ["{} ({})".format(*x) for x in u]; court = False
        lib = e("moyenne (écart-type)", "mean (SD)"); quoi = e("différence des moyennes", "difference in means"); R["methode"] = e("Les deux mesures d'un même patient ont été comparées par le test t apparié", "The two measurements of each patient were compared with the paired t test") if apparie else e("Les moyennes des deux groupes ont été comparées par le test t de Welch", "Group means were compared with Welch's t test")
        R["methode"] += e(", avec l'intervalle de confiance à 95 % de leur différence.", ", with the 95% confidence interval of their difference.")
    else:
        ef, bas, haut, exact = decalage(X - Y) if apparie else decalage(X, Y); p = float((S.wilcoxon(X - Y, correction=not exact, method="exact" if exact else "asymptotic") if apparie else S.mannwhitneyu(X, Y, method="exact" if exact else "asymptotic")).pvalue); court = True
        u = [tuple(e.n(float(v), d, True) for v in np.percentile(x, [50, 25, 75])) for x in (X, Y)]; dit = [f"{a} [{b}{e(' ; ', '; ')}{h}]" for a, b, h in u]; lib = e("médiane [quartiles]", "median [quartiles]"); quoi = e("décalage", "shift")
        R["methode"] = (e("Les deux mesures d'un même patient ont été comparées par le test des rangs signés de Wilcoxon", "The two measurements of each patient were compared with the Wilcoxon signed-rank test") if apparie else e("Les deux groupes ont été comparés par le test de Mann-Whitney", "Groups were compared with the Mann-Whitney test")) + e(". L'effet est le décalage de Hodges-Lehmann, avec son intervalle de confiance à 95 %.", ". The effect is the Hodges-Lehmann shift, with its 95% confidence interval.")
        R["notes"].append("Le décalage est l’écart typique entre un cas d’un côté et un cas de l’autre. Il peut différer de l’écart entre les deux médianes.")
    sans_ic = math.isnan(bas) or math.isnan(haut)
    R["methode"] += BILATERAL(e); R["brut"] |= dict(p=p, effet=ef, bas=bas, haut=haut); c |= dict(effet=e.n(ef, d, court), ic=e.ic(bas, haut, d, court) if not sans_ic else e("intervalle non calculable", "interval not computable"), p=e.p(p), a=dit[0], b=dit[1], na=str(m), nb=str(n)); L = e(f"{lib} de « {nom} »", f"{lib} {nom}") if not apparie else lib
    if apparie: R["resultat"] = e(f"Chez les ⟦n⟧ cas mesurés deux fois, la {lib} était de ⟦a⟧ pour « {na} » et de ⟦b⟧ pour « {nb} », soit {'une' if test == 't' else 'un'} {quoi} de ⟦effet⟧ (⟦ic⟧ ; ⟦p⟧).", f"In the ⟦n⟧ cases measured twice, the {lib} was ⟦a⟧ for {na} and ⟦b⟧ for {nb}, a {quoi} of ⟦effet⟧ (⟦ic⟧; ⟦p⟧).")
    else: R["resultat"] = e(f"La {L} était de ⟦a⟧ dans le groupe « {na} » (n = ⟦na⟧) et de ⟦b⟧ dans le groupe « {nb} » (n = ⟦nb⟧), soit {'une' if test == 'welch' else 'un'} {quoi} de ⟦effet⟧ (⟦ic⟧ ; ⟦p⟧).", f"The {L} was ⟦a⟧ in the {na} group (n = ⟦na⟧) and ⟦b⟧ in the {nb} group (n = ⟦nb⟧), a {quoi} of ⟦effet⟧ (⟦ic⟧; ⟦p⟧).")
    ic_col = "–" if sans_ic else c["ic"].split(chr(160) + "% " if e.fr else "CI ")[-1]
    R["tableau"] = md_table([["", f"{na} (n = {m})", f"{nb} (n = {n})", (quoi[0].upper() + quoi[1:]) + e(" (IC 95 %)", " (95% CI)"), "p"], [f"{nom}, {lib}" if not apparie else lib, *dit, f"{c['effet']} ({ic_col})", c["p"][2:].replace("=\u00a0", "") if c["p"].startswith("p\u00a0") else c["p"]]])
    R["legende"] = e(f"« {nom} » dans les deux groupes.", f"{nom} in the two groups.") if not apparie else e(f"« {na} » et « {nb} » chez les mêmes cas.", f"{na} and {nb} in the same cases.")
    R["legende_figure"] = R["legende"] + (e(" Un point par cas ; trait : moyenne.", " One dot per case; bar: mean.") if test in ("welch", "t") else e(" Un point par cas ; trait : médiane.", " One dot per case; bar: median."))
    return _points(X, Y, na, nb, "" if apparie else nom, test in ("welch", "t"), apparie, e)


def _apparier(K, G, D, O, test, e, R):
    a, b = K
    if test != "mcnemar": return _deux_series(a.v, b.v, "", a.nom, b.nom, test, e, R, apparie=True)
    from scipy.stats import binomtest
    h = O["valeur"]; X, Y = [x == h for x in a.mots()], [x == h for x in b.mots()]; n = len(X); s, t = sum(x and not y for x, y in zip(X, Y)), sum(y and not x for x, y in zip(X, Y)); d, bas, haut = agresti_min(s, t, n); p = float(binomtest(s, s + t).pvalue) if s + t else 1.
    R["brut"] |= dict(p=p, effet=d, bas=bas, haut=haut); u = 0 if n < 200 else 1; R["chiffres"] |= dict(effet=e.points(d, n), ic=e.ic(100 * bas, 100 * haut, u), p=e.p(p), a=e.part(sum(X), n), b=e.part(sum(Y), n), change=str(s + t))
    R["resultat"] = e(f"« {net(h)} » : ⟦a⟧ pour « {a.nom} » et ⟦b⟧ pour « {b.nom} », chez les mêmes cas, soit un écart de ⟦effet⟧ (⟦ic⟧ ; ⟦p⟧) ; ⟦change⟧ cas changeaient.", f"{net(h)}: ⟦a⟧ for {a.nom} and ⟦b⟧ for {b.nom}, in the same cases, a difference of ⟦effet⟧ (⟦ic⟧; ⟦p⟧); ⟦change⟧ cases changed.")
    R["tableau"] = md_table([["", f"{b.nom} : {net(h)}", e("autre", "other")], [f"{a.nom} : {net(h)}", sum(x and y for x, y in zip(X, Y)), s], [e("autre", "other"), t, sum(not x and not y for x, y in zip(X, Y))]])
    R["methode"] = e("Les deux fréquences, mesurées chez les mêmes patients, ont été comparées par le test exact de McNemar, avec l'intervalle de confiance à 95 % de leur différence (méthode d'Agresti et Min).", "The two frequencies, measured in the same patients, were compared with the exact McNemar test, with the 95% confidence interval of their difference (Agresti-Min method).") + BILATERAL(e)
    R["legende"] = e(f"« {a.nom} » et « {b.nom} » chez les mêmes cas.", f"{a.nom} and {b.nom} in the same cases."); R["legende_figure"] = R["legende"] + TRAIT(e); return _barres([a.nom, b.nom], [(sum(X), n), (sum(Y), n)], net(h), e)


def _accord(K, G, D, O, test, e, R):
    a, b = K; n = len(a.v); c = R["chiffres"]
    if test == "icc":
        X, Y = np.asarray(a.v), np.asarray(b.v); r, bas, haut = icc(X, Y); d = X - Y; m, s = float(d.mean()), float(d.std(ddof=1)); from scipy.stats import t as loi; q = float(loi.ppf(.975, n - 1)); em, el = q * s / math.sqrt(n), q * s * math.sqrt(1 / n + Z * Z / 2 / (n - 1)); lo, hi = m - Z * s, m + Z * s; B = [m - em, m + em, lo - el, lo + el, hi - el, hi + el]; k = precision(s, X[:2000], Y[:2000])
        if math.isnan(r): raise Refus("Toutes les valeurs sont identiques.")
        if G: V = par_grappes(lambda i: (icc(X[i], Y[i])[0], (z := d[i].mean()), z - Z * d[i].std(ddof=1), z + Z * d[i].std(ddof=1)), G); (bas, *B0), (haut, *B1) = V.tolist(); B = [x for z in zip(B0, B1) for x in z]
        R["brut"] |= dict(effet=r, bas=bas, haut=haut, biais=m, inf=lo, sup=hi, bornes=B); c |= dict(effet=e.n(r), ic=e.ic(bas, haut) if not math.isnan(bas) else e("intervalle non calculable", "interval not computable"), biais=e.n(m, k), biais_ic=e.ic(B[0], B[1], k), inf=e.n(lo, k), sup=e.n(hi, k))
        R["resultat"] = e(f"Sur ⟦n⟧ lectures doubles, le coefficient de corrélation intraclasse était de ⟦effet⟧ (⟦ic⟧). La différence moyenne, « {a.nom} » moins « {b.nom} », était de ⟦biais⟧ (⟦biais_ic⟧), avec des limites d'agrément de ⟦inf⟧ à ⟦sup⟧.", f"Over ⟦n⟧ paired readings, the intraclass correlation coefficient was ⟦effet⟧ (⟦ic⟧). The mean difference, {a.nom} minus {b.nom}, was ⟦biais⟧ (⟦biais_ic⟧), with limits of agreement from ⟦inf⟧ to ⟦sup⟧.")
        court = lambda x, y, k_: f"{e.n(x, k_)}{e(' à ', ' to ')}{e.n(y, k_)}"; R["tableau"] = md_table([["", e("Valeur", "Value"), e("IC 95 %", "95% CI")], ["ICC", c["effet"], court(bas, haut, 2)], [e("Différence moyenne", "Mean difference"), c["biais"], court(B[0], B[1], k)], [e("Limite basse", "Lower limit"), c["inf"], court(B[2], B[3], k)], [e("Limite haute", "Upper limit"), c["sup"], court(B[4], B[5], k)]])
        R["methode"] = e("L'accord a été mesuré par le coefficient de corrélation intraclasse (modèle à deux facteurs aléatoires, accord absolu, une lecture) et par la méthode de Bland et Altman.", "Agreement was measured with the intraclass correlation coefficient (two-way random effects, absolute agreement, single measurement) and the Bland-Altman method.")
        R["notes"].append("Un ICC haut ne suffit pas : demande-toi si les limites d’agrément sont acceptables en pratique."); R["legende"] = e(f"Accord entre « {a.nom} » et « {b.nom} ».", f"Agreement between {a.nom} and {b.nom}.")
        R["legende_figure"] = e("Graphique de Bland et Altman. Trait plein : différence moyenne ; tirets : limites d'agrément à 95 %.", "Bland-Altman plot. Solid line: mean difference; dashed lines: 95% limits of agreement."); return _bland(X, Y, m, lo, hi, a.nom, b.nom, k, e)
    A, B = a.mots(), b.mots(); H = sorted({*A, *B}, key=lambda x: (nombre(x) is None, nombre(x) or 0, x))
    if len(H) > 2 and O.get("ordre"):
        voulu = [x.strip() for x in re.split(r"\s+<\s+", O["ordre"].strip())]      # « <5 < 5-10 < >10 » : seul un « < » entre deux espaces sépare
        if sorted(voulu) != sorted(H): raise Refus(f"Écris l’ordre avec exactement ces catégories, séparées par « < » : {', '.join(H)}.")
        H = voulu
    pond = test == "pondere"; t = croiser(A, B, H, H); k, s = kappa(t, pond); acc = int(np.trace(t))
    if math.isnan(k): raise Refus("Les deux lecteurs n’emploient qu’une seule et même catégorie : le kappa n’a pas de sens.")
    bas, haut = max(-1., k - Z * s), min(1., k + Z * s); w = wilson(acc, n); parfait = acc == n
    if G and not parfait:
        x, y = np.array([H.index(v) for v in A]), np.array([H.index(v) for v in B]); h = len(H); V = par_grappes(lambda i: (kappa(np.bincount(x[i] * h + y[i], minlength=h * h).reshape(h, h), pond)[0], (x[i] == y[i]).mean()), G); (bas, w0), (haut, w1) = V.tolist(); w = (w0, w1)
    R["brut"] |= dict(effet=k, bas=bas, haut=haut, accord=acc / n, table=t.tolist()); c |= dict(effet=e.n(k), ic=e.ic(bas, haut) if not parfait else e("intervalle non calculable", "interval not computable"), accord=e(f"{acc} cas sur {n}", f"{acc} of {n} cases"), accord_pc=e.pc(acc / n, n), accord_ic=e.ic(*w, pc=n))
    if parfait: R["notes"].append("Accord parfait : l’intervalle ne se calcule pas. Donne l’effectif, il parle mieux.")
    ECHELLE = [(0, "nul"), (.2, "très faible"), (.4, "faible"), (.6, "modéré"), (.8, "fort"), (9, "presque parfait")]; mot = lambda v: next(m for q, m in ECHELLE if v <= q); R["notes"].append(f"Échelle de Landis et Koch : accord {mot(k)}" + ("." if parfait or mot(bas) == mot(haut) else f" ; l’intervalle va de « {mot(bas)} » à « {mot(haut)} »."))
    if max((t.sum(0) + t.sum(1)) / 2 / n) > .85: R["notes"].append("Une catégorie domine : le kappa peut être bas malgré un bon accord. Donne aussi le pourcentage.")
    nom = e("kappa pondéré" if pond else "kappa", "weighted kappa" if pond else "kappa"); R["resultat"] = e(f"Les deux lecteurs s'accordaient sur ⟦accord⟧ (⟦accord_pc⟧ ; ⟦accord_ic⟧). Le {nom} était de ⟦effet⟧ (⟦ic⟧).", f"The two readers agreed on ⟦accord⟧ (⟦accord_pc⟧; ⟦accord_ic⟧). The {nom} was ⟦effet⟧ (⟦ic⟧).")
    tot = e("Total", "Total"); R["tableau"] = md_table([["", *(f"{b.nom} : {net(h)}" for h in H), tot], *([f"**{a.nom} : {net(h)}**", *map(int, t[i]), int(t[i].sum())] for i, h in enumerate(H)), [f"**{tot}**", *map(int, t.sum(0)), n]])
    R["methode"] = e("L'accord entre les deux lecteurs a été mesuré par le kappa de Cohen" + (", avec des poids quadratiques" if pond else "") + ", avec son intervalle de confiance à 95 %.", "Agreement between the two readers was measured with Cohen's kappa" + (", with quadratic weights" if pond else "") + ", with its 95% confidence interval.")
    R["legende"] = R["legende_figure"] = e(f"Accord entre « {a.nom} » et « {b.nom} » (⟦n⟧ cas).", f"Agreement between {a.nom} and {b.nom} (⟦n⟧ cases)."); return _matrice(t, [net(h) for h in H], [net(h) for h in H], a.nom, b.nom, e)


def _diagnostic(K, G, D, O, test, e, R):
    r, t = K; V = np.array([x == O["malade"] for x in r.mots()]); n = len(V); c = R["chiffres"]; IND = [("sens", e("Sensibilité", "Sensitivity")), ("spec", e("Spécificité", "Specificity")), ("vpp", e("Valeur prédictive positive", "Positive predictive value")), ("vpn", e("Valeur prédictive négative", "Negative predictive value"))]

    def indices(P):
        vp, fn, fp, vn = (int(x.sum()) for x in (V & P, V & ~P, ~V & P, ~V & ~P)); F = {"sens": (vp, vp + fn), "spec": (vn, vn + fp), "vpp": (vp, vp + fp), "vpn": (vn, vn + fn)}; I = {k: wilson(*x) if x[1] else (math.nan,) * 2 for k, x in F.items()}
        if G:
            q = lambda x, y: x.sum() / y.sum() if y.sum() else math.nan
            W = par_grappes(lambda i: (q((V & P)[i], V[i]), q((~V & ~P)[i], ~V[i]), q((V & P)[i], P[i]), q((~V & ~P)[i], ~P[i])), G); I = dict(zip(F, W.T.tolist()))
        R["brut"] |= {k: (x[0] / x[1] if x[1] else math.nan, *I[k]) for k, x in F.items()}; R["brut"]["table"] = [[vp, fp], [fn, vn]]; c.update({k: e.pc(x[0] / x[1], x[1]) if x[1] else "–" for k, x in F.items()} | {k + "_n": f"{x[0]}/{x[1]}" for k, x in F.items()} | {k + "_ic": e.ic(*I[k], pc=F[k][1]) if F[k][1] else "–" for k in F})
        return [["", e("Valeur", "Value"), e("IC 95 %", "95% CI")]] + [[lib, f"{c[k]} ({c[k + '_n']})", c[k + "_ic"].split("\u00a0% " if e.fr else "CI ", 1)[-1]] for k, lib in IND]
    prudence = "Les valeurs prédictives ne valent que pour une population où la maladie est aussi fréquente qu’ici."; phrase = e("La sensibilité était de ⟦sens⟧ (⟦sens_n⟧ ; ⟦sens_ic⟧) et la spécificité de ⟦spec⟧ (⟦spec_n⟧ ; ⟦spec_ic⟧)", "Sensitivity was ⟦sens⟧ (⟦sens_n⟧; ⟦sens_ic⟧) and specificity ⟦spec⟧ (⟦spec_n⟧; ⟦spec_ic⟧)"); ecrit = e("La sensibilité, la spécificité et les valeurs prédictives sont données avec leur intervalle de confiance à 95 %" + ("" if G else " (méthode de Wilson)") + ".", "Sensitivity, specificity and predictive values are given with their 95% confidence intervals" + ("" if G else " (Wilson's method)") + ".")
    if test == "indices":
        P = np.array([x == O["positif"] for x in t.mots()]); T = indices(P); c["effet"], c["ic"] = c["sens"], c["sens_ic"]; R["notes"].append(prudence)
        R.update(resultat=phrase + ".", methode=ecrit, tableau=md_table(T), legende=e(f"« {t.nom} » face à « {r.nom} ».", f"{t.nom} against {r.nom}.")); R["legende_figure"] = R["legende"]; autre = lambda N, x: next(y for y in N if y != x)
        return _matrice(np.array(R["brut"]["table"]), [net(O["positif"]), net(autre(categories(t), O["positif"]))], [net(O["malade"]), net(autre(categories(r), O["malade"]))], t.nom, r.nom, e)
    haut_ = O["sens"] == "plutôt haut"; X = np.asarray(t.v, float) * (1 if haut_ else -1); a, s = aire(X[V], X[~V]); bas, haut = max(0., a - Z * s), min(1., a + Z * s)
    if G: bas, haut = par_grappes(lambda i: (aire(X[i][V[i]], X[i][~V[i]])[0] if 1 < V[i].sum() < len(i) - 1 else math.nan,), G)[:, 0].tolist()
    U = np.unique(X)[::-1]; xv, xs = np.sort(X[V]), np.sort(X[~V]); se, fa = (len(xv) - np.searchsorted(xv, U, "left")) / len(xv), (len(xs) - np.searchsorted(xs, U, "left")) / len(xs); j = int(np.argmax(se - fa)); R["brut"] |= dict(effet=a, bas=bas, haut=haut, youden=float(abs(U[j]) if haut_ is False and U[j] < 0 else U[j] * (1 if haut_ else -1)), youden_sens=float(se[j]), youden_spec=float(1 - fa[j]))
    c |= dict(effet=e.n(a), ic=e.ic(bas, haut), malades=str(int(V.sum())), autres=str(int((~V).sum()))); R["resultat"] = e(f"L'aire sous la courbe ROC de « {t.nom} » était de ⟦effet⟧ (⟦ic⟧), chez ⟦malades⟧ cas atteints et ⟦autres⟧ non atteints.", f"The area under the ROC curve of {t.nom} was ⟦effet⟧ (⟦ic⟧), in ⟦malades⟧ affected and ⟦autres⟧ unaffected cases.")
    T = [["", e("Valeur", "Value"), e("IC 95 %", "95% CI")], [e("Aire sous la courbe", "Area under the curve"), c["effet"], c["ic"].split("\u00a0% " if e.fr else "CI ", 1)[-1]]]; R["methode"] = e("La capacité à discriminer a été mesurée par l'aire sous la courbe ROC" + ("" if G else ", avec son intervalle de confiance à 95 % (méthode de DeLong)") + ".", "Discrimination was measured with the area under the ROC curve" + ("" if G else ", with its 95% confidence interval (DeLong's method)") + "."); point = None
    if haut < .5: R["notes"].append("L’aire est sous 0,50 : le test va à l’envers du sens choisi. Vérifie lequel des deux est attendu, avant de le changer.")
    if O.get("seuil"):
        if (q := nombre(O["seuil"])) is None: raise Refus("Le seuil doit être un nombre.")
        P = X >= (q if haut_ else -q); T += indices(P)[1:]; c["seuil"] = e.n(q, 4, True); point = (float((P & ~V).sum() / (~V).sum()), float((P & V).sum() / V.sum())); R["resultat"] += " " + e("Au seuil de ⟦seuil⟧, fixé à l'avance, l", "At the prespecified threshold of ⟦seuil⟧, ") + phrase[1:] .replace("ensitivity", "sensitivity", 1) + "."; R["methode"] += " " + ecrit; R["notes"].append(prudence)
    else: R["notes"].append(f"Le seuil qui sépare le mieux ces données serait {e.n(R['brut']['youden'], 4, True)} (sensibilité {e.pc(se[j], n)}, spécificité {e.pc(1 - fa[j], n)}). Choisi sur ces mêmes cas, il est flatteur : vérifie-le sur d’autres avant de l’écrire.")
    R.update(tableau=md_table(T), legende=e(f"Performance de « {t.nom} » face à « {r.nom} ».", f"Performance of {t.nom} against {r.nom}.")); R["legende_figure"] = e(f"Courbe ROC de « {t.nom} » (aire ⟦effet⟧). Diagonale : le hasard.", f"ROC curve of {t.nom} (area ⟦effet⟧). Diagonal: chance.") + (e(" Point : seuil fixé à l'avance.", " Dot: prespecified threshold.") if point else "")
    return _roc(np.r_[0, fa], np.r_[0, se], point, e)


# ---------- figures : une seule teinte, le sens porté par la position et les étiquettes, lisibles imprimées en gris
BLEU, ENCRE, DOUX, GRILLE = "#257de0", "#191919", "#666666", "#e3e3e3"


def toile(l=4.4, h=3.3):
    from matplotlib.figure import Figure
    f = Figure(figsize=(l, h), dpi=300, layout="constrained"); a = f.add_subplot(); a.spines[["top", "right"]].set_visible(False); a.spines[["left", "bottom"]].set_color(DOUX); a.tick_params(colors=DOUX, labelsize=8, length=3); a.xaxis.label.set(color=ENCRE, size=9); a.yaxis.label.set(color=ENCRE, size=9); a.set_axisbelow(True); return f, a


def png(f): b = io.BytesIO(); f.savefig(b, format="png", facecolor="white"); return b.getvalue()


def virgule(axe, e):
    from matplotlib.ticker import FuncFormatter
    if e.fr: axe.set_major_formatter(FuncFormatter(lambda x, _: f"{x:g}".replace(".", ",").replace("-", "−")))


def pourcent(axe, e):
    from matplotlib.ticker import PercentFormatter
    axe.set_major_formatter(PercentFormatter(1, decimals=0, symbol=" %" if e.fr else "%"))


def court(t, n=24): return t if len(t) <= n else t[:n - 1] + "…"


def _points(X, Y, na, nb, nom, moyenne, apparie, e):
    f, a = toile(); r = np.random.default_rng(0); n = max(len(X), len(Y)); x = [np.zeros(len(V)) if apparie else r.uniform(-.16, .16, len(V)) for V in (X, Y)]; op = max(.15, min(.75, 40 / n))
    if apparie: a.plot([[0] * len(X), [1] * len(X)], [X, Y], color=DOUX, lw=.6, alpha=op * .6, zorder=1)
    for i, V in enumerate((X, Y)):
        a.scatter(x[i] + i, V, s=16, color=BLEU, alpha=op, linewidths=0, zorder=2); m = V.mean() if moyenne else np.median(V); a.plot([i - .26, i + .26], [m, m], color=ENCRE, lw=2, zorder=3, solid_capstyle="round")
    a.set_xticks([0, 1], [f"{court(na)}\nn = {len(X)}", f"{court(nb)}\nn = {len(Y)}"], color=ENCRE, fontsize=9); a.set_xlim(-.5, 1.5); a.set_ylabel(court(nom, 45)); a.grid(axis="y", color=GRILLE, lw=.6); virgule(a.yaxis, e); return png(f)


def _barres(N, KN, nom, e):
    f, a = toile(4.4, 1.7); P = [k / n for k, n in KN]; I = [wilson(k, n) for k, n in KN]; a.barh([1, 0], P, height=.5, color=BLEU); a.hlines([1, 0], [i[0] for i in I], [i[1] for i in I], color=ENCRE, lw=1.4)
    for y, p, i, (k, n) in zip((1, 0), P, I, KN): a.annotate(e.part(k, n), (i[1], y), (5, 0), textcoords="offset points", va="center", fontsize=8, color=ENCRE)
    a.set_yticks([1, 0], [court(x) for x in N], color=ENCRE, fontsize=9); a.set_xlim(0, min(1.35, max(i[1] for i in I) * 1.45)); a.set_ylim(-.5, 1.5); a.set_xticks([t for t in a.get_xticks() if 0 <= t <= 1]); a.set_xlabel(court(nom, 55)); a.grid(axis="x", color=GRILLE, lw=.6); pourcent(a.xaxis, e); return png(f)


def _niveaux(N, P, H, nom, e):
    from matplotlib.figure import Figure
    f = Figure(figsize=(5, .9 + .3 * len(H)), dpi=300, layout="constrained"); A = f.subplots(1, 2, sharey=True); m = max(max(p) for p in P); y = np.arange(len(H))[::-1]
    for a, t, p in zip(A, N, P):
        a.barh(y, p, height=.62, color=BLEU); a.set_title(court(t), fontsize=9, color=ENCRE, loc="left"); a.spines[["top", "right", "bottom"]].set_visible(False); a.spines["left"].set_color(DOUX); a.set_xticks([]); a.set_xlim(0, m * 1.3); a.tick_params(length=0)
        for i, v in zip(y, p): a.annotate(e.pc(v, 100), (v, i), (3, 0), textcoords="offset points", va="center", fontsize=8, color=ENCRE)
    A[0].set_yticks(y, [court(h) for h in H], color=ENCRE, fontsize=8); f.supxlabel(court(nom, 55), fontsize=9, color=ENCRE); return png(f)


def _matrice(t, H, W, na, nb, e):
    from matplotlib.colors import LinearSegmentedColormap
    f, a = toile(1.7 + .62 * len(W), 1.3 + .5 * len(H)); m = t.max() or 1; a.imshow(t / m, cmap=LinearSegmentedColormap.from_list("bleu", ["#ffffff", "#cce3fd", "#84b9f3", "#338ced", "#1757ac"]), vmin=0, vmax=1, aspect="auto")
    for (i, j), v in np.ndenumerate(t): a.text(j, i, str(int(v)), ha="center", va="center", fontsize=10, color="white" if v / m > .6 else ENCRE)
    a.set_xticks(range(len(W)), [court(h, 14) for h in W], color=ENCRE); a.set_yticks(range(len(H)), [court(h, 14) for h in H], color=ENCRE); a.set_xlabel(court(nb, 40)); a.set_ylabel(court(na, 28)); a.tick_params(length=0); a.spines[:].set_visible(False)
    a.set_xticks(np.arange(.5, len(W) - 1), minor=True); a.set_yticks(np.arange(.5, len(H) - 1), minor=True); a.grid(which="minor", color="white", lw=2); a.tick_params(which="minor", length=0); return png(f)


def _bland(X, Y, m, lo, hi, na, nb, k, e):
    f, a = toile(4.8, 3.3); a.scatter((X + Y) / 2, X - Y, s=16, color=BLEU, alpha=max(.15, min(.75, 40 / len(X))), linewidths=0); a.axhline(m, color=ENCRE, lw=1.4)
    for v in (lo, hi): a.axhline(v, color=ENCRE, lw=1, ls=(0, (5, 3)))
    for v in (m, lo, hi): a.annotate(e.n(v, k), (1, v), (4, 0), xycoords=("axes fraction", "data"), textcoords="offset points", va="center", fontsize=8, color=ENCRE)
    a.set_xlabel(e("Moyenne des deux lectures", "Mean of the two readings")); a.set_ylabel(f"{court(na, 18)} − {court(nb, 18)}"); virgule(a.xaxis, e); virgule(a.yaxis, e); return png(f)


def _roc(fa, se, point, e):
    f, a = toile(3.6, 3.5); a.plot([0, 1], [0, 1], color=DOUX, lw=1, ls=(0, (4, 3))); a.plot(fa, se, color=BLEU, lw=2, drawstyle="default", solid_joinstyle="round")
    if point: a.plot(*point, "o", ms=8, color=ENCRE, mec="white", mew=1.5)
    a.set(xlim=(-.01, 1.01), ylim=(-.01, 1.01), aspect="equal"); a.set_xlabel(e("1 − spécificité", "1 − specificity")); a.set_ylabel(e("Sensibilité", "Sensitivity")); a.grid(color=GRILLE, lw=.6); virgule(a.xaxis, e); virgule(a.yaxis, e); return png(f)
