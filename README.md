# Imprimatur

Suivi de thèse et de manuscrit pour un service : écrire, relire, tenir les délais, demander le permis d'imprimer.
**Maquette** : une seule thèse, fictive.

- **Écriture** en Markdown, une page par partie, toutes les versions gardées, brouillon local si le réseau coupe.
- **Relecture** sur le modèle des PR : le directeur commente un paragraphe ou propose une correction, rend le tout en un seul mail ; l'interne accepte, traite ou refuse avec un motif. Une validation porte sur une version : elle tombe si le texte change.
- **Figures et tableaux** numérotés seuls, légendes dans le texte, images gardées en pleine résolution.
- **Calendrier** à rebours depuis la fin de la phase 2, avec alertes et marge estimée.
- **Références** : import et synchronisation Zotero (lecture seule), contrôle de l'existence, des rétractations et des écarts chez Crossref. Le contrôle ne dit pas si l'article soutient la phrase.
- **IA locale** : elle lit le guide de la faculté et propose délais et mise en forme, chaque règle avec sa phrase, vérifiée mot pour mot par le code. Une personne retient ou écarte ; l'usage est au journal. Elle n'écrit pas dans le manuscrit.
- **Permis d'imprimer** : le bouton s'ouvre quand toutes les conditions sont remplies.
- **Export** Word et PDF (couverture sans numéro, page 1 sur un recto) ou dossier Markdown, images et références, lisible par pandoc.

## Lancer

    pip install -r requirements.txt        # plus LibreOffice (exports) et poppler-utils (lecture des PDF)
    python app.py --semer                  # crée la thèse fictive
    python app.py --auth-db auth.db        # http://127.0.0.1:5103
    python test_imprimatur.py              # tout est fabriqué, rien ne sort ; --sans-soffice sans LibreOffice

`auth.db` : table `users(username, password, salt, role, active)`, mot de passe en argon2 ou SHA-256 salé. Un compte `admin` peut jouer chaque rôle de la thèse fictive.
Le service écoute en local : mettre un proxy HTTPS devant.
L'IA passe par la file de travaux Magos (`--magos URL --modele NOM`, routes `/jobs`), un serveur maison devant llama.cpp. Pour un autre serveur, `ia.demander` est la seule fonction à changer.

## Ce qui sort de la machine

Les DOI, vers Crossref et doi.org. Les demandes à l'API Zotero, si une bibliothèque est reliée. Les mails, si un script d'envoi est donné. Rien d'autre.
Pas de données de patient ici : ni dans le texte, ni sur les images.

## Limites

Les délais livrés viennent du guide de Besançon (2025) ; ils se changent dans la page. Pas encore là : création des comptes et des projets, sommaire automatique, assemblage de panels, commentaires de l'IA sur le texte.

## Licence

Apache 2.0, voir [LICENSE](LICENSE).
