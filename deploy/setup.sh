#!/usr/bin/env bash
# One-time server setup, run as root on a fresh Ubuntu server; safe to re-run. deploy/deploy.sh --setup runs it.
#
# Installs updates, uv, sqlite3 and Caddy; creates the `game` user; turns on the ufw firewall; writes the secrets
# file, the systemd service and the Caddyfile. The code itself is installed by deploy.sh.
#
# DOMAIN, OPENAI_API_KEY, ADMIN_PASSWORD (and optionally ACME_EMAIL) come from the environment, else from the
# secrets file of an earlier run, else are asked for. To change one later: rerun with it set, e.g.
#   ADMIN_PASSWORD=... bash setup.sh

set -euo pipefail
APP=centaur-consultation
HOME_DIR=/opt/$APP           # the game user's home; the code is in $HOME_DIR/app
DATA=/var/lib/$APP           # the SQLite database and backups
ETC=/etc/$APP                # the secrets file
[ "$(id -u)" = 0 ] || { echo "Run as root"; exit 1; }

# ---------------------------------------------------------------- settings
existing() { [ -f "$ETC/env" ] && sed -n "s/^$1=//p" "$ETC/env" | head -n 1 || true; }
ask() {  # ask NAME "prompt" [secret]
  local name=$1 prompt=$2 secret=${3:-} value=${!1:-}
  [ -n "$value" ] || value=$(existing "$name")
  if [ -z "$value" ]; then
    if [ -n "$secret" ]; then read -rsp "$prompt: " value; echo; else read -rp "$prompt: " value; fi
  fi
  [ -n "$value" ] || { echo "$name is needed"; exit 1; }
  case $value in *$'\n'*) echo "$name can't contain a line break"; exit 1;; esac
  printf -v "$name" '%s' "$value"
}
ask DOMAIN "Domain for the game (e.g. game.example.org)"
ask OPENAI_API_KEY "OpenAI API key" secret
ask ADMIN_PASSWORD "Admin password" secret
ACME_EMAIL=${ACME_EMAIL:-$(existing ACME_EMAIL)}

# ---------------------------------------------------------------- packages
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get -y upgrade
apt-get install -y curl gnupg ufw sqlite3 unattended-upgrades debian-keyring debian-archive-keyring apt-transport-https

if ! command -v caddy >/dev/null; then  # Caddy's own apt repository (caddyserver.com/docs/install)
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update
  apt-get install -y caddy
fi

if ! command -v uv >/dev/null; then  # Astral's installer (docs.astral.sh/uv); Python 3.12 comes with the first uv sync
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
fi

# ---------------------------------------------------------------- user, folders, secrets
id game >/dev/null 2>&1 || useradd --system --home-dir "$HOME_DIR" --create-home --shell /usr/sbin/nologin game
mkdir -p "$HOME_DIR" "$DATA" "$ETC"
chown game:game "$HOME_DIR" "$DATA"
chmod 750 "$HOME_DIR" "$DATA"

umask 027
cat > "$ETC/env" <<EOF
# Read by the game (GAME_ENV_FILE). Never commit this.
DOMAIN=$DOMAIN
OPENAI_API_KEY=$OPENAI_API_KEY
ADMIN_PASSWORD=$ADMIN_PASSWORD
ACME_EMAIL=$ACME_EMAIL
EOF
chown root:game "$ETC/env"
chmod 640 "$ETC/env"
umask 022

# ---------------------------------------------------------------- firewall (Hetzner's firewall also allows only these)
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

# ---------------------------------------------------------------- service
cat > /etc/systemd/system/$APP.service <<EOF
[Unit]
Description=Centaur Consultation
After=network-online.target
Wants=network-online.target

[Service]
User=game
Group=game
WorkingDirectory=$HOME_DIR/app
Environment=GAME_DATABASE=$DATA/game.db
Environment=GAME_ENV_FILE=$ETC/env
ExecStart=$HOME_DIR/app/.venv/bin/python -m game
Restart=always
RestartSec=3
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
ReadWritePaths=$DATA

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable $APP
[ -x "$HOME_DIR/app/.venv/bin/python" ] && systemctl restart $APP || echo "The service starts once deploy.sh has installed the code."

# ---------------------------------------------------------------- HTTPS
{
  [ -n "$ACME_EMAIL" ] && printf '{\n\temail %s\n}\n\n' "$ACME_EMAIL"
  cat <<EOF
$DOMAIN {
	encode zstd gzip
	reverse_proxy 127.0.0.1:8000
}
EOF
} > /etc/caddy/Caddyfile
systemctl reload caddy || systemctl restart caddy

echo "Setup done for https://$DOMAIN (the certificate arrives once DNS points here)."
