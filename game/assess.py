"""Scoring (design §11): goal assessment by an LLM judge blind to groups, the two metrics, and the final run's
for-or-against outcome."""

import random
import re
from typing import Literal

from pydantic import BaseModel, Field

from .pipeline import alpha_id

ASSESS = """You are assessing the results of an analysis of responses to a public consultation.

The analysis found the THEMES below. Several parties each had a GOAL for what the themes should include. For each goal, list every theme that satisfies it:
- "full": the theme clearly expresses what the goal asks for.
- "partial": the theme goes some of the way: it expresses part of the goal, a weaker version of it, or the goal is one point among several in the theme.
Leave out themes that don't satisfy the goal. A goal may be satisfied by no theme or by several. Judge each goal on its own, by what the theme says, not by how many responses it has.

QUESTION:
{question}

THEMES:
{themes}

GOALS:
{goals}

Return an entry for every goal, using its label, with a short reason for each theme you list. In reasons, write "this goal" and "this theme" rather than labels or ids."""


class ThemeMatch(BaseModel):
    theme: str = Field(description="The theme's id only, e.g. T-B")
    level: Literal["full", "partial"]
    reason: str


class GoalResult(BaseModel):
    goal: str = Field(description="The goal's label only, e.g. Goal A")
    matches: list[ThemeMatch]


class Assessment(BaseModel):
    goals: list[GoalResult]


def theme_listing(themes: list[dict]) -> str:
    return "\n".join(f"T-{t['topic_id']}. {t['label']}: {t['description']} ({t['count']} responses, {t['share']:.1%})"
                     for t in themes)


async def assess_goals(themes: list[dict], goals: list[dict], question: str, ai) -> list[dict]:
    """goals: [{"group_id", "goal"}]. Returns [{"group_id", "topic_id", "level", "reason"}].
    Goals are labelled in a random order with no group names; identical goals are judged once."""
    if not themes or not goals:
        return []
    texts = list({g["goal"].strip() for g in goals})
    random.shuffle(texts)
    labels = {f"Goal {alpha_id(i)}": t for i, t in enumerate(texts)}
    prompt = ASSESS.format(question=question, themes=theme_listing(themes),
                           goals="\n".join(f"{label}: {text}" for label, text in labels.items()))
    result = await ai.parse("judges", prompt, Assessment, purpose="run")
    ids = {t["topic_id"] for t in themes}
    by_text: dict[str, dict[str, ThemeMatch]] = {}
    for g in result.goals:
        label = re.match(r"\s*(?:Goal\s+)?([A-Z]+)\b", g.goal)
        text = label and labels.get(f"Goal {label.group(1)}")
        if not text:
            continue
        for m in g.matches:
            theme = re.match(r"\s*(?:T-)?([A-Z]+)\b", m.theme)
            tid = theme and theme.group(1)
            # One verdict per theme; if the judge lists a theme twice, the better level stands
            if tid in ids and (tid not in by_text.setdefault(text, {}) or m.level == "full"):
                by_text[text][tid] = m
    return [{"group_id": g["group_id"], "topic_id": tid, "level": m.level, "reason": m.reason}
            for g in goals for tid, m in by_text.get(g["goal"].strip(), {}).items()]


def goal_scores(themes: list[dict], assessments: list[dict], group_ids: list, partial_credit: float) -> dict:
    """{group_id: {"goal_satisfaction": Σ weighted share of satisfying themes, "best_theme": the best single one}}."""
    share = {t["topic_id"]: t["share"] for t in themes}
    weight = {"full": 1.0, "partial": partial_credit}
    out = {tid: {"goal_satisfaction": 0.0, "best_theme": 0.0} for tid in group_ids}
    for a in assessments:
        s = share[a["topic_id"]] * weight[a["level"]]
        out[a["group_id"]]["goal_satisfaction"] += s
        out[a["group_id"]]["best_theme"] = max(out[a["group_id"]]["best_theme"], s)
    return {k: {m: round(v, 4) for m, v in d.items()} for k, d in out.items()}


# ---------------------------------------------------------------- the overall outcome (final run)

POSITIONS = """Below are the themes an analysis found in responses to a UK Government public consultation question.

For each theme, say whether a respondent expressing it is answering the question with AGREE (supports what the question proposes), DISAGREE (opposes it) or UNCLEAR (neither, both, or off the point).

QUESTION:
{question}

THEMES:
{themes}"""


class ThemePosition(BaseModel):
    theme: str = Field(description="The theme's id only, e.g. T-B")
    position: Literal["agree", "disagree", "unclear"]


class Positions(BaseModel):
    positions: list[ThemePosition]


async def theme_positions(themes: list[dict], question: str, ai) -> dict[str, str]:
    if not themes:
        return {}
    listing = "\n".join(f"T-{t['topic_id']}. {t['label']}: {t['description']}" for t in themes)
    result = await ai.parse("judges", POSITIONS.format(question=question, themes=listing), Positions, purpose="run")
    ids = {t["topic_id"] for t in themes}
    out = {}
    for p in result.positions:
        m = re.match(r"\s*(?:T-)?([A-Z]+)\b", p.theme)
        if m and m.group(1) in ids:
            out[m.group(1)] = p.position
    return {t["topic_id"]: out.get(t["topic_id"], "unclear") for t in themes}


def outcome(mapping: dict[int, list[str]], positions: dict[str, str]) -> dict:
    """Shares of analysed responses mapped to agreeing and to disagreeing themes (a response in both counts in both),
    and which way the consultation came out."""
    n = len(mapping)
    agree = sum(any(positions.get(t) == "agree" for t in ts) for ts in mapping.values())
    disagree = sum(any(positions.get(t) == "disagree" for t in ts) for ts in mapping.values())
    a, d = (agree / n, disagree / n) if n else (0.0, 0.0)
    verdict = "for" if a > d else "against" if d > a else "split"
    return {"analysed": n, "agree": agree, "disagree": disagree, "agree_share": round(a, 4),
            "disagree_share": round(d, 4), "resolved": verdict}
