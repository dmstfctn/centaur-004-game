# Centaur Consultation

A multiplayer game about steering AI agents. Each player runs a group (parents, gamers, an industry body…) with a fixed stance on a UK Government consultation question. They describe their group, choose a goal, and pick the evidence their AI agents, one per member of the group, use to write responses. They never write or edit a response themselves. Every few minutes [themefinder](https://pypi.org/project/themefinder/) analyses everything written and finds the themes. See [game-design.md](game-design.md) for the design.

## Setup

Needs [uv](https://docs.astral.sh/uv/) and an OpenAI API key.

    cp .env.example .env         # then put your key and an admin password in .env
    uv sync

On Windows, if `uv sync` fails with "Missing expected target directory for Python minor version link", point it at the interpreter:

    uv sync --python 'C:\Users\<you>\AppData\Roaming\uv\python\cpython-3.12.16-windows-x86_64-none\python.exe'

## Run a game

    uv run python -m game          # http://127.0.0.1:8000

- `/admin`: the GM's page (password from `ADMIN_PASSWORD` in `.env`). Create a game from a scenario (with its timings, agents per team, run interval, and "all on mini" for tests), send players the join link, end setup or play early, skip or trigger runs, watch each run's log, the teams, the scores (GM only until the results) and the spend. A team can be handed to a bot ("Play by bot"), which gets a token.
- `/join/<code>`: players read the scenario and pick a team. They get a link to keep: it brings them back to their team.
- `/play`: a player's page, through every phase: alignment, goal, briefing (evidence and the example submission), then play (themes, news, agents, responses).
- `/results/<game>`: everything, for everyone, once the final analysis is done.
- `/bots?game=<id>`: instructions for a bot playing a team through the API (Markdown, no secrets).
- `/styleguide`: every element and module on sample data, with the real `style.css`, for working on the look.

The team API (players' pages and bots alike; token in `Authorization: Bearer …` or the team cookie): `GET /api/team`, `POST /api/alignment`, `POST /api/goal`, `POST /api/evidence`, `PATCH`/`DELETE /api/evidence/<id>`, `POST /api/example`, `POST /api/start`, `GET /api/themes`. Results: `GET /api/results/<game>`. Export (GM any time, everyone after the results): `GET /api/export/<game>.json` or `.zip`.

For local testing, `GAME_DATABASE=var/test.db` uses a separate database, and `ADMIN_PASSWORD` in the environment overrides `.env` (`GAME_ENV_FILE` points at another env file).

## How a game runs

1. **Setup** (15 min): players pick teams and write their alignment. Setup ends when everyone has confirmed, the time runs out, or the GM ends it.
2. **Preparing** (seconds): the system writes each team's personas (traits drawn from `[game.personas]`, the rest by an LLM) and three suggested goals. Evidence for each suggestion is written in the background.
3. **Play** (30 min): players lock a goal, adjust evidence and start their agents. Each agent writes once, at a time on its team's pace curve (low to high, random spikes per team, spikes at world events). Responses are screened for junk on arrival; the analysis runs every 5 minutes.
4. **Final analysis**: once the last responses are written and screened, a final run analyses everything, scores each team and works out whether the consultation came out for or against.
5. **Results**: themes, outcome, each team's metrics across runs, goals, alignments, evidence, personas and every response.

## Simulate a game

    uv run python -m game.simulate [--url http://127.0.0.1:8000] [--setup 1] [--play 6] [--agents 8] [--interval 2] [--full]

Drives a running server (local or deployed) through its API: the GM creates a game and hands every team to a bot. One bot takes a suggested goal and switches a piece of evidence off; one writes its own goal and adds its own evidence; one cuts its evidence to two pieces after the first run. Every model runs on gpt-4.1-mini unless `--full`. It waits for the results and reports each run's time and cost, the metrics, the outcome, screening and near-duplicates by team, and the spend (written to `var/sim-<time>.json`). The admin password comes from `ADMIN_PASSWORD`, `.env` or a prompt.

## Deploy

To Hetzner Cloud, with Caddy for HTTPS: see [deploy/README.md](deploy/README.md).

    uv run python -m game.cli check                  # settings, scenarios, database and OpenAI key
    uv run python -m game.cli export --out DIR       # every game as JSON and a CSV zip

## Code

- `game/games.py`: games, teams and every player and GM action; the phases
- `game/engine.py`: everything that happens by itself: preparing, agents writing, screening, runs, the final run
- `game/generation.py`: personas, suggested goals, evidence, and the agents' responses
- `game/timeline.py`: game days, world events and the pace curve
- `game/analysis.py`: one run: near-duplicates, themefinder, detail detection, theme tracking, goal assessment, metrics
- `game/pipeline.py`: themefinder's steps
- `game/filters/`: the screen (on arrival) and near-duplicates (at each run)
- `game/matching.py`: matches each run's themes to the previous run's
- `game/assess.py`: the goal judge, the metrics and the for-or-against outcome
- `game/views.py`: what players, the GM and the results show; the export
- `game/llm.py`: OpenAI calls with token accounting
- `game/simulate.py`: a simulated game through the HTTP API
- `static/`: the pages, plain HTML and JavaScript with no build step. `common.js` holds the shared helpers; `idiomorph.js` (0.8.0, 0BSD, from npm, unmodified) updates the polled parts of the play and GM pages in place, so clicks, focus and open panels survive each poll

## Config

`config.toml` holds the server settings and, under `[game]`, the defaults for every new game: timings, agents, the pace curve, persona traits, goals, evidence, runs, filters, scoring and models. A scenario's `overrides` change them for that scenario. Prices under `[prices]` only feed the cost estimates.

Scenarios are JSON files in `scenarios/`: title, context, question, source, consultation length in days, teams (key, name, type, stance, description), world events (a day or a window of days, title, text, and which teams' pace spikes), and overrides.

The database is one SQLite file, `var/game.db` by default.
