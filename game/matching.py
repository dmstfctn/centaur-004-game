"""Theme tracking (design §10.3): embedding similarity as a hint, an LLM judge decides which earlier theme, if any,
each new theme continues."""

import re

import numpy as np
from pydantic import BaseModel

from .pipeline import theme_text

PROMPT = """You are comparing two theme lists from successive analyses of responses to the same consultation question.

For each theme in the NEW list, decide whether it expresses the same point of view as a theme in the EARLIER list. Count it as the same if it takes the same stance on the same issue, even if it is worded differently or is a bit broader or narrower. If it expresses a point of view that no earlier theme captures, give null. Each earlier theme can be matched at most once.

QUESTION:
{question}

EARLIER THEMES:
{earlier}

NEW THEMES (each followed by the most similar earlier themes by embedding similarity, as a hint only):
{new}

Earlier theme ids start with E-, new theme ids with N-. Return one entry for every new theme."""


class Match(BaseModel):
    new_topic_id: str
    earlier_topic_id: str | None


class Matches(BaseModel):
    matches: list[Match]


def bare(s: str | None, prefix: str) -> str | None:
    """The id alone: models sometimes echo the whole line ("E-B. Label: ...")."""
    m = s and re.match(rf"\s*(?:{prefix}-)?([A-Z]+)\b", s)
    return m.group(1) if m else None


async def match_themes(earlier: list[dict], earlier_emb, themes: list[dict], theme_emb, question: str, ai) -> dict[str, dict]:
    """For each theme's topic_id: {"previous": matched earlier topic_id or None, "similarity": to the nearest}."""
    if not earlier or not themes or earlier_emb is None or not len(earlier_emb):
        return {t["topic_id"]: {"previous": None, "similarity": None} for t in themes}
    sims = theme_emb @ earlier_emb.T
    new_lines = []
    for i, t in enumerate(themes):
        top = np.argsort(-sims[i])[:3]
        hint = ", ".join(f"E-{earlier[j]['topic_id']} ({sims[i, j]:.2f})" for j in top)
        new_lines.append(f"N-{t['topic_id']}. {theme_text(t)}\n   most similar: {hint}")
    prompt = PROMPT.format(question=question, earlier="\n".join(f"E-{e['topic_id']}. {theme_text(e)}" for e in earlier),
                           new="\n".join(new_lines))
    result = await ai.parse("judges", prompt, Matches, purpose="run")
    judged = {bare(m.new_topic_id, "N"): bare(m.earlier_topic_id, "E") for m in result.matches}
    index = {e["topic_id"] for e in earlier}
    out, used = {}, set()
    for i, t in enumerate(themes):
        # Skipped, made up, or already taken: counts as new
        m = judged.get(t["topic_id"])
        m = m if m in index and m not in used else None
        if m:
            used.add(m)
        out[t["topic_id"]] = {"previous": m, "similarity": round(float(sims[i].max()), 3)}
    return out
