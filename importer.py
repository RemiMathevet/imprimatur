"""Lit un manuscrit Markdown (ou le zip exporté par Imprimatur) : parties, références numérotées, figures, tableaux. Ne touche ni au réseau ni à la base.

Le texte d'une référence est gardé tel quel (champ « imprime ») ; auteur, année, titre et DOI en sont tirés pour le contrôle."""
import html, io, json, re, zipfile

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
                prises = set()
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


def lire_zip(octets, cle_libre, taille_max=300 << 20, neuf=False):
    z = zipfile.ZipFile(io.BytesIO(octets))
    if sum(i.file_size for i in z.infolist()) > taille_max: raise ValueError("archive trop grosse")
    M = [n for n in z.namelist() if n.lower().endswith(".md") and not n.startswith("__")]; texte = z.read(next((n for n in M if n.endswith("manuscrit.md")), M[0])).decode("utf-8")
    I = {re.sub(r"\W+", "-", re.sub(r"\.\w+$", "", n.split("/")[-1])).strip("-"): z.read(n) for n in z.namelist() if re.search(r"\.(png|jpe?g)$", n, re.I) and "donnees" not in n.split("/")[:-1]}; R = next((n for n in z.namelist() if n.split("/")[-1] == "references.json"), None)      # un dossier recompressé porte un étage de plus
    refs = [(str(c.pop("id")), c) for c in json.loads(z.read(R))] if R else None
    if neuf and (j := next((n for n in z.namelist() if n.split("/")[-1] == "imprimatur.json"), None)):      # dans un manuscrit neuf, les calculs ne suivent pas : leurs chiffres deviennent du texte
        V = json.loads(z.read(j)).get("chiffres", {}); texte = re.sub(r"\[@(stat:\d+\.\w+)\]", lambda m: str(V.get(m[1], m[0])), texte).replace("tbl:stat-", "tbl:calcul-")
    return lire(texte, I, refs, cle_libre)
