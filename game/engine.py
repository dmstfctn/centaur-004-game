"""The engine: everything that happens by itself, in the server's event loop.

Every second it moves each live game on: ends setup when everyone has confirmed or time is up, writes personas
and goals (and the house controller's alignment for groups nobody claimed), starts play, prepares evidence, makes the
house controller's moves, rewrites the personas of agents still to write when a group's alignment changes, sends
agents to write when their time comes, screens new responses, runs the analysis every run interval, ends play, and
runs the final analysis once the last responses are in, ending with the executive summary (the government's response).
Example submissions, the player's changes to an agent and the GM's rewrites of the summary are written on request.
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
from .summary import write_summary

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
        self.examples: dict[tuple, asyncio.Future] = {}  # (group, evidence key) → being written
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
        run("UPDATE agents SET persona_pending = 0 WHERE persona_pending = 1")  # rewrites lost: keep the old persona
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
                self.release_evidence(g, now)
                self.house_moves(g)
                self.follow_alignment(g, now)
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
        """Personas and suggested goals for every claimed group, then play starts. Evidence for each suggested goal is
        written in the background while players choose."""
        g = G.get_game(game_id)
        ai, rng = self.ai(g), random.Random()
        claimed = [t for t in G.groups_of(game_id) if t["claimed_at"]]

        async def one_group(group):
            if one("SELECT COUNT(*) AS n FROM agents WHERE group_id = ?", group["id"])["n"] and group["suggestions"]:
                return  # done before a restart
            if group["house"] and not group["alignment"]:  # the house controller describes the group first
                text = await W.house_alignment(ai, g["scenario"], group, G.ALIGNMENT_QUESTIONS)
                with transaction():
                    G.store_alignment(group["id"], text)
                group = G.get_group(group["id"])
            personas, goals = await asyncio.gather(W.make_personas(ai, g["scenario"], group, g["settings"], rng),
                                                   W.suggest_goals(ai, g["scenario"], group, g["settings"]))
            G.store_preparation(group["id"], personas, [{**s, "evidence": None} for s in goals], group["alignment_version"])

        await asyncio.gather(*(one_group(t) for t in claimed))
        G.start_play(game_id)
        for t in G.groups_of(game_id):
            if t["claimed_at"]:
                self.spawn("suggested", t["id"], self.suggested_evidence(g, t["id"]), game_id)

    async def suggested_evidence(self, g: dict, group_id: int) -> None:
        group = G.get_group(group_id)
        ai, rng = self.ai(g), random.Random()

        async def for_goal(i: int, s: dict):
            if s.get("evidence") is None:
                s["evidence"] = await W.make_evidence(ai, g["scenario"], group, s["goal"], g["settings"], rng)

        suggestions = group["suggestions"]
        await asyncio.gather(*(for_goal(i, s) for i, s in enumerate(suggestions)))
        run("UPDATE groups SET suggestions = ? WHERE id = ?", js(suggestions), group_id)

    def prepare_evidence(self, g: dict) -> None:
        """Groups whose goal is locked get their evidence: the suggestion's, once ready, or fresh for their own goal."""
        for t in G.groups_of(g["id"]):
            if not t["goal_locked_at"] or G.has_own_evidence(t["id"]):
                continue
            if t["goal_choice"] is not None:
                ready = t["suggestions"][t["goal_choice"]].get("evidence")
                if ready is not None:
                    G.add_evidence(t["id"], ready, "generated", active=False)
                elif not self.busy("suggested", t["id"]):  # lost, e.g. to a restart
                    self.spawn("suggested", t["id"], self.suggested_evidence(g, t["id"]), g["id"])
            elif not self.busy("evidence", t["id"]):
                self.spawn("evidence", t["id"], self.own_goal_evidence(g, t), g["id"])

    async def own_goal_evidence(self, g: dict, group: dict) -> None:
        pieces = await W.make_evidence(self.ai(g), g["scenario"], group, group["goal"], g["settings"], random.Random())
        if not G.has_own_evidence(group["id"]):
            G.add_evidence(group["id"], pieces, "generated", active=False)

    def release_evidence(self, g: dict, now: float) -> None:
        """World events that carry evidence give each group its piece, switched off. The house controller switches it on
        for half its groups, at random."""
        rng = random.Random()
        for t, eid in G.release_evidence(g["id"], now):
            if t["house"] and rng.random() < 0.5:
                try:
                    G.set_evidence_active(t, eid, True)
                except G.GameError as e:
                    log.warning("house controller, group %s: %s", t["id"], e.message)

    # ------------------------------------------------------------ the house controller (design §5.2)

    def house_moves(self, g: dict) -> None:
        """For each group the house controller plays: lock a random suggested goal, then once the evidence is in,
        switch on a random selection of it, once. Nothing after that (its agents write from the start of play)."""
        rng = random.Random()
        for t in G.groups_of(g["id"]):
            if not t["house"]:
                continue
            try:
                p = G.phase(g, t)
                if p == "goal" and t["suggestions"]:
                    i = rng.randrange(len(t["suggestions"]))
                    G.lock_goal(t, t["suggestions"][i]["goal"], i)
                elif p == "writing":
                    evidence = [e for e in G.evidence_of(t["id"]) if e["source"] != "event"]
                    if not evidence or one("SELECT 1 FROM evidence_log l JOIN evidence e ON e.id = l.evidence_id "
                                           "WHERE e.group_id = ? AND e.source != 'event' AND l.active = 1", t["id"]):
                        continue  # not written yet, or already chosen
                    for e in rng.sample(evidence, rng.randint(1, len(evidence))):
                        G.set_evidence_active(t, e["id"], True)
            except G.GameError as e:
                log.warning("house controller, group %s: %s", t["id"], e.message)

    # ------------------------------------------------------------ personas following the alignment

    def follow_alignment(self, g: dict, now: float) -> None:
        """Once a group's alignment has settled after a change, rewrite the personas of its agents still to write that
        the player hasn't changed. Agents the player changed keep theirs; they can be updated on request."""
        delay = g["settings"]["agents"]["rewrite_delay_seconds"]
        for t in G.groups_of(g["id"]):
            if not t["claimed_at"] or self.busy("realign", t["id"]) or now - (t["alignment_saved_at"] or 0) < delay:
                continue
            stale = all_("SELECT id FROM agents WHERE group_id = ? AND status IN ('waiting', 'scheduled') AND edited_at IS NULL "
                         "AND persona_pending = 0 AND alignment_version < ?", t["id"], t["alignment_version"])
            if stale:
                ids = [a["id"] for a in stale]
                many("UPDATE agents SET persona_pending = 1 WHERE id = ?", [(i,) for i in ids])
                self.spawn("realign", t["id"], self.rewrite(g, t["id"], ids, "alignment"), g["id"])

    def rewrite_agent(self, g: dict, group_id: int, agent_id: int, kind: str) -> None:
        """A player's change to one agent (new traits, or "update for new alignment"): rewrite it in the background."""
        self.spawn("agent", agent_id, self.rewrite(g, group_id, [agent_id], kind), g["id"])

    async def rewrite(self, g: dict, group_id: int, agent_ids: list[int], kind: str) -> None:
        """New personas for these agents (marked persona_pending), keeping each one's traits, from the group's alignment
        as it is now. An agent that started writing meanwhile keeps its old persona."""
        try:
            group = G.get_group(group_id)
            version = group["alignment_version"]
            rows = all_(f"SELECT id, persona FROM agents WHERE id IN ({','.join('?' * len(agent_ids))}) ORDER BY number",
                        *agent_ids)
            traits = [W.with_words(unjs(r["persona"]), g["settings"]) for r in rows]
            others = [unjs(r["persona"]).get("main_point", "") for r in
                      all_("SELECT id, persona FROM agents WHERE group_id = ?", group_id) if r["id"] not in agent_ids]
            personas = await W.fill_personas(self.ai(g), g["scenario"], group, traits, avoid=others)
            for r, p in zip(rows, personas):
                G.store_persona(r["id"], p, version, kind)
        finally:  # whatever happened, nobody stays waiting
            many("UPDATE agents SET persona_pending = 0 WHERE id = ?", [(i,) for i in agent_ids])

    # ------------------------------------------------------------ example submissions

    async def example(self, group: dict) -> str:
        """The example submission for the group's active evidence, written once per combination: by the group's first
        agent, as it would write now, but not submitted."""
        key = G.example_key(group["id"])
        if cached := one("SELECT text FROM examples WHERE group_id = ? AND evidence_key = ?", group["id"], key):
            return cached["text"]
        fut = self.examples.get((group["id"], key))
        if fut is None:
            fut = self.examples[(group["id"], key)] = asyncio.get_running_loop().create_task(self._example(group, key))
        try:
            return await asyncio.shield(fut)
        finally:
            if fut.done():
                self.examples.pop((group["id"], key), None)

    async def _example(self, group: dict, key: str) -> str:
        g = G.get_game(group["game_id"])
        agent = one("SELECT persona FROM agents WHERE group_id = ? ORDER BY number LIMIT 1", group["id"])
        if not agent:
            raise G.GameError(409, "Your agents aren't ready yet")
        evidence = G.evidence_of(group["id"], active_only=True)
        written = await W.write_response(self.ai(g), g["scenario"], group, unjs(agent["persona"]), group["goal"], evidence,
                                         G.events_so_far(g["id"]), g["settings"], purpose="examples")
        run("INSERT OR REPLACE INTO examples (group_id, evidence_key, text) VALUES (?, ?, ?)", group["id"], key,
            written["response"])
        return written["response"]

    # ------------------------------------------------------------ agents writing

    def send_agents(self, g: dict) -> None:
        due = all_("SELECT a.id, a.group_id FROM agents a JOIN groups t ON t.id = a.group_id "
                   "WHERE t.game_id = ? AND a.status = 'scheduled' AND a.write_at <= ? AND a.persona_pending = 0 "
                   "ORDER BY a.write_at",
                   g["id"], time.time())
        for a in due:
            run("UPDATE agents SET status = 'writing' WHERE id = ?", a["id"])
            self.spawn("write", (a["id"], g["id"]), self.write(g, a["id"], a["group_id"]), g["id"])

    async def write(self, g: dict, agent_id: int, group_id: int) -> None:
        group = G.get_group(group_id)
        agent = one("SELECT persona FROM agents WHERE id = ?", agent_id)
        evidence = G.evidence_of(group_id, active_only=True)  # what's active as the agent starts writing
        events = G.events_so_far(g["id"])
        for attempt in range(WRITE_RETRIES + 1):
            try:
                written = await W.write_response(self.ai(g), g["scenario"], group, unjs(agent["persona"]), group["goal"],
                                                 evidence, events, g["settings"])
                break
            except Exception as e:
                if attempt == WRITE_RETRIES:
                    run("UPDATE agents SET status = 'failed', error = ? WHERE id = ?", f"{type(e).__name__}: {e}", agent_id)
                    raise
                await asyncio.sleep(2)
        if G.store_submission(group, agent_id, written) is None:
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
                if final:
                    await self.summarise(run_id, ai, say)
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
        rows = all_("SELECT id, group_id, text, received_at, embedding, flagged FROM submissions "
                    "WHERE game_id = ? AND received_at < ? AND embedding IS NOT NULL ORDER BY received_at", g["id"], cutoff)
        submitted = {t["id"]: one("SELECT COUNT(*) AS n FROM submissions WHERE group_id = ? AND received_at < ?",
                                  t["id"], cutoff)["n"] for t in G.groups_of(g["id"]) if t["claimed_at"]}
        rows = [r for r in rows if not (exclude and r["flagged"])]
        say(f"Snapshot: {len(rows)} responses" + (" (after the screen)" if exclude else ""))
        snapshot = pd.DataFrame([{"submission_id": r["id"], "group_id": r["group_id"], "text": r["text"],
                                  "received_at": r["received_at"]} for r in rows],
                                columns=["submission_id", "group_id", "text", "received_at"])
        emb = np.stack([from_blob(r["embedding"]) for r in rows]) if rows else np.zeros((0, 1), dtype=np.float32)
        goals = [{"group_id": t["id"], "goal": t["goal"]} for t in G.groups_of(g["id"]) if t["goal_locked_at"]]
        prev = self.previous_run(g["id"], run_id)
        r = await run_analysis(snapshot, emb, submitted, goals, g["question"], g["settings"], ai, say, final=final,
                               previous=prev)
        self.store(run_id, r, prev)
        say(f"Done: {len(r['themes'])} themes from {r['analysed']} responses")

    # ------------------------------------------------------------ the executive summary

    async def summarise(self, run_id: int, ai: AI, say=None) -> None:
        """Write the final run's executive summary. A failure is stored for the GM, not raised: the results stand."""
        say = say or (lambda m: log.info("run %s: %s", run_id, m))
        say("Writing the executive summary")
        try:
            s = await write_summary(ai, run_id)
        except Exception as e:
            log.exception("executive summary for run %s failed", run_id)
            run("UPDATE runs SET summary_error = ? WHERE id = ?", f"{type(e).__name__}: {e}", run_id)
            say(f"The executive summary failed: {type(e).__name__}: {e}")
            return
        if s is None:
            say("No themes, so no executive summary")
            return
        run("UPDATE runs SET summary = ?, summary_error = NULL WHERE id = ?", js(s), run_id)
        say(f"Executive summary: {s['words']} words" + (f", {s['dropped_quotes']} quote(s) dropped as not word for word"
                                                        if s["dropped_quotes"] else ""))

    def rewrite_summary(self, game_id: int) -> None:
        """The GM's "rewrite summary": a new executive summary for the latest final run, in the background."""
        g = G.get_game(game_id)
        r = one("SELECT id FROM runs WHERE game_id = ? AND final = 1 AND status = 'done' ORDER BY id DESC LIMIT 1", game_id)
        if not r:
            raise G.GameError(409, "There's no finished final analysis to summarise")
        if self.busy("run", game_id) or self.busy("summary", game_id):
            raise G.GameError(409, "The analysis or the summary is still being written")
        run("UPDATE runs SET summary_error = NULL WHERE id = ?", r["id"])

        async def rewrite():
            meter = Meter()
            try:
                async with AI(self.cfg, g["settings"]["models"], meter) as ai:
                    await self.summarise(r["id"], ai)
            finally:
                run("UPDATE runs SET cost = COALESCE(cost, 0) + ? WHERE id = ?", usage_cost(meter.rows(), self.cfg.prices),
                    r["id"])
                save_usage(game_id, meter, r["id"])

        self.spawn("summary", game_id, rewrite(), game_id)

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
            many("INSERT INTO goal_assessments (run_id, group_id, theme_id, level, reason) VALUES (?, ?, ?, ?, ?)",
                 [(run_id, a["group_id"], theme_ids[a["topic_id"]], a["level"], a["reason"]) for a in r["assessments"]])
            many("INSERT INTO metrics (run_id, group_id, goal_satisfaction, best_theme, share_in_themes, submitted, analysed, "
                 "in_themes, evidence_rich) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 [(run_id, tid, m["goal_satisfaction"], m["best_theme"], m["share_in_themes"], m["submitted"],
                   m["analysed"], m["in_themes"], m["evidence_rich"]) for tid, m in r["metrics"].items()])
