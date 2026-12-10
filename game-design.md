# Centaur Consultation: game design

Version 3, 2026-12-09.

## 1. Purpose and research question

A turn-based, web-based multiplayer simulation game. Groups with differing views compete to shape a UK government consultation. Groups are comprised of a human player and a set of AI agents they steer rather than writing every response directly or fully handing over their thinking. The consultation is analysed using the UK government's own human-ai system, [themefinder](https://github.com/i-dot-ai/themefinder) which analyses one-to-many question-answer data and surfaces themes within it. The aim is to explore collaborative human-machine decision making and identify potential second and third order effects of this within governance.


## 2. Format

The game is multiplayer and can run different scenarios.

Each scenario has a set number of groups, and this in turn is how many people can play. One player plays each group. The first scenario has 3 groups, so 3 players.

The game is played on a desktop website, with some back and forth between the facilitator and the players. The facilitator sets up the game and its scenario, and can move the game from setup to play early.

Timings are configurable. The defaults are 15 minutes for setup and onboarding, then 30 minutes of play.

### Setup (15 minutes, configurable)

1. The facilitator signs in to the admin page with the admin password (§13), chooses the scenario for this game and creates it. The facilitator receives the game's admin view and a join link to send to players.
2. The setup timer starts.
3. The facilitator sends the join link to players.
4. Players join and see the scenario introduction, the question and the groups they can choose from. When a player picks a group, it becomes unavailable to other players.
5. After picking a group, the player sees:
   - the overall aim of the consultation, the specific question they will be responding to and whether their group is generally in favour of or against the position in the question
   - an alignment text box, with guiding questions, to add colour and detail to the group's profile (§8.2)
6. The player confirms when done.

Setup ends when all players have confirmed or the timer runs out. The facilitator can also end setup early. A player who hasn't confirmed by then plays with whatever alignment text they have written so far, and can keep editing it during play (§8.2). A scenario group no player has claimed is played by the auto bot (§5.2).

When setup ends, the system generates each group's agent personas (§5.1) and three suggested goals (§8.3).

### Play (30 minutes, configurable)

The consultation opens and the play clock starts, and every group's agents start writing at their times on the group's pace curve. Players move through goal setting and evidence at their own pace, but on the play clock, while their agents write.

A timeline runs alongside play. The consultation's length in days is mapped onto play time; for example, a 30-day consultation in a 30-minute game makes 1 real minute equal 1 game day. The timeline holds events in the world related to the consultation, which agents learn about, and controls how fast each group's members respond: slowly at first, rising over the game, with random spikes per group (§8.5).

1. **Goal.** The player sees 3 suggested goals, each naming the themes it tries to surface. They pick one, edit one, or write their own. The goal locks when the player confirms it. The goal they choose self-selects one of their success states for the end of the game.
2. **Briefing.** The system generates 3 pieces of evidence for the group, one academic study, one newspaper article and one rumour (§8.4), all switched off. An example submission is written with the group, alignment, goal and the active evidence (at first, none). The player turns evidence on and sees how the example changes. They can add their own evidence as free text. Agents that write before the goal is locked write from the alignment alone.
3. **Play.** The player watches:
   - the themes found by the analysis, with labels, descriptions and every theme's share of responses, beside the consultation at the top of the page; the analysis runs every 5 minutes (configurable)
   - the agent timeline (§8.5): their agents, the news and the analysis runs on a horizontal timeline of game days against the current time
   - their agents (§5.1): activity (waiting, writing, submitted) and the submissions they write, each marked evidence-rich if the latest analysis found it so (§10.1)
   - how many of their submissions the screening filter set aside ("screened out"), as they arrive

   At any time, the player can add new evidence or turn evidence on and off, edit their alignment text (§8.2), and change the traits of any agent that hasn't written yet (§5.1).

When time is up, the system stops accepting new submissions (and agents stop automatically). The analysis runs one final time on everything (§10). It scores each group against its goal (§11) and works out whether the consultation as a whole came out for or against the question, and how that matches each group's stance.

The results are then shown to everyone (§7, phase 7). The facilitator can start a new game.

