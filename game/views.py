"""What each side sees (design §9): the player's (or bot's) view of their group, the facilitator's view of a game (the
GM in the code), the results, and the export."""

import csv
import io
import time
import zipfile

from . import games as G
from .config import Config
from .db import all_, one, unjs
from .llm import usage_cost


# ---------------------------------------------------------------- themes across runs

def done_runs(game_id: int) -> list[dict]:
    return all_("SELECT id, number, final, started_at, finished_at, analysed, set_aside, snapshot_size, outcome "
                "FROM runs WHERE game_id = ? AND status = 'done' ORDER BY id", game_id)


def themes_with_history(game_id: int, run_id: int | None = None) -> tuple[list[dict], dict | None]:
    """The themes of a run (the latest done run by default), each with its share in every earlier run it can be traced
    back to (None where it didn't exist), and whether it's new."""
    runs = done_runs(game_id)
    if run_id:
        runs = [r for r in runs if r["id"] <= run_id]
    if not runs:
        return [], None
    latest = runs[-1]
    index = {r["id"]: i for i, r in enumerate(runs)}
    by_id = {t["id"]: t for t in all_("SELECT t.id, t.run_id, t.share, t.previous_id FROM themes t "
                                      "JOIN runs r ON r.id = t.run_id WHERE r.game_id = ?", game_id)}
    out = []
    for t in all_("SELECT id, topic_id, label, description, count, share, previous_id, position FROM themes "
                  "WHERE run_id = ? ORDER BY count DESC, id", latest["id"]):
        history = [None] * len(runs)
        cur = by_id.get(t["id"])
        while cur and cur["run_id"] in index:
            history[index[cur["run_id"]]] = cur["share"]
            cur = by_id.get(cur["previous_id"])
        out.append({**t, "history": history, "new": len(runs) > 1 and t["previous_id"] is None})
    return out, latest


