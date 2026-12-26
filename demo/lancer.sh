#!/bin/sh
# Dans le conteneur : tout vit dans /donnees, un disque en mémoire. Redémarrer, c'est tout effacer.
set -e
mkdir -p /donnees/base; rm -f /prise/app.sock
if [ -f /prive/demo.db ]; then set -- --demo-prive /prive; fi
# La visionneuse tourne à côté, sans réseau elle non plus : elle passe par la même prise, avec la clé partagée, et lit /images comme ici.
if [ -n "$OCULARIUM" ]; then
    [ -s /prise/liaison.key ] || (umask 077; python -c "import secrets; print(secrets.token_hex(32), end='')" > /prise/liaison.key)
    ln -sf /prise/liaison.key /donnees/base/liaison.key; set -- --ocularium "$OCULARIUM" --racine-donnees /images "$@"
fi
exec python app.py --demo --db /donnees/base/demo.db --ecoute unix:///prise/app.sock --hote "$HOTE" "$@"
