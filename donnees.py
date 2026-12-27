"""Jeux de données : lire un tableau, en prendre l'empreinte, refuser les colonnes nominatives. Rien ici ne modifie un fichier du service."""
import csv, hashlib, http.client, io, ipaddress, itertools, json, re, socket, unicodedata, urllib.parse, urllib.request, zipfile
from copy import copy
from datetime import date, datetime
from pathlib import Path

TABLEAUX = ("csv", "tsv", "xlsx", "json")
IMAGES = ("png", "jpg", "jpeg"); VUES = IMAGES + ("tif", "tiff", "dcm", "svs", "ndpi", "mrxs")      # ce qui se dépose, ce qu'Ocularium sait ouvrir
GRILLE = ("csv", "tsv", "xlsx"); GRILLE_CASES, GRILLE_SIGNES = 6000, 200_000      # ce qui se corrige à l'écran, et jusqu'où ; au-delà, un tableur fait mieux
LU_MAX, EMPREINTE_MAX, FICHIERS_MAX, LIGNES_MAX, CASES_MAX = 40 << 20, 1 << 30, 100_000, 1_000_000, 2_000_000      # au-delà de 1 Go, seules la taille et la date font foi
COLONNES = re.compile(r"(nom|noms|prenoms?|(nom|prenom|name) (de |du |d |of )?(la |the )?(patiente?|mere|pere|naissance|famille|usage|usuel|jeune fille|enfant)|patient name|(first|last|sur|full|family|given|maiden) ?names?|identite|"
                      r"(date (de )?)?naissance|ne ?e? le|ddn|dob|date of birth|birth ?dates?|ipp|nip|nda|iep|nir|insee?|(numero|num|no|n) (de |d )?(securite sociale|secu|dossier|sejour|examen|cas|cr|compte rendu|prelevement)|securite sociale|"
                      r"case (number|no|id)|accession( number| no)?|mrn|medical record number|adresse|address|code postal|e ?mail|mail|courriel|telephone|tel|portable|phone)")
VALEURS = re.compile(r"[12]\d{12}(\d{2})?|\d{2}[A-Z]{1,3}\d{4,6}|[^@\s]+@[^@\s]+\.[a-z]{2,}", re.I)      # numéro de sécurité sociale, numéro d'examen, mail


class Refus(Exception): pass


def simple(s): return re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()).strip()
def ext(nom): return Path(nom).suffix.lower().lstrip(".")
def case(v): return "" if v is None else str(int(v)) if isinstance(v, float) and v.is_integer() else v.isoformat() if hasattr(v, "isoformat") else str(v)


def bornees(L, large=None, deja=None):
    """Les lignes, tant que le tableau tient : quelques ko de lignes inégales, complétées à la plus longue, feraient des Go. deja : [cases déjà comptées], que les feuilles d'un classeur se partagent."""
    deja = [0] if deja is None else deja
    for l in L:
        deja[0] += large or len(l)
        if deja[0] > CASES_MAX: raise Refus("Tableau de plus de deux millions de cases : note-le sans le lire.")
        yield l


def _texte(octets):
    try: return octets.decode("utf-8-sig")
    except UnicodeDecodeError: return octets.decode("cp1252")


def _sep(t, nom): return "\t" if ext(nom) == "tsv" else max(";,\t|", key=t.split("\n", 1)[0].count)


def _feuilles(x, cle=""):
    """Chaque valeur d'un JSON, avec la clé qui la porte."""
    if isinstance(x, dict):
        for k, v in x.items(): yield from _feuilles(v, str(k))
    elif isinstance(x, list):
        for v in x: yield from _feuilles(v, cle)
    elif x is not None: yield cle, case(x)


def _cles(x):
    if isinstance(x, dict):
        for k, v in x.items(): yield k; yield from _cles(v)
    elif isinstance(x, list):
        for v in x: yield from _cles(v)


