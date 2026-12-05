"""Near-duplicates (design §10.2): responses at or above a cosine similarity threshold are linked; each connected
group is a cluster. With `collapse`, the earliest in each cluster is kept and the rest set aside."""

import numpy as np


def components(emb: np.ndarray, threshold: float) -> list[list[int]]:
    """Groups (of 2 or more) of row indices linked by cosine similarity >= threshold."""
    n = len(emb)
    if n < 2:
        return []
    sims = emb @ emb.T
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, j in zip(*np.nonzero(np.triu(sims >= threshold, k=1))):
        parent[find(i)] = find(j)
    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return [g for g in groups.values() if len(g) > 1]


def near_duplicates(ids: list[int], emb: np.ndarray, arrival: list[float], threshold: float, action: str) -> list[dict]:
    """[{"submission_id", "set_aside", "reasons", "cluster"}] for every response in a cluster."""
    if action == "off":
        return []
    out = []
    for c, group in enumerate(components(emb, threshold)):
        sims = emb[group] @ emb[group].T
        np.fill_diagonal(sims, 0)
        keep = min(group, key=lambda i: arrival[i])
        for k, i in enumerate(group):
            out.append({"submission_id": ids[i], "cluster": c,
                        "set_aside": action == "exclude" or (action == "collapse" and i != keep),
                        "reasons": [f"near-duplicate of {len(group) - 1} other response(s) "
                                    f"(highest similarity {sims[k].max():.2f})"]})
    return out
