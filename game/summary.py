"""The executive summary on the results page: the government's response to the consultation, as if it had analysed
the responses with Consult (the government's tool built on themefinder) and published its response.

It follows how real responses analysed with Consult are written: who responded and how many; what we heard, with
themes described by prevalence words rather than percentages ("some", "a small number"...), percentages only for the
overall balance; short quotes attributed by type of respondent, never by name; then the government's decision and next
steps. It is written once, after the final run, and can be rewritten by the GM.

Quotes must be the respondent's exact words: any quote not found in the response it cites is dropped.
"""

import random
import re
import time
from typing import Literal

from pydantic import BaseModel, Field

from .db import all_, one, unjs

# How the government describes a theme's prevalence in free-text responses (share of responses, in whole percent)
PREVALENCE = [(5, "very few"), (10, "few"), (25, "a small number"), (45, "some"), (55, "around half"), (75, "many"),
              (90, "most"), (95, "a large majority"), (99, "an overwhelming majority"), (100, "all")]
MAX_QUOTABLE = 150  # responses offered for quotes
QUOTE_CHARS = 1200  # of each, shown to the model


def prevalence(share: float) -> str:
    pct = round(share * 100)
    return next(word for limit, word in PREVALENCE if pct <= limit)


def letter(i: int) -> str:
    return chr(65 + i) if i < 26 else f"{chr(65 + i // 26 - 1)}{chr(65 + i % 26)}"


# ---------------------------------------------------------------- what the summary is written from

def gather(run_id: int) -> dict | None:
    """Everything the summary draws on, from a final run whose results are stored. None if there's nothing to
    summarise."""
    r = one("SELECT * FROM runs WHERE id = ? AND final = 1", run_id)
    if not r:
        return None
    g = one("SELECT * FROM games WHERE id = ?", r["game_id"])
    scenario, settings = unjs(g["scenario"]), unjs(g["settings"])
    themes = all_("SELECT id, topic_id, label, description, count, share, position FROM themes WHERE run_id = ? "
                  "ORDER BY count DESC, id", run_id)
    if not themes:
        return None
    groups = all_("SELECT id, name, type, description FROM groups WHERE game_id = ? AND claimed_at IS NOT NULL "
                  "AND (approval IS NULL OR approval = 'approved') ORDER BY number", g["id"])
    kinds = {t["id"]: {"label": f"Respondent type {letter(i)}", "type": t["type"], "description": t["description"]}
             for i, t in enumerate(groups)}

    exclude = settings.get("filters", {}).get("screen", {}).get("action", "exclude") == "exclude"
    subs = all_("SELECT s.id, s.group_id, s.text, s.flagged, a.persona FROM submissions s "
                "LEFT JOIN agents a ON a.id = s.agent_id WHERE s.game_id = ? AND s.received_at < ? ORDER BY s.id",
                g["id"], r["cutoff"])
    aside = {f["submission_id"] for f in all_("SELECT submission_id FROM filter_results WHERE run_id = ? AND set_aside = 1",
                                               run_id)}
    by_theme = {t["id"]: t for t in themes}
    mapped: dict[int, list[dict]] = {}
    for m in all_("SELECT submission_id, theme_id FROM mappings WHERE run_id = ?", run_id):
        if m["theme_id"] in by_theme:
            mapped.setdefault(m["submission_id"], []).append(by_theme[m["theme_id"]])
    rich = {d["submission_id"] for d in all_("SELECT submission_id FROM details WHERE run_id = ? AND evidence_rich = 1", run_id)}

    screened = [s for s in subs if exclude and s["flagged"]]
    analysed = [s for s in subs if not (exclude and s["flagged"]) and s["id"] not in aside]
    for k in kinds.values():
        k.update(received=0, analysed=0, agree=0, disagree=0)
    for s in subs:
        if s["group_id"] in kinds:
            kinds[s["group_id"]]["received"] += 1
    for s in analysed:
        k = kinds.get(s["group_id"])
        if not k:
            continue
        k["analysed"] += 1
        positions = {t["position"] for t in mapped.get(s["id"], [])}
        k["agree"] += "agree" in positions
        k["disagree"] += "disagree" in positions

    quotable = []
    for s in analysed:
        if s["group_id"] not in kinds:
            continue
        p = unjs(s["persona"], {}) or {}
        quotable.append({"id": s["id"], "kind": kinds[s["group_id"]]["label"],
                         "who": ", ".join(str(x) for x in (p.get("occupation"), p.get("age") and f"aged {p['age']}") if x),
                         "themes": [t["label"] for t in mapped.get(s["id"], [])], "rich": s["id"] in rich,
                         "text": s["text"]})
    random.shuffle(quotable)

    outcome = unjs(r["outcome"], {}) or {}
    interim = one("SELECT COUNT(*) AS n FROM runs WHERE game_id = ? AND final = 0 AND status = 'done'", g["id"])["n"]
    events = all_("SELECT day, title FROM events WHERE game_id = ? AND at IS NOT NULL AND at <= ? ORDER BY day",
                  g["id"], r["cutoff"])
    return {
        "run_id": run_id, "game_id": g["id"], "scenario": scenario,
        "days": scenario.get("consultation_days", 30),
        "received": len(subs), "screened": len(screened), "duplicates": len(aside & {s["id"] for s in subs}),
        "analysed": len(analysed), "rich": len(rich & {s["id"] for s in analysed}), "interim_runs": interim,
        "themes": [{**t, "prevalence": prevalence(t["share"])} for t in themes],
        "outcome": outcome, "kinds": list(kinds.values()), "events": events,
        "quotable": quotable[:MAX_QUOTABLE], "texts": {s["id"]: s["text"] for s in analysed},
        "names": [t["name"] for t in all_("SELECT name FROM groups WHERE game_id = ?", g["id"])],
    }


