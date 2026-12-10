# Handover

Where the build stands, for whoever picks it up next. The design is [game-design.md](game-design.md); how to run things is in [README.md](README.md).

## Status

Every part of the design (version 3) is built and runs end to end:

- Setup (join, pick a group, alignment), preparing (personas, three suggested goals, evidence in the background), play (goal, briefing with the example submission, agents writing on the pace curve, world events), screening on arrival, analysis runs every few minutes, the final run, and results.
- Version 3: the auto bot for unclaimed groups; the alignment editable through play, with personas of agents still to write rewritten from it; agents' traits editable by the player (persona rewritten to fit) and "Update for new alignment" for changed agents; the agent timeline with the roster beneath it; three pieces of evidence (academic study, newspaper article, rumour), all off at first; rumours as leads for agents' own evidence; "evidence rich" labels on the player's responses; the facilitator's and results pages white on black; the question in bold at 1.2em with a 3px rule.
- The GM's page, the player's page, the results page, the bot API with its instructions at `/bots`, the export (JSON and CSV zip), and `/styleguide`.
- `game.simulate` plays a whole game through the HTTP API: three simulated players on the scenario's groups and one external bot with its own group.

Tested:

- Two simulated games on gpt-4.1-mini (1 min setup, 5 min play, 8 agents per group, runs every 2 min): every run done, no bot or server errors, about $0.08 each.
- One game played by hand in the browser as a player, through every phase from joining to results, with the GM page alongside.
- Version 3: two simulated games on gpt-4.1-mini (1 min setup, 6 min play, 8 agents per group, runs every 2 min), with the auto bot on one group, trait changes, an alignment change after run 1 and an "update for new alignment"; no errors, about $0.10 each. One game played by hand in the browser (one player, two auto bot groups), checking the timeline, the roster's trait changes, the alignment change, the update button, evidence-rich labels, and the dark facilitator and results pages.
- Total test spend so far: about $0.55 of the $5 allowed.

## Decisions made during the build

These aren't spelled out in the design and were judgement calls:

- **Personas.** The system draws register, length, tone and evidence habit from the lists in `[game.personas]`, spread evenly across the group. The LLM writes the rest (name, age, occupation, location, relation to the issue, the point they most want to make, a one-line summary), fitted to the group's description and alignment. Age isn't drawn: a fixed age band put retired parents in the gamers' group.
- **Variety.** Each agent leads with its own main point, makes one or two points well, and doesn't open by restating the question. Before this, 7 of 24 responses in a test game were set aside as near-duplicates; after it, none were (mean similarity within a group fell from 0.87 to 0.82).
- **Evidence of its own.** An agent's response counts as using its own evidence only when it cites a specific study, statistic, article, report or quote that isn't in the group's list. Personal experience doesn't count.
- **The screen's context sample** is twice the batch plus two, up to 20, so a single new response isn't screened alongside a crowd. This halved the screen's cost.
- **Pages revalidate on every load** (`Cache-Control: no-cache`), so nobody plays on a stale page after a deploy.
- **Polled parts of the pages are morphed, not replaced** ([idiomorph](https://github.com/bigskysoftware/idiomorph), vendored in `static/`), so a click, focus or open panel survives each poll. A `<details>` keeps the open state the reader gave it, and list items carry ids so an open panel can't shift to another item. Checked in the browser: an open response and the GM's open alignment panel stayed open, on the same elements, as new responses came in.
- **Bots bring their own groups.** A bot asks to join during setup with its group's name, type, stance and description, and gets the group's key and a token at once. The token reads the group's state (phase `pending`) but does nothing else until the GM approves. A group only counts as claimed once a player picks it or the GM approves it, so pending and declined groups are left out of everything else. Setup doesn't end early by itself while a request waits; requests still waiting when setup ends are declined. At most `[game.bots] max_groups` (6) bot groups per game, with unique names.
- **Stance is a starting point.** The prompts give the group's stance as where it starts and tell the model to follow the player's alignment where the two pull apart, so a group can soften, split or shift.
- **Team is now group** everywhere: the API (`/api/group`), the code, the database (`groups`, `group_id`), config (`per_group`, `group_cap`, `spikes_per_group`), the scenario file (`groups`) and the pages. Databases from before the rename don't open with this code.
- **SSH key on Hetzner:** `provision.sh` reuses your public key if it's already in the Hetzner project under any name (Hetzner refuses a second copy), and only uploads it otherwise.

## Open items

- **World events** in `scenarios/energy-drinks.json` are drafts: check the wording, days and which groups' pace each one spikes.
- **Near-duplicate threshold** (0.92) and the **pace curve** settings should be reviewed after the first real playtest, with 30 agents per group on gpt-4.1.
- **Deploy scripts** in `deploy/` were adapted from the previous version's scripts (renamed to `centaur-consultation`), not written from scratch. They create a separate server from the previous version's (`themefinder-mmo`). They haven't been run against a server.
- **Not yet tested:** a full-size game (3 groups × 30 agents, 30 min, gpt-4.1); the OpenAI rate limits at that size; a deploy to Hetzner.
- themefinder sometimes logs a warning when a theme label is too long; it retries by itself and the run carries on.

## Decisions made building version 3

- **"GM" stays in the code** (`admin` pages and API, comments); only what people read says "facilitator".
- **Persona rewrites** keep the agent's number but give it a new name and everything else, fitted to its traits and the alignment as it stands. The prompt lists the main points of the group's other members so the new one makes a different point. An agent waits to write while it's being rewritten (`agents.persona_pending`); a restart clears that and the old persona stands.
- **Trait changes take effect at once** (the four traits and the word range are saved before the rewrite), so the roster never shows the old traits.
- **Alignment rewrites** wait `[game.agents] rewrite_delay_seconds` (5) after the last change, then rewrite every agent still to write that the player hasn't changed, in one go. Every version of the alignment is in `alignment_log`, every rewrite in `agent_edits`.
- **Editing the alignment in setup** is allowed through the API after confirming, but the page only offers it again once play starts.
- **The example submission** is cached per active evidence, alignment version and the first agent's persona, so it's rewritten when any of them changes.
- **The auto bot** (called the house controller in the code: `groups.house`, `house_moves`, `house_alignment`) writes its group's alignment with an LLM at the end of setup (before the personas), then in play locks a random suggestion, switches on a random, non-empty selection of the evidence and starts the agents at once. It has no token.
- **Rumours.** An agent that takes up a rumour must first name the source it found (`followed_up` in its structured answer, stored as `submissions.source_found` and shown with the response), then cite it; that counts as evidence of its own. Without the separate field, gpt-4.1-mini mostly repeated the rumour. Take-up is still low on mini (1 to 2 of 8 agents with a rumour on): check on gpt-4.1.
- **Evidence types** are fixed in order and the type stored is the one asked for, whatever the model calls it, so the rumour is always labelled `rumour`.
- **Database changes** are added to an existing database on start (new columns and tables only).

## Local test setup

- `.claude/launch.json` (git-ignored) has `game-test`: a throwaway admin password and `var/v3-test.db`.
- `.env` holds the OpenAI key and is git-ignored.
