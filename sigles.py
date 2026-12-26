"""Sigles d'un manuscrit : où ils sont développés, combien de fois ils servent. Méthode de Schwartz et Hearst (2003) pour retrouver le nom complet."""
import re, unicodedata

SIGLE = r"[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*"
MOT = re.compile(rf"(?<![\w/.@#-]){SIGLE}s?(?![\w/@-])"); PAREN = re.compile(rf"\(({SIGLE})s?\)"); INVERSE = re.compile(rf"(?<![\w-])({SIGLE}) \(([^()]{{5,120}})\)")
ROMAIN = re.compile(r"[IVXLC]+")


def bon(s): return sum(c.isupper() for c in s) >= 2 and len(s) <= 10 and not ROMAIN.fullmatch(s)
def plat(s): return "".join(c if len(c) == 1 else c[0] for c in (unicodedata.normalize("NFKD", x)[:1] or " " for x in s)).lower()


def developpe(avant, sigle):
    """Nom complet qui finit `avant`, dont les lettres donnent le sigle, ou None."""
    n = len(re.sub(r"\W", "", sigle)); L = " ".join(re.split(r"[.;:!?()\[\]]\s", avant)[-1].split()[-min(n + 5, 2 * n):]); P, S = plat(L), re.sub(r"\W", "", sigle).lower(); l = len(P) - 1
    for k in range(len(S) - 1, -1, -1):
        while l >= 0 and (P[l] != S[k] or (k == 0 and l > 0 and P[l - 1].isalnum())): l -= 1
        if l < 0: return None
        l -= 1
    return L[l + 1:].strip(" *_«»\"")


def relever(textes):
    """[dict(sigle, sens, n, souci)] dans l'ordre alphabétique. textes : les parties, sans le résumé (il développe ses sigles de son côté)."""
    t = "\n\n".join(textes); t = re.sub(r"\[@[^\]]*\]|`[^`]*`|\]\(fig:[^)]*\)|\{#tbl:[^}]*\}|https?://\S+|doi:\S+", lambda m: " " * len(m[0]), t); vus, sens = {}, {}
    for m in MOT.finditer(t):
        s = m[0][:-1] if m[0].endswith("s") else m[0]
        if bon(s): vus.setdefault(s, []).append(m.start())
    for m in PAREN.finditer(t):
        if m[1] in vus and (d := developpe(t[max(0, m.start() - 200):m.start()], m[1])): sens.setdefault(m[1], []).append((m.start(1), d))
    for m in INVERSE.finditer(t):
        if m[1] in vus and (d := developpe(m[2], m[1])) and len(d) > .8 * len(m[2].strip()): sens.setdefault(m[1], []).append((m.start(1), d))
    out = []
    for s, P in sorted(vus.items(), key=lambda x: plat(x[0])):
        D = sorted(sens.get(s, [])); souci = "jamais développé" if not D else "développé après sa première apparition" if D[0][0] > P[0] else "développé deux fois" if len(D) > 1 else ""
        out.append(dict(sigle=s, sens=D[0][1] if D else "", n=len(P), souci=souci))
    return out
