"""Lit un Word de travail (.docx), pour reprendre dans Imprimatur un texte modifié ailleurs. Rien que la bibliothèque standard.

Le Word de travail garde en clair ce que Word ne connaît pas : [@cle] pour un appel, « [fig:cle] Légende » sous une figure, « [tbl:cle] Titre » sur un tableau.
Un paragraphe laissé intact revient au caractère près : rebaser() rend l'original, jamais ce que Word en a gardé."""
import difflib, html, io, json, re, zipfile
import xml.etree.ElementTree as ET

W, R_, A_ = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}", "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}", "{http://schemas.openxmlformats.org/drawingml/2006/main}"
MEMOIRE = "Références, pour mémoire"                     # dernière partie du Word de travail, jamais relue
HAUT, BAS = str.maketrans("0123456789+-−=()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾ⁿ"), str.maketrans("0123456789+-−=()", "₀₁₂₃₄₅₆₇₈₉₊₋₋₌₍₎")
COTES = {"right": "---:", "end": "---:", "center": ":---:"}


def val(e, chemin, defaut=None):
    e = e.find("/".join(W + x for x in chemin.split("/"))) if e is not None else None
    return defaut if e is None else e.get(W + "val", "true")


def oui(pr, n): return val(pr, n, "0") not in ("0", "false", "none")


class Mot:
    def __init__(self, octets, taille_max=300 << 20):
        self.z = zipfile.ZipFile(io.BytesIO(octets)); self.images, self.n = {}, 0
        if sum(i.file_size for i in self.z.infolist()) > taille_max: raise ValueError("archive trop grosse")
        self.styles = {}; self.listes = {}
        for s in self.xml("word/styles.xml").iter(W + "style"):
            nom, pr = val(s, "name", "").lower(), s.find(W + "pPr"); t = re.fullmatch(r"(?:heading|titre) (\d)", nom); plan = val(pr, "outlineLvl")
            self.styles[s.get(W + "styleId")] = (nom, int(t[1]) if t else int(plan) + 1 if plan and int(plan) < 9 else 0, (val(pr, "numPr/numId"), val(pr, "numPr/ilvl")))
        x = self.xml("word/numbering.xml"); abstrait = {a.get(W + "abstractNumId"): {l.get(W + "ilvl"): (val(l, "numFmt", "bullet"), int(val(l, "start", "1"))) for l in a.iter(W + "lvl")} for a in x.iter(W + "abstractNum")}
        for n in x.iter(W + "num"):
            N = dict(abstrait.get(val(n, "abstractNumId"), {}))
            for o in n.iter(W + "lvlOverride"):
                if (s := val(o, "startOverride")): N[o.get(W + "ilvl")] = (N.get(o.get(W + "ilvl"), ("decimal", 1))[0], int(s))
            self.listes[n.get(W + "numId")] = N
        self.liens = {r.get("Id"): r.get("Target") for r in self.xml("word/_rels/document.xml.rels")}

    def xml(self, n):
        if n not in self.z.namelist(): return ET.Element("vide")
        o = self.z.read(n)
        if b"<!DOCTYPE" in o or b"<!ENTITY" in o: raise ValueError("document refusé")      # Word n'en écrit jamais
        return ET.fromstring(o)

    def morceaux(self, e, cellule=False):
        """[(marques, texte)] d'un paragraphe ; une image donne ("image", clé). Ce que le suivi des modifications a supprimé n'est pas lu."""
        for x in e:
            t = x.tag.removeprefix(W)
            if t in ("del", "moveFrom", "pPr", "sdtPr", "sdtEndPr"): continue
            if t == "hyperlink":
                M = [*self.morceaux(x, cellule)]; u = self.liens.get(x.get(R_ + "id"), "") if x.get(R_ + "id") else ""
                yield from ([("", f"[{joindre(M)}]({u})", True)] if re.match(r"(https?|mailto):", u) and M else M)
            elif t == "r":
                pr = x.find(W + "rPr"); s = self.styles.get(val(pr, "rStyle"), ("",))[0]; v = val(pr, "vertAlign", "")
                marque = "*" * (2 * (oui(pr, "b") or s == "strong") + (oui(pr, "i") or s == "emphasis")) + "`" * (s in ("source text", "html code", "verbatim char"))
                for y in x:
                    k = y.tag.removeprefix(W)
                    if k == "t": c = y.text or ""; T = {"superscript": HAUT, "subscript": BAS}.get(v, {}); yield marque, c.translate(T) if T and all(ord(q) in T for q in c) else c, False
                    elif k in ("tab", "ptab"): yield marque, " ", False
                    elif k in ("br", "cr") and y.get(W + "type") in (None, "textWrapping"): yield "", " " if cellule else "\\\n", True
                    elif k == "noBreakHyphen": yield marque, "\u2011", False
                    elif k not in ("rPr", "instrText", "delText"): yield from (("image", c, True) for i in dict.fromkeys(b.get(R_ + "embed") for b in y.iter(A_ + "blip")) if (c := self.liens.get(i)))
            elif t not in ("commentRangeStart", "commentRangeEnd", "bookmarkStart", "bookmarkEnd", "proofErr"): yield from self.morceaux(x, cellule)

    def style(self, p): return self.styles.get(val(p, "pPr/pStyle"), ("", 0, (None, None)))

    def blocs(self, corps):
        """[(genre, texte)] ; genre : titre 1 à 6, « image », ou « » pour un paragraphe, une liste, un tableau."""
        out, liste, rang = [], None, {}
        for e in enfants(corps):
            if e.tag == W + "tbl": out.append(("", self.tableau(e))); liste = None; continue
            nom, niveau, (sn, sl) = self.style(e); M = [*self.morceaux(e)]; images = [m[1] for m in M if m[0] == "image"]; t = joindre([m for m in M if m[0] != "image"]); plan = val(e, "pPr/outlineLvl")
            if plan and int(plan) < 9: niveau = int(plan) + 1
            out += [("image", i) for i in images]
            if not t: continue
            num, lv = val(e, "pPr/numPr/numId", sn), val(e, "pPr/numPr/ilvl", sl) or "0"
            if niveau: out.append((niveau, t)); liste = None
            elif num and num != "0":
                if num != liste: liste, rang = num, {}; out.append(("", ""))
                fmt, un = self.listes.get(num, {}).get(lv, ("bullet", 1)); lv = int(lv); rang = {k: v for k, v in rang.items() if k <= lv}; rang[lv] = (rang[lv][0] + 1 if lv in rang else un, fmt)
                puce = lambda k: "- " if rang.get(k, (1, "bullet"))[1] in ("bullet", "none") else f"{rang[k][0]}. "
                out[-1] = ("", (out[-1][1] + "\n" + " " * sum(len(puce(k)) for k in range(lv)) + puce(lv) + t.replace("\\\n", " ")).strip("\n"))
            else:
                liste = None; out.append(("legende" if nom in ("caption", "légende") else "", "> " + t.replace("\n", "\n> ") if re.search("quot|citation|block text", nom) else re.sub(r"^(#|>|\+ )", r"\\\1", re.sub(r"^(\d+)([.)] )", r"\1\\\2", t))))
        return out

    def tableau(self, t):
        L, cotes = [], []
        for l in t.findall(W + "tr"):
            if l.find(f"{W}trPr/{W}del") is not None: continue
            C = []; cotes = []
            for c in l.findall(W + "tc"):
                suite = c.find(f"{W}tcPr/{W}vMerge"); T = "" if suite is not None and suite.get(W + "val") != "restart" else " ".join(x for p in c.iter(W + "p") if (x := joindre([m for m in self.morceaux(p, True) if m[0] != "image"])))
                larg = int(val(c, "tcPr/gridSpan", "1")); C += [T.replace("|", "\\|")] + [""] * (larg - 1); cotes += [COTES.get(val(c.find(W + "p"), "pPr/jc", ""), "---")] * larg
            L.append(C)
        n = max(map(len, L), default=0); L = [l + [""] * (n - len(l)) for l in L]; L.insert(1, (cotes + ["---"] * n)[:n])
        return "\n".join("|" + "".join(f"{c}|" if n == 1 else f" {c} |" if c else " |" for c in l) for n, l in enumerate(L))


def enfants(corps):                                       # un sommaire ou un contrôle de contenu enveloppe des paragraphes
    for e in corps:
        if e.tag in (W + "p", W + "tbl"): yield e
        elif e.tag in (W + "sdt", W + "sdtContent", W + "ins", W + "customXml"): yield from enfants(e)


def joindre(M):
    """Markdown d'une suite de morceaux : ceux de même marque se rejoignent, les espaces sortent des marques."""
    G, C = [], []
    for marque, t, brut in M:                               # d'abord le code, coupé en plusieurs morceaux par Word, puis le gras et l'italique qui l'entourent
        if "`" in marque and C and C[-1][0] == marque: C[-1][1] += t
        else: C.append([marque, t, brut])
    for marque, t, brut in C:
        if "`" in marque: marque, t, brut = marque[:-1], f"`{t}`" if t.strip() else t, True
        if not brut: t = re.sub(r"(?<!\w)_|_(?!\w)", r"\\_", re.sub(r"([\\*`])", r"\\\1", t))
        if G and G[-1][0] == marque: G[-1][1] += t
        elif t: G.append([marque, t])
    out = "".join(t if not m or not t.strip() else re.sub(r"^(\s*)(.*?)(\s*)$", lambda x: x[1] + m + x[2] + m + x[3], t, flags=re.S) for m, t in G)
    return out.strip().removesuffix("\\").strip()


def lire(octets):
    """{"parties": [(titre, [blocs])], "images": {clé: octets}, "empreintes": {...}, "notes": [...]}"""
    m = Mot(octets); doc = m.xml("word/document.xml"); corps = doc.find(W + "body"); P, neuves, notes = [], {}, []; B = m.blocs(corps if corps is not None else [])
    i = 0
    while i < len(B):
        g, t = B[i]; suivant = B[i + 1] if i + 1 < len(B) else ("", ""); i += 1
        if g == 1: P.append((html.unescape(re.sub(r"[*`\\]", "", t)).strip(), [])); continue
        if not P or P[-1][0].startswith(MEMOIRE): continue
        if g == "image":
            if re.match(r"\[fig:[\w.-]+\]", suivant[1]): continue                                       # l'image d'une figure connue : celle d'Imprimatur fait foi
            cible = "word/" + t.lstrip("/").removeprefix("word/"); k = f"word-{len(neuves) + 1}"
            if cible not in m.z.namelist(): notes.append("Une image liée, pas incluse dans le Word, est laissée de côté."); continue
            neuves[k] = m.z.read(cible); leg = ""
            if suivant[0] == "legende": leg = re.sub(r"^(\**)(?:Figure|Fig\.?)\s*\d*\s*[.:–-]?\s*", r"\1", suivant[1]); i += 1
            P[-1][1].append(f"![{leg}](fig:{k})")
        elif isinstance(g, int): P[-1][1].append("#" * g + " " + t)
        elif (o := re.match(r"\[(fig|tbl):([\w.-]+)\]\s*(.*)", t, re.S)): P[-1][1].append(f"![{o[3]}](fig:{o[2]})" if o[1] == "fig" else f"Table: {o[3]} {{#tbl:{o[2]}}}")
        else: P[-1][1].append(t)
    for c in m.xml("word/comments.xml").iter(W + "comment"): notes.append(f"Commentaire Word de {c.get(W + 'author') or '?'} : {' '.join(''.join(x.text or '' for x in c.iter(W + 't')).split())[:500]}")
    tags = {x.tag for x in doc.iter()}
    if tags & {W + "ins", W + "del"}: notes.append("Suivi des modifications : les ajouts sont pris, les suppressions appliquées.")
    if any(x.tag == W + "footnoteReference" for x in doc.iter()): notes.append("Les notes de bas de page ne sont pas reprises.")
    if any("officeDocument/2006/math" in x for x in tags): notes.append("Les équations de Word ne sont pas reprises.")
    try: E = next(json.loads(p[0].text) for p in m.xml("docProps/custom.xml") if p.get("name") == "imprimatur")
    except (StopIteration, ValueError, TypeError, IndexError): E = {}
    return dict(parties=[x for x in P if not x[0].startswith(MEMOIRE)], images=neuves, empreintes=E if isinstance(E, dict) else {}, notes=notes)


def rebaser(origine, formes, recus):
    """Texte repris. origine : paragraphes Markdown d'avant ; formes[i] : ce que le paragraphe i devient une fois passé par Word ; recus : ce qui revient."""
    pareil = lambda t: " ".join(t.split()); plat = [(i, pareil(f)) for i, F in enumerate(formes) for f in F]; ou, debut = {}, {}
    for m in difflib.SequenceMatcher(None, [f for _, f in plat], [pareil(r) for r in recus], autojunk=False).get_matching_blocks(): ou |= {m.a + d: m.b + d for d in range(m.size)}
    k = 0
    for i, F in enumerate(formes):
        if F and all(ou.get(k + d, -9) == ou.get(k, -1) + d for d in range(len(F))): debut[ou[k]] = i
        k += len(F)
    out, j = [], 0
    while j < len(recus):
        if (i := debut.get(j)) is None: out.append(recus[j]); j += 1; continue
        out.append(origine[i]); j += len(formes[i])
        while i + 1 < len(origine) and not formes[i + 1]: i += 1; out.append(origine[i])      # un trait de séparation, par exemple, ne se voit pas dans Word
    return "\n\n".join(out)
