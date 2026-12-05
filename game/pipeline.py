"""themefinder's steps (design §10.1): generate candidate themes, condense, refine, map, and detail detection.

Themes are dicts: {"topic_id", "label", "description", "source_topic_count"}.
A mapping is {response_id: [topic_id, ...]}.
"""

import pandas as pd
from themefinder import detail_detection, theme_condensation, theme_generation, theme_mapping, theme_refinement

# Added to every mapping so off-topic responses aren't forced into a theme. They never count as themes.
FALLBACKS = [
    ("Other", "The response discusses an issue not covered by the listed themes"),
    ("No Reason Given", "The response does not provide a substantive answer to the question"),
]


def alpha_id(i: int) -> str:
    """0 → A, 25 → Z, 26 → AA, as themefinder numbers themes."""
    s = ""
    while True:
        i, r = divmod(i, 26)
        s = chr(65 + r) + s
        if i == 0:
            return s
        i -= 1


def theme_text(theme: dict) -> str:
    return f"{theme['label']}: {theme['description']}"


async def find_themes(responses: pd.DataFrame, question: str, llm, concurrency: int, say) -> list[dict]:
    """responses: response_id (int), response. Generation in batches of 50, condensation to at most 30 themes,
    refinement into stance statements numbered A, B, C…"""
    say(f"Finding candidate themes in {len(responses)} responses")
    raw, _ = await theme_generation(responses[["response_id", "response"]].copy(), llm, question=question,
                                    concurrency=concurrency)
    raw = raw[["topic_label", "topic_description", "position"]].reset_index(drop=True)
    raw["position"] = raw["position"].map(lambda p: getattr(p, "value", p))
    say(f"Condensing and refining {len(raw)} candidate themes")
    condensed, _ = await theme_condensation(raw.copy(), llm, question=question, concurrency=concurrency)
    refined, _ = await theme_refinement(condensed, llm, question=question, concurrency=concurrency)
    themes = []
    for _, row in refined.iterrows():
        label, _, description = row["topic"].partition(":")
        themes.append({"topic_id": row["topic_id"], "label": label.strip(), "description": description.strip(),
                       "source_topic_count": int(row["source_topic_count"])})
    return themes


async def map_responses(responses: pd.DataFrame, themes: list[dict], question: str, llm, concurrency: int) -> dict[int, list[str]]:
    """Which themes each response expresses, in batches of 20. Fallbacks are dropped from the result."""
    result = {int(r): [] for r in responses["response_id"]}
    if responses.empty or not themes:
        return result
    entries = [(t["topic_id"], theme_text(t)) for t in themes] + [(None, f"{n}: {d}") for n, d in FALLBACKS]
    keys = [alpha_id(i) for i in range(len(entries))]
    lookup = {k: topic_id for k, (topic_id, _) in zip(keys, entries)}
    themes_df = pd.DataFrame({"topic_id": keys, "topic": [text for _, text in entries]})
    mapped, _ = await theme_mapping(responses[["response_id", "response"]].copy(), llm, question=question,
                                    refined_themes_df=themes_df, concurrency=concurrency)
    for rid, labels in zip(mapped["response_id"], mapped["labels"]):
        result[int(rid)] = [lookup[k] for k in labels if lookup.get(k)]
    return result


async def detect_detail(responses: pd.DataFrame, question: str, llm, concurrency: int) -> dict[int, bool]:
    """themefinder's detail detection: is each response evidence-rich? In batches of 20."""
    if responses.empty:
        return {}
    detailed, _ = await detail_detection(responses[["response_id", "response"]].copy(), llm, question=question,
                                         concurrency=concurrency)
    return {int(r): getattr(v, "value", v) == "YES" for r, v in zip(detailed["response_id"], detailed["evidence_rich"])}
