# Handover

Where the build stands, for whoever picks it up next. The design is [game-design.md](game-design.md); how to run things is in [README.md](README.md).

## Status

Every part of the design is built and runs end to end:

- Setup (join, pick a team, alignment), preparing (personas, three suggested goals, evidence in the background), play (goal, briefing with the example submission, agents writing on the pace curve, world events), screening on arrival, analysis runs every few minutes, the final run, and results.
- The GM's page, the player's page, the results page, the bot API with its instructions at `/bots`, the export (JSON and CSV zip), and `/styleguide`.
- `game.simulate` plays a whole game through the HTTP API with three bots.

Tested:

- Two simulated games on gpt-4.1-mini (1 min setup, 5 min play, 8 agents per team, runs every 2 min): every run done, no bot or server errors, about $0.08 each.
- One game played by hand in the browser as a player, through every phase from joining to results, with the GM page alongside.
- Total test spend so far: about $0.25 of the $5 allowed.

## Decisions made during the build

These aren't spelled out in the design and were judgement calls:

- **Personas.** The system draws register, length, tone and evidence habit from the lists in `[game.personas]`, spread evenly across the team. The LLM writes the rest (name, age, occupation, location, relation to the issue, the point they most want to make, a one-line summary), fitted to the team's description and alignment. Age isn't drawn: a fixed age band put retired parents in the gamers' team.
- **Variety.** Each agent leads with its own main point, makes one or two points well, and doesn't open by restating the question. Before this, 7 of 24 responses in a test game were set aside as near-duplicates; after it, none were (mean similarity within a team fell from 0.87 to 0.82).
- **Evidence of its own.** An agent's response counts as using its own evidence only when it cites a specific study, statistic, article, report or quote that isn't in the team's list. Personal experience doesn't count.
- **The screen's context sample** is twice the batch plus two, up to 20, so a single new response isn't screened alongside a crowd. This halved the screen's cost.
- **Pages revalidate on every load** (`Cache-Control: no-cache`), so nobody plays on a stale page after a deploy.
- **Polled parts of the pages are morphed, not replaced** ([idiomorph](https://github.com/bigskysoftware/idiomorph), vendored in `static/`), so a click, focus or open panel survives each poll. A `<details>` keeps the open state the reader gave it, and list items carry ids so an open panel can't shift to another item. Checked in the browser: an open response and the GM's open alignment panel stayed open, on the same elements, as new responses came in.
- **SSH key on Hetzner:** `provision.sh` reuses your public key if it's already in the Hetzner project under any name (Hetzner refuses a second copy), and only uploads it otherwise.

## Open items

- **World events** in `scenarios/energy-drinks.json` are drafts: check the wording, days and which teams' pace each one spikes.
- **Near-duplicate threshold** (0.92) and the **pace curve** settings should be reviewed after the first real playtest, with 30 agents per team on gpt-4.1.
- **Deploy scripts** in `deploy/` were adapted from the previous version's scripts (renamed to `centaur-consultation`), not written from scratch. They create a separate server from the previous version's (`themefinder-mmo`). They haven't been run against a server.
- **Not yet tested:** a full-size game (3 teams × 30 agents, 30 min, gpt-4.1); the OpenAI rate limits at that size; a deploy to Hetzner.
- themefinder sometimes logs a warning when a theme label is too long; it retries by itself and the run carries on.

## Local test setup

- `.claude/launch.json` has `game` (the real database and password) and `game-test` (a throwaway admin password and `var/ui-test.db`). The parent folder's `.claude/launch.json` also has a `centaur-004-test` entry, because the desktop app's preview reads that file.
- `.env` holds the OpenAI key and is git-ignored.