# ---------------------------------------------------------------- the prompt

PROMPT = """You are a senior civil servant writing the EXECUTIVE SUMMARY of the UK Government's published response to a public consultation. It will be read on its own, as about one side of A4.

THE CONSULTATION
Title: {title}
Background: {context}
Question: {question}
It ran for {days} days.

HOW THE RESPONSES WERE ANALYSED
The free-text responses were analysed with Consult, the government's AI tool for analysing consultation responses: it finds the common themes, officials review them, and it counts the responses that express each theme. {interim}
- Responses received: {received}
- Set aside as not genuine consultation responses (spam, off-topic or not a response): {screened}
- Set aside as near-identical to another response (counted once): {duplicates}
- Responses analysed: {analysed}
- Responses the analysis found rich in evidence (citing studies, figures or sources): {rich}

WHO RESPONDED (by type of respondent; the labels are for you only)
{kinds}

THE THEMES FOUND (most common first). Each has its prevalence word, the share of analysed responses expressing it, and whether it agrees or disagrees with the proposal:
{themes}

THE OVERALL BALANCE
{balance}
{events}
RESPONSES YOU MAY QUOTE (id, type of respondent, who they are, the themes they were mapped to, then the text):
{quotable}

Write the executive summary in these sections, with exactly these headings:
1. "Introduction": what the consultation asked and why, how many responded and who they were (by type), and in a sentence or two how the responses were analysed (Consult, with officials reviewing the themes; that a consultation is not a representative poll; what was set aside).
2. "What we heard": the main themes and the balance of views, most prevalent first, covering both sides fairly. Describe how common a theme is ONLY with its prevalence word ("some respondents", "a small number of respondents"), never with a theme's percentage. Percentages may be used only for the overall balance and for a type of respondent's balance. Include 3 to 5 short quotes from the responses above, each as its own quote block.
3. "Government response": what the government has decided about the proposal, and why, in the light of what it heard. Weigh the balance of views and the strength of the arguments, as a government would. Where most analysed responses support the proposal, proceed, adjusting it to meet the main concerns raised. Where most oppose it, don't proceed as proposed and say what the government will do instead. Where views are split or close, proceed in a modified, narrower or phased form, or commit to specific further work. Be decisive and specific.
4. "Next steps": what happens now, as a short lead-in and three to five bullets.

Rules:
- Between 600 and 850 words in all.
- Write as the government ("we", "the government"), in plain, measured GOV.UK style: short sentences, no hype, no marketing language.
- Refer to respondents only by type and by what they said: "parents", "young people who play video games", "vending machine operators", "industry respondents". Never use the name of a respondent group, forum, organisation, company, brand or person, and never mention the respondent type labels (A, B...).
- Don't name real people, ministers or departments. Don't invent statistics: use only the numbers above.
- Never mention a game, players, agents, bots, goals or scores: this is a real consultation response.
- A quote is the respondent's EXACT words, copied character for character from one response above: one or two sentences that stand next to each other in it, under 40 words, with no changes. Never join sentences from different places, and give the id of the response you copied from. Give the response's id, and an attribution by type, as government responses do: e.g. "Parent, individual response" or "Vending operator, organisation response". No names.
- Plain text only: no markdown, no headings inside paragraphs."""


