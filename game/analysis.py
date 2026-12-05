"""One analysis run (design §10, §11) on data in memory: sample, near-duplicates, themefinder, detail detection,
theme tracking, goal assessment, metrics, and on the final run the for-or-against outcome.

Storage and scheduling are the engine's; this takes a snapshot and returns everything the run found.
"""

import asyncio
from collections.abc import Callable

import numpy as np
import pandas as pd

from .assess import assess_goals, goal_scores, outcome, theme_positions
from .filters.near_duplicate import near_duplicates
from .matching import match_themes
from .pipeline import detect_detail, find_themes, map_responses, theme_text


async def run_analysis(
    snapshot: pd.DataFrame,  # submission_id, group_id, text, received_at: what the screen let through
    emb: np.ndarray,  # row-aligned unit-length embeddings
    submitted: dict,  # group_id → responses the group submitted before the cutoff, screened out included
    goals: list[dict],  # [{"group_id", "goal"}]
    question: str,
    settings: dict,
    ai,
    say: Callable[[str], None],
    final: bool = False,
    previous: dict | None = None,  # {"themes": [...], "emb": ndarray} from the previous run
) -> dict:
    snapshot = snapshot.reset_index(drop=True)
    out = {"snapshot_size": len(snapshot), "sampled": False}

    cap = settings["runs"]["interim_sample_cap"]
    if not final and cap and len(snapshot) > cap:
        keep = snapshot.sample(n=cap).index
        snapshot, emb = snapshot.loc[keep].reset_index(drop=True), emb[keep]
        out["sampled"] = True
        say(f"Sampled {cap} of {out['snapshot_size']} responses")

    nd = settings["filters"]["near_duplicate"]
    filter_rows = near_duplicates(snapshot["submission_id"].tolist(), emb, snapshot["received_at"].tolist(),
                                  nd["threshold"], nd["action"]) if len(snapshot) else []
    for r in filter_rows:
        r.update(filter="near_duplicate", action=nd["action"])
    set_aside = {r["submission_id"] for r in filter_rows if r["set_aside"]}
    if filter_rows:
        say(f"Near-duplicates: {len(filter_rows)} in clusters, {len(set_aside)} set aside")
    kept = snapshot[~snapshot["submission_id"].isin(set_aside)]
    out.update(filter_rows=filter_rows, analysed=len(kept), set_aside=len(set_aside))

    # Shuffled so no group's responses share a batch because of arrival order
    responses = kept.rename(columns={"submission_id": "response_id", "text": "response"}).sample(frac=1)
    themes, mapping, rich = [], {}, {}
    if len(responses):
        llm, n = ai.themefinder("run"), ai.concurrency
        themes = await find_themes(responses, question, llm, n, say)
        say(f"Mapping {len(responses)} responses to {len(themes)} themes; checking them for detail")
        mapping, rich = await asyncio.gather(map_responses(responses, themes, question, llm, n),
                                             detect_detail(responses, question, llm, n))
    else:
        say("Nothing to analyse yet")

    for t in themes:
        t["count"] = sum(t["topic_id"] in ids for ids in mapping.values())
        t["share"] = round(t["count"] / len(responses), 4) if len(responses) else 0.0
    themes.sort(key=lambda t: -t["count"])

    theme_emb = await ai.embed([theme_text(t) for t in themes], purpose="run") if themes else None
    if previous and previous.get("themes") and themes:
        say("Matching themes to the previous run")
    matches = await match_themes(previous["themes"] if previous else [], previous["emb"] if previous else None,
                                 themes, theme_emb, question, ai)
    for t in themes:
        t.update(matches[t["topic_id"]])

    if goals and themes:
        say(f"Assessing {len(goals)} goals against {len(themes)} themes")
    assessments = await assess_goals(themes, goals, question, ai)
    scores = goal_scores(themes, assessments, [g["group_id"] for g in goals], settings["scoring"]["partial_credit"])

    group_of = dict(zip(kept["submission_id"], kept["group_id"]))
    metrics = {}
    for group_id, n_submitted in submitted.items():
        mine = [sid for sid, tid in group_of.items() if tid == group_id]
        in_themes = sum(bool(mapping.get(sid)) for sid in mine)
        metrics[group_id] = {
            **scores.get(group_id, {"goal_satisfaction": 0.0, "best_theme": 0.0}),
            "submitted": n_submitted, "analysed": len(mine), "in_themes": in_themes,
            "share_in_themes": round(in_themes / n_submitted, 4) if n_submitted else None,
            "evidence_rich": sum(bool(rich.get(sid)) for sid in mine),
        }

    if final and themes:
        say("Working out whether the consultation came out for or against")
        positions = await theme_positions(themes, question, ai)
        for t in themes:
            t["position"] = positions[t["topic_id"]]
        out["outcome"] = outcome(mapping, positions)

    out.update(themes=themes, theme_emb=theme_emb, mapping=mapping, rich=rich, assessments=assessments, metrics=metrics)
    return out
