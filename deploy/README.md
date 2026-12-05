# Deploying to Hetzner Cloud

One small server runs everything: the game (FastAPI and uvicorn, as a systemd service) behind Caddy, which gets the HTTPS certificate. The writing and analysis run on OpenAI's side, so the server can be small. Billing is hourly while the server exists, even when it's switched off, so create it before an event and delete it afterwards: an event costs a few euros.

The scripts run from your own machine (on Windows, in Git Bash, which has `ssh`, `tar` and `git`), except `setup.sh`, which runs on the server. They log in as `root` with your SSH key.

| Script | Where | Does |
|---|---|---|
| `provision.sh` | your machine, needs [hcloud](https://github.com/hetznercloud/cli) | creates the server and firewall (ports 22, 80, 443); uses your SSH key if it's already in Hetzner, else uploads it |
| `setup.sh` | the server, as root (`deploy.sh --setup` runs it) | updates, uv, Caddy, sqlite3, the `game` user, ufw, the secrets file, the service, the Caddyfile. Safe to re-run |
| `deploy.sh HOST [--setup]` | your machine | copies the committed code, `uv sync`, restarts, waits for `/health` |
| `check.sh HOST` | your machine | service, firewall, version, settings, scenarios, database, OpenAI key (one tiny call), HTTPS |
| `backup.sh HOST` | your machine | the database and every game's export (JSON and CSV zip) into `backups/<time>/` |
| `teardown.sh` | your machine, needs hcloud | optional snapshot, then deletes the server |

On the server:

| Path | Holds |
|---|---|
| `/opt/centaur-consultation/app` | the code and its `.venv`; `app.old` is the previous deploy |
| `/var/lib/centaur-consultation/game.db` | the database (and `backup-*` folders) |
| `/etc/centaur-consultation/env` | domain, OpenAI key, admin password (readable by root and the `game` user only) |

Game settings come from `config.toml` and the scenario files in the repo; change them there and deploy. The GM sets timings, agents per group, the run interval and "all on mini" for each new game on the admin page.

## First time

1. **Server.** Either:
   - `hcloud context create centaur` (paste an API token from the Hetzner console: project → Security → API tokens), then `deploy/provision.sh`. Change the server type or location with `TYPE=… LOCATION=… deploy/provision.sh`. Your public key (`~/.ssh/id_ed25519.pub`, or `SSH_KEY_FILE=…`) is matched by fingerprint to a key already in the Hetzner project, under any name, such as one from an earlier project; it's only uploaded if it isn't there. `SSH_KEY_NAME=…` picks a key by name instead.
   - Or in the Hetzner console: add your SSH public key; create a firewall allowing inbound TCP 22, 80 and 443; create a server (Ubuntu 24.04, a shared-vCPU type with about 2 vCPU and 4 GB, Nuremberg, Falkenstein or Helsinki) with that key and firewall.
2. **DNS.** Point an A record for your domain (e.g. `game.example.org`) at the server's IP. Caddy can only get a certificate once it resolves.
3. **Setup and first deploy.** `deploy/deploy.sh <ip> --setup`. It asks on the server for the domain, the OpenAI key and the admin password (typed there, never stored on your machine or in git). Set `ACME_EMAIL=you@example.org` in the environment first if you want certificate expiry emails.
4. **Check.** `deploy/check.sh <ip>`, then the test game below.

## Before each event

- [ ] `deploy/check.sh <ip>`: service and Caddy `active`, firewall active, `/health` answers, `OpenAI key: ok`, HTTPS ok.
- [ ] The version is the one you meant (`check.sh` prints the deployed commit).
- [ ] Test game on mini, from your machine: `ADMIN_PASSWORD=… uv run python -m game.simulate --url https://<domain> --setup 1 --play 5 --agents 8 --interval 2`. It plays every group (and one bot group) and prints the runs, metrics and spend (a few cents).
- [ ] Check OpenAI's Limits page for your tier's tokens per minute, and that the account has credit.
- [ ] Create the real game on `https://<domain>/admin` and send players the join link.

During the game, don't deploy or restart: a restart interrupts a run in progress (it's marked as failed; the next slot runs as normal). Agents due to write while the server is down write when it's back. Logs: `ssh root@<ip> journalctl -u centaur-consultation -f`.

## After the event

1. `deploy/backup.sh <ip>`, and check `backups/<time>/` holds `game.db` and `export/game-<n>.json` and `.zip`. (The results page also offers the export.)
2. `deploy/teardown.sh`: optional snapshot, then delete. Without hcloud: in the console, optionally take a snapshot (Server → Snapshots), then delete the server.

The SSH key and firewall stay in the project for next time. A snapshot costs a little per GB per month while kept.

## Next time

- From a snapshot: `SNAPSHOT=<image id> deploy/provision.sh` (`hcloud image list --type snapshot`), point DNS at the new IP if it changed, then `deploy/check.sh <ip>`, and `deploy/deploy.sh <ip>` for newer code.
- From scratch: as the first time. To bring back an old database: `scp backups/<time>/game.db root@<ip>:/var/lib/centaur-consultation/game.db`, then `ssh root@<ip> "chown game:game /var/lib/centaur-consultation/game.db && systemctl restart centaur-consultation"`.

## Changes and fixes

- New admin password or OpenAI key: `ssh -t root@<ip> "ADMIN_PASSWORD='…' bash /opt/centaur-consultation/app/deploy/setup.sh && systemctl restart centaur-consultation"` (unset values keep their current ones). Or leave the variable out to be asked.
- Roll back a deploy: `ssh root@<ip> "cd /opt/centaur-consultation && mv app app.bad && mv app.old app && systemctl restart centaur-consultation"`.
- Group links carry their token in the address, so the game's access log hides `t=` values; Caddy keeps no access log.
