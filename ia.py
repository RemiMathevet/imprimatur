"""Lecture d'un guide du thésard et des articles cités par un modèle : celui du service (Magos, Ollama, llama.cpp…) ou, si l'administrateur le règle, un modèle extérieur au format OpenAI. Le modèle CITE ; le code vérifie la citation mot pour mot et calcule les jours ; un humain retient ou écarte."""
import http.client, ipaddress, json, re, socket, subprocess, tempfile, threading, time, unicodedata, urllib.error, urllib.parse, urllib.request

from donnees import SansDetour, ouvreur

INDICES = re.compile(r"semaine|jours?\b|mois\b|délai|avant la soutenance|police|interligne|marge|justifi|recto|taille|lignes maximum|mots.?cl[ée]s|pagination|vancouver", re.I)
NOMBRES = {k: i + 1 for i, k in enumerate("un deux trois quatre cinq six sept huit neuf dix".split())} | {"une": 1, "quinze": 15}
COURT = 2000                                    # au-delà, c'est un guide : on trie les paragraphes et on exige des citations plus longues
UNITES = {"jour": 1, "semaine": 7, "mois": 30}
CHAMPS = ("police", "taille", "interligne", "marge", "justifie", "pagination", "autre")
CONSIGNE = """Tu lis un extrait du guide du thésard d'une faculté de médecine. Relève seulement ce qui y est écrit.
« delais » : chaque chose à faire un certain nombre de jours, de semaines ou de mois AVANT LA SOUTENANCE. libelle = l'action, courte, sans le délai. avant_soutenance = false si le délai se compte depuis autre chose (inscription, impression, réservation).
« forme » : chaque consigne de mise en forme du manuscrit. champ = police, taille (en points), interligne, marge (en cm), justifie (valeur « oui »), pagination (valeur « arabe » ou « romain », selon les chiffres demandés), sinon « autre ». valeur = la valeur seule, avec un point décimal (« 2.5 »). Une consigne par champ : « Arial 11 » en donne deux, police et taille.
« citation » : la phrase du guide recopiée mot pour mot, sans rien changer ni couper au milieu. Rien trouvé : listes vides.
Réponds seulement par ce JSON : {"delais": [{"libelle": "", "avant_soutenance": true, "citation": ""}], "forme": [{"champ": "", "valeur": "", "libelle": "", "citation": ""}]}"""


def texte_pdf(octets, plafond=4 << 20):
    """Le texte d'un PDF, borné : une page citée mille fois en rendrait des centaines de Mo, tous gardés en mémoire."""
    with tempfile.TemporaryFile() as f:
        f.write(octets); f.seek(0)
        p = subprocess.Popen(["pdftotext", "-layout", "-", "-"], stdin=f, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL); garde = threading.Timer(60, p.kill); garde.start()
        try: o = p.stdout.read(plafond)
        except BaseException: p.kill(); raise
        finally: p.stdout.close()
        if len(o) >= plafond: p.kill()          # assez lu : le reste ne servirait pas
        p.wait(); garde.cancel()
    if p.returncode and len(o) < plafond: raise subprocess.CalledProcessError(p.returncode, "pdftotext")
    return o.decode("utf-8", "replace")


def plat(s): return re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", s).lower()).strip()


def jours(citation):
    """« 4 semaines » → 28. None si la citation ne porte pas un délai et un seul."""
    D = {int(NOMBRES.get(n.lower(), n)) * UNITES[u.lower()] for n, u in re.findall(r"\b(\d+|" + "|".join(NOMBRES) + r")\s+(jour|semaine|mois)", citation, re.I) if n.isdigit() or n.lower() in NOMBRES}
    return D.pop() if len(D) == 1 else None


