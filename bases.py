"""Les bases bibliographiques du service, par MCP (Model Context Protocol) : une phrase part, des passages reviennent, avec livre et page.

Une base : dict(nom, url, jeton, outil, champ, nombre). C'est le code qui appelle l'outil de recherche choisi par l'administrateur, jamais un modèle.
Réseau interne seulement : la phrase d'un manuscrit ne sort pas. ponytail: révisions MCP « à initialize » (2025) ; un serveur qui ne parle que celle de 2026 est refusé avec un message clair."""
import http.client, json, re, time, urllib.error, urllib.parse, urllib.request

import ia

VERSION = "2025-11-25"
RENDUS, LONG = 8, 4000                          # passages montrés par base, signes par passage
CHERCHE = re.compile(r"cherch|search|query|retriev|recherche|find|lookup", re.I)
CLES = dict(texte="texte text content passage chunk chunk_text extrait excerpt snippet page_content document", source="source titre title livre book file filename nom name reference", chapitre="chapitre chapter section heading",
            page="page page_number page_label pages", preuve="preuve", lien="lien url link", licence="licence license")


class Panne(Exception):
    """À montrer telle quelle : ni jeton, ni réponse brute du serveur."""


REFUS = {401: "Le jeton est refusé.", 403: "Le jeton est refusé, ou il n'ouvre pas cette base.", 404: "Rien ne répond en MCP à cette adresse : elle finit souvent par /mcp.", 405: "Rien ne répond en MCP à cette adresse : elle finit souvent par /mcp.", 429: "Trop de demandes à cette base : réessaie plus tard."}


def poste(b, entetes, methode, params=None, attente=60):
    """(résultat, en-têtes) d'un appel JSON-RPC ; une notification ne rend rien. Aucune redirection suivie : elle emporterait le jeton et la phrase."""
    try: hors = ia.dehors(b["url"])
    except ia.Panne as e: raise Panne(str(e)) from None
    if hors: raise Panne("Cette adresse sort du réseau interne : rien n'est parti.")
    note = methode.startswith("notifications/"); m = {"jsonrpc": "2.0", "method": methode, "params": params or {}} | ({} if note else {"id": 1}); fin = time.monotonic() + attente
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": "imprimatur/0.1"} | ({"Authorization": "Bearer " + b["jeton"]} if b["jeton"] else {}) | entetes
    try:
        with urllib.request.build_opener(ia.SansDetour).open(urllib.request.Request(b["url"], json.dumps(m).encode(), h), timeout=attente) as r:
            if note: return None, r.headers
            if r.headers.get_content_type() != "text/event-stream": d = json.loads(r.read(8 << 20))
            else:                               # un flux : des messages « data: » séparés par une ligne vide, dont un porte notre numéro
                d, bloc, lus = None, [], 0
                while d is None and (l := r.readline(8 << 20)):
                    lus += len(l); l = l.decode("utf-8", "replace").rstrip("\r\n")
                    if lus > 8 << 20 or time.monotonic() > fin: raise Panne("Cette base met trop de temps à répondre.")
                    if l.startswith("data:"): bloc.append(l[5:].removeprefix(" "))
                    elif not l and bloc:
                        x = json.loads("\n".join(bloc)) if "".join(bloc).strip() else None; bloc = []
                        if isinstance(x, dict) and x.get("id") == 1 and "method" not in x: d = x
    except urllib.error.HTTPError as e:
        if e.code == 400 and methode == "initialize": raise Panne("Cette base refuse la version de MCP que parle Imprimatur (2025).") from None
        raise Panne(REFUS.get(e.code) or ("L'adresse renvoie ailleurs : donne l'adresse finale." if e.code < 400 else f"Cette base est en panne ({e.code}).")) from None
    except TimeoutError: raise Panne("Cette base met trop de temps à répondre.") from None
    except ValueError: raise Panne("Ce serveur répond, mais pas en MCP : l'adresse finit souvent par /mcp.") from None
    except (OSError, http.client.HTTPException): raise Panne("Cette base ne répond pas.") from None
    if not isinstance(d, dict) or not isinstance(d.get("result"), dict): raise Panne("Cette base refuse la demande." if isinstance(d, dict) and "error" in d else "Ce serveur répond, mais pas en MCP : l'adresse finit souvent par /mcp.")
    return d["result"], r.headers


def ouvrir(b):
    """Le salut d'usage ; rend les en-têtes à porter ensuite."""
    r, h = poste(b, {}, "initialize", {"protocolVersion": VERSION, "capabilities": {}, "clientInfo": {"name": "imprimatur", "version": "0.1"}}, 20)
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", v := str(r.get("protocolVersion"))): raise Panne("Ce serveur répond, mais pas en MCP : l'adresse finit souvent par /mcp.")
    s = {"MCP-Protocol-Version": v} | ({"Mcp-Session-Id": x} if re.fullmatch(r"[\x21-\x7e]{1,500}", x := h.get("Mcp-Session-Id") or "") else {})
    poste(b, s, "notifications/initialized", attente=20); return s


