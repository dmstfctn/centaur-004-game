#!/usr/bin/env bash
# Pre-event health check, run on your own machine: the service is up, HTTPS works, the settings and database
# are fine, and the OpenAI key works (one tiny call on gpt-4.1-mini). Then do a test run: see deploy/README.md.
#
#   deploy/check.sh HOST

set -euo pipefail
HOST=${1:?Usage: deploy/check.sh HOST}
APP=centaur-consultation

ssh "root@$HOST" bash -s <<EOF
set -euo pipefail
echo "service: \$(systemctl is-active $APP)   caddy: \$(systemctl is-active caddy)   firewall: \$(ufw status | head -n 1)"
echo "version: \$(cat /opt/$APP/app/REVISION 2>/dev/null || echo unknown)"
curl -fsS http://127.0.0.1:8000/health && echo
cd /opt/$APP/app
sudo -u game GAME_DATABASE=/var/lib/$APP/game.db GAME_ENV_FILE=/etc/$APP/env .venv/bin/python -m game.cli check
EOF

DOMAIN=$(ssh "root@$HOST" "sed -n 's/^DOMAIN=//p' /etc/$APP/env")
echo "HTTPS: $(curl -fsS "https://$DOMAIN/health" && echo " ok: https://$DOMAIN")"
