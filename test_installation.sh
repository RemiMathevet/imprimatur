#!/bin/bash
# Suit INSTALLER.md pour de vrai, sur des ports à part, puis efface tout : HTTPS, premier compte, sauvegarde, perte des données, retour.
set -euo pipefail
cd "$(dirname "$0")"; T=$(mktemp -d -p "$HOME");      # sous le dossier personnel : le Docker du magasin snap ne voit pas /tmp
mkdir -m 777 "$T/svg"; P="imprimatur-essai-$$"; H=essai.localhost
printf 'HOTE=%s\nSAUVEGARDE=%s/svg\nPORT_HTTP=%s\nPORT_HTTPS=%s\nOPTIONS=--sans-totp\n' $H "$T" "${1:-18080}" "${2:-18443}" > "$T/env"
dc() { docker compose -p "$P" --env-file "$T/env" "$@"; }
couper() { for s in "$@"; do c=$(dc ps -q "$s"); [ -z "$c" ] || docker stop -t 10 "$c" >/dev/null 2>&1 || { docker update --restart no "$c" >/dev/null; docker exec "$c" sh -c "kill 1"; docker wait "$c" >/dev/null; }; done; }      # le Docker du magasin snap n'arrête pas toujours ses conteneurs
fin() { r=$?; [ $r = 0 ] || dc logs --tail 40 imprimatur || true; couper imprimatur https || true; dc down -v --timeout 5 >/dev/null 2>&1 || true; docker run --rm -v "$T:/t" --entrypoint rm imprimatur -rf /t/svg/base /t/svg/figures /t/svg/donnees /t/svg/etat.json /t/svg/.verrou || true; rm -rf "$T"; exit $r; }
trap fin EXIT
dit() { echo "ok   $*"; }; page() { curl -sS --cacert "$T/racine.crt" --connect-to "$H:443:127.0.0.1:${PORT}" --max-time 20 "$@"; }
PORT="${2:-18443}"
contient() { page -o "$T/page" "${@:2}"; grep -aq "$1" "$T/page" || { echo "« $1 » absent de ${*: -1}"; return 1; }; }      # par un fichier : « curl | grep -q » échoue selon le moment sous pipefail

dc up -d --build --wait --wait-timeout 180 2>&1 | tail -3
for i in $(seq 20); do dc cp https:/data/caddy/pki/authorities/local/root.crt "$T/racine.crt" >/dev/null 2>&1 && break; sleep 1; done
for i in $(seq 20); do page -o /dev/null "https://$H/connexion" 2>/dev/null && break; sleep 1; done
contient Imprimatur "https://$H/connexion"; dit "page de connexion en HTTPS, certificat vérifié"
[ "$(curl -s -o /dev/null -w '%{http_code}' -H "Host: $H" "http://127.0.0.1:${1:-18080}/")" = 308 ]; dit "HTTP renvoie vers HTTPS"

lien=$(dc exec -T imprimatur python app.py --admin "Prénom Nom" 2>&1 | grep -o 'https://[^ ]*'); [ "${lien#https://$H/invitation/}" != "$lien" ]; dit "lien du premier compte"
O="Origin: https://$H"; page -c "$T/c" "$lien" >/dev/null
page -b "$T/c" -c "$T/c" -H "$O" -o /dev/null --data-urlencode "mail=admin@exemple.fr" --data-urlencode "mdp=une phrase de passe assez longue" --data-urlencode "encore=une phrase de passe assez longue" "$lien"
page -b "$T/c" -c "$T/c" -H "$O" -o /dev/null -D "$T/tetes" --data-urlencode "identifiant=admin@exemple.fr" --data-urlencode "mdp=une phrase de passe assez longue" "https://$H/connexion"
grep -qi 'set-cookie:.*secure' "$T/tetes"; contient "Dernière copie réussie" -b "$T/c" "https://$H/parametres"; dit "connexion, cookie Secure, première sauvegarde déjà faite"

url=$(page -b "$T/c" -H "$O" -o /dev/null -w '%{redirect_url}' -d genre=article -d langue=fr -d role=interne --data-urlencode "titre=Un manuscrit à retrouver" --data-urlencode "nom=Prénom Nom" "https://$H/nouveau"); contient "à retrouver" -b "$T/c" "$url"
page -b "$T/c" -H "$O" -o /dev/null -d x=1 "https://$H/parametres/sauvegarde"; dc exec -T imprimatur python sauvegarde.py verifier /sauvegarde | tee "$T/v"; grep -q "Manuscrits : 1" "$T/v"
contient "^%PDF" -b "$T/c" "$url/export.pdf"; dit "manuscrit créé, PDF exporté, copie vérifiée"

couper imprimatur; dc rm -f imprimatur >/dev/null 2>&1; docker volume rm "${P}_donnees" >/dev/null; dit "données effacées"
dc run --rm -T imprimatur python sauvegarde.py revenir /sauvegarde /donnees/imprimatur.db; dc up -d --wait --wait-timeout 120 >/dev/null 2>&1
page -c "$T/c2" -H "$O" -o /dev/null --data-urlencode "identifiant=admin@exemple.fr" --data-urlencode "mdp=une phrase de passe assez longue" "https://$H/connexion"
contient "à retrouver" -b "$T/c2" "$url"; dit "tout est revenu, avec le même mot de passe"
echo OK
