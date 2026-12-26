"""Lit un manuscrit Markdown, un Word commencé ailleurs ou le zip exporté par Imprimatur : parties, références numérotées, figures, tableaux. Ne touche ni au réseau ni à la base.

Le texte d'une référence est gardé tel quel (champ « imprime ») ; auteur, année, titre et DOI en sont tirés pour le contrôle."""
import html, io, json, re, unicodedata, zipfile
from PIL import Image
import retour

AN = r"(?<![\d:./])(?:19|20)\d\d(?!\d|\.\d)"                                     # pas « arXiv:2003.10778 »
BLOC = re.compile(r"\n\s*\n"); NUM = re.compile(r"\[(\d+(?:[,–-] ?\d+)*)\](?!\()")


def entete(t):
    m = re.match(r"---\n(.*?)\n---\n", t, re.S); d = {k: v.strip().strip('"') for k, v in re.findall(r"^(\w+):[ \t]*(.+)$", m[1], re.M)} if m else {}
    return d, t[m.end():] if m else t


def reference(ligne):
    """Une ligne de bibliographie Vancouver → CSL."""
    brut = ligne.strip(); s = re.sub(r"[*]", "", brut); doi = re.search(r"\b10\.\d{4,9}/[^\s;,]+", s); c = {"type": "article-journal", "imprime": brut}
    if doi: c["DOI"] = doi[0].rstrip(".)")
    m = re.match(r"(.+?(?:et al|[^.\s]))\.\s+(.+?[.?!])(?:\s|$)(.*)", s) or re.match(r"()(.+)()", s); A, ti, suite = m[1], m[2], m[3]
    an = re.search(AN, suite) or re.search(AN, s)
    if an: c["issued"] = {"date-parts": [[int(an[0])]]}
    c["title"] = ti.rstrip(". ")
    for a in filter(None, (x.strip() for x in A.split(","))):
        if a in ("et al", "et al."): continue
        n = re.fullmatch(r"(.+) ([A-Z][A-Z-]{0,3})", a); c.setdefault("author", []).append({"family": n[1], "given": n[2]} if n else {"literal": a})
    if (r := re.match(r"\s*([^.;]+(?:\.[^.;]*?)*?)\.?\s*(?:19|20)\d\d", suite)): c["container-title"] = r[1].strip(" .")
    return c


def image_de(n, images):
    """Clé de l'image de la figure n quand le texte n'en montre pas : « fig1_… », « figure1 »…"""
    return next((k for k in sorted(images) if re.fullmatch(rf"fig(?:ure)?[-_ ]?0*{n}(?:\D.*)?", k, re.I)), None)


