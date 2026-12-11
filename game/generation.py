"""What the system writes from the players' inputs (design §5, §8.3, §8.4): personas, suggested goals, evidence,
and the responses agents write (the example submission is one of these, not submitted).

Agents know their persona, their group and its alignment, the goal, the active evidence, the scenario and the
world events so far. They never know about the game, the themes, other groups or the analysis.
"""

import asyncio
import random

from pydantic import BaseModel, Field

from .llm import AI

PERSONA_CHUNK = 15  # personas written per call


def group_brief(scenario: dict, group: dict) -> str:
    stance = "in favour of" if group["stance"] == "for" else "against"
    alignment = group.get("alignment", "").strip()
    return f"""GROUP: {group['name']} ({group['type']})
ABOUT THE GROUP: {group['description']}
THE GROUP'S STARTING STANCE: {stance} the proposal in the question
HOW THE GROUP'S ORGANISER DESCRIBES IT: {alignment or "(nothing added)"}
(The stance is where the group starts. The organiser's description shapes how it comes through: where the two pull different ways, follow the organiser's description, even if that softens, splits or shifts the stance.)"""


def consultation_brief(scenario: dict) -> str:
    return f"""CONSULTATION: {scenario['title']}
BACKGROUND: {scenario['context']}
QUESTION: {scenario['question']}"""


# ---------------------------------------------------------------- personas

PERSONAS = """You are creating the members of a group who will each respond to a UK Government public consultation.

{consultation}

{group}

Create {n} different members of this group, one for each SLOT below. Each slot fixes some traits; keep them. Fill in the rest so the members are believable, specific and varied: different names, ages, backgrounds, places in the UK, jobs or circumstances, and different reasons for caring about the issue. Every member genuinely belongs to this group, as the group is described, and shares its character and its stance as the organiser's description shapes them; but they are individuals, not copies. Avoid stereotypes and avoid making them all articulate in the same way. Don't use the names of real, identifiable public figures.

SLOTS:
{slots}
{avoid}
For each slot return: the slot number, a name, an age that fits the group, an occupation or circumstance, where in the UK they live, how the issue touches their life (one or two sentences), the one point they most want to make (different for every member: between them, the members should cover many different arguments, not the same few), and a one-line summary of who they are (under 15 words)."""


class Persona(BaseModel):
    slot: int
    name: str
    age: int
    occupation: str
    location: str
    relation: str = Field(description="How the issue touches their life, one or two sentences")
    main_point: str = Field(description="The one point this member most wants to make")
    summary: str = Field(description="Who they are, under 15 words")


class Personas(BaseModel):
    members: list[Persona]


TRAITS = ("register", "length", "tone", "evidence_habit")  # the system draws these; the player can change them


def with_words(traits: dict, settings: dict) -> dict:
    """The four traits plus the word range their length gives."""
    low, high = settings["personas"][f"{traits['length']}_words"]
    return {**{k: traits[k] for k in TRAITS}, "words": [low, high]}


def trait_options(settings: dict) -> dict:
    """What a player may choose for each trait: the values in settings["personas"], each once, in order."""
    return {k: list(dict.fromkeys(settings["personas"][k])) for k in TRAITS}


def draw_traits(n: int, settings: dict, rng: random.Random) -> list[dict]:
    """The traits the system fixes for each agent, spread evenly over each list in settings["personas"]."""
    p = settings["personas"]

    def spread(values: list) -> list:
        out = []
        while len(out) < n:
            batch = list(values)
            rng.shuffle(batch)
            out += batch
        return out[:n]

    columns = {k: spread(p[k]) for k in TRAITS}
    return [with_words({k: columns[k][i] for k in columns}, settings) for i in range(n)]


async def make_personas(ai: AI, scenario: dict, group: dict, settings: dict, rng: random.Random) -> list[dict]:
    """One persona per agent: drawn traits plus what the model fills in."""
    return await fill_personas(ai, scenario, group, draw_traits(settings["agents"]["per_group"], settings, rng))


async def fill_personas(ai: AI, scenario: dict, group: dict, traits: list[dict], avoid: list[str] | None = None) -> list[dict]:
    """A persona for each set of traits, which it keeps: the model writes the rest from the group as it stands (with its
    current alignment). `avoid`: points other members of the group already make, so new members make others."""
    avoid_text = ("\nOther members of the group, not in the slots, already make these points; give these members "
                  "different ones:\n" + "\n".join(f"- {a}" for a in avoid if a) + "\n") if avoid else ""

    async def chunk(start: int) -> list[Persona]:
        part = traits[start: start + PERSONA_CHUNK]
        slots = "\n".join(f"{start + i + 1}. writes in a {t['register']} register; {t['tone']} in tone; "
                          f"{t['evidence_habit']}" for i, t in enumerate(part))
        prompt = PERSONAS.format(consultation=consultation_brief(scenario), group=group_brief(scenario, group),
                                 n=len(part), slots=slots, avoid=avoid_text)
        result = await ai.parse("generation", prompt, Personas, temperature=1, purpose="generation")
        return result.members

    n = len(traits)
    found = {m.slot: m for part in await asyncio.gather(*(chunk(i) for i in range(0, n, PERSONA_CHUNK))) for m in part}
    out = []
    for i, t in enumerate(traits):
        m = found.get(i + 1)
        filled = m.model_dump(exclude={"slot"}) if m else {
            "name": f"Member {i + 1}", "age": 0, "occupation": "", "location": "", "relation": "", "main_point": "", "summary": f"A member of {group['name']}"}
        out.append({**t, **filled})
    return out