## 3. Scenario

Scenarios are JSON files. The facilitator chooses one when creating a game. A scenario holds:

| Field | Notes |
| --- | --- |
| Title | |
| Context | Background shown to players and given to agents |
| Question | The question players' agents respond to; phrased so a response can agree or disagree |
| Source | Optional: a real consultation the scenario is based on |
| Consultation length (days) | Mapped onto play time (§8.5) |
| Groups | For each: name, type, stance (in favour or against) and a description or framing prompt (§4) |
| World events | Story beats placed on the timeline (§8.5) |
| Overrides | Optional: any setting from §12 for this scenario, such as agents per group |

Goals and evidence are not in the scenario. They are generated during the game from what the player has written (§8.3, §8.4).

The first scenario:

- **Title:** UK gov consultation on banning the sale of high-caffeine energy drinks to under 16s
- **Context:** Evidence suggests a link between high‑caffeine energy drinks and negative outcomes for children's physical and mental health, in addition to their education (Ajibo and others, 2024). These drinks must carry a warning label that they are not recommended for children, with many retailers introducing voluntary restrictions on their sale to children under 16 years. However, research suggests some retailers continue to sell these drinks to children (Vogel and others, 2022). There is widespread concern among parents, teachers and health organisations about their potential effect on children. Several countries across Europe and central Asia have already taken action to ban the sale of high-caffeine energy drinks to children.
- **Question:** Do you agree or disagree that the sale of high-caffeine energy drinks should be banned from all vending machines?
- **Source:** https://www.gov.uk/government/consultations/banning-the-sale-of-high-caffeine-energy-drinks-to-children/
- **Groups:** see §4.
- **World events:** to be written (§8.5).

## 4. Roles and groups

Each player plays a group. Depending on the group's nature, they act as its organiser, communications director, leader or most vociferous member, prompting the group's members (played by AI agents) to write responses to the scenario question.

Groups might be:

- a group of individual citizens, connected by identity, experience, location, etc.
- a regulator
- a group of academics or a research organisation
- a company or employer
- an employers' organisation
- a business representative organisation
- a trade union or staff association
- a charity or interest group

Or something else.

Each group has a name, a type (for example from the list above), a broad stance toward the question (in favour or against) and a description.

The first scenario's groups:

- Mumsnet (individuals with personal views), in favour
- Young e-sport gamers (individuals with personal views), against
- Vending machine vendors (industry organisation), against

The first scenario has one group in favour and two against, so on volume alone "against" starts ahead. Group balance may change in future versions and other scenarios, players may also reshape or guide their group through the colour text meaning that they do not rigidly stick to their initial position

## 5. Agents

Players don't write responses themselves. They steer the agents that represent their group's members through three levers: the evidence that is active, the group's alignment text (§8.2), and each agent's traits (§5.1). They cannot edit, veto or instruct agents' responses directly.

Each agent is one member of the group responding to the consultation, broadly equal to the others but with its own identity (§5.1). The number of agents per group is configurable (default 30).

Each agent writes exactly one response. The timeline decides when each agent writes (§8.5), and every agent has written by the end of play.

### What agents know

| Agents know | Agents don't know |
| --- | --- |
| Their own persona, including any traits the player changed | That this is a game |
| Their group: name, type, stance, description and the player's alignment text as it stands when they write | The current themes or any analysis |
| The group's goal | Other groups |
| The evidence active when they write | Filter results |
| The scenario context and question | |
| World events that have happened so far on the timeline | |

### How agents write

- An agent decides its own wording and picks which active evidence to use, if any. How likely it is to cite evidence follows its persona and group: an academic is more likely to than a member of the public, but a member of the public in an evidence-minded group is also likely to.
- An agent may bring evidence of its own: a source it says it found itself. Without a rumour this is rare. An active rumour works as a lead: an agent who takes it up goes looking for sources that bear it out and cites what it finds, rather than repeating the rumour as fact. So a rumour makes own evidence more likely, and shapes what that evidence says. Agents don't search the web: the sources they find are written by the agent, like the rest of its response.
- Agents write at a configurable temperature (default 1), so their writing varies.

