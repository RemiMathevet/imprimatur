"""python test_bases.py — les livres du service, par un serveur MCP fabriqué : deux façons de répondre, jetons, pannes, droits. Rien ne sort de la machine."""
import http.server, json, logging, re, sys, threading, time

sys.modules["app"] = sys.modules.get("app") or __import__("app")
import app as A, bases as B, ia
from test_solidite import Client, monde, tout, valeur

JETON, RECU, F = "jeton-du-service-0123456789", [], {}      # F : le comportement du moment
PASSAGES = [{"source": "Traité A, 3e éd.", "chapitre": "Rein", "page": "8-12", "preuve": "livre", "texte": "Un passage <script>x</script> utile."}, {"title": "Cours B", "page_number": 4, "text": "mot " * 300, "url": "javascript:alert(1)"}]
OUTILS = {"seul": [{"name": "chercher_passages", "inputSchema": {"type": "object", "required": ["question"], "properties": {"question": {"type": "string"}, "k": {"type": "integer"}}}}]}
OUTILS["deux"] = OUTILS["seul"] + [{"name": "search_all", "description": "Tout", "inputSchema": {"properties": {"query": {"anyOf": [{"type": "string"}, {"type": "null"}]}}}}, {"name": "effacer", "inputSchema": {"required": ["texte"], "properties": {"texte": {"type": "string"}}}, "annotations": {"readOnlyHint": False}}]
OUTILS["aucun"] = [{"name": "chercher", "inputSchema": {"required": ["a", "b"], "properties": {"a": {"type": "string"}, "b": {"type": "string"}}}}]

class Mcp(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def rendre(self, code, corps=b"", genre="application/json", **h):
        self.send_response(code); self.send_header("Content-Type", genre); self.send_header("Content-Length", str(len(corps))); [self.send_header(k.replace("_", "-"), v) for k, v in h.items()]; self.end_headers(); self.wfile.write(corps)
    def do_POST(self):
        m = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); RECU.append((m, dict(self.headers)))
        if F.get("ailleurs"): return self.rendre(307, Location=F["ailleurs"])
        if self.headers.get("Authorization") != f"Bearer {JETON}": return self.rendre(401, b"jeton attendu : " + JETON.encode())
        if F.get("code") and (F.get("sur") or m["method"]) == m["method"]: return self.rendre(F["code"], b"detail interne")
        if "id" not in m: return self.rendre(202)
        if m["method"] != "initialize" and F.get("session") and (self.headers.get("Mcp-Session-Id"), self.headers.get("MCP-Protocol-Version")) != ("s1", "2025-06-18"): return self.rendre(400)
        if m["method"] == "initialize": r = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "x", "version": "1"}}
        elif m["method"] == "tools/list": r = {"tools": OUTILS[F.get("outils", "seul")]}
        else: r = F.get("rend") or {"structuredContent": {"passages": PASSAGES}, "content": []}
        if "brut" in F and m["method"] == "tools/call": return self.rendre(200, F["brut"], F.get("genre", "application/json"))
        d = json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}).encode(); s = {"Mcp_Session_Id": "s1"} if m["method"] == "initialize" and F.get("session") else {}
        if F.get("flux"): d = b": bonjour\n\ndata: \n\nevent: message\ndata: " + json.dumps({"jsonrpc": "2.0", "method": "notifications/progress", "params": {}}).encode() + b"\n\ndata: " + d.replace(b', "result"', b',\ndata:  "result"', 1) + b"\n\n"; return self.rendre(200, d, "text/event-stream", **s)
        self.rendre(200, d, **s)
    def do_GET(self): self.rendre(200, b"{}")
def serveur(): s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Mcp); threading.Thread(target=s.serve_forever, daemon=True).start(); return f"http://127.0.0.1:{s.server_port}/mcp"
URL = serveur(); AUTRE = serveur()
def avec(**k): F.clear(); F.update(k); RECU.clear()
def panne(f, dit):
    try: f(); raise SystemExit(f"aurait dû échouer : {dit}")
    except B.Panne as e: assert dit in str(e) and JETON not in str(e) and "detail" not in str(e), e