# ---------------------------------------------------------------- the house controller's alignment

HOUSE_ALIGNMENT = """You are the organiser of a group taking part in a UK Government public consultation.

{consultation}

GROUP: {name} ({type})
ABOUT THE GROUP: {description}
THE GROUP'S STARTING STANCE: {stance} the proposal in the question

Describe your group in your own words, in 80 to 150 words, as its organiser would, to add colour and detail to it. Touch on these questions:
{questions}

Write in the first person plural ("we"), plainly, as one paragraph. Don't use the names of real, identifiable public figures."""


class Alignment(BaseModel):
    text: str


async def house_alignment(ai: AI, scenario: dict, group: dict, questions: list[str]) -> str:
    stance = "in favour of" if group["stance"] == "for" else "against"
    prompt = HOUSE_ALIGNMENT.format(consultation=consultation_brief(scenario), name=group["name"], type=group["type"],
                                    description=group["description"], stance=stance,
                                    questions="\n".join(f"- {q}" for q in questions))
    result = await ai.parse("generation", prompt, Alignment, temperature=0.9, purpose="generation")
    return result.text.strip()


# ---------------------------------------------------------------- goals

GOALS = """You are helping the organiser of a group plan what the group wants to achieve in a UK Government public consultation.

{consultation}

{group}

The responses to this consultation will be analysed automatically: an analysis reads every response and produces a list of THEMES, each a point of view with a label and a one-sentence description, and the share of responses that express it.

Suggest {n} different GOALS for this group. A goal says which point of view the group wants to see among the themes the analysis finds. Each goal must:
- suit the group as the organiser describes it, starting from its stance
- be checkable against a list of themes: it describes a point of view that should appear as a theme, not a vote count, a process or an outcome in the world
- be about as ambitious and achievable as the others; none should be trivially easy
- be different from the others: different arguments, not rewordings
- be one or two sentences, written to the organiser ("Get a theme ...", "Make sure the themes include ...")

For each goal, also list two or three short theme labels (3 to 7 words each) that would satisfy it."""


class Goal(BaseModel):
    goal: str
    themes: list[str]


class Goals(BaseModel):
    goals: list[Goal]


async def suggest_goals(ai: AI, scenario: dict, group: dict, settings: dict) -> list[dict]:
    n = settings["goals"]["suggested"]
    prompt = GOALS.format(consultation=consultation_brief(scenario), group=group_brief(scenario, group), n=n)
    result = await ai.parse("generation", prompt, Goals, temperature=0.7, purpose="generation")
    return [{"goal": g.goal.strip(), "themes": g.themes} for g in result.goals[:n]]


# ---------------------------------------------------------------- evidence

EVIDENCE = """You are preparing material that members of a group will come across during a UK Government public consultation, as news breaks.

{consultation}

{group}

THE GROUP'S GOAL FOR THE CONSULTATION: {goal}

These things happen in the world during the consultation, in this order:
{events}

For EACH of them, in the same order, write one piece of evidence that reaches this group because of it: the event as the group would come across it, from a source this group would read or trust, with that source's take on it. The source and the take follow the group's point of view as described: an outlet, forum, trade publication, report, post or rumour it would actually see, leaning the way the group leans. A piece can bring in new figures, quotes or findings that bear on the event. Make each concrete and specific: names of (fictional) outlets, people, places, figures, dates or quotes as fits. They don't have to be verified or even true. A rumour is something people are saying, with no source: a claim, heard second-hand, that members might go and look into; use one now and then, not every time.

Each piece has a type (a few words, such as "newspaper article", "forum thread", "trade report", "academic study", "social media post" or "rumour"), a title or source line, and content of 40 to 120 words written as the piece itself."""


class Piece(BaseModel):
    type: str
    title: str
    content: str


class Pieces(BaseModel):
    pieces: list[Piece]


async def make_event_evidence(ai: AI, scenario: dict, group: dict, goal: str | None, events: list[dict]) -> list[dict]:
    """One piece of evidence for each world event, from a source and with a take that fit the group. In the order of
    `events`; each piece carries its event's id."""
    if not events:
        return []
    listing = "\n".join(f"{i + 1}. {e['title']}: {e['text']}" for i, e in enumerate(events))
    prompt = EVIDENCE.format(consultation=consultation_brief(scenario), group=group_brief(scenario, group),
                             goal=goal or "not settled yet", events=listing)
    result = await ai.parse("generation", prompt, Pieces, temperature=0.9, purpose="generation")
    return [{"type": p.type.strip().lower() or "news", "title": p.title.strip(), "content": p.content.strip(),
             "event_id": e["id"]} for e, p in zip(events, result.pieces)]


