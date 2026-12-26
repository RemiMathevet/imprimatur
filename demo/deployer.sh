#!/bin/bash
# Démonstration publique et isolée : demo/deployer.sh utilisateur@serveur nom.public
# N'envoie que ce qui est committé. Le tunnel ou le proxy qui mène à 172.31.6.2:5103 se règle à part.
set -euo pipefail
S="$1"; HOTE="$2"; cd "$(dirname "$0")/.."
git archive --format=tar HEAD | ssh "$S" 'rm -rf ~/imprimatur-demo/image && mkdir -p ~/imprimatur-demo/image && tar -x -C ~/imprimatur-demo/image'
ssh "$S" bash -s "$HOTE" <<'FIN'
set -e
docker build -q -t imprimatur-demo -f ~/imprimatur-demo/image/demo/Dockerfile ~/imprimatur-demo/image
docker network inspect imprimatur-isole >/dev/null 2>&1 || docker network create --internal --subnet 172.31.6.0/29 imprimatur-isole
docker rm -f imprimatur-demo >/dev/null 2>&1 || true
# Cloison : ni internet ni réseau local, racine en lecture seule, aucun privilège, aucun dossier du serveur, disque en mémoire borné.
docker run -d --name imprimatur-demo --restart unless-stopped --network imprimatur-isole --ip 172.31.6.2 -e HOTE="$1" \
    --user 1000:1000 --read-only --tmpfs /tmp:size=300m --tmpfs /donnees:size=500m,uid=1000,mode=700 --cap-drop ALL --security-opt no-new-privileges --init \
    --memory 1500m --memory-swap 1500m --cpus 4 --pids-limit 300 imprimatur-demo
FIN