# ---------- le client : réponse simple ou en flux, session, outil choisi sans deviner
for k in ({}, {"flux": 1}, {"session": 1}, {"flux": 1, "session": 1}):
    avec(**k); b, _ = B.regler("Livres", URL, JETON); assert (b["outil"], b["champ"], b["nombre"]) == ("chercher_passages", "question", "k") and [m["method"] for m, _ in RECU] == ["initialize", "notifications/initialized", "tools/list"], k
    L = B.chercher(b, "Une phrase à vérifier", 3); assert L[0] == PASSAGES[0] and L[1]["source"] == "Cours B" and L[1]["page"] == "4" and "lien" not in L[1] and RECU[-1][0]["params"] == {"name": "chercher_passages", "arguments": {"question": "Une phrase à vérifier", "k": 3}}, (k, L)
avec(outils="deux"); b2, L = B.regler("Livres", URL, JETON); assert b2 is None and [x["outil"] for x in L] == ["chercher_passages", "search_all"]; b2, _ = B.regler("Livres", URL, JETON, "search_all"); assert b2["champ"] == "query" and b2["nombre"] is None and B.regler("Livres", URL, JETON, "effacer")[0] is None
avec(outils="aucun"); panne(lambda: B.regler("Livres", URL, JETON), "aucun de ses outils")
# ce que rendent d'autres bases : texte nu, JSON dans du texte, métadonnées à part, rien
for r, attendu in (({"content": [{"type": "text", "text": "Un\uf0b7 \n bloc."}]}, [{"texte": "Un bloc."}]), ({"content": [{"type": "text", "text": '{"page_content": "P", "metadata": {"source": "S", "page": 3}}'}]}, [{"texte": "P", "source": "S", "page": "3"}]), ({"content": [{"type": "text", "text": '[{"text": "a"}, {"text": "b"}]'}]}, [{"texte": "a"}, {"texte": "b"}]),
                   ({"structuredContent": {"result": []}, "content": []}, []), ({"content": [{"type": "image", "data": "x"}]}, []), ({"structuredContent": {"n": 2, "results": [{"content": "z" * 9000}] * 30}}, [{"texte": "z" * B.LONG}] * B.RENDUS)): assert B.ranger(r) == attendu, r
# les pannes, en clair et sans rien répéter du serveur
avec(); panne(lambda: B.regler("Livres", URL, "mauvais"), "jeton est refusé"); panne(lambda: B.regler("Livres", URL, "a b"), "espaces"); panne(lambda: B.regler("", URL, JETON), "nom court"); panne(lambda: B.regler("L", "http://127.0.0.1:1/mcp", JETON), "ne répond pas")
for u in ("ftp://x/mcp", "http://u:p@127.0.0.1/mcp", "http://127.0.0.1:99999/mcp", URL + "?k=1", "http://é.fr/mcp"): panne(lambda: B.regler("L", u, JETON), "Adresse")
panne(lambda: B.regler("L", "http://8.8.8.8/mcp", JETON), "sort du réseau interne")
n = len(RECU); vrai = ia.dehors; ia.dehors = lambda u: "8.8.8.8"; panne(lambda: B.chercher(b, "Une phrase"), "rien n'est parti"); ia.dehors = vrai; assert len(RECU) == n      # l'adresse a changé de main depuis le réglage
avec(ailleurs=AUTRE); panne(lambda: B.chercher(b, "Une phrase"), "renvoie ailleurs"); assert len(RECU) == 1
for c, dit in ((403, "n'ouvre pas"), (404, "/mcp"), (429, "Trop de demandes"), (500, "en panne")): avec(code=c); panne(lambda: B.chercher(b, "Une phrase"), dit)
avec(code=400); panne(lambda: B.chercher(b, "Une phrase"), "version de MCP"); avec(rend={"isError": True, "content": [{"type": "text", "text": "detail " + JETON}]}); panne(lambda: B.chercher(b, "Une phrase"), "a échoué")
for brut, genre in ((b"<html>", "text/html"), (b"[1]", "application/json"), (b'{"jsonrpc":"2.0","id":1,"error":{"message":"detail"}}', "application/json"), (b"", "text/event-stream"), (b"data: pas du json\n\n", "text/event-stream"), (b"data: {}\n\n", "text/event-stream")): avec(brut=brut, genre=genre); panne(lambda: B.chercher(b, "Une phrase"), "")

