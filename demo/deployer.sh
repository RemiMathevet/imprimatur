#!/bin/bash
# Démonstration publique et isolée : demo/deployer.sh utilisateur@serveur nom.public [dossier_prive]
# dossier_prive : préparé par demo/presenter.py. Il voyage à part, hors de l'image, et reste en place aux déploiements suivants.
# OCULARIUM=https://… IMAGES=/chemin/sur/le/serveur devant la commande : la visionneuse de démonstration et les images publiques qu'elle montre.
# N'envoie que ce qui est committé. Le tunnel ou le proxy se règle à part, vers la prise ~/imprimatur-demo/prise/app.sock.
set -euo pipefail
S="$1"; HOTE="$2"; cd "$(dirname "$0")/.."
git archive --format=tar HEAD | ssh "$S" 'rm -rf ~/imprimatur-demo/image && mkdir -p ~/imprimatur-demo/image && tar -x -C ~/imprimatur-demo/image'
if [ -n "${3:-}" ]; then tar -c -C "$3" . | ssh "$S" 'umask 077; rm -rf ~/imprimatur-demo/prive && mkdir -p ~/imprimatur-demo/prive && tar -x -C ~/imprimatur-demo/prive'; fi
ssh "$S" bash -s "$HOTE" "${OCULARIUM:-}" "${IMAGES:-}" <<'FIN'
set -e
docker build -q -t imprimatur-demo -f ~/imprimatur-demo/image/demo/Dockerfile ~/imprimatur-demo/image
mkdir -p ~/imprimatur-demo/prise ~/imprimatur-demo/prive
docker rm -f imprimatur-demo >/dev/null 2>&1 || true
# Cloison : aucun réseau (on y entre par un fichier-prise), racine en lecture seule, aucun privilège, données sur un disque en mémoire borné.
docker run -d --name imprimatur-demo --restart unless-stopped --network none -v ~/imprimatur-demo/prise:/prise -v ~/imprimatur-demo/prive:/prive:ro -e HOTE="$1" -e OCULARIUM="$2" ${3:+-v "$3:/images:ro"} \
    --user 1000:1000 --read-only --tmpfs /tmp:size=300m --tmpfs /donnees:size=500m,uid=1000,mode=700 --cap-drop ALL --security-opt no-new-privileges --init \
    --memory 1500m --memory-swap 1500m --cpus 4 --pids-limit 300 imprimatur-demo
FIN
