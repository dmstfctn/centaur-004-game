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
SSH_KEY_NAME=${SSH_KEY_NAME:-}      # an SSH key already in Hetzner, by name; default: found from SSH_KEY_FILE
SNAPSHOT=${SNAPSHOT:-}

set -euo pipefail
command -v hcloud >/dev/null || { echo "Install the hcloud CLI first: https://github.com/hetznercloud/cli"; exit 1; }

if hcloud server describe "$NAME" >/dev/null 2>&1; then
  echo "A server called $NAME already exists: $(hcloud server ip "$NAME")"
  exit 1
fi

# SSH key and firewall are free and kept between events.
# Hetzner holds each public key once, under one name, so reuse your key if it's already there under any name
# (an earlier project's, say). SSH_KEY_NAME picks one by name instead.
KEY=${SSH_KEY_NAME:-}
if [ -z "$KEY" ]; then
  [ -f "$SSH_KEY_FILE" ] || { echo "No public key at $SSH_KEY_FILE (set SSH_KEY_FILE, or run ssh-keygen -t ed25519)"; exit 1; }
  FINGERPRINT=$(ssh-keygen -l -E md5 -f "$SSH_KEY_FILE" | awk '{print $2}' | sed 's/^MD5://')
  KEY=$(hcloud ssh-key list -o noheader -o columns=name,fingerprint | awk -v fp="$FINGERPRINT" '$2 == fp {print $1; exit}')
  if [ -n "$KEY" ]; then
    echo "Using the SSH key already in Hetzner as $KEY"
  else
    KEY=$NAME
    hcloud ssh-key create --name "$KEY" --public-key-from-file "$SSH_KEY_FILE"
  fi
elif ! hcloud ssh-key describe "$KEY" >/dev/null 2>&1; then
  echo "No SSH key called $KEY in this Hetzner project (see hcloud ssh-key list)"
  exit 1
fi
if ! hcloud firewall describe "$NAME" >/dev/null 2>&1; then
  hcloud firewall create --name "$NAME"
  for port in 22 80 443; do
    hcloud firewall add-rule "$NAME" --direction in --protocol tcp --port "$port" \
      --source-ips 0.0.0.0/0 --source-ips ::/0 --description "port $port"
  done
fi

hcloud server create --name "$NAME" --type "$TYPE" --location "$LOCATION" --image "${SNAPSHOT:-$IMAGE}" \
  --ssh-key "$KEY" --firewall "$NAME"

IP=$(hcloud server ip "$NAME")
cat <<EOF

Server $NAME is at $IP (billed by the hour until deleted).
Next:
  1. Point your domain's A record at $IP.
  2. deploy/deploy.sh $IP --setup     (a restored snapshot only needs: deploy/check.sh $IP)
EOF
