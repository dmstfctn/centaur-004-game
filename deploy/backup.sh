#!/usr/bin/env bash
# Copy the database and every game's export off the server. Run on your own machine before a snapshot or
# delete, and after an event. Safe while the game runs (SQLite's online backup).
#
#   deploy/backup.sh HOST            # into backups/<time>/: game.db and export/game-<n>.json and .zip

set -euo pipefail
HOST=${1:?Usage: deploy/backup.sh HOST}
APP=centaur-consultation
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
cd "$(dirname "$0")/.."
mkdir -p backups

ssh "root@$HOST" bash -s <<EOF
set -euo pipefail
d=/var/lib/$APP/backup-$STAMP
sudo -u game mkdir -p \$d
sudo -u game sqlite3 /var/lib/$APP/game.db ".backup \$d/game.db"
cd /opt/$APP/app
sudo -u game GAME_DATABASE=/var/lib/$APP/game.db .venv/bin/python -m game.cli export --out \$d/export
EOF

ssh "root@$HOST" "tar -C /var/lib/$APP -cf - backup-$STAMP" | tar -xf - -C backups
mv "backups/backup-$STAMP" "backups/$STAMP"
echo "Backed up to backups/$STAMP (a copy stays on the server in /var/lib/$APP/backup-$STAMP):"
ls -l "backups/$STAMP" "backups/$STAMP/export"
