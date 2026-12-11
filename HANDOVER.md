# Handover

Where the build stands, for whoever picks it up next. The design is [game-design.md](game-design.md); how to run things is in [README.md](README.md).

## Status

Every part of the design (version 3) is built and runs end to end:

- Setup (join, pick a group, goal, alignment), preparing (personas, each group's evidence to come), play (agents writing on the pace curve from the start, evidence arriving with the world events, the example submission), screening on arrival, analysis runs every few minutes, the final run, and results.
- Version 3: the auto bot for unclaimed groups; the alignment editable through play, with personas of agents still to write rewritten from it; agents' traits editable by the player (persona rewritten to fit) and "Update for new alignment" for changed agents; the agent timeline; three pieces of evidence (academic study, newspaper article, rumour), all off at first; rumours as leads for agents' own evidence; "evidence rich" labels on the player's responses; the facilitator's page white on black. The player and results pages were reworked after that (see "Interface after version 3").
- The GM's page, the player's page, the results page, the bot API with its instructions at `/bots`, the export (JSON and CSV zip), and `/styleguide`.
- `game.simulate` plays a whole game through the HTTP API: three simulated players on the scenario's groups and one external bot with its own group.

Tested:

- Two simulated games on gpt-4.1-mini (1 min setup, 5 min play, 8 agents per group, runs every 2 min): every run done, no bot or server errors, about $0.08 each.
- One game played by hand in the browser as a player, through every phase from joining to results, with the GM page alongside.
- Version 3: two simulated games on gpt-4.1-mini (1 min setup, 6 min play, 8 agents per group, runs every 2 min), with the auto bot on one group, trait changes, an alignment change after run 1 and an "update for new alignment"; no errors, about $0.10 each. One game played by hand in the browser (one player, two auto bot groups), checking the timeline, the roster's trait changes, the alignment change, the update button, evidence-rich labels, and the dark facilitator and results pages.
- The interface changes after version 3 were checked in the browser, mostly on a finished game, at 680px, 800px and 1440px wide. The live phases (setup and goal, the countdown, the "Themes updated" notice on a real new analysis) were checked only by faking times or in code: play a fresh game before an event.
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
- **Trait changes take effect at once** (the four traits and the word range are saved before the rewrite), so the agents table never shows the old traits.
- **Alignment rewrites** wait `[game.agents] rewrite_delay_seconds` (5) after the last change, then rewrite every agent still to write that the player hasn't changed, in one go. Every version of the alignment is in `alignment_log`, every rewrite in `agent_edits`.
- **Editing the alignment in setup** is allowed through the API after confirming, but the page only offers it again once play starts.
- **The example submission** is cached per active evidence, alignment version and the first agent's persona, so it's rewritten when any of them changes.
- **The auto bot** (called the house controller in the code: `groups.house`, `house_moves`, `house_alignment`) writes its group's alignment with an LLM at the end of setup (before the personas), then in play locks a random suggestion, switches on a random, non-empty selection of the evidence, once. It has no token.
- **Rumours.** An agent that takes up a rumour must first name the source it found (`followed_up` in its structured answer, stored as `submissions.source_found` and shown with the response), then cite it; that counts as evidence of its own. Without the separate field, gpt-4.1-mini mostly repeated the rumour. Take-up is still low on mini (1 to 2 of 8 agents with a rumour on): check on gpt-4.1.
- **Evidence types** are whatever the model calls each piece (lower-cased); a piece counts as a rumour when its type says "rumour".
- **Database changes** are added to an existing database on start (new columns and tables only).

## Executive summary

The results page has an executive summary, under the outcome in a box closed until opened: the government's response to the consultation, as if it had used Consult (design §11.5). Modelled on the government's July 2026 response to "Growing up in the online world" (analysed with Consult) and its methodology annex, which describes themes by prevalence words, not percentages, and attributes quotes by type of respondent.

- Written by `game/summary.py` as the last step of the final run, under the run's cost (purpose `summary`; about $0.02 on gpt-4.1). A failure is stored in `runs.summary_error` and the run still finishes. The facilitator's "Rewrite summary" button writes a new one.
- Stored as JSON in `runs.summary`: title, sections of paragraph, quote and bullet blocks, word count. Quotes carry the response's id; the results view adds the group and agent for the hover box.
- Quotes are checked word for word against the response they cite (ignoring case, curly quotes and spacing); any that aren't found are dropped and counted.
- The government's decision follows the balance of views, as the prompt sets out. It's in-world: it says officials reviewed the themes, which in the game nobody does.
- Respondents are given to the model as "Respondent type A, B..." with each group's type and description, so it describes them by type; the description can still carry a group's character (e.g. "members of an online parenting forum").

## Interface after version 3

Changes made by hand-testing the pages after version 3. `game-design.md` §14 describes the result.

- **The consultation section** (`consultation()` and `consultAside()` in `common.js`) opens the join, play and results pages: black, full width, the context, the question and the time left in the stage ("Day X of Y, mm:ss remaining" in play, "Analysing consultation..." in analysis, "Results" after). Once it scrolls away, a one-line bar with the question and time stays fixed at the top; clicking it opens the whole section over the page, clicking again or scrolling closes it. The play page scrolls past its end so the section can always scroll away.
- **Themes live in that section** on the play and results pages, beside the description (stacked below 800px), one line each: label, change since the last analysis (▲/▼ points, or "new"), sparkline, share; the description opens on click. On results each also shows agree, disagree or unclear. Players never see which themes match their goal (no mapping before the results).
- **New analysis notice.** When an analysis lands and the themes aren't on screen, "Themes updated HH:MM ↑" shows in the timeline strip and "(New themes)" in the tab title, until the themes have been on screen; clicking it opens the bar or scrolls up. What's been seen is kept in the browser's localStorage per group, so another browser starts with nothing to announce.
- **The agent timeline** is a strip fixed under the bar: 30 days at once by default (`[game.timeline] window_days`, copied into each game when it's created), days counted from 1 everywhere, agents as squares, news as triangles, analysis runs as T marks along the bottom (faded until due, the latest outlined; scheduled times, not when a run actually finished). Clicking a mark opens a popup; an agent's has "view", which scrolls to its row and makes its name bold until the next click. A key and a "Current time" button sit under it.
- **The play page** is one centred column: goal, alignment, evidence, example submission, agents (ordered by who writes next; responses open in their rows). From 1400px wide a fixed contents list sits on the left (the section in view in bold; its heading turns into "top" once scrolled) and the Results link on the right.
- **Removed:** the stats strip, the breadcrumbs (and `statusCrumbs`), the news list (the news is on the timeline), the separate responses section, the dark results page (only its top section is black now).
- **The facilitator's page** has the same consultation section, under a top bar that stays on screen (`--top-h` moves the consultation bar and the timeline strip down under it). Its timeline shows every world event and analysis from the start of play, those to come faded; the "view" link on an analysis opens the run it matches (the final run, or the run started within half an interval of that time). The world events list is gone. The timeline is hidden until play starts, since play times are only set then.
- **Goal first, in setup.** The setup order is goal, then alignment (phases `goal`, `alignment`, `ready`). Each scenario group has two goals in the scenario file (`groups[].goals`, drafted from goals the model suggested in test games: check the wording); a bot's own group gets two from the model when approved. A group that reaches play without a goal is asked for it then (phase `goal` in play).
- **Evidence comes with the news.** No evidence at the start; `make_event_evidence` writes one piece per world event for each group at the end of setup (one call per group, alongside its personas), stored with `evidence.event_id` and shown once the event's time has passed. Pieces arrive switched off. The three fixed pieces (study, article, rumour), `[game.evidence]` and the evidence written per suggested goal are gone. The auto bot switches on each arriving piece with a fixed 50% chance.
- **Players' timeline** has no analysis T marks (the facilitator's still has them).
- **Agents write from the start of play.** There's no "start my agents" button (or `POST /api/start`): `start_play` gives every playing group's agents their times on the pace curve, and the briefing phase is gone (phases in play are `goal` and `writing`, which begins when the goal is locked). Agents due before their group's goal is locked write from the alignment alone, with no evidence, and are told the goal isn't settled. The pace curve starts low, so few do.
- **Browsers.** The pages use `:has()`, the `lh` unit, `contain: inline-size` and `Array.findLastIndex`: Safari 16.4, Firefox 120 and Chrome 111 or later. On older Safari the timeline fails with a script error.

## Local test setup

- `.claude/launch.json` (git-ignored) has `game-test`: a throwaway admin password and `var/ui-test.db`.
- `.env` holds the OpenAI key and is git-ignored.