def morceaux(texte, taille=7000):
    """Paragraphes utiles seulement, regroupés ; chaque paragraphe gardé vient avec le précédent, pour le contexte. Quelques lignes tapées à la main passent entières."""
    if len(texte) <= COURT: return [texte.strip()] if texte.strip() else []
    P = [re.sub(r"[ \t]+", " ", p).strip() for p in re.split(r"\n\s*\n", texte) if p.strip()]; P = [p for p in P if not re.search(r"\.{8}", p)]      # sans la table des matières
    garde = sorted({j for i, p in enumerate(P) if INDICES.search(p) for j in (i - 1, i) if j >= 0}); out = [""]
    for i in garde:
        if len(out[-1]) + len(P[i]) > taille: out.append("")
        out[-1] += P[i][:taille] + "\n\n"
    return [m for m in out if m.strip()]


class Panne(Exception):
    """Ce qui cloche avec le modèle, à montrer tel quel : ni clé, ni réponse brute du serveur."""


# Un modèle, partout ici : dict(genre « magos » ou « openai », url, modele, cle, hors), hors = le nom à montrer s'il reçoit le texte hors du réseau interne, None sinon.
def envoyer(consigne, texte, m): return (magos if m["genre"] == "magos" else compatible)(consigne, texte, m, m.get("attente", 600))


def magos(consigne, texte, m, attente):
    """Un travail dans la file de Magos ; « cas » = ne quitte jamais la machine."""
    def appel(chemin, corps=None):
        with ouvreur(True).open(urllib.request.Request(m["url"] + chemin, json.dumps(corps).encode() if corps else None, {"Content-Type": "application/json"}), timeout=attente + 20) as r:      # Magos est sur la machine : jamais par un proxy
            return json.loads(r.read(20 << 20))
    j = appel("/jobs", {"model": m["modele"], "system": consigne, "prompt": texte, "options": {"temperature": 0, "num_predict": 4000}, "timeout_s": attente, "keep_alive": "60s", "client_id": "imprimatur", "sensibilite": "cas"})
    r = appel(f"/jobs/{j['uuid']}/wait?timeout={attente}")
    if r["status"] != "done":
        raise RuntimeError("Magos : " + r["status"])
    return r["response"]


def dehors(url):
    """Le nom de l'hôte si une seule de ses adresses sort du réseau interne, None sinon."""
    h = urllib.parse.urlparse(url).hostname
    try: A = [ipaddress.ip_address(x[4][0].split("%")[0]) for x in socket.getaddrinfo(h, None)]
    except (OSError, ValueError): raise Panne(f"« {h} » ne mène nulle part : vérifie l'adresse.") from None
    return None if all(a.is_private or a.is_loopback for a in A) else h


REFUS = {401: "La clé est refusée.", 403: "La clé est refusée, ou ce modèle ne lui est pas ouvert.", 402: "Il n'y a plus de crédit.", 404: "Adresse ou modèle introuvable.", 400: "La demande est refusée : modèle inconnu, ou texte trop long pour lui.", 413: "Le texte est trop long pour ce modèle.", 422: "La demande est refusée : modèle inconnu, ou réglage qu'il n'accepte pas.", 429: "Trop de demandes, ou plus de crédit."}