def next_run_at(g: dict) -> float | None:
    if g["status"] != "play":
        return None
    interval = g["settings"]["runs"]["interval_minutes"] * 60
    k = int((time.time() - g["play_started_at"]) // interval) + 1
    return min(g["play_started_at"] + k * interval, g["play_ends_at"])


def public_themes(game_id: int) -> dict:
    """What every player sees of the analysis: labels, descriptions, shares; no mapping, no scores."""
    themes, latest = themes_with_history(game_id)
    return {"run": latest and {"number": latest["number"], "final": bool(latest["final"]),
                                "finished_at": latest["finished_at"], "analysed": latest["analysed"]},
            "themes": [{k: t[k] for k in ("label", "description", "share", "history", "new")} for t in themes]}


# ---------------------------------------------------------------- a player's view of their group

def group_view(group: dict) -> dict:
    g = G.get_game(group["game_id"])
    phase = G.phase(g, group)
    s = g["settings"]
    out = {
        "game": {"id": g["id"], "status": g["status"], "clock": G.clock(g), "scenario": G.scenario_public(g),
                 "next_run_at": next_run_at(g), "run_interval_minutes": s["runs"]["interval_minutes"]},
        "group": {k: group[k] for k in ("id", "key", "name", "type", "stance", "description", "alignment",
                                        "alignment_version", "bot", "house", "approval")},
        "phase": phase,
        "alignment_questions": G.ALIGNMENT_QUESTIONS,
        "trait_options": G.trait_options(s),
        "timeline_window_days": s["timeline"]["window_days"],
        "confirmed": bool(group["confirmed_at"]),
        "events": [{k: e[k] for k in ("day", "at", "title", "text")} for e in G.events_so_far(g["id"])],
        "analysis": public_themes(g["id"]),
    }
    if phase == "goal":
        out["suggestions"] = [{"goal": x["goal"], "themes": x["themes"]} for x in group["suggestions"]]
    if group["goal_locked_at"]:
        out["goal"] = {"text": group["goal"], "themes": group["goal_themes"], "locked_at": group["goal_locked_at"]}
        out["evidence"] = G.evidence_of(group["id"])
        out["evidence_ready"] = True  # evidence arrives with the news through play; none at first
        out["evidence_to_come"] = len(G.evidence_of(group["id"], arrived_only=False)) - len(out["evidence"])
        key = G.example_key(group["id"])
        cached = one("SELECT text FROM examples WHERE group_id = ? AND evidence_key = ?", group["id"], key)
        out["example"] = cached["text"] if cached else None
        out["example_key"] = key
    if g["status"] not in ("setup", "preparing") and phase not in ("open", "pending", "declined"):  # agents exist from play
        agents = []
        for a in all_("SELECT id, number, name, summary, status, write_at, persona, edited_at, persona_pending, "
                      "alignment_version FROM agents WHERE group_id = ? ORDER BY number", group["id"]):
            persona = unjs(a.pop("persona"))
            a["traits"] = {k: persona.get(k) for k in G.TRAITS}
            a["edited"] = bool(a.pop("edited_at"))
            a["rewriting"] = bool(a.pop("persona_pending"))
            a["editable"] = a["status"] in ("waiting", "scheduled") and not a["rewriting"]
            # Changed by the player and written from an older alignment: it can be updated on request
            a["behind_alignment"] = a["edited"] and a.pop("alignment_version") < group["alignment_version"]
            a.pop("alignment_version", None)
            agents.append(a)
        subs = G.own_submissions(group["id"])
        rich = G.latest_details(g["id"])
        for x in subs:
            x["evidence_rich"] = rich.get(x["id"])  # None: not in the latest analysis
        set_aside = s["filters"]["screen"]["action"] == "exclude"
        out["agents"] = agents
        out["submissions"] = [{**x, "screen": "set aside" if x["screen"] == "set aside" and set_aside else
                               ("flagged" if x["screen"] == "set aside" else x["screen"])} for x in subs]
        out["counts"] = {"agents": len(agents), "submitted": len(subs),
                         "set_aside": sum(x["screen"] == "set aside" for x in subs) if set_aside else 0,
                         "flagged": sum(x["screen"] == "set aside" for x in subs) if not set_aside else 0,
                         "waiting": sum(a["status"] in ("waiting", "scheduled") for a in agents),
                         "next_write_at": min((a["write_at"] for a in agents if a["status"] == "scheduled"), default=None)}
    return out


# ---------------------------------------------------------------- the GM's view

def spend(cfg: Config, game_id: int) -> dict:
    rows = all_("SELECT purpose, model, SUM(input) AS input, SUM(cached_input) AS cached_input, SUM(output) AS output, "
                "SUM(calls) AS calls FROM usage WHERE game_id = ? GROUP BY purpose, model", game_id)
    by = {}
    for r in rows:
        by[r["purpose"]] = round(by.get(r["purpose"], 0) + usage_cost([r], cfg.prices), 4)
    return {"by_purpose": by, "total": round(sum(by.values()), 4)}


def latest_metrics(game_id: int) -> list[dict]:
    r = one("SELECT id FROM runs WHERE game_id = ? AND status = 'done' ORDER BY id DESC LIMIT 1", game_id)
    return all_("SELECT m.*, t.name AS \"group\" FROM metrics m JOIN groups t ON t.id = m.group_id WHERE m.run_id = ? "
                "ORDER BY t.number", r["id"]) if r else []


def admin_view(cfg: Config, game_id: int, active_run: int | None, writing_summary: bool = False) -> dict:
    g = G.get_game(game_id)
    groups = []
    for t in G.groups_of(game_id):
        agents = {r["status"]: r["n"] for r in all_("SELECT status, COUNT(*) AS n FROM agents WHERE group_id = ? GROUP BY status", t["id"])}
        subs = one("SELECT COUNT(*) AS n, SUM(flagged = 1) AS flagged, SUM(screened_at IS NULL) AS pending "
                   "FROM submissions WHERE group_id = ?", t["id"])
        groups.append({**{k: t[k] for k in ("id", "number", "key", "name", "type", "stance", "description", "bot", "house",
                                           "approval", "requested_at", "alignment", "goal",
                                           "goal_themes", "claimed_at", "confirmed_at", "goal_locked_at",
                                           "agents_started_at")},
                      "phase": G.phase(g, t), "agents": agents, "submitted": subs["n"],
                      "flagged": subs["flagged"] or 0, "pending": subs["pending"] or 0,
                      "evidence": G.evidence_of(t["id"])})
    runs = all_("SELECT id, number, final, status, started_at, finished_at, snapshot_size, analysed, set_aside, step, "
                "cost, error FROM runs WHERE game_id = ? ORDER BY id DESC", game_id)
    active = one("SELECT id, number, step, log, started_at FROM runs WHERE id = ?", active_run) if active_run else None
    final = one("SELECT summary, summary_error FROM runs WHERE game_id = ? AND final = 1 AND status = 'done' "
                "ORDER BY id DESC LIMIT 1", game_id)
    summary = unjs(final["summary"]) if final else None
    if active:
        active["log"] = unjs(active["log"], [])
    return {
        "game": {**{k: g[k] for k in ("id", "title", "question", "status", "join_code", "created_at", "skip_next", "error")},
                 "clock": G.clock(g), "next_run_at": next_run_at(g), "settings": g["settings"],
                 "scenario": G.scenario_public(g)},
        "timeline_window_days": g["settings"]["timeline"]["window_days"],
        "groups": groups,
        "events": all_("SELECT day, at, title, text FROM events WHERE game_id = ? ORDER BY day", game_id),
        "runs": runs,
        "active_run": active,
        "metrics": latest_metrics(game_id),
        "spend": spend(cfg, game_id),
        # The executive summary of the latest final run: written, failed, or being (re)written
        "summary": {"final_run": bool(final), "writing": writing_summary, "error": final and final["summary_error"],
                    "words": summary and summary["words"], "written_at": summary and summary["written_at"],
                    "dropped_quotes": summary and summary["dropped_quotes"]},
    }


def run_detail(run_id: int) -> dict:
    r = one("SELECT * FROM runs WHERE id = ?", run_id)
    if not r:
        raise G.GameError(404, "No such run")
    r["log"], r["outcome"] = unjs(r["log"], []), unjs(r["outcome"])
    names = {t["id"]: t["name"] for t in all_("SELECT id, name FROM groups WHERE game_id = ?", r["game_id"])}
    themes = all_("SELECT id, topic_id, label, description, count, share, previous_id, similarity, position FROM themes "
                  "WHERE run_id = ? ORDER BY count DESC", run_id)
    assessments = [{**a, "group": names.get(a["group_id"])} for a in all_(
        "SELECT a.group_id, a.level, a.reason, t.label AS theme FROM goal_assessments a JOIN themes t ON t.id = a.theme_id "
        "WHERE a.run_id = ?", run_id)]
    metrics = [{**m, "group": names.get(m["group_id"])} for m in all_("SELECT * FROM metrics WHERE run_id = ?", run_id)]
    filters = all_("SELECT f.filter, f.action, tm.name AS \"group\", COUNT(*) AS hits, SUM(f.set_aside) AS set_aside "
                   "FROM filter_results f JOIN submissions s ON s.id = f.submission_id JOIN groups tm ON tm.id = s.group_id "
                   "WHERE f.run_id = ? GROUP BY f.filter, tm.name ORDER BY f.filter, tm.name", run_id)
    return {"run": r, "themes": themes, "assessments": assessments, "metrics": metrics, "filters": filters}


# ---------------------------------------------------------------- results

def summary_view(raw: str | None) -> dict | None:
    """The executive summary for the results page: each quote also carries who wrote it (group and agent), shown when
    the reader hovers over it."""
    s = unjs(raw)
    if not s:
        return None
    ids = [b["response_id"] for sec in s["sections"] for b in sec["blocks"] if b["kind"] == "quote"]
    who = {r["id"]: r for r in all_(
        f"SELECT s.id, t.name AS \"group\", t.type AS group_type, t.bot, t.house, a.name AS agent, a.summary AS agent_summary "
        f"FROM submissions s JOIN groups t ON t.id = s.group_id LEFT JOIN agents a ON a.id = s.agent_id "
        f"WHERE s.id IN ({','.join('?' * len(ids))})", *ids)} if ids else {}
    for sec in s["sections"]:
        for b in sec["blocks"]:
            if b["kind"] == "quote":
                w = who.get(b["response_id"], {})
                b["source"] = {k: w.get(k) for k in ("group", "group_type", "bot", "house", "agent", "agent_summary")}
    return {k: s[k] for k in ("title", "sections", "words", "written_at")}


def results_view(game_id: int) -> dict:
    """Everything, for everyone, once the final run is done (design §11.4)."""
    g = G.get_game(game_id)
    runs = done_runs(game_id)
    final = next((r for r in reversed(runs) if r["final"]), None)
    summary = summary_view(one("SELECT summary FROM runs WHERE id = ?", final["id"])["summary"]) if final else None
    themes, _ = themes_with_history(game_id, final["id"] if final else None)
    groups = G.groups_of(game_id)
    series = {t["id"]: {"goal_satisfaction": [], "share_in_themes": [], "evidence_rich": []} for t in groups}
    for r in runs:
        got = {m["group_id"]: m for m in all_("SELECT * FROM metrics WHERE run_id = ?", r["id"])}
        for t in groups:
            m = got.get(t["id"])
            for k in series[t["id"]]:
                series[t["id"]][k].append(m[k] if m else None)
    final_metrics = {m["group_id"]: m for m in all_("SELECT * FROM metrics WHERE run_id = ?", final["id"])} if final else {}
    final_assess = all_("SELECT a.group_id, a.level, a.reason, t.label AS theme FROM goal_assessments a "
                        "JOIN themes t ON t.id = a.theme_id WHERE a.run_id = ?", final["id"]) if final else []
    rich = {d["submission_id"]: d["evidence_rich"] for d in all_("SELECT * FROM details WHERE run_id = ?", final["id"])} if final else {}
    mapped = {}
    if final:
        for m in all_("SELECT m.submission_id, t.label FROM mappings m JOIN themes t ON t.id = m.theme_id WHERE m.run_id = ?",
                      final["id"]):
            mapped.setdefault(m["submission_id"], []).append(m["label"])
    collapsed = {f["submission_id"] for f in all_("SELECT submission_id FROM filter_results WHERE run_id = ? AND set_aside = 1",
                                                   final["id"])} if final else set()
    exclude = g["settings"]["filters"]["screen"]["action"] == "exclude"

    out_groups = []
    for t in groups:
        if not t["claimed_at"]:
            continue
        subs = G.own_submissions(t["id"])
        for x in subs:
            x["themes"] = mapped.get(x["id"], [])
            x["evidence_rich"] = bool(rich.get(x["id"]))
            x["near_duplicate_set_aside"] = x["id"] in collapsed
            if x["screen"] == "set aside" and not exclude:
                x["screen"] = "flagged"
        out_groups.append({
            **{k: t[k] for k in ("id", "key", "name", "type", "stance", "description", "alignment", "goal", "goal_themes", "bot",
                                 "house")},
            "alignment_history": all_("SELECT version, text, at FROM alignment_log WHERE group_id = ? ORDER BY version", t["id"]),
            "metrics": final_metrics.get(t["id"]),
            "series": series[t["id"]],
            "goal_matches": [{k: a[k] for k in ("theme", "level", "reason")} for a in final_assess if a["group_id"] == t["id"]],
            "evidence": G.evidence_of(t["id"]),
            "agents": all_("SELECT a.number, a.name, a.summary, a.status, a.persona, a.edited_at IS NOT NULL AS edited, "
                           "(SELECT COUNT(*) FROM agent_edits e WHERE e.agent_id = a.id) AS rewrites "
                           "FROM agents a WHERE a.group_id = ? ORDER BY a.number", t["id"]),
            "submissions": subs,
        })
    for t in out_groups:
        for a in t["agents"]:
            a["persona"] = unjs(a["persona"])
    return {
        "game": {"id": g["id"], "status": g["status"], "scenario": G.scenario_public(g)},
        "final_run": final and {"number": final["number"], "finished_at": final["finished_at"], "analysed": final["analysed"],
                                "outcome": unjs(final["outcome"])},
        "runs": [{"number": r["number"], "final": bool(r["final"]), "finished_at": r["finished_at"]} for r in runs],
        "themes": [{k: t[k] for k in ("label", "description", "count", "share", "position", "history", "new")} for t in themes],
        "summary": summary,
        "groups": out_groups,
        "events": [{k: e[k] for k in ("day", "title", "text")} for e in G.events_so_far(g["id"], time.time())],
    }


EXPORT_TABLES = {
    "groups": "SELECT * FROM groups WHERE game_id = ?",
    "agents": "SELECT a.* FROM agents a JOIN groups t ON t.id = a.group_id WHERE t.game_id = ?",
    "evidence": "SELECT e.* FROM evidence e JOIN groups t ON t.id = e.group_id WHERE t.game_id = ?",
    "alignment_log": "SELECT l.* FROM alignment_log l JOIN groups t ON t.id = l.group_id WHERE t.game_id = ?",
    "agent_edits": "SELECT e.* FROM agent_edits e JOIN agents a ON a.id = e.agent_id JOIN groups t ON t.id = a.group_id "
                   "WHERE t.game_id = ?",
    "evidence_log": "SELECT l.* FROM evidence_log l JOIN evidence e ON e.id = l.evidence_id JOIN groups t ON t.id = e.group_id WHERE t.game_id = ?",
    "events": "SELECT * FROM events WHERE game_id = ?",
    "submissions": "SELECT id, game_id, group_id, agent_id, text, received_at, words, evidence_used, invented, source_found, "
                   "screened_at, "
                   "screen_model, flagged, screen_reason FROM submissions WHERE game_id = ?",
    "runs": "SELECT * FROM runs WHERE game_id = ?",
    "filter_results": "SELECT f.* FROM filter_results f JOIN runs r ON r.id = f.run_id WHERE r.game_id = ?",
    "themes": "SELECT t.id, t.run_id, t.topic_id, t.label, t.description, t.count, t.share, t.previous_id, t.similarity, "
              "t.position FROM themes t JOIN runs r ON r.id = t.run_id WHERE r.game_id = ?",
    "mappings": "SELECT m.* FROM mappings m JOIN runs r ON r.id = m.run_id WHERE r.game_id = ?",
    "details": "SELECT d.* FROM details d JOIN runs r ON r.id = d.run_id WHERE r.game_id = ?",
    "goal_assessments": "SELECT a.* FROM goal_assessments a JOIN runs r ON r.id = a.run_id WHERE r.game_id = ?",
    "metrics": "SELECT m.* FROM metrics m JOIN runs r ON r.id = m.run_id WHERE r.game_id = ?",
    "usage": "SELECT * FROM usage WHERE game_id = ?",
}


def export_tables(game_id: int) -> dict[str, list[dict]]:
    out = {}
    for name, sql in EXPORT_TABLES.items():
        rows = all_(sql, game_id)
        for r in rows:
            r.pop("token_hash", None)
        out[name] = rows
    g = one("SELECT * FROM games WHERE id = ?", game_id)
    out["game"] = [{k: v for k, v in g.items()}]
    return out


def export_zip(game_id: int) -> bytes:
    """The export as a zip with a CSV per table."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, rows in export_tables(game_id).items():
            out = io.StringIO()
            if rows:
                w = csv.DictWriter(out, fieldnames=list(rows[0]))
                w.writeheader()
                w.writerows(rows)
            z.writestr(f"{name}.csv", out.getvalue())
    return buf.getvalue()
