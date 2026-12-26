#!/bin/sh
# Dans le conteneur : tout vit dans /donnees, un disque en mémoire. Redémarrer, c'est tout effacer.
set -e
mkdir -p /donnees/base; rm -f /prise/app.sock
python - <<'P'
import hashlib, secrets, sqlite3
sel = secrets.token_hex(8); c = sqlite3.connect("/donnees/auth.db")
c.execute("CREATE TABLE IF NOT EXISTS users(username, password, salt, role, active)"); c.execute("DELETE FROM users")
c.execute("INSERT INTO users VALUES('soffoet',?,?,'admin',1)", (hashlib.sha256((sel + "soffoet").encode()).hexdigest(), sel)); c.commit()
P
exec python app.py --demo --db /donnees/base/demo.db --auth-db /donnees/auth.db --ecoute unix:///prise/app.sock --hote "$HOTE"
