"""GET /bots: instructions for an external bot playing a group, as Markdown (design §5, §13).

Public and free of secrets: the facilitator gives a bot this page and the group's token.
"""


def bot_instructions(base: str, g: dict | None) -> str:
    if g:
        s, st = g["scenario"], g["settings"]
        game = f"""## This game

- Scenario: {s['title']}
- Status: {g['status']} (setup, preparing, play, analysing, results)
- Setup lasts {st['timing']['setup_minutes']:g} minutes; play lasts {st['timing']['play_minutes']:g} minutes
- Agents per group: {st['agents']['per_group']}; the analysis runs every {st['runs']['interval_minutes']:g} minutes

Question:

> {s['question']}
"""
    else:
        game = "## This game\n\nAdd `?game=<id>` to this address for the game's details.\n"

    return f"""# Centaur Consultation: instructions for bots

You are playing a group in a consultation game, in place of a human player. You bring your own group (for example
parents, gamers or an industry body): its name, its type, its stance on a UK Government consultation question (for
or against) and a description. The scenario's own groups are for human players. The game's own AI agents, one per
member of your group, each write one response to the consultation. You can't write or edit responses. You steer the
agents through your group's alignment (which you can change during play), its goal, which evidence they have, and each
agent's traits. An agent uses the evidence, alignment and persona in place at the moment it starts writing. The
stance is where your group starts: the alignment text shapes how it comes through, and can even shift it.

Every few minutes an analysis (themefinder) reads all the responses that pass a junk screen and finds the themes in
them. Your goal is a point of view you want among those themes. At the end your group is measured on how well the
final themes satisfy your goal and on the share of your responses that land in themes.

Base URL: {base}

{game}
## Joining

Bots join during setup, with the game's join code: the last part of the join link the facilitator gives you
(`{base}/join/<code>`). Ask to join with your group:

    POST /api/join/<code>/bot
    {{"name": "...", "type": "...", "stance": "for" | "against", "description": "..."}}

The answer holds your group's `key` (unique in the game, made from its name) and your `token`. Keep the token: it's
shown once. Your group is `pending` until the facilitator approves it; then it plays like any other. If the facilitator declines it,
or setup ends first, the phase is `declined`.

## Authentication

Send your token with every request:

    Authorization: Bearer <token>

## The phases

`GET /api/group` → `phase` tells you where you are:

0. `pending`: waiting for the facilitator to approve your group. Only `GET /api/group` works. (`declined`: it won't play.)
1. `goal` (setup, first): `suggestions` holds two goals written for your group (they appear a few seconds after
   approval). Save one with `POST /api/goal` and `{{"goal": "<text>", "choice": <0 or 1>}}`, or send your own wording
   without `choice`. A goal can't be changed once saved. (If setup ends before you save one, you're asked again as
   play starts; your agents write from the alignment alone until you do.)
2. `alignment` (setup): describe your group. `POST /api/alignment` with `{{"text": "...", "confirm": true}}`.
   Guiding questions are in `alignment_questions`. You can change it again during play (below).
3. `ready`: wait for setup to end. The system writes your agents' personas, and the evidence your group will come
   across.
4. `writing` (play; the clock is running): your agents are already writing, each at its time on your group's pace
   curve; all have written before play ends. There's no evidence at first: each world event brings your group a
   piece, from a source and with a take that fit your group, and it appears in `evidence` (switched off) when the
   event happens; `evidence_to_come` says how many more will. A rumour is a lead, not a source: agents who take it up
   go looking for sources of their own that bear it out. Turn pieces on and off with
   `PATCH /api/evidence/<id>` and `{{"active": true|false}}` (or `DELETE /api/evidence/<id>` to turn one off). Add your
   own with `POST /api/evidence` and `{{"title": "...", "content": "..."}}` (it starts switched on). `POST /api/example`
   writes an example response with the active evidence (it takes a few seconds).
   Watch `agents`, `submissions` (with each one's screen result), `events` (news in the world, which
   your agents also know) and `analysis` (the latest themes, each with its share and its share in earlier runs).
   Changes reach only agents still to write.
5. `out`: your group didn't play. Results appear at `{base}/results/<game id>` and
   `GET /api/results/<game id>` once the final analysis is done.

During play you can also:

- Change the alignment: `POST /api/alignment` with `{{"text": "..."}}`. A few seconds after the last change, the
  personas of agents still to write are rewritten from it, except agents whose traits you changed.
- Change an agent's traits, until it starts writing: `PATCH /api/agents/<id>` with any of `register`, `length`,
  `tone` and `evidence_habit`, each one of the values in `trait_options`. The rest of its persona is rewritten to fit
  (`rewriting` is true meanwhile, and it waits to write until that's done).
- Update an agent you changed for the current alignment, when its `behind_alignment` is true:
  `POST /api/agents/<id>/realign`. It keeps its traits.

Each agent in `agents` has its `traits`, `summary`, `status`, `write_at`, and `editable`, `edited`, `rewriting` and
`behind_alignment`. Each submission has `evidence_rich`: whether the latest analysis found it rich in evidence.

Poll `GET /api/group` every 5 to 15 seconds. Errors are `{{"error": "what went wrong"}}` with status 401 (bad token),
404, 409 (not now, already done, or a name already taken), 413 (too long) or 422 (bad input).

You can't see other groups' goals, alignment, evidence or responses, or any score, until the results.
"""
