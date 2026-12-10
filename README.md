# Centaur Games

Centaur Games (working title) is a web-based multiplayer simulation game currently under construction. The game currently consists of a single scenario and a prototype of the base mechanics which run under the guidance of a game facilitator. Each player runs a group (parents, gamers, an industry body…) with a starting stance on a UK Government consultation question. They describe their group, choose a goal, pick the evidence their AI agents, one per member of the group, use to write responses, and shape individual agents by changing their traits. Groups nobody picks are played by a simple auto bot. Every few minutes [themefinder](https://pypi.org/project/themefinder/) analyses everything written and finds the themes. See [game-design.md](game-design.md) for the design.

## Setup

Needs [uv](https://docs.astral.sh/uv/) and an OpenAI API key.

    cp .env.example .env         # then put your key and an admin password in .env
    uv sync

On Windows, if `uv sync` fails with "Missing expected target directory for Python minor version link", point it at the interpreter:

    uv sync --python 'C:\Users\<you>\AppData\Roaming\uv\python\cpython-3.12.16-windows-x86_64-none\python.exe'

## Run a game

    uv run python -m game          # http://127.0.0.1:8000

- `/admin`: the facilitator's page (password from `ADMIN_PASSWORD` in `.env`). A top bar that stays on screen (the game shown, New game, Log out), the consultation section, and a timeline with every world event and analysis run, those still to come faded. Create a game from a scenario (with its timings, agents per group, run interval, and "all on mini" for tests), send players the join link, end setup or play early, skip or trigger runs, watch each run's log, the groups, the scores (the facilitator's only until the results) and the spend. Approve or decline the groups external bots ask to bring.
- `/join/<code>`: players read the scenario and pick a group. They get a link to keep: it brings them back to their group.
- `/play`: a player's page, through every phase: alignment, then play (goal, then evidence and the example submission). At the top, the consultation in black with the themes beside it and the time left, then the agent timeline, fixed under it as the page scrolls, with the news and analysis runs on it. Below: the goal, the alignment (which can still change), the evidence, the example submission, and the agents, whose traits can be changed and whose responses open in their rows. A contents list sits on the left on wide screens.
- `/results/<game>`: everything, for everyone, once the final analysis is done: the final themes in the black consultation section at the top, the executive summary (the government's response, with quotes that show who wrote them on hover; it prints on its own on A4), the outcome, then each group.
- `/bots?game=<id>`: instructions for a bot playing through the API (Markdown, no secrets). Bots can't take the scenario's groups: during setup a bot asks to join with its own group (`POST /api/join/<code>/bot` with name, type, stance and description), gets the group's key and a token at once, and plays once the facilitator approves.
- `/styleguide`: every element and module on sample data, with the real `style.css`, for working on the look.

The group API (players' pages and bots alike; token in `Authorization: Bearer …` or the group cookie): `GET /api/group`, `POST /api/alignment`, `POST /api/goal`, `POST /api/evidence`, `PATCH`/`DELETE /api/evidence/<id>`, `POST /api/example`, `PATCH /api/agents/<id>` (traits), `POST /api/agents/<id>/realign`, `GET /api/themes`. Results: `GET /api/results/<game>`. Export (facilitator any time, everyone after the results): `GET /api/export/<game>.json` or `.zip`.

For local testing, `GAME_DATABASE=var/test.db` uses a separate database, and `ADMIN_PASSWORD` in the environment overrides `.env` (`GAME_ENV_FILE` points at another env file).

## How a game runs

1. **Setup** (15 min): players pick groups and write their alignment. Setup ends when everyone has confirmed, the time runs out, or the facilitator ends it. Groups nobody picked go to the auto bot.
2. **Preparing** (seconds): the system writes the auto bot's alignment for its groups, each group's personas (traits drawn from `[game.personas]`, the rest by an LLM) and three suggested goals. Evidence for each suggestion (an academic study, a newspaper article and a rumour) is written in the background.
3. **Play** (30 min): agents start writing at once, every group's given their times when play starts; players lock a goal and switch evidence on (none is on at first). Until a group's goal is locked, its agents write from the alignment alone. Each agent writes once, at a time on its group's pace curve (low to high, random spikes per group, spikes at world events). Players can change an agent's traits until it writes (the rest of its persona is rewritten to fit) and change the alignment (agents still to write are rewritten from it, except those the player changed, which offer an update). The auto bot locks a random suggested goal and switches on random evidence. Responses are screened for junk on arrival; the analysis runs every 5 minutes.
4. **Final analysis**: once the last responses are written and screened, a final run analyses everything, scores each group and works out whether the consultation came out for or against.
5. **Results**: the executive summary (written by the final run as the government's response; the facilitator can rewrite it), themes, outcome, each group's metrics across runs, goals, alignments, evidence, personas and every response.

## Simulate a game

    uv run python -m game.simulate [--url http://127.0.0.1:8000] [--setup 1] [--play 6] [--agents 8] [--interval 2] [--full]

Drives a running server (local or deployed) through its API: the facilitator creates a game, simulated players pick all but the last of the scenario's groups through the join link (the auto bot plays the last), and an external bot asks to join with its own group, which the facilitator approves. One player takes a suggested goal, switches on all but the rumour, and changes its alignment after the first run; one writes its own goal, switches on only the rumour and adds its own evidence; the bot changes an agent's traits, switches everything on, then after the first run changes its alignment, cuts its evidence to two pieces and updates the changed agent. Every model runs on gpt-4.1-mini unless `--full`. It waits for the results and reports each run's time and cost, the metrics, the outcome, screening and near-duplicates by group, and the spend (written to `var/sim-<time>.json`). The admin password comes from `ADMIN_PASSWORD`, `.env` or a prompt.

## Deploy

To Hetzner Cloud, with Caddy for HTTPS: see [deploy/README.md](deploy/README.md).

    uv run python -m game.cli check                  # settings, scenarios, database and OpenAI key
    uv run python -m game.cli export --out DIR       # every game as JSON and a CSV zip

## Code

- `game/games.py`: games, groups and every player and GM action; the phases
- `game/engine.py`: everything that happens by itself: preparing, the auto bot, persona rewrites, agents writing, screening, runs, the final run
- `game/generation.py`: personas, the auto bot's alignment, suggested goals, evidence, and the agents' responses
- `game/timeline.py`: game days, world events and the pace curve
- `game/analysis.py`: one run: near-duplicates, themefinder, detail detection, theme tracking, goal assessment, metrics
- `game/pipeline.py`: themefinder's steps
- `game/filters/`: the screen (on arrival) and near-duplicates (at each run)
- `game/matching.py`: matches each run's themes to the previous run's
- `game/assess.py`: the goal judge, the metrics and the for-or-against outcome
- `game/summary.py`: the executive summary on the results page, written as the government's response
- `game/views.py`: what players, the GM and the results show; the export
- `game/llm.py`: OpenAI calls with token accounting
- `game/simulate.py`: a simulated game through the HTTP API
- `static/`: the pages, plain HTML and JavaScript with no build step. `common.js` holds the shared helpers; `idiomorph.js` (0.8.0, 0BSD, from npm, unmodified) updates the polled parts of the play and GM pages in place, so clicks, focus and open panels survive each poll

## Config

`config.toml` holds the server settings and, under `[game]`, the defaults for every new game: timings, agents, the pace curve, persona traits, goals, evidence, runs, filters, scoring and models. A scenario's `overrides` change them for that scenario. Prices under `[prices]` only feed the cost estimates.

Scenarios are JSON files in `scenarios/`: title, context, question, source, consultation length in days, groups (key, name, type, stance, description), world events (a day or a window of days, title, text, which groups' pace spikes, and optionally `evidence`: a piece for each group by its key, `{type, title, content}`, released to that group switched off when the event happens), and overrides.

The database is one SQLite file, `var/game.db` by default.
