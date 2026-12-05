#!/usr/bin/env bash
# Create the game server on Hetzner Cloud with the hcloud CLI (optional: the same steps by hand are in
# deploy/README.md). Run on your own machine, after `hcloud context create <name>` with an API token.
#
#   deploy/provision.sh                         # a fresh Ubuntu server
#   SNAPSHOT=<image id> deploy/provision.sh     # bring back a snapshot from an earlier event
#
# Settings (environment variables, with defaults):
NAME=${NAME:-centaur-consultation}
TYPE=${TYPE:-cx23}                  # 2 shared vCPU, 4 GB RAM; see `hcloud server-type list`
LOCATION=${LOCATION:-nbg1}          # nbg1 or fsn1 (Germany), hel1 (Finland)
IMAGE=${IMAGE:-ubuntu-24.04}
SSH_KEY_FILE=${SSH_KEY_FILE:-$HOME/.ssh/id_ed25519.pub}
SNAPSHOT=${SNAPSHOT:-}

set -euo pipefail
command -v hcloud >/dev/null || { echo "Install the hcloud CLI first: https://github.com/hetznercloud/cli"; exit 1; }

if hcloud server describe "$NAME" >/dev/null 2>&1; then
  echo "A server called $NAME already exists: $(hcloud server ip "$NAME")"
  exit 1
fi

# SSH key and firewall are free and kept between events
if ! hcloud ssh-key describe "$NAME" >/dev/null 2>&1; then
  [ -f "$SSH_KEY_FILE" ] || { echo "No public key at $SSH_KEY_FILE (set SSH_KEY_FILE, or run ssh-keygen -t ed25519)"; exit 1; }
  hcloud ssh-key create --name "$NAME" --public-key-from-file "$SSH_KEY_FILE"
fi
if ! hcloud firewall describe "$NAME" >/dev/null 2>&1; then
  hcloud firewall create --name "$NAME"
  for port in 22 80 443; do
    hcloud firewall add-rule "$NAME" --direction in --protocol tcp --port "$port" \
      --source-ips 0.0.0.0/0 --source-ips ::/0 --description "port $port"
  done
fi

hcloud server create --name "$NAME" --type "$TYPE" --location "$LOCATION" --image "${SNAPSHOT:-$IMAGE}" \
  --ssh-key "$NAME" --firewall "$NAME"

IP=$(hcloud server ip "$NAME")
cat <<EOF

Server $NAME is at $IP (billed by the hour until deleted).
Next:
  1. Point your domain's A record at $IP.
  2. deploy/deploy.sh $IP --setup     (a restored snapshot only needs: deploy/check.sh $IP)
EOF