# ---------- dans l'application
avec(); d, con = monde(); C, K = Client("a"), Client("i"); lit = lambda k, u: k.lire(u).get_data(as_text=True); secret = A.reglage("bases")
def regle(k=C, **f): r = k.poster("/parametres/bases", {"acte": "garder", "nom": "Livres de patho", "adresse": URL, "jeton": JETON} | f); return r.status_code, r.get_data(as_text=True)
journal = []; H = logging.Handler(); H.emit = lambda r: journal.append(r.getMessage()); logging.getLogger().addHandler(H); A.app.logger.addHandler(H)
assert regle(K)[0] == 403 and not secret.exists() and "Aucune base" in lit(K, "/p/1/livres") and "Dans les livres du service" not in lit(K, "/p/1/appuis")
s, h = regle(); assert s == 200 and "répond en" in h and "Traité A" in h and (secret.stat().st_mode & 0o777) == 0o600
assert regle(jeton="")[0] == 200 and json.loads(secret.read_text())[0]["jeton"] == JETON and "jeton est refusé" in regle(jeton="", adresse=AUTRE)[1] and json.loads(secret.read_text())[0]["url"] == URL      # vide : on garde l'actuel, sauf si l'adresse change
avec(outils="deux"); s, h = regle(nom="Seconde"); assert "plusieurs outils" in h and "search_all" in h and "effacer" not in h and len(json.loads(secret.read_text())) == 1; regle(nom="Seconde", outil="search_all"); assert len(json.loads(secret.read_text())) == 2; C.poster("/parametres/bases", acte="retirer", nom="Seconde"); assert [x["nom"] for x in json.loads(secret.read_text())] == ["Livres de patho"]
assert JETON not in lit(C, "/parametres") and JETON not in tout(con) and "Livres de patho" in lit(C, "/parametres") and "Livres de patho" not in lit(K, "/parametres")
# chercher depuis une citation : l'appel de référence et le Markdown ne partent pas, le passage est montré sans danger, rien n'est gardé
avec(); h = lit(K, "/p/1/appuis"); assert 'action="/p/1/livres"' in h; phrase = A.html.unescape(re.search(r'name="phrase" value="([^"]*)"', h)[1]); avant = tout(con)
h = K.poster("/p/1/livres", phrase=phrase).get_data(as_text=True); envoi = RECU[-1][0]["params"]["arguments"]["question"]; assert len(envoi) > 20 and not re.search(r"\[@|⟦|\*\*|  ", envoi), envoi
assert "Traité A, 3e éd." in h and "p. 8-12" in h and "<script>x" not in h and "javascript:" not in h and tout(con) == avant and not any(envoi[:30] in x for x in journal)
assert K.poster("/p/1/livres", phrase="court").status_code == 400
assert Client("l").poster("/p/1/livres", phrase=phrase).status_code == 403 and Client("x").poster("/p/1/livres", phrase=phrase).status_code == 404
avec(code=500); h = K.poster("/p/1/livres", phrase=phrase); assert h.status_code == 200 and "en panne" in h.get_data(as_text=True)
avec(rend={"structuredContent": {"passages": [{"texte": {"a": 1}}, 3, None]}}); assert "Aucun passage" in K.poster("/p/1/livres", phrase=phrase).get_data(as_text=True)
secret.write_text("{abîmé"); assert A.lire_bases() == [] and K.lire("/p/1/livres").status_code == C.lire("/parametres").status_code == 200
print("OK")