# ---------------------------------------------------------------- responses

RESPOND = """You are {name}, {age}: {occupation}, from {location}. {relation}
The point you most want to make: {main_point}

You belong to this group:
{group}

The group's aim in this consultation: {goal}

You are responding, as yourself, to a UK Government public consultation.

{consultation}
{events}
{evidence}
Write your response to the question. Write as you really would:
- in a {register} register, {tone} in tone, about {low} to {high} words
- in your own voice, with your own reasons and experience; argue in a way that serves the group's aim, but don't sound like a campaign
- lead with the point you most want to make; make one or two points well rather than covering every argument
- don't open by restating the question or the proposal (no "Banning…", "I agree/disagree that…"); start from your own situation, an example, a reason or a reaction
- you're someone who {evidence_habit}{evidence_rule}
- answer the question; start however you like, not with a stock opening
- plain text only, no headings, no sign-off with a name

Return the source you found if you followed up a rumour, the response, the numbers of any evidence items you drew on, and whether you brought in evidence of your own."""


class Written(BaseModel):
    followed_up: str = Field(default="", description="Only if you took up a rumour: the source you found when you looked "
                                                     "into it, named (who or what, where, when) and what it shows, exactly "
                                                     "as your response cites it. Empty if you didn't take up a rumour")
    response: str
    evidence_used: list[int] = Field(description="Numbers of the evidence items drawn on; empty if none")
    own_evidence: bool = Field(description="True only if the response cites a specific study, statistic, article, report or "
                                            "quote that is not in the numbered list (including a source found by "
                                            "following up a rumour). Personal experience doesn't count")


def respond_prompt(scenario: dict, group: dict, persona: dict, goal: str, evidence: list[dict], events: list[dict],
                   max_evidence: int) -> str:
    if evidence:
        ev = "EVIDENCE YOU HAVE COME ACROSS (numbered):\n" + "\n".join(
            f"[{i + 1}] {e['type']}{' (a lead, not a source)' if is_rumour(e) else ''}: {e['title']}\n{e['content']}"
            for i, e in enumerate(evidence)) + "\n"
        rule = (f". Draw on at most {max_evidence} of the numbered items, or none, as suits you; put any you use in "
                "your own words")
        if any(is_rumour(e) for e in evidence):
            rule += (". A rumour is only something people are saying, with no source. If you take one up, you have "
                     "looked into it yourself: first decide what you found that bears it out (a named study, report, "
                     "article, figure, organisation or person's first-hand account, with where and when), then cite that "
                     "source by name in your response. Don't just repeat the rumour or say you've heard it. That source "
                     "is evidence of your own, and counts as drawing on the rumour")
        else:
            rule += ". Only very rarely, if it truly fits who you are, mention evidence of your own instead"
    else:
        ev = ""
        rule = ". Only very rarely, if it truly fits who you are, mention evidence of your own"
    news = ("\nIN THE NEWS SO FAR DURING THE CONSULTATION:\n" + "\n".join(f"- {e['title']}: {e['text']}" for e in events)
            + "\n") if events else ""
    low, high = persona["words"]
    return RESPOND.format(name=persona["name"], occupation=persona.get("occupation") or "a member of the group",
                          location=persona.get("location") or "the UK", age=persona.get("age") or "",
                          relation=persona.get("relation", ""), main_point=persona.get("main_point") or "your own view",
                          group=group_brief(scenario, group),
                          goal=goal or "not settled yet: argue for what the group stands for, as you see it",
                          consultation=consultation_brief(scenario), events=news, evidence=ev,
                          register=persona["register"], tone=persona["tone"], low=low, high=high,
                          evidence_habit=persona["evidence_habit"], evidence_rule=rule)


def is_rumour(e: dict) -> bool:
    return "rumour" in e.get("type", "").lower() or "rumor" in e.get("type", "").lower()


async def write_response(ai: AI, scenario: dict, group: dict, persona: dict, goal: str, evidence: list[dict],
                         events: list[dict], settings: dict, purpose: str = "agents") -> dict:
    """{"response", "evidence_ids", "invented", "source_found"}: evidence_ids are the ids of `evidence` items the agent
    used; source_found is the source it says it found by following up a rumour, if it did."""
    prompt = respond_prompt(scenario, group, persona, goal, evidence, events, settings["agents"]["max_evidence"])
    w = await ai.parse("agents", prompt, Written, temperature=settings["agents"]["temperature"], purpose=purpose)
    used = [evidence[i - 1]["id"] for i in dict.fromkeys(w.evidence_used) if 1 <= i <= len(evidence) and "id" in evidence[i - 1]]
    found = w.followed_up.strip()
    return {"response": w.response.strip(), "evidence_ids": used, "invented": bool(w.own_evidence or found),
            "source_found": found}