def lire(octets, nom):
    """{feuille: (colonnes, lignes)} ; Refus si ce n'est pas lisible. Un JSON qui n'est pas une liste de fiches rend ses clés, sans lignes."""
    e = ext(nom)
    try:
        if e == "xlsx":
            import openpyxl
            with zipfile.ZipFile(io.BytesIO(octets)) as z:
                if sum(i.file_size for i in z.infolist()) > 300 << 20: raise Refus("Classeur trop gros une fois ouvert.")
            wb = openpyxl.load_workbook(io.BytesIO(octets), read_only=True, data_only=True); n = [0]      # un seul compte pour tout le classeur : trois cents feuilles juste sous le plafond le passeraient trois cents fois
            try: F = {f.title: [[case(v) for v in L] for L in bornees(f.iter_rows(values_only=True, max_row=LIGNES_MAX), deja=n)] for f in wb.worksheets}
            finally: wb.close()
        else:
            t = _texte(octets)
            if e == "json":
                x = json.loads(t)
                if isinstance(x, list) and x and all(isinstance(y, dict) for y in x): C = list(dict.fromkeys(k for y in x for k in y)); list(bornees(x, len(C))); return {"": (C, [[case(y.get(k)) if not isinstance(y.get(k), (dict, list)) else json.dumps(y[k], ensure_ascii=False) for k in C] for y in x])}
                return {"": (list(dict.fromkeys(_cles(x))), [])}
            sep = _sep(t, nom); F = {"": list(bornees(L for _, L in zip(range(LIGNES_MAX), csv.reader(io.StringIO(t, newline=""), delimiter=sep))))}      # compté ligne à ligne : quarante Mo de séparateurs ne sont pas tous dépliés avant d'être refusés
    except Refus: raise
    except Exception as x: raise Refus(f"Fichier illisible ({type(x).__name__}).")
    out = {}
    for f, L in F.items():
        L = [l for l in L if any(l)]
        if L: n = max(map(len, L)); list(bornees(L, n)); out[f] = ([c or f"colonne {i + 1}" for i, c in enumerate(L[0] + [""] * (n - len(L[0])))], [l + [""] * (n - len(l)) for l in L[1:]])
    if not out: raise Refus("Fichier vide.")
    return out


