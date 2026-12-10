"""Scenarios: JSON files in scenarios/ (design §3). The file name, without .json, is the scenario's id."""

import json

from .config import ROOT, Config, check_settings

DIR = ROOT / "scenarios"
STANCES = ("for", "against")


def list_scenarios() -> list[dict]:
    out = []
    for path in sorted(DIR.glob("*.json")):
        try:
            s = json.loads(path.read_text(encoding="utf-8"))
            out.append({"id": path.stem, "title": s.get("title", path.stem), "groups": len(s.get("groups", []))})
        except ValueError as e:
            out.append({"id": path.stem, "title": f"{path.stem} (unreadable: {e})", "groups": 0})
    return out


def load_scenario(cfg: Config, scenario_id: str) -> dict:
    path = (DIR / f"{scenario_id}.json").resolve()
    if path.parent != DIR.resolve() or not path.is_file():
        raise ValueError(f"No scenario called {scenario_id}")
    s = json.loads(path.read_text(encoding="utf-8"))
    check_scenario(cfg, s)
    return {**s, "id": scenario_id}


def check_scenario(cfg: Config, s: dict) -> None:
    """Raise ValueError if a scenario is missing something or refers to a group it doesn't have."""
    for k in ("title", "context", "question", "groups"):
        if not s.get(k):
            raise ValueError(f"The scenario needs a {k}")
    if not isinstance(s.get("consultation_days", 30), (int, float)) or s.get("consultation_days", 30) <= 0:
        raise ValueError("consultation_days must be a positive number")
    keys = set()
    for t in s["groups"]:
        for k in ("key", "name", "type", "stance", "description"):
            if not t.get(k):
                raise ValueError(f"Every group needs a {k}")
        if t["stance"] not in STANCES:
            raise ValueError(f"Group {t['name']}: stance must be one of {', '.join(STANCES)}")
        if t["key"] in keys:
            raise ValueError(f"Two groups have the key {t['key']}")
        keys.add(t["key"])
    days = s.get("consultation_days", 30)
    for e in s.get("events", []):
        if not e.get("title") or not e.get("text"):
            raise ValueError("Every event needs a title and text")
        window = e.get("days", [e.get("day")] * 2)
        if (not isinstance(window, list) or len(window) != 2 or not all(isinstance(d, (int, float)) for d in window)
                or not 0 <= window[0] <= window[1] <= days):
            raise ValueError(f"Event {e['title']}: give a day, or days [first, last], within the consultation")
        if unknown := set(e.get("spikes", [])) - keys:
            raise ValueError(f"Event {e['title']}: no group called {', '.join(unknown)}")
        evidence = e.get("evidence", {})
        if not isinstance(evidence, dict):
            raise ValueError(f"Event {e['title']}: evidence is a piece for each group, by the group's key")
        if unknown := set(evidence) - keys:
            raise ValueError(f"Event {e['title']}: evidence for no group called {', '.join(unknown)}")
        for k, p in evidence.items():
            if not isinstance(p, dict) or not all(isinstance(p.get(f), str) and p[f].strip()
                                                  for f in ("type", "title", "content")):
                raise ValueError(f"Event {e['title']}: the evidence for {k} needs a type, title and content")
    check_settings(s.get("overrides", {}), cfg.defaults)