def lire(texte, images=None, refs=None, cle_libre=None):
    """images : {nom court: octets}. refs : [(clé, CSL)] si elles viennent à part. Rend un dict ; « alertes » dit ce qui mérite un œil."""
    images = images or {}; meta, t = entete(texte.replace("\r\n", "\n")); t = re.sub(r"<!--.*?-->", "", t, flags=re.S).strip(); alertes = []
    if not meta.get("title") and len(re.findall(r"^# ", t, re.M)) == 1:         # un seul grand titre : c'est celui du manuscrit
        m = re.search(r"^# (.+)$", t, re.M); meta["title"] = m[1].strip(); t = re.sub(r"^#(#+ )", r"\1", t[:m.start()] + t[m.end():], flags=re.M)
    M = [(m[1].strip(), m.start(), m.end()) for m in re.finditer(r"^# (.+)$", t, re.M)]
    P = [("", t[:M[0][1]] if M else t)] + [(ti, t[e:M[i + 1][1] if i + 1 < len(M) else len(t)]) for i, (ti, _, e) in enumerate(M)]; R = refs or []
    if refs is None:
        for i, (ti, corps) in enumerate(P):
            if re.fullmatch(r"(references|références|bibliographie|bibliography)", ti, re.I) and (L := re.findall(r"^\d+\. +(.+(?:\n(?!\d+\. |\n).+)*)", corps, re.M)):
                prises = set(); hors = " ".join(re.sub(r"^\d+\. +.+(?:\n(?!\d+\. |\n).+)*", "", corps, flags=re.M).split())
                if hors: alertes.append(f"Dans « {ti} », ce qui n'est pas dans la liste numérotée n'est pas repris : « {hors[:200]} ».")
                for l in L: c = reference(l.replace("\n", " ")); k = cle_libre(c, prises); prises.add(k); R.append((k, c))
                P.pop(i); break
    cles = [k for k, _ in R]
    est_table = lambda b: b.lstrip().startswith("|"); V = [([est_table(x) for x in B[max(0, i - 1):i]] == [True]) - (i + 1 < len(B) and est_table(B[i + 1])) for _, c in P for B in [[b for b in BLOC.split(c) if b.strip()]] for i, b in enumerate(B) if re.match(r"\*\*Table \d+\.", b.strip())]
    apres = sum(V) > 0                                                          # ce manuscrit met ses titres sous les tableaux ; ici ils passent au-dessus

    def citer(m):
        N, plafond = [], max(len(cles), 200)
        for x in re.split(r", ?", m[1]):
            a, *b = [int(v) for v in re.split("[–-]", x.strip())]; f = b[0] if b else a
            if not 1 <= a <= f <= len(cles) or len(N) + f - a + 1 > plafond: return m[0]
            N += range(a, f + 1)
        return "[" + "; ".join("@" + cles[n - 1] for n in N) + "]" if N else m[0]
    num = {}; tables = set()                                                    # n° imprimé → clé de l'image ; n° des tableaux repris

    def objets(corps):
        B, out, i = [b.strip("\n") for b in BLOC.split(corps) if b.strip()], [], 0
        while i < len(B):
            b = B[i].strip(); img = re.fullmatch(r'<img [^>]*src="([^"]+)"[^>]*>|!\[(.*?)\]\(([^)]+)\)(?:\{#fig:([\w.-]+)\})?', b, re.S); leg = lambda x, mot: re.match(rf"\*\*{mot} (\d+)\.(?:\*\*)?\s*(.+)$", x.strip(), re.S)
            if img and not (img[3] or "").startswith("fig:"):
                k = img[4] or re.sub(r"\W+", "-", re.sub(r"\.\w+$", "", (img[1] or img[3]).split("/")[-1])).strip("-"); l = img[2]
                if k not in images: alertes.append(f"image absente : {img[1] or img[3]}")
                if l is None and i + 1 < len(B) and (m := leg(B[i + 1], "Figure")): num[m[1]] = k; l = net(m[2]); i += 1
                out.append(f"![{l or ''}](fig:{k})")
            elif (m := leg(b, "Figure")) and (k := image_de(m[1], images)): num[m[1]] = k; out.append(f"![{net(m[2])}](fig:{k})")
            elif apres and (m := leg(b, "Table")) and out and est_table(out[-1]): tables.add(m[1]); out.insert(-1, f"Table: {net(m[2])} {{#tbl:t{m[1]}}}")
            elif not apres and (m := leg(b, "Table")) and i + 1 < len(B) and B[i + 1].lstrip().startswith("|"): tables.add(m[1]); out.append(f"Table: {net(m[2])} {{#tbl:t{m[1]}}}")
            else: out.append(B[i])
            i += 1
        return "\n\n".join(out)

    def net(l): return re.sub(r"\s+", " ", l.replace("**", "", 1) if l.count("**") % 2 else l).strip()
    P = [(ti, objets(c)) for ti, c in P]

    def appels(c):
        c = NUM.sub(citer, c) if refs is None else c
        c = re.sub(r"\bTable (\d+)\b", lambda m: f"[@tbl:t{m[1]}]" if m[1] in tables else m[0], c)
        return re.sub(r"\b(?:Figure|Fig\.) (\d+)\b", lambda m: f"[@fig:{num[m[1]]}]" if m[1] in num else m[0], c)
    P = [(ti or "Title page", appels(c)) for ti, c in P if ti or c.strip()]
    vues = [k for _, c in P for m in re.finditer(r"\[(@[^\]]+)\]", c) for k in re.findall(r"@([\w:.-]+)", m[1]) if k in cles]; ordre = list(dict.fromkeys(vues))
    if refs is None and ordre != [k for k in cles if k in vues]: alertes.append("références pas numérotées dans l'ordre d'apparition : elles le seront ici")
    if jamais := [k for k in cles if k not in vues]: alertes.append("jamais citées : " + ", ".join(jamais))
    anglais = len(re.findall(r"\b(the|of|and)\b", t)) > len(re.findall(r"\b(le|la|les|des|et)\b", t))
    return dict(titre=html.unescape(meta.get("title", "")), auteurs=meta.get("author", ""), affiliation=meta.get("affiliations", ""), langue="en" if anglais else "fr", parties=P, refs=R, images={k: images[k] for k in images}, alertes=alertes)