def nominatives(T):
    """Colonnes qui désignent une personne, d'après leur nom ou leurs valeurs. Un garde-fou, pas une garantie : une colonne mal nommée peut passer."""
    N = []
    for C, L in T.values():
        for i, c in enumerate(C):
            V = [v for l in L if (v := l[i].strip())]
            if COLONNES.fullmatch(simple(c)) or VALEURS.fullmatch(c.strip()) or V and sum(bool(VALEURS.fullmatch(v)) for v in V) >= max(1, len(V) // 5): N.append(c)
    return list(dict.fromkeys(N))


def sain(octets, nom):
    """Lit et vérifie ; rend les feuilles."""
    T = lire(octets, nom); N = nominatives(T)
    if ext(nom) == "json":                      # un JSON n'est pas toujours une liste de fiches plates : ses valeurs se regardent toutes, rangées par clé
        K = {}
        for k, v in _feuilles(json.loads(_texte(octets))): K.setdefault(k, []).append(v)
        N += [k for k, V in K.items() if k not in N and nominatives({"": ([k], [[v] for v in V])})]
    if N: raise Refus(f"Colonnes nominatives : {', '.join(N[:6])}. Retire-les, ou déclare ces données « nominatives » : seul leur chemin sera noté.")
    return T


# --- corriger un petit tableau à l'écran
NOMBRE = re.compile(r"-?(0|[1-9]\d{0,14})([.,]\d{1,15})?")
AILLEURS = " Corrige-le dans ton tableur, puis remplace le fichier."


def tient(T): return sum(len(C) * (len(L) + 1) for C, L in T.values()) <= GRILLE_CASES and sum(len(v) for C, L in T.values() for l in (C, *L) for v in l) <= GRILLE_SIGNES


def _typer(v, m):
    """Ce qui a été tapé, dans le type de la case modèle : « 007 » reste un texte, « 1,5 » devient un nombre, une date reste une date."""
    if not v or isinstance(m, str): return v or None
    for f in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%d/%m/%Y") if isinstance(m, date) else ():
        try: return datetime.strptime(v, f)
        except ValueError: pass
    return float(v.replace(",", ".")) if NOMBRE.fullmatch(v) else v


def _xlsx(octets, feuille, lignes):
    """(classeur corrigé, lignes telles qu'elles s'y lisent). Seules les cases changées sont touchées : types, mises en forme et autres feuilles restent."""
    import openpyxl
    with zipfile.ZipFile(io.BytesIO(octets)) as z:
        if sum(i.file_size for i in z.infolist()) > 30 << 20: raise Refus("Ce classeur est trop gros pour être corrigé ici." + AILLEURS)
    wb = openpyxl.load_workbook(io.BytesIO(octets)); ws = wb[feuille]
    if any(c.data_type == "f" for f in wb.worksheets for l in f.iter_rows() for c in l): raise Refus("Ce classeur contient des formules : corrigé ici, leurs résultats seraient perdus." + AILLEURS)
    if ws.merged_cells.ranges: raise Refus("Cette feuille contient des cases fusionnées." + AILLEURS)
    R = [l[0].row for l in ws.iter_rows() if any(case(c.value) for c in l)]; tete, R = R[0], R[1:]; bas = max(R, default=tete); lu = []
    for o, l in lignes:
        r = R[o] if o is not None else (bas := bas + 1); lu.append([])
        for j, v in enumerate(l, 1):
            m = ws.cell(r if o is not None else R[-1] if R else tete, j); x = m.value if R else None      # une ligne neuve prend les types et la mise en forme de la dernière
            if o is None or case(x) != v:
                c = ws.cell(r, j, _typer(v, x)); x = c.value
                if c.data_type == "f": c.data_type = "s"      # « =A1 » tapé ici est un texte
                if o is None and R: c._style = copy(m._style)
            lu[-1].append(case(x))
    for r in sorted(set(R) - {R[o] for o, _ in lignes if o is not None}, reverse=True): ws.delete_rows(r)
    s = io.BytesIO(); wb.save(s); return s.getvalue(), lu


def recrire(octets, nom, feuille, lignes):
    """Le même fichier, où cette feuille porte ces lignes : [(rang d'origine ou None, cases)], les anciennes dans l'ordre puis les neuves. Relu avant d'être rendu : rien d'autre n'a bougé, ou Refus."""
    T = lire(octets, nom)
    try:
        if ext(nom) == "xlsx": neuf, lu = _xlsx(octets, feuille, lignes)
        else:
            t = _texte(octets); s = io.StringIO(); lu = [l for _, l in lignes]; csv.writer(s, delimiter=_sep(t, nom), lineterminator="\r\n" if "\r\n" in t else "\n").writerows([T[feuille][0], *lu])
            try: octets.decode("utf-8"); code = "utf-8-sig" if octets[:3] == b"\xef\xbb\xbf" else "utf-8"
            except UnicodeDecodeError: code = "cp1252"
            try: neuf = s.getvalue().encode(code)
            except UnicodeEncodeError: neuf = s.getvalue().encode("utf-8-sig")      # un « ≥ » tapé dans un vieux fichier Windows
        pareil = lambda A, B: len(A) == len(B) and all(x == y for a, b in zip(A, B) for x, y in itertools.zip_longest(a, b, fillvalue="")); N = lire(neuf, nom)      # des colonnes vides à droite peuvent disparaître
        if N.keys() != T.keys() or not all(pareil(lu if f == feuille else T[f][1], N[f][1]) and N[f][0] == T[f][0][:len(N[f][0])] for f in T): raise ValueError("relu autrement")
    except Refus: raise
    except Exception as x: raise Refus(f"Ce fichier ne se réécrit pas à l'identique ({type(x).__name__})." + AILLEURS)
    return neuf


def ligne_md(l): return "| " + " | ".join(re.sub(r"\s+", " ", v).replace("|", "\\|").strip() for v in l) + " |"


def cases_md(l, n=None):
    """Les cases d'une ligne de tableau Markdown, complétées ou coupées à n, comme à l'affichage."""
    l = l.strip().removeprefix("|"); l = l[:-1] if l.endswith("|") and not l.endswith("\\|") else l
    c = [x.strip().replace("\\|", "|") for x in re.split(r"(?<!\\)\|", l)]; return c if n is None else (c + [""] * n)[:n]


def image(octets):
    """Une image déposée s'ouvre vraiment ; ce qu'elle montre, seule la personne peut le vérifier."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(octets), formats=("PNG", "JPEG")) as im: genre = im.format; im.verify()
    except Exception: genre = None
    if genre not in ("PNG", "JPEG"): raise Refus("Image illisible : il faut un PNG ou un JPEG.")


def permis(chemin, dossiers):
    """Chemin réel s'il est dans un dossier déclaré (liens symboliques suivis, fichiers cachés exclus), sinon None."""
    if not chemin.startswith("/") or "\0" in chemin: return None
    try: p = Path(chemin).resolve()
    except OSError: return None
    return p if any(p.is_relative_to(r := Path(d).resolve()) and not any(x.startswith(".") for x in p.relative_to(r).parts) for d in dossiers) else None


def _dec(p):
    while (q := urllib.parse.unquote(p)) != p: p = q
    return p


def adresse_permise(url, bases):
    try:
        u = urllib.parse.urlsplit(url); ici = lambda x: (x.scheme, x.hostname, x.port); p = _dec(u.path)      # urlsplit garde « ; » dans le chemin : « /public;.. » n'est pas sous « /public/ »
        return u.scheme in ("http", "https") and not (u.username or u.password) and "@" not in u.netloc and ".." not in p and "\\" not in p and any(ici(u) == ici(b := urllib.parse.urlsplit(x)) and (u.path + "/").startswith(b.path.rstrip("/") + "/") for x in bases)
    except ValueError: return False             # un port qui n'en est pas un


class SansDetour(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None      # une redirection mènerait hors de l'adresse déclarée


def interne(adresse):
    """Une adresse du réseau du service ou de la machine. « ::ffff:8.8.8.8 » est 8.8.8.8."""
    a = ipaddress.ip_address(adresse.split("%")[0]); a = getattr(a, "ipv4_mapped", None) or a
    return a.is_private or a.is_loopback


def _dedans(adr, *a, **k):
    """La connexion de ce qui a été jugé interne : le nom est résolu une fois, jugé, puis joint à cette adresse-là. Un DNS qui change de réponse entre le contrôle et la connexion ne fait donc rien sortir."""
    A = list(dict.fromkeys(x[4][0] for x in socket.getaddrinfo(adr[0], adr[1], type=socket.SOCK_STREAM)))
    if not all(interne(x) for x in A): raise OSError(f"« {adr[0]} » ne mène plus au réseau interne : rien n'est parti")
    for i, x in enumerate(A):
        try: return socket.create_connection((x, adr[1]), *a, **k)      # une adresse en chiffres : plus aucune question au DNS
        except OSError:
            if i == len(A) - 1: raise


def _relie(classe):
    def fabrique(*a, **k): c = classe(*a, **k); c._create_connection = _dedans; return c      # http.client garde le reste : le certificat est toujours jugé sur le nom
    return fabrique


class _Http(urllib.request.HTTPHandler):
    def http_open(self, req): return self.do_open(_relie(http.client.HTTPConnection), req)


class _Https(urllib.request.HTTPSHandler):
    def https_open(self, req): return self.do_open(_relie(http.client.HTTPSConnection), req, context=self._context)


def ouvreur(direct=False):
    """Aucune redirection suivie. direct : pour ce qui a été jugé interne. Sans le proxy que l'environnement donnerait (http_proxy), et vers une adresse interne seulement, jugée au moment même de la connexion."""
    return urllib.request.build_opener(SansDetour, *([urllib.request.ProxyHandler({}), _Http, _Https] if direct else []))


def telecharger(url, direct=False):
    try:
        with ouvreur(direct).open(urllib.request.Request(url, headers={"User-Agent": "imprimatur/0.1"}), timeout=30) as r: o = r.read(LU_MAX + 1)
    except Exception as x: raise Refus(f"L'adresse ne répond pas ({getattr(x, 'code', '') or type(x).__name__}).")
    if len(o) > LU_MAX: raise Refus("Fichier de plus de 40 Mo : note-le sans le lire.")
    return o


def mesurer(p, empreinte=True):
    """(taille, date de modification, SHA-256 ou None, nombre de fichiers ou None) d'un fichier ou d'un dossier."""
    date = lambda t: datetime.fromtimestamp(t).isoformat(timespec="seconds")
    if p.is_dir():
        n = taille = quand = 0
        for f in p.rglob("*"):
            if f.is_file(): s = f.stat(); n += 1; taille += s.st_size; quand = max(quand, s.st_mtime)
            if n >= FICHIERS_MAX: break
        return taille, date(quand or p.stat().st_mtime), None, n
    s = p.stat()
    if not empreinte or s.st_size > EMPREINTE_MAX: return s.st_size, date(s.st_mtime), None, None
    with open(p, "rb") as f: return s.st_size, date(s.st_mtime), hashlib.file_digest(f, "sha256").hexdigest(), None


def markdown(T, feuille, colonnes, n):
    C, L = T[feuille]; I = [i for i in colonnes if 0 <= i < len(C)]
    if not I: raise Refus("Choisis au moins une colonne.")
    if len(L) > n: raise Refus(f"{len(L)} lignes : un tableau de manuscrit en porte {n} au plus. Dépose plutôt le tableau résumé, « traité », issu de celui-ci.")
    return "\n".join(ligne_md(x) for x in ([C[i] for i in I], ["---"] * len(I), *([l[i] for i in I] for l in L)))