def compatible(consigne, texte, m, attente):
    """Le format OpenAI, que parlent Ollama, llama.cpp, vLLM, Mistral, OpenRouter… Aucune redirection suivie : elle emporterait la clé et le texte."""
    if not m["hors"] and dehors(m["url"]): raise Panne("L'adresse du modèle ne mène plus au réseau interne : rien n'est parti. L'administrateur doit la régler à nouveau.")
    corps = {"model": m["modele"], "messages": [{"role": "system", "content": consigne}, {"role": "user", "content": texte}], "temperature": 0, "max_tokens": 8000}      # le plafond arrête un modèle qui raisonne en boucle
    entetes = {"Content-Type": "application/json", "User-Agent": "imprimatur/0.1"} | ({"Authorization": "Bearer " + m["cle"]} if m["cle"] else {})
    for tour in range(5):
        try:
            with ouvreur(not m["hors"]).open(urllib.request.Request(m["url"] + "/chat/completions", json.dumps(corps).encode(), entetes), timeout=attente) as r: d = json.loads(r.read(20 << 20)); break
        except urllib.error.HTTPError as e:
            if e.code in (400, 422) and "temperature" in corps: del corps["temperature"], corps["max_tokens"]; continue      # certains modèles d'OpenAI refusent l'un ou l'autre
            if e.code in (429, 503) and tour < 3 and attente >= 600: time.sleep(min(int(x) if (x := e.headers.get("Retry-After") or "").isdigit() else 5 * 2 ** tour, 60)); continue
            raise Panne(REFUS.get(e.code) or ("L'adresse renvoie ailleurs : donne l'adresse finale." if e.code < 400 else f"Le serveur du modèle est en panne ({e.code}).")) from None
        except ValueError: raise Panne("Ce serveur répond, mais pas au format OpenAI : l'adresse finit souvent par /v1.") from None
        except (OSError, http.client.HTTPException): raise Panne("Le serveur du modèle ne répond pas.") from None
    try: c = d["choices"][0]; t = c["message"]["content"]; t = "".join(x.get("text") or "" for x in t if isinstance(x, dict)) if isinstance(t, list) else t
    except (KeyError, IndexError, TypeError): raise Panne("Le modèle n'a rendu aucun texte.") from None
    if c.get("finish_reason") == "length": raise Panne("Le modèle s'est arrêté au milieu de sa réponse, souvent à force de raisonner : coupe son raisonnement, ou prends-en un qui répond directement.")
    if not isinstance(t, str) or not t.strip(): raise Panne("Le modèle n'a rendu aucun texte.")
    lus = u.get("prompt_tokens") if isinstance(u := d.get("usage"), dict) else None      # Ollama coupe sans le dire ce qui dépasse sa fenêtre ; un jeton fait moins de 6 signes. Un compte minuscule est celui d'un texte déjà en mémoire
    if isinstance(lus, int) and 1000 < lus and lus * 6 < len(consigne) + len(texte): raise Panne(f"Le modèle n'a lu qu'une partie du texte, {lus} jetons : {FENETRE}")
    return re.sub(r"(?s)^.*</think>", "", t)


FENETRE = "sa fenêtre est trop courte, il en faut 32 768. Avec Ollama : OLLAMA_CONTEXT_LENGTH=32768."


def regler(adresse, modele, cle, relais, avant=None):
    """Le réglage tapé par l'administrateur, vérifié. Une clé gardée ne part jamais vers une autre adresse que celle pour laquelle elle a été donnée."""
    url = re.sub(r"(/chat/completions)?/*$", "", adresse.strip())
    try: u = urllib.parse.urlparse(url); ici = (u.scheme, u.hostname, u.port)
    except ValueError: raise Panne("Adresse illisible.") from None
    if u.scheme not in ("http", "https") or not u.hostname or "@" in u.netloc or u.query or u.fragment or not url.isascii() or re.search(r"\s", url): raise Panne("Adresse à écrire comme https://api.exemple.org/v1, sans identifiant.")
    if not u.path: url += "/v1"
    if not modele or len(modele) > 120: raise Panne("Il manque le nom du modèle.")
    if not re.fullmatch(r"[\x21-\x7e]{0,500}", cle := cle.strip()): raise Panne("Cette clé contient des espaces ou des accents : recopie-la.")
    hors = dehors(url)
    if hors and u.scheme != "https": raise Panne("Une adresse extérieure doit commencer par https:// : sinon la clé et le texte circulent en clair.")
    a = urllib.parse.urlparse(avant["url"]) if avant and avant["genre"] == "openai" else None
    if not cle and a and (a.scheme, a.hostname, a.port) == ici: cle = avant["cle"]
    return dict(genre="openai", url=url, modele=modele, cle=cle, hors=hors or (f"{u.netloc}, qui transmet ailleurs" if relais else None))


