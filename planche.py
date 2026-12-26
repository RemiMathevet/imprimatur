"""Planche : plusieurs images en panneaux A, B, C, avec barres d'échelle. Aucune image n'est réduite : chaque rangée prend la hauteur de la plus haute."""
import io, math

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
                im = ImageOps.exif_transpose(im); w = T[i][0] * h / T[i][1]
                if im.mode != "RGB": im = im.convert("RGBA"); fond = Image.new("RGBA", im.size, "white"); im = Image.alpha_composite(fond, im).convert("RGB")
                a, b, c, e = round(x), round(y), min(W, round(x + w)), min(HT, round(y + h)); out.paste(im if im.size == (c - a, e - b) else im.resize((c - a, e - b), Image.LANCZOS), (a, b))
            if lettres: cartouche(d, a, b, chr(ord(lettres) + i), corps)
            if barre and I[i][1] and (n := round(barre / I[i][1] * h / T[i][1])) < (c - a) * .8:
                cartouche(d, c, e, f"{barre:g} µm", max(10, round(corps * .75)), n)
            x += w + ecart
        y += h + ecart
    s = io.BytesIO(); out.save(s, "PNG", compress_level=4)
    return s.getvalue(), W, HT
