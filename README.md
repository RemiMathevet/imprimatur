# Imprimatur

[![tests](https://github.com/RemiMathevet/imprimatur/actions/workflows/tests.yml/badge.svg)](https://github.com/RemiMathevet/imprimatur/actions/workflows/tests.yml)

Suivi de thèse et d'article pour un service : écrire, relire, tenir les délais, demander le permis d'imprimer, exporter.

**Essayer** : https://imprimatur-demo.pazuzu.uk, identifiant et mot de passe `soffoet`. Thèse fictive, une copie par visiteur, effacée chaque nuit.

- **Écriture** en Markdown, une page par partie, toutes les versions gardées, brouillon local si le réseau coupe.
- **Relecture** sur le modèle des PR : le directeur commente un paragraphe ou propose une correction, rend le tout en un seul mail ; l'interne accepte, traite ou refuse avec un motif. Une validation porte sur une version : elle tombe si le texte change.
- **Figures et tableaux** numérotés seuls, légendes dans le texte, images gardées en pleine résolution. **Planches** : plusieurs images en panneaux A, B, C, avec une barre d'échelle calculée pour chacune ; aucune n'est réduite, et la planche peut se refaire. Une image se **remplace** sans toucher au texte : clé, légende et numéro restent, l'ancienne va dans son historique.
- **Sigles** relevés dans le texte : jamais développé, développé trop tard ou deux fois.
- **Calendrier** à rebours depuis la fin de la phase 2, avec alertes et marge estimée.
- **Références** : import et synchronisation Zotero (lecture seule), contrôle de l'existence, des rétractations et des écarts chez Crossref. Avec un modèle local, la page « Ce que disent les articles cités » compare chaque phrase à l'article qu'elle cite (article entier s'il est en accès libre, sinon résumé) : autre sujet, ne le dit pas, pas vérifiable, soutient. Le passage montré est retrouvé mot pour mot dans l'article par le code, et une personne tranche.
- **Statistiques** : on choisit une question sur un jeu de données, l'outil propose le test et dit pourquoi, puis calcule. Du calcul classique, jamais une IA. Voir [Statistiques](#statistiques).
- **IA** : un modèle du service, ou extérieur si on le choisit (voir [IA](#ia)). Elle lit le guide de la faculté et propose délais et mise en forme, chaque règle avec sa phrase, vérifiée mot pour mot par le code. Une personne retient ou écarte ; l'usage est au journal. Elle n'écrit pas dans le manuscrit.
- **Permis d'imprimer** : le bouton s'ouvre quand toutes les conditions sont remplies.
- **Export** Word, PDF et HTML : couverture, jury, sommaire, table des figures, table des tableaux et liste des abréviations se font seuls, avec les vrais numéros de page ; ou un dossier Markdown, images et références, lisible par pandoc et par « Nouveau manuscrit ».
- **Partir d'un Word déjà commencé** : « Nouveau manuscrit » prend un `.docx`. Les titres de style « Titre 1 » donnent les parties. Les références viennent des champs Zotero ou Mendeley, dans le texte ou en notes de bas de page. Chaque légende rejoint sa figure ou son tableau, et « Figure 3 » dans le texte devient un renvoi. Une image rognée dans Word arrive rognée. Ce qui ne suit pas est listé dans « À faire », avec son texte.
- **Plan** : sur la page du manuscrit, chaque partie et chaque titre a son bouton « Modifier » : monter, descendre, renommer, ajouter dedans ou après ; un titre se décale aussi à gauche ou à droite, et passe dans la partie voisine. Il emporte tout ce qu'il couvre ; chaque texte touché devient une nouvelle version, et les commentaires suivent leur paragraphe à l'intérieur de la partie. Une partie ne se supprime que si rien n'y a jamais été écrit.
- **Écrire** : sur grand écran, le rendu s'affiche à côté du texte et suit la frappe. Un menu donne à chaque paragraphe son style (texte, titre, sous-titre, sous-sous-titre) ; le bouton « Plan » montre l'arbre des titres de la partie et mène à chacun. Cet arbre suit dans les exports : sommaire, styles de titre du Word, signets du PDF. Ce qui se tape est gardé tout seul en brouillon, sur le serveur et dans le navigateur : on le retrouve après une coupure, ou sur un autre appareil. Personne d'autre ne le voit et il n'entre pas dans les exports ; le bouton « Enregistrer la version » en fait une version, à faire relire.
- **Travailler ailleurs** : « Emporter » donne un zip avec un Word à modifier, le Markdown, les figures et les données traitées, jamais les brutes ni les nominatives. « Reprendre mon travail » lit le Word modifié (ou le zip), montre ce qui change partie par partie, puis enregistre ce qui est coché comme nouvelles versions. Un paragraphe non touché reste le même au caractère près ; une partie qui a changé entre-temps est signalée. Le suivi des modifications est appliqué, les commentaires Word sont montrés. **Ce n'est pas une compatibilité Word complète** : voir [Limites](#limites).
- **À voir** : une bulle prévient qui relit d'une demande, et qui écrit d'une relecture rendue, d'une réponse ou d'une version écrite par un autre. Vérifié chaque minute, page ouverte ; sur ordinateur, le navigateur peut prévenir hors de l'onglet.
- **Liens de lecture** : pour un cosignataire ou un juré sans compte, le manuscrit en une page, 7 à 90 jours, avec ou sans les lames. Le lien se coupe d'un geste. Qui l'a peut lire.
- **Menu Fichier** : nouveau manuscrit (vide, Markdown ou dossier exporté), archives, accès, envoi au service.
- **Menu Paramètres** : clair ou sombre d'un geste depuis toutes les pages, mode malvoyant (contraste maximal, texte agrandi, traits épais, liens soulignés ; fond noir ou fond blanc), taille du texte et largeur de la page, gardés par appareil ; trois thèmes pour le plaisir, un peu cachés ; pour l'administrateur, dossiers et adresses du service, comptes, et ce qui a été réglé au lancement.

## Envoyer au service

L'administrateur règle les destinations dans le menu Paramètres : un dossier du serveur (un partage réseau monté), ou une adresse `http://` ou `https://`, nom ou IP, qui accepte le dépôt WebDAV (`PUT`). Les dossiers permis se donnent au lancement : `--racine-export /srv/theses`.

## Données

Une fiche par jeu : brut ou traité, d'où il vient, taille, empreinte SHA-256, licence, jeu dont il est tiré, script. Quatre origines :

- **fichier déposé** (CSV, TSV, Excel, JSON, PNG, JPEG) : copie figée, téléchargeable, tableaux affichés ;
- **chemin sur le serveur** ou **adresse web, IP** : ouverts seulement si l'administrateur a déclaré le dossier ou l'adresse, sinon notés sans être ouverts. Une adresse s'écrit sans identifiant ni paramètre (rien après « ? ») : un jeton d'accès irait sinon dans le manifeste. « Vérifier » dit si le fichier a changé ;
- **nominatives** : seul le chemin sur la machine locale est noté, visible de l'auteur. Le fichier n'est jamais ouvert et le chemin ne sort dans aucun export.

**Corriger une case ou ajouter un cas se fait à l'écran** : la fiche d'un petit CSV, TSV ou Excel (6 000 cases au plus) s'ouvre en grille, où l'on tape, retire des lignes ou colle des cases copiées d'un tableur. Chaque enregistrement est une nouvelle copie figée ; l'ancienne reste dans l'historique de la fiche, avec qui, quand et pourquoi, et peut être reprise ou effacée. D'un classeur Excel, seules les cases changées sont touchées ; s'il contient des formules ou des cases fusionnées, il est à corriger dans le tableur. Les tableaux tapés dans le texte se modifient de la même façon, depuis « Figures ».

Un petit jeu devient un tableau du manuscrit ; si les données changent, le tableau est signalé et se refait d'un geste. L'export en archive porte un manifeste, et la page propose un brouillon de « Data availability ». Un fichier dont une colonne ressemble à un nom, une date de naissance, un numéro de dossier ou d'examen est refusé : c'est un garde-fou, pas une garantie.

## Statistiques

Cinq questions : décrire une population, comparer deux groupes, comparer deux mesures chez les mêmes patients, mesurer l'accord entre deux lecteurs, juger un test ou un score face à la vérité. Le résultat donne l'effet, son intervalle à 95 %, p, les effectifs et les données manquantes, avec une figure, un tableau et la phrase de « Matériel et méthodes ».

- **Une ligne, c'est un patient ?** La question est posée à chaque fois. Si un patient revient sur plusieurs lignes, elles sont résumées en une seule (description, comparaison), ou gardées (accord, diagnostic) : le chiffre porte alors sur les prélèvements, chacun comptant pour un, et l'intervalle est calculé par tirage de patients entiers.
- **Le critère principal se déclare d'abord**, daté. Tous les essais restent au journal, visible du directeur et des relecteurs, avec la probabilité d'avoir trouvé quelque chose par hasard.
- **Les chiffres sont reliés au texte** : `[@stat:3.effet]` affiche la valeur du calcul n° 3. Si les données changent, le manuscrit le signale ; « Refaire » met à jour les phrases, le tableau et la figure.
- Un jeu nominatif n'est jamais ouvert, donc jamais calculé.

Tests : t de Welch, Mann-Whitney avec Hodges-Lehmann, t apparié, Wilcoxon, chi², Fisher, McNemar, kappa simple ou pondéré, coefficient de corrélation intraclasse ICC(A,1), Bland-Altman, sensibilité, spécificité, valeurs prédictives, courbe ROC avec l'intervalle de DeLong.

## Lames, photos, radios

Relié à Ocularium, une visionneuse à part (pas encore publiée), Imprimatur lui sert de porte et de source : une seule connexion pour les deux, et « Voir dans Ocularium » sur chaque jeu qui contient des images, « Annoter l'image » sous chaque figure pour encadrer, flécher ou écrire dessus (l'original reste, les marques se reprennent ; un calcul ou une planche s'annote en copie). Rien n'est copié : la visionneuse demande à chaque page ce que le compte a le droit de voir. Une région qu'on y choisit revient en figure du manuscrit, avec ses µm par pixel et un lien vers sa place sur la lame ; elle se reprend de là, avec ses flèches et ses lettres, et la nouvelle prend la place de l'ancienne. Les données nominatives ne lui sont jamais transmises.

`--ocularium https://ocularium.exemple` crée la clé partagée, `liaison.key`, à côté de la base. Les deux services tournent sur la même machine.

## Comptes

Mot de passe et code TOTP. L'administrateur crée le compte et transmet un lien valable sept jours, une seule fois ; la personne choisit son mail et son mot de passe, règle son application et reçoit huit codes de secours. Les essais sont limités, et le restent après un redémarrage, un appareil est reconnu trente jours, couper un compte ferme ses sessions aussitôt. Un compte partagé n'a pas de code mais ne peut que lire. `--sans-totp` se contente du mot de passe pour tous : à garder pour un réseau fermé, celui d'un hôpital par exemple. Un compte ne voit que la thèse fictive tant qu'on ne l'ajoute pas à un manuscrit.

## Articles tenus ailleurs

`python synchro.py --db imprimatur.db publis.json` verse des manuscrits Markdown avec leurs références, figures, tableaux et liste de choses à faire, et se relance quand ils changent. Une partie retouchée dans Imprimatur n'est jamais écrasée. Le format est en tête du script.

## Installer

**Pour un service** : `docker compose up`, avec HTTPS, mails, sauvegarde de nuit et retour en arrière. La marche à suivre est dans [INSTALLER.md](INSTALLER.md).

**Pour essayer ou développer** :

    pip install -r requirements.txt        # plus LibreOffice (exports) et poppler-utils (lecture des PDF)
    python app.py --semer                  # crée la thèse fictive
    python app.py --admin "Prénom Nom"     # crée ton compte et affiche son lien d'activation
    python app.py                          # http://127.0.0.1:5103 ; --sans-totp : mot de passe seul ; servi par gunicorn, sous Linux ou macOS (Windows : WSL ou Docker)
    python test_imprimatur.py              # tout est fabriqué, rien ne sort ; --sans-soffice sans LibreOffice
    python test_stats.py                   # les statistiques, comparées à R ; test_stats.R refait les valeurs de R
    python test_sauvegarde.py              # copies coupées net, retour, mails par un serveur SMTP fabriqué
    python test_bases.py                   # livres du service, par un serveur MCP fabriqué
    ./test_installation.sh                 # suit INSTALLER.md avec Docker, puis efface tout
    python test_solidite.py                # droits, audit, tableaux, concurrence, interruption, Word, exports ; un nom pour une seule famille

`--auth-db auth.db`, facultatif : les administrateurs d'un autre site entrent avec leur mot de passe et leur TOTP, table `users(username, password, salt, role, active, totp_secret)`. Un administrateur peut jouer chaque rôle de la thèse fictive.
`--racine-donnees /srv/donnees` : dossier où l'administrateur peut ouvrir des lectures à l'onglet Données.
Le service écoute en local : mettre un proxy HTTPS devant.

### IA

Un administrateur branche un modèle dans « Paramètres », « IA » : une adresse au format OpenAI, un nom de modèle et, s'il en faut une, une clé. « Enregistrer et essayer » vérifie qu'il retrouve une phrase en tête d'un texte de 25 000 signes.

- **Un modèle du service** (Ollama, llama.cpp, vLLM) : rien ne sort. Il lui faut une fenêtre de 32 768 jetons ; Ollama en ouvre une plus petite sur une carte de moins de 24 Go, à régler avec `OLLAMA_CONTEXT_LENGTH=32768`. Un modèle de 3 milliards de paramètres s'est montré trop petit.
- **Un modèle extérieur** (Mistral, OpenRouter, OpenAI…) : en `https://` seulement. Il reçoit les consignes qu'on lui donne à lire dans l'onglet « IA ». Les phrases d'un manuscrit n'y partent que si la personne qui l'écrit l'autorise, pour ce manuscrit et pour ce fournisseur. Les données, les images et les comptes n'y partent jamais. Le journal de l'IA garde le nom du modèle et du fournisseur.
- **La clé** est dans `ia.json`, à côté de la base, lisible par le seul compte du service. Elle n'est ni dans la base, ni dans les exports, ne se relit pas à l'écran et ne suit pas si l'adresse change.

Le client a été essayé avec llama.cpp ; les services extérieurs, d'après leur documentation seulement. `--magos URL --modele NOM` branche au lancement une file de travaux maison (routes `/jobs`) ; le réglage de la page passe devant.

### Livres du service

Un service qui a déjà une base de livres ou d'articles interrogeable par MCP (Model Context Protocol) peut la relier dans « Paramètres », « Livres du service » : un nom, une adresse, un jeton. Depuis une citation, « Dans les livres du service » montre alors les passages les plus proches de la phrase, avec livre, chapitre et page. C'est utile pour les livres et les articles sans accès libre, que la lecture automatique ne peut pas vérifier.

- **Pas de verdict.** Ce sont d'autres sources que l'article cité ; un passage proche ne prouve rien à lui seul.
- **Pas de modèle au milieu.** Le code appelle un seul outil, celui qui cherche. Si la base en a plusieurs, l'administrateur choisit ; rien n'est deviné, certains outils écrivent.
- **Rien ne sort.** La base doit être sur le réseau interne. La phrase et les passages ne sont pas gardés, et les invités ne les voient pas. Le jeton est dans `bases.json`, à côté de la base.

Essayé avec le kit MCP officiel en Python (1.30 et 2.4) et une vraie base de livres d'anatomie pathologique. Il faut un serveur qui accepte les versions 2025 du protocole, en HTTP.

## Ce qui sort de la machine

Les DOI, vers Crossref et doi.org, et vers Europe PMC si l'on fait lire les articles (les articles libres sont alors demandés au NCBI) ; seul le DOI part, pas la phrase. Les demandes à l'API Zotero, si une bibliothèque est reliée. Les mails, vers le serveur SMTP que l'administrateur a réglé : titre de la partie, avis, résumé de la relecture et lien, jamais le texte du manuscrit. La lecture des adresses de données déclarées par l'administrateur, et les envois au service.

Ce qui est réglé comme interne (modèle, base de livres, adresse de données) n'est joint qu'à une adresse interne, jugée au moment même de la connexion.

Seulement si un administrateur branche un modèle d'IA extérieur : les consignes qu'on lui fait lire, et les phrases qui citent un article, avec l'accord de la personne qui écrit (voir [IA](#ia)). Rien d'autre.

Pas de données de patient ici : ni dans le texte, ni sur les images.

## Limites

**Word n'est repris qu'en partie.** Reviennent : titres, paragraphes, gras, italique, exposants, indices, listes, tableaux, images collées. Ne reviennent pas : notes de bas de page et de fin, équations, zones de texte, graphiques, objets incorporés, en-têtes, couleurs, soulignés, mise en page. La page le dit avant de déposer le fichier, puis liste ce que ce Word-là contient et qui ne sera pas repris, avec le texte de chaque note ou équation. Essayé avec des fichiers de LibreOffice et des fichiers fabriqués comme Word les écrit, pas encore avec Microsoft Word lui-même. Le manuscrit lui-même n'a ni notes de bas de page ni équations.

**Partir d'un Word** a été essayé sur trois vrais documents de Microsoft Word (thèse et mémoire avec Zotero, jusqu'à 85 Mo), sans perte de texte non signalée. Les références EndNote et celles de Word lui-même ne sont pas lues : leurs appels restent tels qu'affichés, sauf s'ils sont écrits [1] avec une bibliographie numérotée. Les flèches dessinées dans Word par-dessus une image ne suivent pas.

**La lecture des articles cités se trompe, dans les deux sens.** Elle montre où regarder et ne remplace pas la lecture. Mesure du 26/12/2026 avec Qwen4-35B sur SciFact, un banc public où des chercheurs ont jugé des affirmations face à un résumé, sur des couples jamais vus pendant le réglage : 95 verdicts justes sur 110 en anglais, 83 sur 96 avec les phrases traduites en français. En anglais, 2 citations fautives sur 60 passent pour bonnes et 3 bonnes sur 30 sont signalées à tort ; les 20 articles sans rapport sont tous repérés. Pas mesuré : les articles entiers, où le modèle peut manquer un passage. Sans DOI, rien n'est lu ; sans résumé ni article libre chez Europe PMC (livres, conférences d'informatique), le verdict est « pas vérifiable ».

**Les statistiques couvrent les cas simples.** Deux groupes, deux lecteurs, 20 000 lignes. Pas de survie, de régression, de modèle mixte, de comparaison de trois groupes ou plus, de calcul d'effectif ni de correction pour tests multiples : c'est le travail d'un biostatisticien. 65 valeurs sont comparées à celles de R 4.5 sur des données fabriquées ; les intervalles par tirage de patients ne le sont pas, ils sont seulement vérifiés par simulation. L'outil propose un test, il ne juge ni la question ni la qualité des données.

Les délais livrés viennent du guide de Besançon (2025) ; ils se changent dans la page. L'envoi des mails a été essayé avec un serveur SMTP fabriqué, pas encore avec celui d'un hôpital ; la connexion moderne de Microsoft 365 et de Google (OAuth) n'est pas là. Sans serveur réglé, `--mail-script` et `--mail-a` envoient tout à une seule adresse d'essai. Pas encore là : commentaires de l'IA sur le texte.

## Démonstration isolée

`demo/deployer.sh utilisateur@serveur nom.public` construit l'image et la lance sans internet ni réseau local, racine en lecture seule, données en mémoire. L'IA, Crossref, Zotero et les mails y sont coupés.

Pour montrer un vrai manuscrit sans le publier : `python demo/presenter.py manuscrit.md "Prénom Nom" demo-prive/base`, puis `demo/deployer.sh utilisateur@serveur nom.public demo-prive/base`. Il n'est visible que du compte « presentation », dont le mot de passe reste dans `demo-prive/mot_de_passe.txt`.

## Licence

Apache 2.0, voir [LICENSE](LICENSE). Les polices DM Sans et JetBrains Mono (`static/polices/`) sont sous licence OFL 1.1, jointe à côté d'elles.