def essayer(m):
    """(bon, ce qu'il faut en dire). Un article inventé, dont la phrase utile est tout au début : une fenêtre trop courte la perd."""
    source = "Dans cette série inventée, le poids moyen du placenta était de 471 grammes. " + " ".join(f"Le paragraphe {i} décrit la salle {i * 7}, où personne n'a rien mesuré." for i in range(1, 380)); t = time.time()
    try: v = juger("Le poids moyen du placenta était de 471 grammes ⟦ICI⟧.", "", source, m | {"attente": 80})
    except Panne as e: return False, str(e)
    except Exception as e: return False, f"Le modèle ne répond pas ({type(e).__name__})."
    dit = f"{time.time() - t:.1f} s".replace(".", ",")
    if v["verdict"] == "soutient": return True, f"Il répond en {dit} et retrouve la bonne phrase dans un texte de {len(source) // 1000} 000 signes."
    return False, f"Il répond en {dit}, mais n'a pas retrouvé une phrase écrite en tête d'un texte de {len(source) // 1000} 000 signes. Ce modèle est sans doute trop petit ; sinon, {FENETRE}"


def demander(extrait, m): return valide(envoyer(CONSIGNE, extrait, m))


def valide(t):
    """JSON du modèle, champs manquants ou de mauvais type écartés : rien de ce qu'il rend n'est supposé bien formé."""
    d = json.loads(t[t.index("{"):t.rindex("}") + 1]); s = lambda x, *k: isinstance(x, dict) and all(isinstance(x.get(i), str) for i in k)
    return {"delais": [x for x in d.get("delais") or [] if s(x, "libelle", "citation") and isinstance(x.get("avant_soutenance"), bool)],
            "forme": [x for x in d.get("forme") or [] if s(x, "champ", "valeur", "libelle", "citation") and x["champ"] in CHAMPS]}


def trier(brut, source):
    """Garde les règles dont la citation est dans le guide et dont la valeur est dans la citation. Rend (règles, nombre écarté)."""
    S, out, vues, ecartees = f" {plat(source)} ", [], set(), 0; mini = 8 if len(source) > COURT else 1
    for genre, X in (("délai", brut["delais"]), ("forme", brut["forme"])):
        for x in X:
            c = re.sub(r"\s+", " ", x["citation"]).strip(); champ = x.get("champ"); valeur = (x.get("valeur") or "").strip().replace(",", "."); j = jours(c) if genre == "délai" else None
            if genre == "délai" and not x["avant_soutenance"]: continue
            bon = len(plat(c)) > mini and f" {plat(c)} " in S and (j is not None if genre == "délai" else True)
            if bon and champ in ("taille", "interligne", "marge"):
                valeur = (re.findall(r"\d+(?:\.\d+)?", valeur) or [""])[0]; bon = bool(valeur) and float(valeur) in {float(n.replace(",", ".")) for n in re.findall(r"\d+(?:[.,]\d+)?", c)}
            if bon and champ == "police": bon = plat(valeur) != "" and f" {plat(valeur)} " in f" {plat(c)} "
            if bon and champ == "pagination": valeur = valeur.lower().rstrip("s"); bon = valeur in ("arabe", "romain") and valeur in plat(c)
            if not bon: ecartees += 1; continue
            k = (genre, j, plat(x["libelle"])) if genre == "délai" else (genre, champ, valeur if champ != "autre" else plat(c))
            if k not in vues:
                vues.add(k); out.append(dict(genre=genre, champ=champ, valeur=valeur, libelle=x["libelle"].strip()[:160], jours=j, citation=c))
    return out, ecartees


def lire_guide(texte, m, demander=demander):
    brut = {"delais": [], "forme": []}
    for x in morceaux(texte):
        r = demander(x, m); brut["delais"] += r["delais"]; brut["forme"] += r["forme"]
    return trier(brut, texte)


