"""Lecture d'un guide du thésard par un modèle local (API compatible OpenAI). Le modèle CITE ; le code vérifie la citation mot pour mot et calcule les jours ; un humain retient ou écarte."""
import json, re, subprocess, unicodedata, urllib.request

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


def texte_pdf(octets):
    return subprocess.run(["pdftotext", "-layout", "-", "-"], input=octets, capture_output=True, check=True, timeout=60).stdout.decode("utf-8", "replace")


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


def demander(extrait, url, modele):
    """Un travail dans la file de Magos ; « cas » = ne quitte jamais la machine."""
    def appel(chemin, corps=None):
        with urllib.request.urlopen(urllib.request.Request(url + chemin, json.dumps(corps).encode() if corps else None, {"Content-Type": "application/json"}), timeout=620) as r:
            return json.load(r)
    j = appel("/jobs", {"model": modele, "system": CONSIGNE, "prompt": extrait, "options": {"temperature": 0, "num_predict": 4000}, "timeout_s": 600, "keep_alive": "60s", "client_id": "imprimatur", "sensibilite": "cas"})
    r = appel(f"/jobs/{j['uuid']}/wait?timeout=600")
    if r["status"] != "done":
        raise RuntimeError("Magos : " + r["status"])
    return valide(r["response"])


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


def lire_guide(texte, url, modele, demander=demander):
    brut = {"delais": [], "forme": []}
    for m in morceaux(texte):
        r = demander(m, url, modele); brut["delais"] += r["delais"]; brut["forme"] += r["forme"]
    return trier(brut, texte)