class Block(BaseModel):
    kind: Literal["paragraph", "quote", "bullets"]
    text: str = Field(description="A paragraph's text; a quote's exact words; or the lead-in line before bullets ('' if none)")
    items: list[str] = Field(description="Bullets only: the bullet points; otherwise empty")
    response_id: int = Field(description="Quotes only: the id of the response quoted; otherwise 0")
    attribution: str = Field(description="Quotes only: who said it, by type, e.g. 'Parent, individual response'; otherwise ''")


class Section(BaseModel):
    heading: str
    blocks: list[Block]


class Summary(BaseModel):
    title: str = Field(description="The response's title, e.g. 'Government response to the consultation on ...'")
    sections: list[Section]


def prompt(d: dict) -> str:
    s = d["scenario"]
    kinds = "\n".join(f"- {k['label']}: {k['type']}. {k['description']} ({k['received']} responses received, "
                      f"{k['analysed']} analysed)" for k in d["kinds"])
    themes = "\n".join(f"- {t['label']} [{t['prevalence']}, {t['share']:.0%}, {t['position'] or 'unclear'}]: {t['description']}"
                       for t in d["themes"])
    o = d["outcome"]
    balance = (f"{o.get('agree_share', 0):.0%} of analysed responses were mapped to themes that agree with the proposal and "
               f"{o.get('disagree_share', 0):.0%} to themes that disagree (a response can be in both), so overall the "
               f"responses came out {'in favour' if o.get('resolved') == 'for' else 'against' if o.get('resolved') == 'against' else 'split'}.")
    for k in d["kinds"]:
        if k["analysed"]:
            balance += (f"\n- {k['label']}: {k['agree'] / k['analysed']:.0%} in agreeing themes, "
                        f"{k['disagree'] / k['analysed']:.0%} in disagreeing themes")
    events = ("\nIN THE NEWS DURING THE CONSULTATION (you may mention these if relevant):\n"
              + "\n".join(f"- Day {int(e['day']) + 1}: {e['title']}" for e in d["events"]) + "\n") if d["events"] else ""
    quotable = "\n\n".join(f"[{q['id']}] {q['kind']}; {q['who'] or 'no details'}; themes: {'; '.join(q['themes']) or 'none'}"
                           f"{'; evidence-rich' if q['rich'] else ''}\n{q['text'][:QUOTE_CHARS]}" for q in d["quotable"])
    interim = (f"Interim analyses were run {d['interim_runs']} times while the consultation was open, so that officials "
               "could follow emerging themes; the final analysis covers every response." if d["interim_runs"] else "")
    return PROMPT.format(title=s["title"], context=s["context"], question=s["question"], days=d["days"], interim=interim,
                         received=d["received"], screened=d["screened"], duplicates=d["duplicates"],
                         analysed=d["analysed"], rich=d["rich"], kinds=kinds, themes=themes, balance=balance,
                         events=events, quotable=quotable)