def texte_de(o):
    """Un Markdown écrit sous Windows n'est pas toujours en UTF-8 ; un fichier binaire, lui, n'est pas un texte."""
    try: return o.decode("utf-8-sig")
    except UnicodeDecodeError:
        if b"\x00" in o: raise
        return o.decode("cp1252")


def lire_zip(octets, cle_libre, taille_max=300 << 20, neuf=False, saine=None):
    """saine(csl) : dit si une référence a la forme attendue ; les autres sont laissées de côté, et le bilan le dit."""
    z = zipfile.ZipFile(io.BytesIO(octets))
    if sum(i.file_size for i in z.infolist()) > taille_max: raise ValueError("archive trop grosse")
    lu = lambda n: z.read(n) if z.getinfo(n).file_size <= 16 << 20 else (_ for _ in ()).throw(ValueError("texte trop gros"))      # un manuscrit pèse quelques centaines de ko : 250 Mo de texte dans 250 ko d'archive occuperaient le service douze secondes
    M = [n for n in z.namelist() if n.lower().endswith(".md") and not n.startswith("__")]; texte = texte_de(lu(next((n for n in M if n.endswith("manuscrit.md")), M[0])))
    I = {re.sub(r"\W+", "-", re.sub(r"\.\w+$", "", n.split("/")[-1])).strip("-"): z.read(n) for n in z.namelist() if re.search(r"\.(png|jpe?g)$", n, re.I) and "donnees" not in n.split("/")[:-1]}; R = next((n for n in z.namelist() if n.split("/")[-1] == "references.json"), None)      # un dossier recompressé porte un étage de plus
    J = json.loads(lu(R)) if R else None; J = J if isinstance(J, list) or J is None else []
    refs = [(str(c.pop("id")), c) for c in J if isinstance(c, dict) and "id" in c and (not saine or saine(c))] if R else None; ecartees = len(J) - len(refs) if R else 0
    if neuf and (j := next((n for n in z.namelist() if n.split("/")[-1] == "imprimatur.json"), None)):      # dans un manuscrit neuf, les calculs ne suivent pas : leurs chiffres deviennent du texte
        V = json.loads(lu(j)).get("chiffres", {}); texte = re.sub(r"\[@(stat:\d+\.\w+)\]", lambda m: str(V.get(m[1], m[0])), texte).replace("tbl:stat-", "tbl:calcul-")
    doc = lire(texte, I, refs, cle_libre)
    if ecartees: doc["alertes"].append(f"{ecartees} référence{'s' if ecartees > 1 else ''} mal formée{'s' if ecartees > 1 else ''} dans references.json : laissée{'s' if ecartees > 1 else ''} de côté")
    return doc


# --- un Word commencé ailleurs
LEGENDE = re.compile(r"[*\s]*(fig(?:ure)?s?|photo|image|tableau|table)\b\.?\s*(\d*)[*\s]*([.:–—-]?)[*\s]*(.*)", re.S | re.I)
SECTION = re.compile(r"(?:(?:\d+|[IVX]+)[.) -]+)?((?:introduction|mat[ée]riels?(?: et |s et )m[ée]thodes?|patients et m[ée]thodes?|m[ée]thodes?|r[ée]sultats?|discussion|conclusions?|r[ée]sum[ée]|abstract|methods|materials and methods|results|bibliographie|r[ée]f[ée]rences|references|annexes?|remerciements)(?: g[ée]n[ée]rale)?)\s*:?", re.I)
DEBUT = "Pages de début"


