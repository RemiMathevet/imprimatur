"""Planche : plusieurs images en panneaux A, B, C, avec barres d'échelle. Aucune image n'est réduite : chaque rangée prend la hauteur de la plus haute."""
import functools, io, math, threading

from PIL import Image, ImageDraw, ImageFont, ImageOps


class Trop(Exception): pass


def police(h):
    for f in ("DejaVuSans.ttf", "LiberationSans-Regular.ttf", "arial.ttf"):         # la police de Pillow n'a pas le « µ »
        try: return ImageFont.truetype(f, h)
        except OSError: pass
    return ImageFont.load_default(h)


def cartouche(d, x, y, texte, h, barre=0):
    """Noir sur blanc, lisible sur n'importe quelle coloration. barre=0 : lettre en haut à gauche de (x, y) ; sinon échelle calée en bas à droite."""
    p = police(h); a, b, c, e = d.textbbox((0, 0), texte, font=p); m = max(3, h // 3); ep = max(3, h // 5) if barre else 0; l, t = max(c - a, barre) + 2 * m, e - b + 2 * m + (ep + m if barre else 0)
    if barre: x, y = x - l, y - t
    d.rectangle((x, y, x + l - 1, y + t - 1), fill="white"); d.text((x + (l - c + a) // 2 - a, y + m - b), texte, fill="black", font=p)
    if barre: g = x + (l - barre) // 2; d.rectangle((g, y + t - m - ep, g + barre - 1, y + t - m - 1), fill="black")


def aplatir(im):
    """En RVB sur fond blanc, quel que soit le mode du fichier. Le 16 bits d'un microscope se ramène à 8 : Pillow, lui, le tronquerait en blanc."""
    if im.mode.startswith("I"): im = im.point(lambda v: v / 256).convert("L")
    if im.mode == "RGB": return im
    im = im.convert("RGBA"); return Image.alpha_composite(Image.new("RGBA", im.size, "white"), im).convert("RGB")


VERROU = threading.Lock()      # une image de 80 millions de pixels à la fois en mémoire


@functools.lru_cache(maxsize=500)
def vignette(fichier, _etat, cote=480):
    """JPEG réduit, gardé en mémoire : une grande région de lame met une seconde à se décoder."""
    with VERROU, Image.open(fichier, formats=("PNG", "JPEG")) as im:
        im.draft("RGB", (cote, cote)); im = ImageOps.exif_transpose(im)
        if im.mode not in ("RGB", "RGBA", "L", "LA"): im = aplatir(im)
        im.thumbnail((cote, cote), Image.LANCZOS); s = io.BytesIO(); aplatir(im).save(s, "JPEG", quality=85); return s.getvalue()


def composer(I, colonnes=2, lettres="A", barre=None, pixels_max=80_000_000):
    """I = [(octets, µm par pixel ou None)] dans l'ordre. barre = longueur en µm. Rend (PNG, largeur, hauteur)."""
    T = []
    for o, _ in I:
        with Image.open(io.BytesIO(o)) as im: T.append(im.size[::-1] if im.getexif().get(274, 1) > 4 else im.size)
    R = [list(range(i, min(i + colonnes, len(I)))) for i in range(0, len(I), colonnes)]
    H = [max(T[i][1] for i in r) for r in R]; L = [sum(T[i][0] * h / T[i][1] for i in r) for r, h in zip(R, H)]
    ecart = max(2, round(max(L) * .008)); pleines = [k for k, r in enumerate(R) if len(r) == colonnes or len(R) == 1]; large = max(L[k] + ecart * (len(R[k]) - 1) for k in pleines)
    if len(R[-1]) < colonnes and len(R) > 1: large = max(large, L[-1] + ecart * (len(R[-1]) - 1))
    H = [h * (large - ecart * (len(r) - 1)) / l if k in pleines else h for k, (r, h, l) in enumerate(zip(R, H, L))]           # rangées pleines : même largeur ; la dernière, incomplète, garde sa taille
    W, HT = round(large), round(sum(H) + ecart * (len(R) - 1))
    if W * HT > pixels_max: raise Trop(f"{W} × {HT}")
    out = Image.new("RGB", (W, HT), "white"); d = ImageDraw.Draw(out); y, corps = 0., max(12, round(W * .024))
    for r, h in zip(R, H):
        x = 0.
        for i in r:
            with Image.open(io.BytesIO(I[i][0])) as im:
                im = aplatir(ImageOps.exif_transpose(im)); w = T[i][0] * h / T[i][1]
                a, b, c, e = round(x), round(y), min(W, round(x + w)), min(HT, round(y + h)); out.paste(im if im.size == (c - a, e - b) else im.resize((c - a, e - b), Image.LANCZOS), (a, b))
            if lettres: cartouche(d, a, b, chr(ord(lettres) + i), corps)
            if barre and I[i][1] and (n := round(barre / I[i][1] * h / T[i][1])) < (c - a) * .8:
                cartouche(d, c, e, f"{barre:g} µm", max(10, round(corps * .75)), n)
            x += w + ecart
        y += h + ecart
    s = io.BytesIO(); out.save(s, "PNG", compress_level=4)
    return s.getvalue(), W, HT