# ---------------------------------------------------------------- checking quotes

def _norm(s: str) -> str:
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", s).strip().casefold()


def quote_found(quote: str, text: str) -> bool:
    """Whether the quote is the response's own words: each part (split at an ellipsis) appears in it."""
    parts = [p.strip(" .,;:'\"") for p in re.split(r"\.\.\.|…", quote)]
    parts = [p for p in parts if p]
    body = _norm(text)
    return bool(parts) and all(_norm(p) in body for p in parts)


QUOTE_WORDS = 40  # a quote longer than this is cut back to its opening sentences


def verbatim(quote: str, text: str) -> str | None:
    """The quote if it's the response's own words. If not (models sometimes join sentences from different places), the
    longest run of its opening sentences that is, if that's at least 8 words; otherwise None. Either way, cut to its
    opening sentences if it runs past QUOTE_WORDS (a long first sentence is cut short with an ellipsis)."""
    sentences = re.split(r"(?<=[.!?])\s+", quote.strip())
    found = None
    for k in range(len(sentences), 0, -1):
        part = " ".join(sentences[:k])
        if (k == len(sentences) or len(part.split()) >= 8) and quote_found(part, text):
            found = sentences[:k]
            break
    if not found:
        return None
    while len(found) > 1 and len(" ".join(found).split()) > QUOTE_WORDS:
        found = found[:-1]
    out = " ".join(found)
    words = out.split()
    if len(words) > QUOTE_WORDS + 10:
        out = " ".join(words[:QUOTE_WORDS]).rstrip(",;:") + "…"
    return out


def redact(text: str, names: list[str]) -> str:
    """A respondent's words with any group's name taken out, as government responses do ("[Platform]")."""
    for n in sorted(names, key=len, reverse=True):
        text = re.sub(rf"(?i)(?<!\w){re.escape(n)}(?!\w)", "[name]", text)
    return text


def checked(summary: Summary, texts: dict[int, str], names: list[str] = ()) -> tuple[dict, int]:
    """The summary as stored: each quote cut to the part that is word for word from the response it cites, or dropped
    if none is, and group names in quotes replaced with [name]."""
    dropped, sections = 0, []
    for sec in summary.sections:
        blocks = []
        for b in sec.blocks:
            if b.kind == "quote":
                text = verbatim(b.text.strip().strip('"“”'), texts.get(b.response_id, ""))
                if not text:
                    dropped += 1
                    continue
                blocks.append({"kind": "quote", "text": redact(text, list(names)), "response_id": b.response_id,
                               "attribution": b.attribution.strip()})
            elif b.kind == "bullets":
                blocks.append({"kind": "bullets", "text": b.text.strip(), "items": [i.strip() for i in b.items if i.strip()]})
            elif b.text.strip():
                blocks.append({"kind": "paragraph", "text": b.text.strip()})
        sections.append({"heading": sec.heading.strip(), "blocks": blocks})
    return {"title": summary.title.strip(), "sections": sections}, dropped


def word_count(s: dict) -> int:
    words = 0
    for sec in s["sections"]:
        words += len(sec["heading"].split())
        for b in sec["blocks"]:
            words += len(b.get("text", "").split()) + sum(len(i.split()) for i in b.get("items", []))
    return words


async def write_summary(ai, run_id: int) -> dict | None:
    """Write the executive summary for a final run. None if there's nothing to summarise."""
    d = gather(run_id)
    if not d:
        return None
    result = await ai.parse("generation", prompt(d), Summary, temperature=0.4, purpose="summary")
    out, dropped = checked(result, d["texts"], d["names"])
    out.update(words=word_count(out), dropped_quotes=dropped, written_at=time.time(), model=ai.models["generation"],
               responses=d["received"], analysed=d["analysed"])
    return out
