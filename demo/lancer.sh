#!/bin/sh
# Dans le conteneur : tout vit dans /donnees, un disque en mémoire. Redémarrer, c'est tout effacer.
set -e
mkdir -p /donnees/base; rm -f /prise/app.sock
exec python app.py --demo --db /donnees/base/demo.db --ecoute unix:///prise/app.sock --hote "$HOTE"
