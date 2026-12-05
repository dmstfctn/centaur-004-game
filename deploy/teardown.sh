#!/usr/bin/env bash
# After an event: optionally snapshot the server, then delete it so billing stops. Run on your own machine with
# the hcloud CLI. Back up first (deploy/backup.sh): deleting the server deletes everything on it.
#
#   deploy/teardown.sh

set -euo pipefail
NAME=${NAME:-centaur-consultation}
command -v hcloud >/dev/null || { echo "Install the hcloud CLI first: https://github.com/hetznercloud/cli"; exit 1; }
hcloud server describe "$NAME" >/dev/null || exit 1
IP=$(hcloud server ip "$NAME")

read -rp "Have you run deploy/backup.sh $IP and checked the files in backups/? [y/N] " ok
[ "$ok" = y ] || { echo "Back up first."; exit 1; }

read -rp "Take a snapshot first, to bring the server back as it is? (billed per GB per month while kept) [y/N] " snap
if [ "$snap" = y ]; then
  hcloud server create-image --type snapshot --description "$NAME $(date -u +%Y-%m-%d)" "$NAME"
  hcloud image list --type snapshot
fi

read -rp "Type the server's name ($NAME) to delete it: " confirm
[ "$confirm" = "$NAME" ] || { echo "Not deleted."; exit 1; }
hcloud server delete "$NAME"
echo "Deleted. The SSH key and firewall are kept (free) for next time; remove the domain's A record if you like."
