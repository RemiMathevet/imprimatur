#!/bin/bash
# Démonstration publique et isolée : demo/deployer.sh utilisateur@serveur nom.public
# N'envoie que ce qui est committé. Le tunnel ou le proxy se règle à part, vers la prise ~/imprimatur-demo/prise/app.sock.
set -euo pipefail
S="$1"; HOTE="$2"; cd "$(dirname "$0")/.."
git archive --format=tar HEAD | ssh "$S" 'rm -rf ~/imprimatur-demo/image && mkdir -p ~/imprimatur-demo/image && tar -x -C ~/imprimatur-demo/image'
ssh "$S" bash -s "$HOTE" <<'FIN'
set -e
docker build -q -t imprimatur-demo -f ~/imprimatur-demo/image/demo/Dockerfile ~/imprimatur-demo/image
mkdir -p ~/imprimatur-demo/prise
docker rm -f imprimatur-demo >/dev/null 2>&1 || true
# Cloison : aucun réseau (on y entre par un fichier-prise), racine en lecture seule, aucun privilège, données sur un disque en mémoire borné.
docker run -d --name imprimatur-demo --restart unless-stopped --network none -v ~/imprimatur-demo/prise:/prise -e HOTE="$1" \
    --user 1000:1000 --read-only --tmpfs /tmp:size=300m --tmpfs /donnees:size=500m,uid=1000,mode=700 --cap-drop ALL --security-opt no-new-privileges --init \
    --memory 1500m --memory-swap 1500m --cpus 4 --pids-limit 300 imprimatur-demo
FIN
