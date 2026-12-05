#!/usr/bin/env bash
# Install the committed code on the server and restart the game. Run on your own machine (Git Bash on Windows).
#
#   deploy/deploy.sh HOST            # code update: copy, uv sync, restart
#   deploy/deploy.sh HOST --setup    # first time: also run setup.sh on the server (asks for the domain and secrets)
#
# HOST is the server's IP or domain; you log in as root with your SSH key. Sends `git archive HEAD`, so only
# committed files go (never .env or var/). Restarting interrupts a run in progress: don't deploy mid-game.

set -euo pipefail
HOST=${1:?Usage: deploy/deploy.sh HOST [--setup]}
SETUP=${2:-}
APP=centaur-consultation
cd "$(dirname "$0")/.."

[ -z "$(git status --porcelain)" ] || echo "Note: uncommitted changes aren't deployed (only HEAD, $(git rev-parse --short HEAD))."

echo "Copying $(git rev-parse --short HEAD) to $HOST"
git archive --format=tar HEAD | ssh "root@$HOST" "rm -rf /opt/$APP/app.new && mkdir -p /opt/$APP/app.new && tar -x -C /opt/$APP/app.new"

if [ "$SETUP" = "--setup" ]; then
  ssh -t "root@$HOST" "bash /opt/$APP/app.new/deploy/setup.sh"
fi

ssh "root@$HOST" bash -s <<EOF
set -euo pipefail
cd /opt/$APP
id game >/dev/null 2>&1 || { echo "Run with --setup first"; exit 1; }
echo "$(git rev-parse HEAD)" > app.new/REVISION
chown -R game:game app.new
sudo -u game -H bash -c 'cd app.new && uv sync --locked --no-dev --quiet'
rm -rf app.old
[ -d app ] && mv app app.old
mv app.new app
systemctl restart $APP
for i in \$(seq 30); do
  curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1 && { echo "Running $(git rev-parse --short HEAD)"; exit 0; }
  sleep 1
done
echo "The game didn't come up; see: journalctl -u $APP -n 50"
exit 1
EOF
echo "Deployed. The previous version is in /opt/$APP/app.old (to roll back: mv app app.bad && mv app.old app, then restart)."
