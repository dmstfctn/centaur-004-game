"""The engine: everything that happens by itself, in the server's event loop.

Every second it moves each live game on: ends setup when everyone has confirmed or time is up, writes personas
and goals, starts play, prepares evidence, sends agents to write when their time comes, screens new responses,
runs the analysis every run interval, ends play, and runs the final analysis once the last responses are in.
Example submissions are written on request.
"""

import asyncio
import logging
import random
import time
import traceback

import numpy as np
import pandas as pd

from . import games as G
from . import generation as W
from .analysis import run_analysis
from .config import Config
from .db import all_, from_blob, js, many, one, run, to_blob, transaction, unjs
from .filters.screen import model_tag, screen
from .llm import AI, Meter, save_usage, usage_cost

log = logging.getLogger("game")

TICK = 1.0
WRITE_RETRIES = 2
FINAL_WAIT = 90  # seconds to wait for in-flight writes and screening before the final run goes ahead anyway


class Engine:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.ais: dict[int, AI] = {}  # game → AI for writing, screening and generation
        self.tasks: dict[tuple, asyncio.Task] = {}  # (kind, key) → task
        self.task_game: dict[tuple, int | None] = {}  # (kind, key) → its game
        self.examples: dict[tuple, asyncio.Future] = {}  # (team, evidence key) → being written
        self.active_run: dict[int, int] = {}  # game → run id
        self.last_screen: dict[int, float] = {}
        self.last_flush = 0.0

    # ------------------------------------------------------------ plumbing

    def start(self) -> None:
        self.recover()
        self.tasks[("loop", 0)] = asyncio.get_running_loop().create_task(self.loop())

    def recover(self) -> None:
        """After a restart: agents caught writing go back on the schedule, and runs caught running are marked."""
        run("UPDATE agents SET status = 'scheduled' WHERE status = 'writing'")
        run("UPDATE runs SET status = 'error', error = 'Interrupted by a server restart', finished_at = ? "
            "WHERE status = 'running'", time.time())

    def ai(self, game: dict) -> AI:
        if game["id"] not in self.ais:
            self.ais[game["id"]] = AI(self.cfg, game["settings"]["models"])
        return self.ais[game["id"]]

    def busy(self, kind: str, key) -> bool:
        t = self.tasks.get((kind, key))
        return bool(t and not t.done())

    def spawn(self, kind: str, key, coro, game_id: int | None = None) -> None:
        async def guarded():
            try:
                await coro
            except Exception as e:
                log.exception("%s %s failed", kind, key)
                if game_id:
                    run("UPDATE games SET error = ? WHERE id = ?", f"{kind}: {type(e).__name__}: {e}", game_id)
        self.tasks[(kind, key)] = asyncio.get_running_loop().create_task(guarded())
        self.task_game[(kind, key)] = game_id

    async def loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("engine tick failed")
            await asyncio.sleep(TICK)

    def flush_usage(self, force: bool = False) -> None:
        if force or time.time() - self.last_flush > 10:
            self.last_flush = time.time()
            for gid, ai in self.ais.items():
                save_usage(gid, ai.meter)

    # ------------------------------------------------------------ the tick

    async def tick(self) -> None:
        now = time.time()
        for row in all_("SELECT id FROM games WHERE status IN ('setup', 'preparing', 'play', 'analysing')"):
            g = G.get_game(row["id"])
            gid = g["id"]
            if g["status"] == "setup":
                if now >= g["setup_ends_at"] or G.setup_done(g):
                    G.end_setup(gid)
                    self.spawn("prepare", gid, self.prepare(gid), gid)
            elif g["status"] == "preparing":
                if not self.busy("prepare", gid):
                    self.spawn("prepare", gid, self.prepare(gid), gid)
            elif g["status"] == "play":
                self.prepare_evidence(g)
                self.send_agents(g)
                self.screen_new(g)
                self.schedule_runs(g, now)
                if now >= g["play_ends_at"]:
                    G.end_play(gid)
            elif g["status"] == "analysing":
                self.screen_new(g)
                self.final_when_ready(g, now)
        self.flush_usage()
        for gid in list(self.ais):  # games that are over don't need a client
            if one("SELECT status FROM games WHERE id = ?", gid)["status"] == "results" and not self.writing(gid):
                save_usage(gid, self.ais[gid].meter)
                await self.ais.pop(gid).close()

    def writing(self, game_id: int) -> bool:
        """Any background work for this game still going that uses its AI (runs have their own)."""
        return any(gid == game_id and k[0] != "run" and not self.tasks[k].done() for k, gid in self.task_game.items())

    # ------------------------------------------------------------ preparing: personas and goals

    async def prepare(self, game_id: int) -> None:
        """Personas and suggested goals for every claimed team, then play starts. Evidence for each suggested goal is
        written in the background while players choose."""
        g = G.get_game(game_id)
        ai, rng = self.ai(g), random.Random()
        claimed = [t for t in G.teams_of(game_id) if t["claimed_at"]]

        async def one_team(team):
            if one("SELECT COUNT(*) AS n FROM agents WHERE team_id = ?", team["id"])["n"] and team["suggestions"]:
                return  # done before a restart
            personas, goals = await asyncio.gather(W.make_personas(ai, g["scenario"], team, g["settings"], rng),
                                                   W.suggest_goals(ai, g["scenario"], team, g["settings"]))
            G.store_preparation(team["id"], personas, [{**s, "evidence": None} for s in goals])

        await asyncio.gather(*(one_team(t) for t in claimed))
        G.start_play(game_id)
        for t in G.teams_of(game_id):
            if t["claimed_at"]:
                self.spawn("suggested", t["id"], self.suggested_evidence(g, t["id"]), game_id)

    async def suggested_evidence(self, g: dict, team_id: int) -> None:
        team = G.get_team(team_id)
        ai, rng = self.ai(g), random.Random()

        async def for_goal(i: int, s: dict):
            if s.get("evidence") is None:
                s["evidence"] = await W.make_evidence(ai, g["scenario"], team, s["goal"], g["settings"], rng)

        suggestions = team["suggestions"]
        await asyncio.gather(*(for_goal(i, s) for i, s in enumerate(suggestions)))
        run("UPDATE teams SET suggestions = ? WHERE id = ?", js(suggestions), team_id)

    def prepare_evidence(self, g: dict) -> None:
        """Teams whose goal is locked get their evidence: the suggestion's, once ready, or fresh for their own goal."""
        for t in G.teams_of(g["id"]):
            if not t["goal_locked_at"] or one("SELECT 1 FROM evidence WHERE team_id = ?", t["id"]):
                continue
            if t["goal_choice"] is not None:
                ready = t["suggestions"][t["goal_choice"]].get("evidence")
                if ready is not None:
                    G.add_evidence(t["id"], ready, "generated")
                elif not self.busy("suggested", t["id"]):  # lost, e.g. to a restart
                    self.spawn("suggested", t["id"], self.suggested_evidence(g, t["id"]), g["id"])
            elif not self.busy("evidence", t["id"]):
                self.spawn("evidence", t["id"], self.own_goal_evidence(g, t), g["id"])

    async def own_goal_evidence(self, g: dict, team: dict) -> None:
        pieces = await W.make_evidence(self.ai(g), g["scenario"], team, team["goal"], g["settings"], random.Random())
        if not one("SELECT 1 FROM evidence WHERE team_id = ?", team["id"]):
            G.add_evidence(team["id"], pieces, "generated")

    # ------------------------------------------------------------ example submissions

    async def example(self, team: dict) -> str:
        """The example submission for the team's active evidence, written once per combination: by the team's first
        agent, as it would write now, but not submitted."""
        key = G.evidence_key(team["id"])
        if cached := one("SELECT text FROM examples WHERE team_id = ? AND evidence_key = ?", team["id"], key):
            return cached["text"]
        fut = self.examples.get((team["id"], key))
        if fut is None:
            fut = self.examples[(team["id"], key)] = asyncio.get_running_loop().create_task(self._example(team, key))
        try:
            return await asyncio.shield(fut)
        finally:
            if fut.done():
                self.examples.pop((team["id"], key), None)

    async def _example(self, team: dict, key: str) -> str:
        g = G.get_game(team["game_id"])
        agent = one("SELECT persona FROM agents WHERE team_id = ? ORDER BY number LIMIT 1", team["id"])
        if not agent:
            raise G.GameError(409, "Your agents aren't ready yet")
        evidence = G.evidence_of(team["id"], active_only=True)
        written = await W.write_response(self.ai(g), g["scenario"], team, unjs(agent["persona"]), team["goal"], evidence,
                                         G.events_so_far(g["id"]), g["settings"], purpose="examples")
        run("INSERT OR REPLACE INTO examples (team_id, evidence_key, text) VALUES (?, ?, ?)", team["id"], key,
            written["response"])
        return written["response"]

    # ------------------------------------------------------------ agents writing

    def send_agents(self, g: dict) -> None:
        due = all_("SELECT a.id, a.team_id FROM agents a JOIN teams t ON t.id = a.team_id "
                   "WHERE t.game_id = ? AND a.status = 'scheduled' AND a.write_at <= ? ORDER BY a.write_at",
                   g["id"], time.time())
        for a in due:
            run("UPDATE agents SET status = 'writing' WHERE id = ?", a["id"])
            self.spawn("write", (a["id"], g["id"]), self.write(g, a["id"], a["team_id"]), g["id"])

    async def write(self, g: dict, agent_id: int, team_id: int) -> None:
        team = G.get_team(team_id)
        agent = one("SELECT persona FROM agents WHERE id = ?", agent_id)
        evidence = G.evidence_of(team_id, active_only=True)  # what's active as the agent starts writing
        events = G.events_so_far(g["id"])
        for attempt in range(WRITE_RETRIES + 1):
            try:
                written = await W.write_response(self.ai(g), g["scenario"], team, unjs(agent["persona"]), team["goal"],
                                                 evidence, events, g["settings"])
                break
            except Exception as e:
                if attempt == WRITE_RETRIES:
                    run("UPDATE agents SET status = 'failed', error = ? WHERE id = ?", f"{type(e).__name__}: {e}", agent_id)
                    raise
                await asyncio.sleep(2)
        if G.store_submission(team, agent_id, written) is None:
            run("UPDATE agents SET status = 'stopped' WHERE id = ? AND status = 'writing'", agent_id)

    def writes_in_flight(self, game_id: int) -> bool:
        return any(k[0] == "write" and k[1][1] == game_id and not t.done() for k, t in self.tasks.items())

    # ------------------------------------------------------------ screening on arrival

    def screen_new(self, g: dict) -> None:
        interval = g["settings"]["filters"]["screen"]["interval_seconds"]
        if self.busy("screen", g["id"]) or time.time() - self.last_screen.get(g["id"], 0) < interval:
            return
        if one("SELECT 1 FROM submissions WHERE game_id = ? AND (screened_at IS NULL OR embedding IS NULL) LIMIT 1", g["id"]):
            self.last_screen[g["id"]] = time.time()
            self.spawn("screen", g["id"], self.screen_pending(g), g["id"])

    async def screen_pending(self, g: dict) -> None:
        """Embed and screen every response not yet done, in batches."""
        ai, s = self.ai(g), g["settings"]["filters"]["screen"]
        todo = all_("SELECT id, text FROM submissions WHERE game_id = ? AND embedding IS NULL", g["id"])
        if todo:
            emb = await ai.embed([r["text"] for r in todo])
            many("UPDATE submissions SET embedding = ? WHERE id = ?", [(to_blob(v), r["id"]) for v, r in zip(emb, todo)])

        pending = all_("SELECT id, text FROM submissions WHERE game_id = ? AND screened_at IS NULL", g["id"])
        if not pending:
            return
        if s["action"] == "off":
            many("UPDATE submissions SET screened_at = ?, screen_model = 'off', flagged = 0, screen_reason = '' WHERE id = ?",
                 [(time.time(), r["id"]) for r in pending])
            return
        others = all_("SELECT id, text FROM submissions WHERE game_id = ? AND screened_at IS NOT NULL", g["id"])
        random.shuffle(pending)
        batches = [pending[i: i + s["batch"]] for i in range(0, len(pending), s["batch"])]
        results = await asyncio.gather(*(screen(ai, g["question"], b, others, s["context"]) for b in batches),
                                       return_exceptions=True)
        tag, now = model_tag(ai), time.time()
        for r in results:
            if isinstance(r, Exception):
                log.warning("screening a batch failed: %s", r)
                continue
            many("UPDATE submissions SET screened_at = ?, screen_model = ?, flagged = ?, screen_reason = ? WHERE id = ?",
                 [(now, tag, int(flagged), reason, sid) for sid, (flagged, reason) in r.items()])

    # ------------------------------------------------------------ analysis runs

    def schedule_runs(self, g: dict, now: float) -> None:
        """A run is due every interval from the start of play; a slot that falls due while a run is going, or that the
        GM chose to skip, is skipped and logged. The final run comes after play ends."""
        interval = g["settings"]["runs"]["interval_minutes"] * 60
        slot = int((now - g["play_started_at"]) // interval)
        if slot <= g["run_slot"] or now >= g["play_ends_at"]:
            return
        run("UPDATE games SET run_slot = ? WHERE id = ?", slot, g["id"])
        if self.busy("run", g["id"]):
            self.skipped(g["id"], "the previous run was still going")
        elif g["skip_next"]:
            run("UPDATE games SET skip_next = 0 WHERE id = ?", g["id"])
            self.skipped(g["id"], "skipped by the GM")
        else:
            self.launch(g["id"], final=False)

    def skipped(self, game_id: int, reason: str) -> None:
        now = time.time()
        run("INSERT INTO runs (game_id, number, status, started_at, finished_at, error) VALUES (?, 0, 'skipped', ?, ?, ?)",
            game_id, now, now, reason)

    def final_when_ready(self, g: dict, now: float) -> None:
        if self.busy("run", g["id"]) or one("SELECT 1 FROM runs WHERE game_id = ? AND final = 1", g["id"]):
            return  # running, or a final run happened (if it failed, the GM reruns it)
        waited = now - (g["ended_at"] or now)
        pending = one("SELECT 1 FROM submissions WHERE game_id = ? AND (screened_at IS NULL OR embedding IS NULL) LIMIT 1",
                      g["id"])
        if (self.writes_in_flight(g["id"]) or pending) and waited < FINAL_WAIT:
            return
        self.launch(g["id"], final=True)

    def trigger(self, game_id: int) -> None:
        """The GM's "run now". After play this reruns the final analysis."""
        g = G.get_game(game_id)
        if self.busy("run", game_id):
            raise G.GameError(409, "A run is already going")
        if g["status"] == "play":
            self.launch(game_id, final=False)
        elif g["status"] in ("analysing", "results"):
            run("UPDATE games SET status = 'analysing' WHERE id = ?", game_id)
            self.launch(game_id, final=True)
        else:
            raise G.GameError(409, "Runs happen once play has started")

    def launch(self, game_id: int, final: bool) -> None:
        now = time.time()
        number = one("SELECT COUNT(*) AS n FROM runs WHERE game_id = ? AND status != 'skipped'", game_id)["n"] + 1
        run_id = run("INSERT INTO runs (game_id, number, final, status, cutoff, started_at, step) "
                     "VALUES (?, ?, ?, 'running', ?, ?, 'Starting')", game_id, number, int(final), now, now)
        self.active_run[game_id] = run_id
        self.spawn("run", game_id, self.analyse(game_id, run_id, final), game_id)

    async def analyse(self, game_id: int, run_id: int, final: bool) -> None:
        g = G.get_game(game_id)
        lines: list[dict] = []

        def say(message: str) -> None:
            lines.append({"t": time.time(), "m": message})
            run("UPDATE runs SET step = ?, log = ? WHERE id = ?", message, js(lines), run_id)
            log.info("game %s run %s: %s", game_id, run_id, message)

        meter = Meter()
        try:
            async with AI(self.cfg, g["settings"]["models"], meter) as ai:
                await self._analyse(g, run_id, final, ai, say)
            run("UPDATE runs SET status = 'done', finished_at = ? WHERE id = ?", time.time(), run_id)
            if final:
                run("UPDATE games SET status = 'results' WHERE id = ? AND status = 'analysing'", game_id)
        except Exception as e:
            run("UPDATE runs SET status = 'error', finished_at = ?, error = ? WHERE id = ?", time.time(),
                f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=5)}", run_id)
            raise
        finally:
            self.active_run.pop(game_id, None)
            run("UPDATE runs SET cost = ? WHERE id = ?", usage_cost(meter.rows(), self.cfg.prices), run_id)
            save_usage(game_id, meter, run_id)

    async def _analyse(self, g: dict, run_id: int, final: bool, ai: AI, say) -> None:
        cutoff = one("SELECT cutoff FROM runs WHERE id = ?", run_id)["cutoff"]
        if not final:  # anything that arrived before the cutoff is screened first, so the snapshot is complete
            await self.screen_pending(g)
        exclude = g["settings"]["filters"]["screen"]["action"] == "exclude"
        rows = all_("SELECT id, team_id, text, received_at, embedding, flagged FROM submissions "
                    "WHERE game_id = ? AND received_at < ? AND embedding IS NOT NULL ORDER BY received_at", g["id"], cutoff)
        submitted = {t["id"]: one("SELECT COUNT(*) AS n FROM submissions WHERE team_id = ? AND received_at < ?",
                                  t["id"], cutoff)["n"] for t in G.teams_of(g["id"]) if t["claimed_at"]}
        rows = [r for r in rows if not (exclude and r["flagged"])]
        say(f"Snapshot: {len(rows)} responses" + (" (after the screen)" if exclude else ""))
        snapshot = pd.DataFrame([{"submission_id": r["id"], "team_id": r["team_id"], "text": r["text"],
                                  "received_at": r["received_at"]} for r in rows],
                                columns=["submission_id", "team_id", "text", "received_at"])
        emb = np.stack([from_blob(r["embedding"]) for r in rows]) if rows else np.zeros((0, 1), dtype=np.float32)
        goals = [{"team_id": t["id"], "goal": t["goal"]} for t in G.teams_of(g["id"]) if t["goal_locked_at"]]
        prev = self.previous_run(g["id"], run_id)
        r = await run_analysis(snapshot, emb, submitted, goals, g["question"], g["settings"], ai, say, final=final,
                               previous=prev)
        self.store(run_id, r, prev)
        say(f"Done: {len(r['themes'])} themes from {r['analysed']} responses")

    def previous_run(self, game_id: int, run_id: int) -> dict | None:
        prev = one("SELECT id FROM runs WHERE game_id = ? AND status = 'done' AND id < ? ORDER BY id DESC LIMIT 1",
                   game_id, run_id)
        if not prev:
            return None
        themes = all_("SELECT id, topic_id, label, description, embedding FROM themes WHERE run_id = ? ORDER BY id", prev["id"])
        if not themes:
            return None
        return {"themes": themes, "emb": np.stack([from_blob(t["embedding"]) for t in themes]),
                "ids": {t["topic_id"]: t["id"] for t in themes}}

    def store(self, run_id: int, r: dict, prev: dict | None) -> None:
        prev_ids = prev["ids"] if prev else {}
        with transaction():
            run("UPDATE runs SET snapshot_size = ?, sampled = ?, analysed = ?, set_aside = ?, outcome = ? WHERE id = ?",
                r["snapshot_size"], int(r["sampled"]), r["analysed"], r["set_aside"],
                js(r["outcome"]) if r.get("outcome") else None, run_id)
            many("INSERT INTO filter_results (run_id, submission_id, filter, action, set_aside, reasons, cluster) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?)",
                 [(run_id, f["submission_id"], f["filter"], f["action"], int(f["set_aside"]), js(f["reasons"]), f["cluster"])
                  for f in r["filter_rows"]])
            theme_ids = {}
            for i, t in enumerate(r["themes"]):
                theme_ids[t["topic_id"]] = run(
                    "INSERT INTO themes (run_id, topic_id, label, description, count, share, previous_id, similarity, "
                    "position, embedding) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", run_id, t["topic_id"], t["label"],
                    t["description"], t["count"], t["share"], prev_ids.get(t.get("previous")), t.get("similarity"),
                    t.get("position"), to_blob(r["theme_emb"][i]))
            many("INSERT INTO mappings (run_id, submission_id, theme_id) VALUES (?, ?, ?)",
                 [(run_id, sid, theme_ids[tid]) for sid, tids in r["mapping"].items() for tid in tids if tid in theme_ids])
            many("INSERT INTO details (run_id, submission_id, evidence_rich) VALUES (?, ?, ?)",
                 [(run_id, sid, int(v)) for sid, v in r["rich"].items()])
            many("INSERT INTO goal_assessments (run_id, team_id, theme_id, level, reason) VALUES (?, ?, ?, ?, ?)",
                 [(run_id, a["team_id"], theme_ids[a["topic_id"]], a["level"], a["reason"]) for a in r["assessments"]])
            many("INSERT INTO metrics (run_id, team_id, goal_satisfaction, best_theme, share_in_themes, submitted, analysed, "
                 "in_themes, evidence_rich) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 [(run_id, tid, m["goal_satisfaction"], m["best_theme"], m["share_in_themes"], m["submitted"],
                   m["analysed"], m["in_themes"], m["evidence_rich"]) for tid, m in r["metrics"].items()])