def outils(b):
    """Les outils à qui une seule phrase suffit : [dict(outil, champ, nombre, dit)], ceux qui ont l'air de chercher d'abord."""
    L = []
    for t in poste(b, ouvrir(b), "tools/list", attente=20)[0].get("tools") or []:
        s = t.get("inputSchema") or {}; P = s.get("properties") or {}; il_faut = s.get("required") or []
        textes = [k for k, v in P.items() if isinstance(v, dict) and (v.get("type") == "string" or any(isinstance(x, dict) and x.get("type") == "string" for x in v.get("anyOf") or []))]
        champ = next((k for k in il_faut if k in textes), None) or next((k for k in textes if re.search(r"q|text|phrase", k, re.I)), None)
        if not champ or set(il_faut) - {champ} or (t.get("annotations") or {}).get("readOnlyHint") is False: continue
        L.append(dict(outil=t["name"], champ=champ, nombre=next((k for k in P if k in ("k", "n", "limit", "top_k", "topk", "nombre", "max_results", "num_results")), None), dit=str(t.get("title") or t.get("description") or "")[:120]))
    return sorted(L, key=lambda x: not CHERCHE.search(x["outil"]))


def regler(nom, adresse, jeton, outil="", avant=None):
    """(base, outils au choix) ; base est None quand l'administrateur doit dire quel outil cherche. Un jeton gardé ne part que vers l'adresse pour laquelle il a été donné."""
    url, jeton = adresse.strip(), jeton.strip()
    try: u = urllib.parse.urlparse(url); u.port
    except ValueError: raise Panne("Adresse illisible.") from None
    if u.scheme not in ("http", "https") or not u.hostname or "@" in u.netloc or u.query or u.fragment or not url.isascii() or re.search(r"\s", url): raise Panne("Adresse à écrire comme http://127.0.0.1:5087/mcp, sans identifiant.")
    if not nom or len(nom) > 60: raise Panne("Il manque un nom court, celui que les gens liront.")
    if not re.fullmatch(r"[\x21-\x7e]{0,2000}", jeton): raise Panne("Ce jeton contient des espaces ou des accents : recopie-le.")
    if not jeton and avant and avant["url"] == url: jeton = avant["jeton"]
    b = dict(nom=nom, url=url, jeton=jeton); L = outils(b); vus = [x for x in L if CHERCHE.search(x["outil"])]
    if not L: raise Panne("Cette base répond, mais aucun de ses outils ne se contente d'une phrase.")
    x = next((x for x in L if x["outil"] == outil), None) or (vus[0] if len(vus) == 1 else None)      # jamais un outil deviné : certains écrivent
    return (b | {k: x[k] for k in ("outil", "champ", "nombre")}, L) if x else (None, L)


def ranger(r):
    """Ce que l'outil a rendu, quel que soit le nom de ses champs : [dict(texte, source, chapitre, page, …)]."""
    def liste(x):
        if isinstance(x, dict): x = next((v for v in x.values() if isinstance(v, list) and v and all(isinstance(y, dict) for y in v)), [x] if any(k in x for k in CLES["texte"].split()) else [])
        return [y for y in x if isinstance(y, dict)] if isinstance(x, list) else []
    L = liste(r.get("structuredContent"))
    for c in [] if L else r.get("content") or []:
        t = c.get("text") if isinstance(c, dict) and c.get("type") == "text" else None
        if not isinstance(t, str) or not t.strip(): continue
        try: d = json.loads(t)
        except ValueError: d = None
        L += liste(d) if isinstance(d, (dict, list)) else [{"texte": t}]
    out = []
    for x in L:
        x = (x["metadata"] if isinstance(x.get("metadata"), dict) else {}) | {k: v for k, v in x.items() if v not in (None, "")}; y = {}
        for k, noms in CLES.items():
            v = next((x[n] for n in noms.split() if isinstance(x.get(n), (str, int)) and not isinstance(x[n], bool) and str(x[n]).strip()), None)
            if v is not None: y[k] = re.sub(r"[\s\x00-\x1f\x7f-\x9f\ue000-\uf8ff\ufffd]+", " ", str(v)).strip()[:LONG if k == "texte" else 300]
        if not re.match(r"https?://", y.get("lien", "https://")): del y["lien"]
        if y.get("texte"): out.append(y)
    return out[:RENDUS]


def chercher(b, phrase, n=5):
    r, _ = poste(b, ouvrir(b), "tools/call", {"name": b["outil"], "arguments": {b["champ"]: phrase} | ({b["nombre"]: n} if b["nombre"] else {})})
    if r.get("isError"): raise Panne("La recherche a échoué dans cette base. Réessaie plus tard.")
    return ranger(r)


def essayer(b):
    """(bon, ce qu'il faut en dire)."""
    t = time.time()
    try: L = chercher(b, "Quels sont les critères histologiques du diagnostic ?", 3)
    except Panne as e: return False, str(e)
    except Exception as e: return False, f"Cette base a rendu quelque chose d'illisible ({type(e).__name__})."
    dit = f"{time.time() - t:.1f} s".replace(".", ",")
    if not L: return False, f"« {b['nom']} » répond en {dit}, sans aucun passage lisible."
    return True, f"« {b['nom']} » répond en {dit}, avec {len(L)} passage{'s' if len(L) > 1 else ''}" + (f", le premier de « {L[0]['source']} »." if L[0].get("source") else ", sans dire de quel livre.")