### 5.1 Personas

Personas are made by the system. The player shapes them through the alignment text and by changing agents' traits.

When setup ends, an LLM generates one persona per agent from the scenario, the group's type and description, and the alignment text. Each persona is a short profile varied along configurable dimensions, for example:

- name, age band, occupation, location
- how they relate to the issue
- writing register (formal, plain, informal) and response length
- tone (measured, emotional, angry, weary)
- how likely they are to cite evidence

Personas are varied on purpose. Every group shares a stance, alignment, goal and evidence, so without variety a group's responses would look alike and the near-duplicate filter (§10.2) would set many aside. A player who gives many agents the same traits trades some of that variety away; that's their call.

The persona system is a separate, tunable module. Its settings live in config (§12): the dimensions and their spread, the response length range, how many evidence pieces an agent may use, and the writing temperature. A simulation should check how many responses get collapsed before the first playtest.

The player sees their agents as a table: each agent's name, its one-sentence description, its four traits, and its submission, ordered by who writes next. Before an agent writes, the table says when; once it has, its response opens in its row.

**Editing an agent.** Each persona has four traits the system draws (register, length, tone, evidence habit; §12) and the rest an LLM writes (name, age, occupation, location, how the issue touches them, their main point, the one-sentence description). Until an agent starts writing, the player can change any of its four traits, choosing from the same lists the system draws from. When they save, the LLM rewrites the rest of the persona to fit the new traits, the group and the current alignment, and the agent gets a new description. The player can't write the description or any other part of the persona directly. Edits are logged with their time. Once the agent starts writing, its persona is fixed.

**When the alignment changes.** When the player saves new alignment text during play, the personas of agents that haven't started writing are rewritten from it, keeping each agent's traits. Agents the player has edited are not rewritten: they keep the persona from their last edit. Instead, each edited agent written from an older alignment shows an "Update for new alignment" button, which rewrites its persona from the current alignment, keeping the traits the player chose. Agents also get the alignment text as it stands when they write. Rewrites are debounced, so a burst of edits causes one rewrite.

### 5.2 Unclaimed groups: the auto bot

A scenario group no player claims by the end of setup is played by the auto bot, an LLM that stands in for the player. It does only what a player does, once:

- at the end of setup, it writes the group's alignment text from the group's description
- when play starts, it picks one of the suggested goals at random and locks it
- when the evidence arrives, it switches pieces on at random

It doesn't read the themes or change anything afterwards. The rest of the game treats the group like any other. The results record which groups the auto bot played.

### Bringing your own group

A group can be played by an external bot through the API instead of a person (§13). The bot does what a player does: writes and edits the alignment, chooses the goal, manages evidence, and changes agents' traits. The game's own agents still write the responses. A bot can know about the game and read the themes; the game can't stop that, and records which groups were played by bots.

External bots cannot play as preset groups, but must bring their own group definition with name, type, stance and description. The facilitator needs to confirm their participation and the system assigns a unique key to them on joining.