def image_vue(o, cadre):
    """L'image telle que Word la montre : rognée et tournée sans perte, en PNG ; un PNG ou un JPEG montré entier reste le même fichier."""
    *r, tour = cadre or (0, 0, 0, 0, 0)
    with Image.open(io.BytesIO(o), formats=("PNG", "JPEG", "GIF", "TIFF", "BMP")) as im:      # ce que Word range dans un .docx et que Pillow lit seul
        if im.format in ("PNG", "JPEG") and not any(r) and not tour: return o
        l, h = im.size
        if l * h > 100_000_000: raise ValueError("image trop grande")
        im = im.crop((round(l * r[0]), round(h * r[1]), round(l * (1 - r[2])), round(h * (1 - r[3])))) if any(r) else im
        if tour: im = im.transpose({1: Image.Transpose.ROTATE_270, 2: Image.Transpose.ROTATE_180, 3: Image.Transpose.ROTATE_90}[tour])      # Word tourne dans le sens des aiguilles, Pillow dans l'autre
        s = io.BytesIO(); (im if im.mode in ("1", "L", "LA", "P", "RGB", "RGBA", "I;16") else im.convert("RGB")).save(s, "PNG"); return s.getvalue()


def lire_word(octets, cle_libre):
    """Un .docx commencé ailleurs → le même dict que lire(). Références : champs de Zotero ou de Mendeley, dans le texte ou en notes de bas de page ; à défaut, [1] et une partie « Références » numérotée.
    Rien ne se perd en silence : ce qui n'est pas repris est dans « alertes »."""
    R, connues, prises, alertes, autres = [], {}, set(), [], []

    def reprendre(x):
        d = x.get("itemData") or {}; ids = [str(i).lower() for i in (d.get("DOI"), *(x.get("uris") or x.get("uri") or [])) if i] or [re.sub(r"\W+", "", f"{d.get('title')}{d.get('issued')}").lower()]
        k = next((connues[i] for i in ids if i in connues), None)
        if not k: c = {a: v for a, v in d.items() if a not in ("id", "abstract", "note")}; k = cle_libre(c, prises); prises.add(k); R.append((k, c))
        connues.update(dict.fromkeys(ids, k)); p = ", ".join(str(x[a]).strip() for a in ("prefix", "locator", "suffix") if x.get(a))
        if p: alertes.append(f"Précision d'un appel non reprise, à remettre dans la phrase : [@{k}], « {p} ».")
        return "@" + k

    def citer(instr):
        if (i := instr.find("{")) >= 0 and "CSL_CITATION" in instr[:i]:
            try: X = json.JSONDecoder().raw_decode(instr[i:])[0]["citationItems"]; assert X and all((x.get("itemData") or {}).get("title") for x in X)
            except (ValueError, KeyError, TypeError, AssertionError): autres.append("Zotero"); return False, ""
            return True, "[" + "; ".join(map(reprendre, X)) + "]"
        if m := re.match(r"\s*(?:ADDIN (EN\.CITE)\b(?!\.DATA)|(CITATION) )", instr): autres.append("EndNote" if m[1] else "Word")
        return bool(re.match(r"\s*(TOC|INDEX|ADDIN ZOTERO_BIBL|ADDIN Mendeley Bibliography)\b", instr)), ""

    m = retour.Mot(octets, citer=citer); corps = m.xml("word/document.xml").find(retour.W + "body"); corps = corps if corps is not None else []; B = [b for b in m.blocs(corps) if b[1]]
    nu = lambda t: re.sub(r"^(?:\d+|[IVX]+)[.)]\s+", "", html.unescape(re.sub(r"[*`\\]", "", t)).strip()).strip(" \u00a0:")
    T = [i for i, b in enumerate(B) if b[0] == "titre"]; titre = nu(B[T[0]][1]) if T else ""; B = [("", b[1]) if i in T[1:] else b for i, b in enumerate(B) if i not in T[:1]]      # un second paragraphe en style « Titre » reste dans le texte
    N = [g for g, _ in B if isinstance(g, int)]
    if 1 not in N and (S := [i for i, (g, t) in enumerate(B) if g != "image" and len(t) < 60 and SECTION.fullmatch(nu(t))]):
        for i in S: B[i] = (1, B[i][1])
        B = [(g + 1, t) if isinstance(g, int) and i not in S and min(N) == 1 else (g, t) for i, (g, t) in enumerate(B)]; alertes.append("Aucun titre de style « Titre 1 » dans ce Word : le découpage suit les noms de parties reconnus (Introduction, Résultats…).")
    elif N and (min(N) > 1 or N.count(1) == 1 and N.count(2) > 1 and not SECTION.fullmatch(nu(next(t for g, t in B if g == 1)))):      # un seul grand titre au-dessus des autres : c'est celui du manuscrit
        if min(N) == 1: titre = titre or nu(next(t for g, t in B if g == 1)); B = [b for b in B if b[0] != 1]
        k = min(g for g, _ in B if isinstance(g, int)) - 1; B = [(g - k, t) if isinstance(g, int) else (g, t) for g, t in B]
    elif not N: alertes.append("Aucun titre dans ce Word : tout est dans une seule partie. Mets tes titres en style « Titre 1 » et recommence, le découpage se fera seul.")

    # une légende va à l'image ou au tableau d'à côté, du côté où ce Word les met d'habitude
    est = lambda i, quoi: 0 <= i < len(B) and (B[i][0] == "image" if quoi == "f" else B[i][0] == "" and B[i][1].startswith("|"))
    L = {i: ("t" if x[1].lower().startswith("tab") else "f", x) for i, (g, t) in enumerate(B) if g in ("", "legende") and (x := LEGENDE.fullmatch(t)) and (g or x[2] and (x[3] or len(t) < 200) and any(est(i + k, q) for k in (-1, 1) for q in "ft"))}
    A, seules = {}, []                                          # bloc de l'image ou du tableau → légende
    for q in "ft":
        X = [i for i in L if L[i][0] == q]; avant = sum(est(i - 1, q) for i in X) >= sum(est(i + 1, q) for i in X)
        for i in X:
            for pas in ((-1, 1) if avant else (1, -1)):
                j = next((j for j in (i + pas * k for k in range(1, 4)) if est(j, q) or not 0 <= j < len(B) or isinstance(B[j][0], int) or j in L), -1)
                if est(j, q) and j not in A: A[j] = i; break
            else: seules.append(L[i][1][0])
    num, I, P, sans = {}, {}, [[DEBUT, []]], 0
    for i, (g, t) in enumerate(B):
        if g == 1: P.append([nu(t) or "Sans titre", []]); continue
        out = P[-1][1]; x = L[A[i]][1] if i in A else None; leg = re.sub(r"\s+", " ", x[4]).strip() if x else ""; leg = leg.replace("**", "", 1) if leg.count("**") % 2 else leg
        if i in A.values(): continue
        if g == "image":
            chemin, cadre = t; cible = "word/" + chemin.lstrip("/").removeprefix("word/"); base = "-".join(re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", re.sub(r"\[@[^\]]*\]", "", leg)).encode("ascii", "ignore").decode().lower())[:5]) or "image"; k, n = base, 1
            while k in I: n += 1; k = f"{base}-{n}"
            dit = f"Figure {x[2]}" if x and x[2] else f"image dans « {P[-1][0]} »"
            try: I[k] = image_vue(m.z.read(cible), cadre)
            except Exception: alertes.append(f"{dit} : format {cible.rsplit('.')[-1].upper()} non repris. Enregistre-la en PNG et ajoute-la dans Figures."); I.pop(k, None)
            else:
                if cadre and any(cadre[:4]): alertes.append(f"{dit} : rognée dans Word, reprise rognée. Les bords cachés ne sont pas dans Imprimatur.")
            if x and x[2]: num.setdefault(("f", x[2]), f"fig:{k}")
            sans += not x and P[-1][0] != DEBUT; out.append(f"![{leg}](fig:{k})")
        elif est(i, "t"):
            if not re.search(r"\w", re.sub(r"---", "", t)):                           # cadre de mise en page, vide
                if x: alertes.append(f"Légende d'un tableau vide, non reprise : « {leg[:150]} ».")
                continue
            if x: k = f"tbl:t{len([1 for a in num if a[0] == 't']) + 1}"; num.setdefault(("t", x[2] or k), k); out.append(f"Table: {leg} {{#{k}}}")
            out.append(t)
        else: out.append("#" * g + " " + t if isinstance(g, int) else t)

    def renvoi(x):                                              # « Figure 3 », « Tableaux 1 et 2 » : par leur nom, plus par leur numéro
        q = "t" if x[1].lower().startswith("tab") else "f"; V = re.split(r"(\s*(?:,|\bet\b|\band\b)\s*)", x[2]); return "".join(f"[@{num[q, v]}]" if i % 2 == 0 else v for i, v in enumerate(V)) if all((q, v) in num for v in V[::2]) else x[0]

    def finir(t):
        t = re.sub(r"\b(fig(?:ures?|s?\.)|tableaux?|tables?)\s*(\d+(?:\s*(?:,|\bet\b|\band\b)\s*\d+)*)(?!\s*[-–à]\s*\d|\d)", renvoi, t, flags=re.I) if not t.startswith("#") else t
        while (u := re.sub(r"(\[@(?!fig:|tbl:)[^\]]+)\]\s*,?\s*\[(@(?!fig:|tbl:)[^\]]+\])", r"\1; \2", t)) != t: t = u
        return re.sub(r"(?<=[^\s(\[«'’])\[@", " [@", t)
    P = [(ti, [*map(finir, b)]) for ti, b in P if b or ti != DEBUT]
    if not R: P = [(ti, [re.sub(r"^(\d+)\\\.", r"\1.", x) for x in b] if re.fullmatch(r"(references|références|bibliographie|bibliography)", ti, re.I) else b) for ti, b in P]
    P = [(ti, b) for ti, b in P if b or not re.match(r"(liste|table|index|sommaire|bibliograph|r[ée]f[ée]rences?$|references$)", ti, re.I)]      # vides une fois les listes automatiques ôtées
    d = lire("---\ntitle: x\n---\n" + "\n\n".join(f"# {ti}\n\n" + "\n\n".join(b) for ti, b in P), I, R or None, cle_libre)
    if autres: alertes.append(f"{len(autres)} appels de {' et '.join(sorted(set(autres)))} gardés tels qu'affichés, sans leur référence" + (", sauf ceux écrits [1] que la bibliographie numérotée a permis de relier." if d["refs"] and not R else ". Ajoute-les dans Références."))
    if sans: alertes.append(f"Sans légende dans ce Word : {sans} image{'s' if sans > 1 else ''}. Chacune prend un numéro de figure : écris sa légende, ou réunis plusieurs images en une planche dans Figures.")
    if P and P[0][0] == DEBUT: alertes.append(f"« {DEBUT} » rassemble ce qui précède le premier titre. Garde ce qui compte (remerciements), efface le reste : couverture, sommaire et jury se font ici tout seuls.")
    alertes += [f"Légende sans image ni tableau à côté, laissée dans le texte : « {re.sub(r'[*]', '', t)[:150]} »." for t in seules] + [f"Texte d'une note de bas de page, à replacer : « {t[:300]} »." for t in m.restes]
    d.update(titre=titre, auteurs="", affiliation="", alertes=[a for a in d["alertes"] if not a.startswith("image absente")] + alertes + retour.marges(m) + retour.pertes(m, corps)); return d
