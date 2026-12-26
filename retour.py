"""Lit un Word de travail (.docx), pour reprendre dans Imprimatur un texte modifié ailleurs. Rien que la bibliothèque standard.

Le Word de travail garde en clair ce que Word ne connaît pas : [@cle] pour un appel, « [fig:cle] Légende » sous une figure, « [tbl:cle] Titre » sur un tableau.
Un paragraphe laissé intact revient au caractère près : rebaser() rend l'original, jamais ce que Word en a gardé."""
import difflib, hashlib, html, io, json, re, zipfile
import xml.etree.ElementTree as ET

W, R_, A_, PIC = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}", "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}", "{http://schemas.openxmlformats.org/drawingml/2006/main}", "{http://schemas.openxmlformats.org/drawingml/2006/picture}"
MEMOIRE = "Références, pour mémoire"                     # dernière partie du Word de travail, jamais relue
HAUT, BAS = str.maketrans("0123456789+-−=()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾ⁿ"), str.maketrans("0123456789+-−=()", "₀₁₂₃₄₅₆₇₈₉₊₋₋₌₍₎")
NON_REPRIS = "notes de bas de page et de fin, équations, zones de texte, graphiques, objets incorporés, en-têtes, couleurs, soulignés, mise en page"      # montré partout où l'on emporte ou reprend un Word
MISES = {"u": "souligné", "highlight": "surligné", "strike": "barré", "dstrike": "barré", "color": "couleur", "smallCaps": "petites capitales", "caps": "capitales"}
# police Symbol, celle d'Insertion > Symbole : sans cette table, « 5 μm » reviendrait « 5 m »
SYMBOL = dict(zip(range(0x20, 0x7F), " !∀#∃%&∋()∗+,−./0123456789:;<=>?≅ΑΒΧΔΕΦΓΗΙϑΚΛΜΝΟΠΘΡΣΤΥςΩΞΨΖ[∴]⊥_αβχδεφγηιϕκλμνοπθρστυϖωξψζ{|}∼")) | dict(zip(range(0xA1, 0xBD), "ϒ′≤⁄∞ƒ♣♦♥♠↔←↑→↓°±″≥×∝∂•÷≠≡≈…")) | {0xCE: "∈", 0xD6: "√", 0xD7: "⋅", 0xE5: "∑"}      # table d'Unicode pour cette police
COTES = {"right": "---:", "end": "---:", "center": ":---:"}


def val(e, chemin, defaut=None):
    e = e.find("/".join(W + x for x in chemin.split("/"))) if e is not None else None
    return defaut if e is None else e.get(W + "val", "true")


def symbole(police, n):
    """Caractère d'une police à symboles ; « � » quand on ne sait pas lequel."""
    prive = 0xF000 <= n < 0xF100
    return SYMBOL.get(n - 0xF000 if prive else n, "\ufffd") if police.lower() == "symbol" else "\ufffd" if prive else chr(n)


def oui(pr, n): return val(pr, n, "0") not in ("0", "false", "none")


class Mot:
    """citer, pour un Word commencé ailleurs : fonction(instruction d'un champ) → (cacher ce que Word affiche, Markdown à mettre à la place). Sans elle, on lit ce que Word affiche."""
    def __init__(self, octets, taille_max=300 << 20, citer=None):
        self.z = zipfile.ZipFile(io.BytesIO(octets)); self.images, self.n = {}, 0; self.citer, self.pile, self.notes, self.prises, self.restes, self.dans_tableau = citer, [], {}, set(), [], []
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
        if self.z.getinfo(n).file_size > 40 << 20: raise ValueError("morceau trop gros")      # le texte d'une thèse en fait un ou deux Mo ; 300 Mo de vide compressé rempliraient la mémoire
        o = self.z.read(n).decode("utf-8-sig")      # Word écrit de l'UTF-8 ; en UTF-16, le contrôle qui suit ne verrait rien
        if "<!DOCTYPE" in o or "<!ENTITY" in o: raise ValueError("document refusé")      # Word n'en écrit jamais
        return ET.fromstring(o)

    def champ(self, quoi):
        """Un champ de Word (référence, sommaire, renvoi) court sur plusieurs morceaux, parfois sur plusieurs paragraphes : début, instruction, séparation, texte affiché, fin."""
        if quoi == "begin": self.pile.append(["", None]); return
        if not self.pile: return
        c = self.pile[-1]
        if c[1] is None:
            c[1], t = self.citer(c[0])
            if t and not any(x[1] for x in self.pile[:-1]): yield "", t, True
        if quoi == "end": self.pile.pop()

    def note(self, genre, i):
        """Une note de bas de page qui porte des références rend leurs appels, là où elle est appelée ; ce qu'elle dit d'autre est mis de côté."""
        if genre not in self.notes: self.notes[genre] = {n.get(W + "id"): n for n in self.xml(f"word/{genre}s.xml").iter(W + genre)}
        n, dehors = self.notes[genre].get(i), self.pile; self.pile = []
        M = [m for p in (n.iter(W + "p") if n is not None else ()) for m in self.morceaux(p)]; self.pile = dehors; C = [m for m in M if m[2] and m[1].startswith("[@")]
        if not C: return
        self.prises.add((genre, i)); yield from C
        if re.search(r"\w{2}", r := joindre([m for m in M if m not in C and m[0] != "image"])): self.restes.append(r)

    def cadre(self, y):
        """{image: (rognage gauche, haut, droite, bas, en parts de 1 ; quarts de tour)} : Word garde l'image entière et ne fait que cacher ses bords."""
        D = {}
        for p in y.iter(PIC + "pic"):
            r, x = next(p.iter(A_ + "srcRect"), None), next(p.iter(A_ + "xfrm"), None); b = next(p.iter(A_ + "blip"), None)
            if b is not None: D[b.get(R_ + "embed")] = tuple(max(0, int(r.get(c, 0)) / 1e5) if r is not None else 0 for c in "ltrb") + (round(int(x.get("rot", 0)) / 5400000) % 4 if x is not None else 0,)
        return D

    def morceaux(self, e, cellule=False):
        """[(marques, texte)] d'un paragraphe ; une image donne ("image", clé). Ce que le suivi des modifications a supprimé n'est pas lu."""
        for x in e:
            t = x.tag.removeprefix(W)
            if t in ("del", "moveFrom", "pPr", "sdtPr", "sdtEndPr"): continue
            if t == "hyperlink":
                M = [*self.morceaux(x, cellule)]; u = self.liens.get(x.get(R_ + "id"), "") if x.get(R_ + "id") else ""
                yield from ([("", f"[{joindre(M)}]({u})", True)] if re.match(r"(https?|mailto):", u) and M else M)
            elif t == "r":
                pr = x.find(W + "rPr"); police = next((p for f in x.iter(W + "rFonts") if (p := f.get(W + "ascii") or f.get(W + "hAnsi"))), ""); s = self.styles.get(val(pr, "rStyle"), ("",))[0]; v = val(pr, "vertAlign", "")
                marque = "*" * (2 * (oui(pr, "b") or s == "strong") + (oui(pr, "i") or s == "emphasis")) + "`" * (s in ("source text", "html code", "verbatim char"))
                for y in x:
                    k = y.tag.removeprefix(W)
                    if self.citer:
                        if k == "fldChar": yield from self.champ(y.get(W + "fldCharType")); continue
                        if k == "instrText" and self.pile: self.pile[-1][0] += y.text or ""
                        if any(c[1] for c in self.pile): continue
                        if k in ("footnoteReference", "endnoteReference"): yield from self.note(k.removesuffix("Reference"), y.get(W + "id")); continue
                    if k == "t": c = re.sub(r"[\uf000-\uf0ff]", lambda m: symbole(police, ord(m[0])), y.text or ""); T = {"superscript": HAUT, "subscript": BAS}.get(v, {}); yield marque, c.translate(T) if T and all(ord(q) in T for q in c) else c, False
                    elif k == "sym": yield marque, symbole(y.get(W + "font") or "", int(y.get(W + "char") or "f000", 16)), False
                    elif k in ("tab", "ptab"): yield marque, " ", False
                    elif k in ("br", "cr") and y.get(W + "type") in (None, "textWrapping"): yield "", " " if cellule else "\\\n", True
                    elif k == "noBreakHyphen": yield marque, "\u2011", False
                    elif k not in ("rPr", "instrText", "delText"): yield from (("image", (c, self.cadre(y).get(i)) if self.citer else c, True) for i in dict.fromkeys(b.get(R_ + "embed") for b in y.iter(A_ + "blip")) if (c := self.liens.get(i)))
            elif t.endswith("}AlternateContent"): yield from self.morceaux(x[:1], cellule)      # deux écritures du même contenu : la première
            elif t not in ("commentRangeStart", "commentRangeEnd", "bookmarkStart", "bookmarkEnd", "proofErr"): yield from self.morceaux(x, cellule)

    def style(self, p): return self.styles.get(val(p, "pPr/pStyle"), ("", 0, (None, None)))

    def blocs(self, corps):
        """[(genre, texte)] ; genre : titre 1 à 6, « image », ou « » pour un paragraphe, une liste, un tableau."""
        out, liste, rang = [], None, {}
        for e in enfants(corps):
            if e.tag == W + "tbl": self.dans_tableau = []; out.append(("", self.tableau(e))); out += [("image", i) for i in self.dans_tableau]; liste = None; continue      # une image posée dans un tableau passe dessous
            nom, niveau, (sn, sl) = self.style(e)
            if niveau: self.pile = []                                   # un sommaire mal refermé ne cache pas la suite
            M = [*self.morceaux(e)]; images = [m[1] for m in M if m[0] == "image"]; t = joindre([m for m in M if m[0] != "image"]); plan = val(e, "pPr/outlineLvl")
            if plan and int(plan) < 9: niveau = int(plan) + 1
            out += [("image", i) for i in images]
            if not t or self.citer and re.match(r"toc \d|toc heading|table of figures", nom): continue      # sommaire et listes : l'export refait les siens
            num, lv = val(e, "pPr/numPr/numId", sn), val(e, "pPr/numPr/ilvl", sl) or "0"
            if niveau: out.append((niveau, t)); liste = None
            elif num and num != "0":
                if num != liste: liste, rang = num, {}; out.append(("", ""))
                fmt, un = self.listes.get(num, {}).get(lv, ("bullet", 1)); lv = min(max(int(lv), 0), 8);      # Word s'arrête à neuf niveaux : un fichier qui en annonce un milliard ne fait pas tourner la boucle
                rang = {k: v for k, v in rang.items() if k <= lv}; rang[lv] = (rang[lv][0] + 1 if lv in rang else un, fmt)
                puce = lambda k: "- " if rang.get(k, (1, "bullet"))[1] in ("bullet", "none") else f"{rang[k][0]}. "
                out[-1] = ("", (out[-1][1] + "\n" + " " * sum(len(puce(k)) for k in range(lv)) + puce(lv) + t.replace("\\\n", " ")).strip("\n"))
            else:
                liste = None; out.append(("titre" if self.citer and nom in ("title", "titre") else "legende" if nom in ("caption", "légende") else "", "> " + t.replace("\n", "\n> ") if re.search("quot|citation|block text", nom) else re.sub(r"^(#|>|\+ )", r"\\\1", re.sub(r"^(\d+)([.)] )", r"\1\\\2", t))))
        return out

    def tableau(self, t):
        L, cotes = [], []
        for l in enfants(t, ("tr",)):
            if l.find(f"{W}trPr/{W}del") is not None: continue
            C = []; cotes = []
            for c in enfants(l, ("tc",)):
                suite = c.find(f"{W}tcPr/{W}vMerge"); T = "" if suite is not None and suite.get(W + "val") != "restart" else " ".join(x for p in c.iter(W + "p") if (x := joindre([m for m in self.morceaux(p, True) if m[0] != "image" or self.dans_tableau.append(m[1])])))
                larg = min(max(int(val(c, "tcPr/gridSpan", "1")), 1), 63);      # 63 colonnes au plus dans Word : une case « large de 500 millions » ne remplit pas la mémoire
                C += [T.replace("|", "\\|")] + [""] * (larg - 1); cotes += [COTES.get(val(c.find(W + "p"), "pPr/jc", ""), "---")] * larg
            L.append(C)
        n = max(map(len, L), default=0); L = [l + [""] * (n - len(l)) for l in L]; L.insert(1, (cotes + ["---"] * n)[:n])
        return "\n".join("|" + "".join(f"{c}|" if n == 1 else f" {c} |" if c else " |" for c in l) for n, l in enumerate(L))


def enfants(corps, noms=("p", "tbl")):                    # un sommaire ou un contrôle de contenu enveloppe des paragraphes, des lignes, des cellules
    for e in corps:
        if e.tag in {W + n for n in noms}: yield e
        elif e.tag in (W + "sdt", W + "sdtContent", W + "ins", W + "customXml"): yield from enfants(e, noms)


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


def marges(m):
    """Ce que Word tient à côté du texte, et qui ne se voit pas dans ce qui est repris : commentaires, suivi des modifications, images liées."""
    doc = m.xml("word/document.xml"); out = [f"Commentaire Word de {c.get(W + 'author') or '?'} : {' '.join(''.join(x.text or '' for x in c.iter(W + 't')).split())[:500]}" for c in m.xml("word/comments.xml").iter(W + "comment")]
    if {x.tag for x in doc.iter()} & {W + "ins", W + "del", W + "moveTo", W + "moveFrom"}: out.append("Suivi des modifications : les ajouts sont pris, les suppressions appliquées.")
    if any(b.get(R_ + "link") and not b.get(R_ + "embed") for b in doc.iter(A_ + "blip")): out.append("Une image liée, pas incluse dans le Word, est laissée de côté.")
    return out


def pertes(m, corps):
    """Ce que ce Word contient et qui ne sera pas repris : où, et le texte, pour pouvoir le recopier à la main."""
    texte = lambda e: " ".join("".join(x.text or "" for x in e.iter() if x.tag.endswith("}t")).split())[:300]; out, mises, titre = [], set(), ""
    N = {(k, n.get(W + "id")): texte(n) for k in ("footnote", "endnote") for n in m.xml(f"word/{k}s.xml").iter(W + k)}
    dire = lambda quoi, t="": out.append(f"{quoi}{f', dans « {titre} »' if titre else ''}{f' : « {t} »' if t else '.'}")
    for e in enfants(corps, ("p", "tbl", "altChunk")):
        if e.tag == W + "p" and m.style(e)[1] == 1: titre = texte(e)
        if titre.startswith(MEMOIRE): break
        if e.tag == W + "altChunk": dire("Document incorporé non repris"); continue
        for x in e.iter():
            k = x.tag.split("}")[-1]
            if k in ("footnoteReference", "endnoteReference") and (k.removesuffix("Reference"), x.get(W + "id")) in m.prises: continue
            if k == "footnoteReference": dire("Note de bas de page non reprise", N.get(("footnote", x.get(W + "id")), ""))
            elif k == "endnoteReference": dire("Note de fin non reprise", N.get(("endnote", x.get(W + "id")), ""))
            elif k == "oMath": dire("Équation non reprise", texte(x))
            elif k == "txbxContent": dire("Zone de texte non reprise", texte(x))
            elif k == "chart": dire("Graphique non repris")
            elif k == "wsp" and not texte(x): dire("Flèche ou forme dessinée par-dessus, non reprise")
            elif k in ("object", "imagedata"): dire("Objet incorporé non repris")
            elif x.tag == W + "sym" and symbole(x.get(W + "font") or "", int(x.get(W + "char") or "f000", 16)) == "\ufffd": dire(f"Symbole de la police {x.get(W + 'font')} remplacé par « \ufffd »")
            elif x.tag == W + "r" and texte(x) and (pr := x.find(W + "rPr")) is not None: mises |= {d for n, d in MISES.items() if val(pr, n, "none") not in ("none", "0", "false", "auto", "000000")}
    if any(texte(m.xml(n)).strip(" 0123456789") for n in m.z.namelist() if re.fullmatch(r"word/(header|footer)\d*\.xml", n)): out.append("En-tête et pied de page non repris : l'export fait les siens.")
    if mises: out.append(f"Mise en forme non reprise : {', '.join(sorted(mises))}. Le texte, lui, est repris.")
    out = list(dict.fromkeys(out)); return out[:40] + [f"Et {len(out) - 40} autres éléments non repris."] * (len(out) > 40)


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
            cible = "word/" + t.lstrip("/").removeprefix("word/")
            if cible not in m.z.namelist(): notes.append("Une image liée, pas incluse dans le Word, est laissée de côté."); continue
            o = m.z.read(cible); k = "word-" + hashlib.sha256(o).hexdigest()[:8]; neuves[k] = o; leg = ""      # nommée d'après son contenu : au retour suivant, une autre image collée n'est pas prise pour celle-ci
            if suivant[0] == "legende": leg = re.sub(r"^(\**)(?:Figure|Fig\.?)\s*\d*\s*[.:–-]?\s*", r"\1", suivant[1]); i += 1
            P[-1][1].append(f"![{leg}](fig:{k})")
        elif isinstance(g, int): P[-1][1].append("#" * g + " " + t)
        elif (o := re.match(r"\[(fig|tbl):([\w.-]+)\]\s*(.*)", t, re.S)): P[-1][1].append(f"![{o[3]}](fig:{o[2]})" if o[1] == "fig" else f"Table: {o[3]} {{#tbl:{o[2]}}}")
        else: P[-1][1].append(t)
    notes += marges(m) + pertes(m, corps if corps is not None else [])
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
    out, j, mis = [], 0, -1
    while j < len(recus):
        if (i := debut.get(j)) is None: out.append(recus[j]); j += 1; continue
        a = i; b = i + 1; j += len(formes[i])
        while a - 1 > mis and not formes[a - 1]: a -= 1                    # un trait de séparation, par exemple, ne se voit pas dans Word :
        while b < len(origine) and not formes[b]: b += 1                   # il suit le paragraphe intact d'avant ou d'après
        out += origine[a:b]; mis = b - 1
    return "\n\n".join(out)