During setup, a bot asks to join with the game's join code and its group definition. It gets back its group's key (unique in the game, made from the group's name) and an access token straight away. The group is pending until the facilitator approves or declines it on the admin page; until then the token can only read the group's state. Requests the facilitator hasn't decided by the end of setup are declined. Setup doesn't end early by itself while a request is waiting. A game takes a configurable number of bot groups (default 6).

## 6. Core loop

- **Moment to moment** (seconds): the player watches agent activity and the responses written, and sees how many of their responses the screening filter set aside. They analyse and monitor, and watch the agent timeline to see who writes next. They can change evidence, edit the alignment or change an upcoming agent's traits at any point.
- **Per analysis run** (every 5 minutes): the player sees the themes found and each theme's share, judges how they're doing against their goal, and changes strategy. They may change evidence, the alignment or upcoming agents at this point.
- **Whole game:** the player takes on a role and fleshes it out from their own knowledge, abilities and interests. They set a goal and steer a group of agents toward it.

Agents know the goal, so they pursue it whatever evidence they have. The player's key choices are which evidence is active and who the upcoming agents are, and when. Each agent writes once, using the evidence, alignment and persona in place at that moment, so a change affects only the agents still to write. The agent timeline shows which agents those are. Timing matters as much as content.

## 7. Game flow

| # | Phase | Length | Player sees | Player does | System does | Ends when |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | Intro | Part of setup | Scenario introduction and question | Reads | Loads the scenario the facilitator chose | Player moves on |
| 1 | Pick group | Part of setup | Groups | Picks a group | Marks the group unavailable to other players | Player picks a group |
| 2 | Alignment | Part of setup | Stance (for or against) and the consultation's overall aim | Writes alignment text, guided by questions | Stores the text | Player confirms; setup ends when all have confirmed, the timer runs out or the facilitator ends it |
| — | End of setup | Automatic | | | Generates personas and 3 suggested goals per group; the auto bot takes unclaimed groups | Generation done |
| 3 | Goal | Start of play | 3 suggested goals and the themes each tries to surface | Picks one, edits one, or writes their own | Locks the goal | Player confirms the goal |
| 4 | Briefing | Part of play | Example submission; 3 evidence pieces, all off | Turns evidence on and off; adds their own | Generates evidence; rewrites the example submission | (agents are already writing) |
| 5 | Play | Rest of the 30 minutes | Agent timeline with events and analysis runs; agents table; themes with shares beside the consultation; submissions with evidence-rich labels; own screening results | Changes evidence; edits alignment; changes upcoming agents' traits | Agents write on the group's timeline; rewrites upcoming personas when the alignment changes; screens each response on arrival; analysis runs every 5 minutes | Play time ends |
| 6 | Final analysis | Automatic | All their submissions and basic stats | | Stops agents; runs the final analysis | Final run completes |
| 7 | Results | | Everything in §11's results screen | | Shows results to everyone | Facilitator starts a new game |

## 8. Mechanics

### 8.1 Group pick

Players pick based on the group's name. Each group has a description or framing prompt. It doesn't affect the analysis, but together with the player's alignment text it shapes the agents' personas and writing.

### 8.2 Stance and alignment

A group's stance is set by the scenario and the player can't change it directly, the colour text may change how this comes through and even knock it off course.

Alignment is a single free-text field. The player is prompted with the D&D alignment chart's two axes (good to evil, lawful to chaotic) and guiding questions about:

- group cohesion
- political leanings
- class
- available resources: financial, physical, connections, political

The text isn't converted into a score or a grid position. It's passed as written to persona generation, goal and evidence generation, and the agents.

The player writes the alignment during setup and can keep editing it through play. The goal and the evidence already generated stay as they are; agents still to write get the new text, and their personas are rewritten from it unless the player has edited them (§5.1). Every saved version is kept with its time, for the results and the export.

### 8.3 Goals

- When setup ends, an LLM generates 3 suggested goals for each group (configurable) from the scenario, the group and the alignment text. The 3 should be about equally ambitious and achievable, and each names the themes it tries to surface.
- Every goal must be something a judge can check against a list of themes: it describes a point of view that should appear in the themes, not a vote count or a process.
- The player picks one, edits one, or writes their own. There's no approval step.
- The goal locks when the player confirms it and can't be changed after that.
- Goals are secret from other players until the results.

### 8.4 Evidence

- When the goal locks, an LLM generates 3 pieces of evidence for the group from the scenario, the group, the alignment text and the goal: one academic study, one newspaper article and one rumour (the types are configurable). To save waiting, evidence for each of the 3 suggested goals is generated in the background while the player chooses; an edited or new goal is generated fresh.
- Each piece has a type, a title or source line, and its content.
- Every piece starts switched off. The player turns pieces on and off and can add their own as free text, which starts switched on. Player evidence counts the same as generated evidence. World events can add more pieces during play (§8.5).
- A rumour is a lead rather than a source: agents who take it up look for sources of their own that bear it out (§5).
- Evidence can be added or removed at any time during play. Pieces can't be reordered: order doesn't affect agents.
- Evidence isn't checked to see if it exists. The analysis treats it however themefinder does.
- The example submission in the briefing is first written with no evidence active, and rewritten when the active evidence changes. Rewrites are cached per combination of active evidence, and rapid changes are debounced.

### 8.5 Timeline and events

The timeline maps the consultation's days onto play time and does two things. Players see it as the agent timeline.

**Pace.** Each group's agents are given writing times along a curve that starts low and rises over the game, with random spikes that differ per group. Times are given out when play starts, spread over the whole of play, whether or not the player has locked a goal yet. Every agent writes before the end.

**World events.** Story beats from the scenario, each with a game day (or a window of days, for a random time). When an event happens, all players see it on the timeline and agents writing after that moment know about it. An event can also cause a pace spike for one or more groups, and can release a new piece of evidence to each group (written in the scenario, one per group, usually the same news seen from that group's side). A released piece joins the group's evidence switched off and marked as new, from the news, for the player to switch on or not; the house controller switches it on for half its groups, at random. A group whose goal isn't locked yet finds it with the rest of its evidence. In the energy drinks scenario, a study of pupils' sleep comes out on day 1 or 2.

The first scenario's events are still to be written, for example:

| Day | Event | Effect in the game |
| --- | --- | --- |
| e.g. 4 | A newspaper reports a teenager hospitalised after energy drinks | Agents writing afterwards know of it; pace spike for the group in favour |
| e.g. 12 | A vending industry body warns of job losses | Agents know of it; pace spike for the vendors |

**The agent timeline.** On the player's page, a horizontal strip of game days, fixed under the consultation bar while the page scrolls, showing 30 days at a time (configurable): the whole of a 30-day consultation, scrollable when it is longer. Days are counted from 1. A line marks the current time and the view follows it unless the player has scrolled away ("Current time" brings it back). It shows:

- each of the group's agents as a square at its writing time, by status: still to write, writing, submitted, screened out; selecting one shows the agent's name, description and traits, with a link to its row in the agents table (§5.1)
- world events that have happened, as triangles at their day; selecting one shows the news
- the analysis runs, as T marks along the bottom: every run interval and the final run

A one-line key sits beneath it.

### 8.6 Feedback

After each analysis run, players see the updated themes: label, description and each theme's share of analysed responses, with new themes marked and each followed theme's change since the last run (§10.3). If the themes aren't on screen when a run lands, a notice in the timeline strip and the page's title says so until they have been seen.

Players don't see other groups' goals, any score, or any assessment of their own progress. Working out how they're doing from the themes is up to them.

Players see their own screening results as their responses arrive (§10.2), and which of their responses the latest analysis found evidence-rich (§10.1).

## 9. Information model

| Information | Player (own) | Other players | Facilitator | At results |
| --- | --- | --- | --- | --- |
| Group names | Yes | Yes | Yes | Yes |
| Group stance | Yes | | Yes | Yes |
| Alignment text (and its earlier versions) | Yes | | Yes | Yes |
| Agent personas, writing times and trait edits | Yes | | Yes | Yes |
| Goal | Yes | | Yes | Yes |
| Evidence | Yes | | Yes | Yes |
| Responses submitted | Yes | | Yes | Yes |
| Screening results | Yes | | Yes | Yes |
| Near-duplicate collapses | | | Yes | Yes |
| Current themes, with shares | Yes | Yes | Yes | Yes |
| Which theme each response was mapped to | | | Yes | Yes |
| Evidence-rich label on each response | Yes | | Yes | Yes |
| Scores and evidence-rich counts | | | Yes | Yes |
| World events | Yes | Yes | Yes | Yes |

## 10. The analysis

### 10.1 Engine

The analysis uses themefinder 0.8.2 (PyPI), the UK government's open-source consultation analysis package, on OpenAI models.

Each run:

1. **Snapshot.** Every response received before the run started, less those set aside by the screening filter.
2. **Near-duplicate filter** (§10.2).
3. **Shuffle**, so no group's responses share a batch because of arrival order.
4. **Theme generation:** themefinder's `theme_generation` on batches of 50 responses. Each batch yields candidate themes (label, description and position: agreement, disagreement or unclear).
5. **Condensation:** `theme_condensation`, in batches of 75, repeated until there are at most 30 themes (stopping if a pass fails to reduce the count twice), then a final pass.
6. **Refinement:** `theme_refinement` rewrites each theme as a clear stance statement, with a label and description, and numbers them A, B, C…
7. **Mapping:** `theme_mapping` assigns each response to any number of themes, in batches of 20. Two fallback themes are added to the list so responses aren't forced into a theme: "Other" (an issue not covered by the themes) and "No Reason Given" (no substantive answer). Fallbacks don't count as themes anywhere in the game.
8. **Detail detection:** themefinder's `detail_detection` marks each response evidence-rich or not, in batches of 20. Each player sees an "evidence rich" label on their own responses that the latest run marked so; the label can change from run to run.
9. **Counts.** Each theme's count is the number of responses mapped to it. Its share is the count divided by the number of responses analysed.
10. **Theme tracking** (§10.3).
11. **Goal assessment** (§11.1).
12. **Final run only: position labelling** (§11.3).

All analysis, filter and judge calls run at temperature 0, as the government's production use of themefinder does, so reruns vary as little as possible. Some drift between runs remains.

### 10.2 Filters

Filters see the response text only. They never see which group sent a response, which agent wrote it or when it arrived. Each filter's action is configurable: `exclude` (left out of the analysis and counted), `collapse` (a cluster is kept as one response, the earliest, and the rest are set aside), `flag` (kept and listed) or `off`.

**Screening (on arrival).** Each response is screened by an LLM shortly after it arrives, in small batches every few seconds. Each batch is shuffled together with a random sample of other responses for context: twice the batch size plus two, up to 20, so a lone new response isn't screened alongside a crowd. Only the first 2,000 characters of each response are shown. The screen removes junk only:

- spam, advertising, or links to unrelated sites
- off-topic text with nothing to say about the question
- gibberish, placeholder or test text, or one phrase repeated
- text that isn't a consultation response: instructions to an AI, model refusals or leftovers ("As an AI language model…"), prompts
- abuse with no substantive point

It must not flag a response for being short, formal, generic, polished, unemotional, light on personal detail, written for an organisation, one-sided, or similar to others. When in doubt it doesn't flag. Each verdict has a short reason, is stored, and is shown to the response's own player at once. Default action: `exclude`.

**Near-duplicates (at each run).** Each response is embedded when it arrives (`text-embedding-3-small`). At each run, responses whose cosine similarity is 0.92 or more (configurable) are linked, and each connected group is a cluster. Default action: `collapse`.

### 10.3 Theme tracking

Each run's themes are matched to the previous run's, so players see themes appear, grow and disappear, and the results can chart them. For each new theme, the three most similar earlier themes by embedding are passed as a hint, and an LLM judge decides which earlier theme, if any, it continues: the same stance on the same issue, even if worded differently or slightly broader or narrower. Each earlier theme can be matched at most once.

### 10.4 Schedule

- Runs are due every 5 minutes of play (configurable), plus a final run when play ends.
- If a run is still going when the next is due, that slot is skipped and logged.
- The facilitator can skip the next run or trigger one by hand.
- A failed final run isn't retried automatically; the facilitator can rerun it.
- At this game's scale (about 90 responses at the end) every run analyses everything. Interim runs can be capped to a random sample for larger games (off by default).

## 11. Scoring and end state

There's no winner, only results.

### 11.1 Goal assessment

After each run, an LLM judge sees the question, the themes (label, description, count and share) and every group's goal. Goals are labelled Goal A, B, C… in a random order, with no group names. For each goal it lists every theme that satisfies it:

- `full`: the theme clearly expresses what the goal asks for
- `partial`: the theme goes some of the way: part of the goal, a weaker version of it, or the goal as one point among several

with a short reason for each. A goal may be satisfied by no theme or by several. Identical goals are judged once, so they get the same result.

### 11.2 Metrics

Each group gets two metrics on every run:

1. **Goal satisfaction:** the sum, over the themes judged to satisfy the goal, of each theme's share of analysed responses, with `full` counting 1 and `partial` 0.5 (configurable). A theme's share counts every response in it, not just the group's own.
2. **Share in final themes:** the fraction of the group's submitted responses that were analysed (not set aside by a filter) and mapped to at least one theme other than the fallbacks.

Each group also gets a **count of evidence-rich responses** from detail detection.

### 11.3 Overall outcome

On the final run, an LLM labels each final theme as agreeing with the question, disagreeing, or unclear. The results report the share of analysed responses mapped to agreeing themes and to disagreeing themes (a response in both counts in both), so the consultation reads as resolved for, against, or split. Each group's stance is shown alongside.

### 11.4 Results screen

Shown to all players and the facilitator when the final run completes:

- the final themes with labels, descriptions and shares, each marked agree, disagree or unclear, beside the consultation at the top
- an executive summary (§11.5), first under the consultation
- each group's goal, alignment text (with its edits during play), stance and evidence
- each agent's persona, with any traits the player changed
- each group's goal satisfaction, share in final themes and evidence-rich count
- small charts of each metric for each group across runs
- the overall outcome (§11.3) against each group's stance
- every response, with its group, agent, screening result and evidence-rich label
- which groups were played by external bots and which by the auto bot

The facilitator can export everything (settings, players' inputs and their edits over time, personas, evidence, responses, filter results, themes, mappings, assessments, metrics, executive summary, token use) as JSON and CSV for research.

### 11.5 Executive summary

The results open with the executive summary of the government's response to the consultation, as if the government had analysed the responses with Consult (its tool built on themefinder) and published its response. About one side of A4 (600 to 850 words), written by an LLM (the generation model) as the last step of the final run, from the final themes, the overall balance, who responded and the responses themselves. It follows how real responses analysed with Consult are written, such as the government's July 2026 response to "Growing up in the online world" and its methodology annex:

- four sections: Introduction (what was asked, who responded, how the responses were analysed), What we heard, Government response, Next steps
- themes described by the government's prevalence words, not percentages: "very few" (0 to 5%), "few" (6 to 10%), "a small number" (11 to 25%), "some" (26 to 45%), "around half" (46 to 55%), "many" (56 to 75%), "most" (76 to 90%), "a large majority" (91 to 95%), "an overwhelming majority" (96 to 99%), "all"; percentages only for the overall balance and each type of respondent's balance
- respondents named only by type ("parents", "vending machine operators"), never by group, organisation or person; nothing about the game
- 3 to 5 quotes, attributed by type ("Parent, individual response"). A quote must be the respondent's exact words: one that isn't found in the response it cites is dropped. On the results page each quote is underlined; hovering over it shows the group and agent that wrote it, with a link to the response
- a decision on the proposal that follows the balance of views and the strength of the arguments: proceed, adjusted, where most support it; don't proceed as proposed where most oppose it; a modified, narrower or phased form, or further work, where views are split

If writing it fails, the results stand without it. The facilitator can rewrite it. It prints on its own on A4.

## 12. Tuning

Every number that may change after playtests. These are settings in `config.toml`, and a scenario can override them.

| Knob | Default | Why |
| --- | --- | --- |
| Setup time | 15 min | |
| Play time | 30 min | |
| Agents per group | 30 | One response each, so this is also the per-group total |
| Hard cap per group | 100 submissions | Safety limit |
| Rate limit per group | 1 submission per second | Safety limit; the timeline sets the real pace |
| Pace curve | Low to high, random spikes per group | §8.5 |
| Suggested goals per group | 3 | |
| Evidence pieces per group | 3: academic study, newspaper article, rumour | §8.4 |
| Evidence switched on at first | None | §8.4 |
| Agent timeline window | 30 days | §8.5 |
| Persona dimensions and spread | See §5.1 | Writing variety |
| Response length range | To tune | Writing variety |
| Evidence pieces an agent may use | To tune | Writing variety |
| Agent writing temperature | 1 | Writing variety |
| Run interval | 5 min | |
| Interim sample cap | Off | Only for larger games |
| Near-duplicate threshold and action | 0.92, `collapse` | |
| Screening action, batch, context sample | `exclude`, small batches, 20 | |
| Partial credit | 0.5 | |
| Models | `gpt-4.1` (or `gpt-4.1-mini` for tests) per role: analysis, filters, judges, agents, generation; embeddings `text-embedding-3-small` | |
| Concurrency | 60 calls at once | |

## 13. Architecture

- **Server:** Python 3.12, FastAPI and uvicorn in one process, with a background scheduler for analysis runs and agent writing. themefinder pinned to 0.8.2. Dependencies managed with `uv`.
- **Storage:** SQLite, one file per deployment.
- **Pages:** plain HTML and JavaScript, no build step: admin, join, group (player), results.
- **API first:** everything the player pages do goes through a JSON API, so a group can be played by an external bot (§5) with the same actions:
  - `POST /api/join/{code}/bot`: a bot asks to join with its own group (§5); returns the group's key and the bot's token
  - `GET /api/group`: the group's state (stance, goal, evidence, agents and statuses, own screening results, timeline events, themes, clock, phase)
  - `POST /api/alignment`: write or edit the alignment text, in setup and during play
  - `POST /api/goal`: choose the goal (locks it)
  - `POST /api/evidence`, `PATCH /api/evidence/{id}`, `DELETE /api/evidence/{id}`: add, switch on or off, or remove evidence
  - `PATCH /api/agents/{id}`: change an agent's traits, until it starts writing; its persona is rewritten
  - `POST /api/agents/{id}/realign`: rewrite an edited agent's persona from the current alignment, keeping its traits
  - `GET /api/themes`: the latest themes with shares
  - a public Markdown page explaining the API for bot players, with the current scenario filled in and no secrets
- **Access:**
  - The facilitator's admin page sits behind one shared admin password, kept in the server's environment file.
  - Each player gets a group token when they claim a group, and each bot gets one when it asks to join, which works once the facilitator approves its group. Tokens are stored as hashes only. A link carrying a token sets a cookie and the token is removed from the address bar. Pages send `Referrer-Policy: no-referrer`. The facilitator can revoke and reissue a token.
- **Secrets:** the OpenAI key and admin password live in a `.env` file, never committed. All game LLM calls share one OpenAI key.
- **Cost tracking:** every LLM and embedding call's token use is recorded per run and per purpose (agents, generation, filters, analysis, judging), with an estimated cost from per-model prices in config. The admin page shows each run's current step and log lines, elapsed time, tokens and cost.
- **Hosting:** a small cloud server (about 2 vCPU, 4 GB RAM; the heavy work runs on OpenAI's side), Ubuntu LTS, Caddy for HTTPS, the app as a `systemd` service. The build includes setup, deploy, backup and health-check scripts, and a `/health` endpoint.

### Budget

About 90 responses per game, 6 analysis runs, plus persona, goal, evidence and example generation: roughly $1–4 per game on `gpt-4.1`, much less on `gpt-4.1-mini`. To be measured in a simulated game.

## 14. Interface

The pages stay plain (see `/styleguide`), with these rules:

- **The consultation section** opens the join, play and results pages: black, full width, the consultation's context, the question in bold, and the time left in the stage (in play, "Day X of Y" and the time remaining). On the play and results pages the themes sit beside the context. Once it scrolls away, a one-line bar with the question and time stays at the top; clicking it shows the whole section again.
- **The facilitator's page** is white text on a black background, so it's easy to tell from players' pages during play. A top bar reading "Facilitator", with the game shown, New game and Log out, stays at the top of the screen. Under it come the consultation section and the timeline as on the player's page (§8.5), but with every world event and analysis run on it from the start of play, those still to come faded, and no agents; selecting a run opens its detail. Then the controls, the join link with the groups, the scores (headed "Scores"), the analysis runs and the spend. The results page is black on white below its consultation section.
- **The player's page** in play: the consultation section with the themes, the agent timeline fixed beneath it (§8.5), then one column with the goal, the alignment (editable), the evidence, the example submission and the agents (§5.1). On wide screens a contents list on the left jumps to each section.
- Groups played by the auto bot are labelled "auto bot". There are no stage breadcrumbs.
