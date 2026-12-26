"""HTML → Word et PDF par LibreOffice. Le PDF est tiré du docx : les deux sont identiques.

Dans le HTML : §SECTION§ (paragraphe seul) finit les pages liminaires, sans numéro ; la suite commence page 1, sur un recto (guide de Besançon).
§P:nom§ (seul dans sa case) devient le numéro de la page où se trouve <a name="nom">, sous forme de champ que Word sait mettre à jour."""
import contextlib, io, re, subprocess, tempfile, threading, zipfile
from pathlib import Path

PLACES = threading.BoundedSemaphore(2)       # deux conversions à la fois au plus


class Occupe(Exception): pass


@contextlib.contextmanager
def place(attente=90):
    """Une des deux places, ou Occupe : sans borne, des exports demandés en rafale garderaient tous les fils du serveur."""
    if not PLACES.acquire(timeout=attente): raise Occupe
    try: yield
    finally: PLACES.release()


# InitialView 1 : le PDF s'ouvre avec ses signets, l'arbre des titres, dans le volet de gauche
PDF = 'pdf:writer_pdf_Export:{"ReduceImageResolution":{"type":"boolean","value":"false"},"UseLosslessCompression":{"type":"boolean","value":"true"},"IsSkipEmptyPages":{"type":"boolean","value":"false"},"ExportBookmarksToPDFDestination":{"type":"boolean","value":"true"},"InitialView":{"type":"long","value":"1"}}'


def soffice(d, source, filtre, *plus):       # profil à part : sinon une fenêtre LibreOffice ouverte bloque la conversion
    subprocess.run(["soffice", f"-env:UserInstallation=file://{d}/profil", "--headless", *plus, "--convert-to", filtre, "--outdir", d, f"{d}/{source}"], check=True, capture_output=True, timeout=120)


def romain(n):
    out = ""; n = max(n, 0)                       # une page d'avant la première numérotée n'a pas de numéro
    for v, s in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        out += s * (n // v); n %= v
    return out


def sections(x, marque="§SECTION§"):
    """Marges égales en haut et en bas, pied de page dans la marge, et deux sections si le document porte le marqueur de section."""
    x = re.sub(r'w:top="(\d+)" w:footer="\d+" w:bottom="\d+"', r'w:top="\1" w:footer="708" w:bottom="\1"', x)
    if not marque or marque not in x: return x
    page = "".join(re.search(rf"<w:{b}[^>]*/>", x)[0] for b in ("pgSz", "pgMar")); i = x.index(marque); j = x.rindex("</w:pPr>", 0, i)
    x = x[:j] + f'<w:sectPr><w:type w:val="nextPage"/>{page}</w:sectPr>' + x[j:i] + x[i + len(marque):]; k = x.rindex("<w:sectPr>")
    return x[:k] + x[k:].replace('w:type w:val="nextPage"', 'w:type w:val="oddPage"').replace("<w:pgNumType ", '<w:pgNumType w:start="1" ')


def champs(x, pages):
    run = lambda c: f"<w:r><w:rPr></w:rPr>{c}</w:r>"
    champ = lambda m: run('<w:fldChar w:fldCharType="begin"/>') + run(f'<w:instrText xml:space="preserve"> PAGEREF {m[1]} \\h </w:instrText>') + run('<w:fldChar w:fldCharType="separate"/>') + run(f"<w:t>{pages.get(m[1], '')}</w:t>") + run('<w:fldChar w:fldCharType="end"/>')
    return re.sub(r"<w:r><w:rPr></w:rPr><w:t[^>]*>§P:([\w-]+)§</w:t></w:r>", champ, x)


def modifier(f, fonction):
    src, out = zipfile.ZipFile(io.BytesIO(f.read_bytes())), io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n in src.namelist(): z.writestr(n, fonction(src.read(n).decode()).encode() if n == "word/document.xml" else src.read(n))
    f.write_bytes(out.getvalue())


def convertir(html, fmt, premiere=None, chiffres="arabic", section="§SECTION§"):
    """premiere : nom de l'ancre qui porte la page 1."""
    html = re.sub(r' class="(titre|image|legende)[^"]*"', ' align="center"', html).replace(' class="cite"', "")      # LibreOffice ignore les classes, et une classe sur <sup> lui fait perdre l'exposant
    html = re.sub(r"<(/?)strong>", r"<\1b>", re.sub(r"<(/?)em>", r"<\1i>", html))      # en styles, LibreOffice n'en garde qu'un des deux : le gras italique devenait gras
    html = html.replace("<table>", '<table border="1" cellspacing="0" cellpadding="4" width="100%">')
    with place(), tempfile.TemporaryDirectory() as d:
        f = Path(d) / "m.docx"; (Path(d) / "m.html").write_text(html, encoding="utf-8"); soffice(d, "m.html", "docx", "--infilter=HTML (StarWriter)"); modifier(f, lambda x: sections(x, section))
        if "§P:" in html:
            brut = f.read_bytes(); modifier(f, lambda x: champs(x, {})); soffice(d, "m.docx", PDF)               # premier passage : où tombe chaque ancre
            P = {m[2]: int(m[1]) for m in re.finditer(r'^\s*(\d+) \[.*\] "(.+)"$', subprocess.run(["pdfinfo", "-dests", f"{d}/m.pdf"], check=True, capture_output=True, text=True).stdout, re.M)}
            un = P.get(premiere, 1); f.write_bytes(brut); modifier(f, lambda x: champs(x, {k: romain(p - un + 1) if chiffres == "lroman" else str(p - un + 1) for k, p in P.items()}))
        if fmt == "pdf": soffice(d, "m.docx", PDF)
        return io.BytesIO((Path(d) / f"m.{fmt}").read_bytes())