# --- l'article cité soutient-il la phrase ? Le modèle montre un passage, le code vérifie qu'il est bien dans l'article, une personne tranche
VERDICTS = ("hors sujet", "ne soutient pas", "non vérifiable", "soutient")      # dans l'ordre où les regarder
LU_MAX = 80000                                  # signes d'article donnés au modèle : environ 18 000 jetons, pour un contexte de 32 768
CONSIGNE_APPUI = """Tu contrôles une citation dans un manuscrit scientifique : l'article cité soutient-il ce que la phrase lui fait dire ? Tu juges seulement d'après le TEXTE LU (résumé ou article entier), jamais d'après ce que tu sais par ailleurs. Le manuscrit et l'article peuvent être dans deux langues différentes.
Dans la phrase, ⟦ICI⟧ marque la citation à juger et ⟦autre⟧ les autres articles : ne juge que ce que ⟦ICI⟧ doit appuyer.
« passage » : la phrase du texte lu qui parle le plus directement de cette affirmation, recopiée mot pour mot dans sa langue, sans rien couper ni changer. Vide si le texte lu n'en parle pas.
« raison » : une phrase courte, en français.
« verdict » :
- « soutient » : le passage dit la même chose que la phrase, même avec d'autres mots.
- « ne soutient pas » : le passage est incompatible avec la phrase : sens inverse, autre chiffre pour la même mesure, absence de l'effet annoncé.
- « non vérifiable » : l'article est dans le sujet, mais le texte lu ne dit rien de ce point précis. Si ta raison est « le texte ne mentionne pas » ou « ne précise pas », c'est ce verdict, jamais « ne soutient pas ».
- « hors sujet » : l'article traite d'un tout autre sujet, sans rapport avec la phrase : sans doute une erreur de référence.
Réponds seulement par ce JSON : {"passage": "", "raison": "", "verdict": ""}"""


NOMBRE = r"\d+(?:[ \u202f\xa0]\d{3}\b)*(?:[.,]\d+)*"
def ecritures(x): x = re.sub(r"\s", "", x); return {re.sub(r"[.,]", "", x), x.replace(",", ".")}      # 1 234 = 1,234 = 1234 ; 0,05 = 0.05
def couvert(phrase):
    """Le morceau de phrase que ⟦ICI⟧ appuie : tout, si elle est seule ; sinon ce qui la précède depuis la citation d'avant."""
    if "⟦autre⟧" not in phrase: return phrase
    return next((m for m in reversed(re.split(r"⟦autre⟧", phrase.split("⟦ICI⟧")[0])) if re.search(r"\w", m)), "")


def nombres_absents(phrase, source):
    """Nombres de la phrase que l'article lu n'écrit nulle part. « p53 » ou « IL-6 » n'en sont pas."""
    S = set().union(*(ecritures(x) for m in (NOMBRE, r"\d+(?:[.,]\d+)?") for x in re.findall(m, source)))
    return [x for x in re.findall(r"(?<![\w.,-])" + NOMBRE + r"(?![\w-])", phrase) if not ecritures(x) & S]


def juger(phrase, contexte, source, m, envoyer=envoyer):
    """dict(verdict, passage, raison). Sans passage retrouvé mot pour mot dans l'article, le verdict est « non vérifiable », quoi que dise le modèle."""
    source = source[:LU_MAX]; r = envoyer(CONSIGNE_APPUI, f"TEXTE LU :\n{source}\n\nCE QUI PRÉCÈDE LA PHRASE :\n{contexte or '(rien)'}\n\nPHRASE :\n{phrase}", m)      # l'article d'abord : relu une fois pour toutes ses phrases
    try: d = json.loads(r[r.index("{"):r.rindex("}") + 1]); v, p, dit = (re.sub(r"\s+", " ", d[k]).strip() for k in ("verdict", "passage", "raison"))
    except (ValueError, KeyError, TypeError): return dict(verdict="non vérifiable", passage="", raison="Réponse du modèle illisible.")
    if v not in VERDICTS: return dict(verdict="non vérifiable", passage="", raison="Réponse du modèle illisible.")
    vrai = len(plat(p).split()) >= 4 and f" {plat(p)} " in f" {plat(source)} "
    if v in ("soutient", "ne soutient pas") and not vrai: return dict(verdict="non vérifiable", passage="", raison="Le modèle n'a pas montré de passage exact de l'article.")
    if v == "soutient" and (N := nombres_absents(couvert(phrase), source)): v, dit = "non vérifiable", f"Nombre absent du texte lu : {', '.join(N)}. {dit}"
    return dict(verdict=v, passage=p[:900] if vrai else "", raison=dit[:400])
