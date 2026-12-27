# Installer Imprimatur dans un service

Un serveur, une commande, trois réglages. `./test_installation.sh` suit cette page pour de vrai sur des ports à part, puis efface tout.

## Ce qu'il faut

- Une machine Linux allumée en permanence : 4 Go de mémoire, 5 Go de disque pour le logiciel, le reste pour les figures et les données.
- [Docker](https://docs.docker.com/engine/install/) 25 ou plus, avec Compose, par le dépôt officiel. Le paquet snap d'Ubuntu peut marcher, mais il ne voit que les dossiers personnels et refuse parfois d'arrêter ses conteneurs.
- Un nom qui mène à cette machine, par exemple `theses.mon-chu.fr`, à demander à l'informatique.
- Un dossier de sauvegarde, sur un autre disque ou un partage réseau.

Internet sert à construire l'image, puis à vérifier les DOI et à lire les articles libres. Sans lui, le reste marche. Machine sans internet : construire ailleurs, `docker save imprimatur caddy:2-alpine | gzip > images.tgz`, puis `docker load < images.tgz` ici et `--no-build` à la place de `--build`.

## Installer

    git clone https://github.com/RemiMathevet/imprimatur && cd imprimatur
    cp .env.exemple .env && mkdir -p certificats  # puis remplir HOTE, SAUVEGARDE et TLS
    sudo mkdir -p /mnt/sauvegarde/imprimatur && sudo chown 1000:1000 /mnt/sauvegarde/imprimatur
    docker compose up -d --build --wait
    docker compose exec imprimatur python app.py --admin "Prénom Nom"

La dernière commande affiche un lien, valable sept jours et une seule fois : la première personne y choisit son mail et son mot de passe. Elle crée les autres comptes dans « Paramètres », « Comptes », et transmet à chaque personne son lien.

**Le certificat**, dans `.env` : `internal` pour commencer. Le navigateur avertit tant que l'autorité fabriquée ici n'est pas installée sur les postes ; elle se copie avec `docker compose cp https:/data/caddy/pki/authorities/local/root.crt .`. Avec un certificat de l'informatique, déposer les deux fichiers dans `certificats/` et indiquer leurs noms.

## Régler, dans « Paramètres »

- **Mails** : le serveur SMTP du service, son port, une adresse d'expédition. Un essai part aussitôt. Chaque personne reçoit alors ses mails à l'adresse de son compte, dix par jour au plus. Sans serveur, ils s'écrivent dans la page et ne partent pas.
- **Sauvegarde** : rien à faire, seulement à regarder. La page d'accueil prévient l'administrateur si la dernière copie a plus de deux jours ou a échoué.
- **IA** et **Livres du service**, facultatifs : voir le [README](README.md#ia). Dans Docker, `127.0.0.1` désigne le conteneur : pour un service de la même machine, écrire `http://host.docker.internal:PORT/…`, et le faire écouter aussi sur le réseau de Docker.

## Sauvegarde et retour en arrière

Chaque nuit après 2 h 30, la base, les figures et les données déposées sont copiées dans `SAUVEGARDE`. Les 14 dernières copies de la base restent, puis une par mois pendant un an. Un fichier n'est copié qu'une fois. Ces copies contiennent les manuscrits et les comptes, en clair : le dossier doit rester fermé.

    docker compose exec imprimatur python sauvegarde.py verifier /sauvegarde      # relit la dernière copie et chaque fichier

Revenir à la dernière copie, ou à une autre en ajoutant son nom (`2026-12-26_02h30`) :

    docker compose stop imprimatur
    docker compose run --rm imprimatur python sauvegarde.py revenir /sauvegarde /donnees/imprimatur.db
    docker compose start imprimatur

La base remplacée est gardée à côté, sous le nom `imprimatur_avant_retour_….db`. Sur une machine neuve : installer, puis ces trois commandes. Les mots de passe des personnes reviennent avec la base ; chacun se reconnecte. La clé d'IA, les jetons des bases de livres et le mot de passe des mails n'y sont pas : à redonner.

## Mettre à jour

« Copier maintenant » dans « Paramètres », puis :

    git pull && docker compose up -d --build --wait

La base se met à jour seule. Une version plus ancienne ne relit pas une base mise à jour : pour reculer, reprendre l'ancienne version du logiciel et la copie faite avant.

## Sans Docker

Python 3.12, LibreOffice Writer et poppler-utils, puis `pip install -r requirements.txt`, sous un compte qui ne sert qu'à cela :

    [Service]
    User=imprimatur
    UMask=0077
    KillMode=mixed
    Restart=on-failure
    ExecStart=/srv/imprimatur/venv/bin/python /srv/imprimatur/app.py --db /srv/imprimatur/donnees/imprimatur.db --hote theses.mon-chu.fr --derriere-proxy --sauvegarde /mnt/sauvegarde/imprimatur

Le service écoute sur `127.0.0.1:5103` ; mettre devant un proxy HTTPS qui transmet `Host` et `X-Forwarded-For`.

## Exploitation

**Un seul processus.** Le service sert cent connexions à la fois dans un seul processus : ses files d'attente et sa copie de nuit y vivent. Ne pas en lancer un second sur la même base.

**Ce qu'il y a sur le disque**, à côté de la base (`/donnees` dans Docker), lisible du seul compte du service :

| Fichier | Ce qu'il porte | Dans la sauvegarde |
|---|---|---|
| `imprimatur.db` | manuscrits, versions, commentaires, comptes, journal de l'IA, mails | oui |
| `figures/`, `donnees/` | images et données déposées | oui |
| `secret.key` | la clé qui signe les sessions et les appareils reconnus | non |
| `liaison.key` | la clé partagée avec Ocularium, s'il est relié | non |
| `ia.json`, `courrier.json`, `bases.json` | clé d'IA, mot de passe des mails, jetons des bases de livres | non |
| `porte.db` | essais de connexion ratés du dernier quart d'heure, dernier code servi à chaque compte | non |

`porte.db` garde ces deux protections d'un redémarrage à l'autre. Service arrêté, il peut être effacé sans rien perdre d'autre.

**Changer une clé.** `secret.key`, après un doute ou le départ de qui administrait la machine : la supprimer et relancer. Une clé neuve est créée, toutes les sessions se ferment, chacun se reconnecte avec son code ; rien d'autre ne change.

    docker compose exec imprimatur rm /donnees/secret.key && docker compose restart imprimatur

`liaison.key` : de même, puis relancer aussi Ocularium. La clé d'IA, le mot de passe des mails et les jetons des livres se remplacent dans « Paramètres ». Mot de passe ou téléphone perdu : « Paramètres », « Comptes », « Tout réinitialiser » donne à la personne un nouveau lien ; quand elle s'en sert, son mot de passe et son code changent et ses anciennes sessions se ferment. Pour fermer tout de suite, couper le compte.

**Journaux.** Les accès et les erreurs vont sur la sortie du service : `docker compose logs imprimatur`, ou `journalctl -u imprimatur` sans Docker. Les liens de lecture y sont masqués. Le service ne les efface pas : leur durée se règle dans Docker ou journald.

**Ce qui est gardé.** Une session dure sept jours, un appareil reste reconnu trente jours, un essai raté compte un quart d'heure, un lien de lecture vaut de 7 à 90 jours. Les copies de sauvegarde : quatorze jours, puis une par mois pendant un an. Une donnée ou une image remplacée reste dans l'historique de sa fiche jusqu'à ce qu'on l'y efface. Le dossier de sauvegarde, lui, garde sans limite chaque image et chaque donnée qu'il a copiées : un fichier à faire disparaître est aussi à effacer dans ses dossiers `figures/` et `donnees/`. Le reste, versions du texte, commentaires, journal de l'IA et mails, n'est jamais effacé par le service : c'est au service hospitalier de dire combien de temps il le garde.

## Avant d'ouvrir

Pas de données de patient dans les manuscrits, les figures ou les données déposées. Les comptes portent des noms et des mails professionnels : prévenir le délégué à la protection des données. La liste de [ce qui sort de la machine](README.md#ce-qui-sort-de-la-machine) est dans le README.
