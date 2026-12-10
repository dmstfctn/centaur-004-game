"""A simulated game through the HTTP API, for testing, timing and cost. The GM creates a game; simulated players pick
all but the last of the scenario's groups through the join link, as a person's browser would (the house controller
plays the last), and an external bot asks to join with a group of its own, which the GM approves. Each saves a goal and aligns in
setup; in play (agents write from the start) each switches evidence on as it arrives with the news; along the way they change an agent's traits, change the alignment
after the first run, and bring a changed agent up to date.

    uv run python -m game.simulate [--url http://127.0.0.1:8000] [--setup 1] [--play 6] [--agents 8] [--interval 2] [--full]

Every model runs on gpt-4.1-mini unless --full. The admin password comes from ADMIN_PASSWORD, .env or a prompt.
The report (runs, metrics, outcome, screening, near-duplicates, spend) is printed and written to var/sim-<time>.json.
"""

import argparse
import getpass
import json
import os
import threading
import time

import httpx

from .config import ROOT, load_config

ALIGNMENTS = [
    "Lawful good. A tight-knit, mostly middle-class group of parents who organise through the forum; well connected to "
    "local councillors and school governors, with a few members working in the NHS. We trust evidence and official "
    "advice, and we're angry about retailers who ignore voluntary rules.",
    "Chaotic neutral. A loose Discord community, mostly 15 to 22, working-class and suspicious of politicians. No money "
    "but huge reach through streams. Members argue a lot, but they all hate being told what to do.",
    "Lawful neutral. A trade body run by a board of operators, with paid staff, a lobbyist and good contacts in "
    "the department. Members are mostly small family firms who worry about costs; we prefer measured, technical "
    "arguments and want to be seen as responsible.",
    "Lawful good. A national union for secondary school teachers: thousands of members, a research office and a "
    "press team, used to giving evidence to select committees. Members see the effects in classrooms every day, but "
    "some worry that bans just push pupils to corner shops.",
]
BOT_GROUP = {"name": "Secondary teachers' union", "type": "trade union", "stance": "for",
             "description": "A union representing secondary school teachers across England, Scotland and Wales. Its "
                            "members teach 11 to 18 year olds and deal with pupils' behaviour, concentration and "
                            "wellbeing every day."}
LATER = {0: "Since the hospital story, many of us have become angrier and less patient with official process.",
         2: "After hearing from members, the executive now wants to look open to compromise, such as age checks."}
OWN_GOAL = "Get a theme saying that a ban would hurt grassroots e-sport events and the young people who run them."
OWN_EVIDENCE = {"title": "Post on a gaming forum, 3 days ago",
                "content": "Our county league only exists because a drinks brand pays for the venue and the prizes. "
                           "If they pull out, 200 kids lose their Saturday tournaments. Nobody asked us."}


def say(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class Bot:
    def __init__(self, url: str, token: str, plan: int):
        self.http = httpx.Client(base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=120)
        self.plan, self.log, self.error = plan, [], None

    def state(self) -> dict:
        r = self.http.get("/api/group")
        r.raise_for_status()
        return r.json()

    def wait(self, test, what: str, timeout: float = 900) -> dict:
        end = time.time() + timeout
        while time.time() < end:
            s = self.state()
            if test(s):
                return s
            time.sleep(2)
        raise TimeoutError(f"{what}: timed out")

    def call(self, method: str, path: str, **kw) -> dict:
        r = self.http.request(method, path, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {r.status_code} {r.text}")
        return r.json()

    def play(self):
        try:
            self._play()
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            say(f"bot {self.plan}: {self.error}")

    def _play(self):
        s = self.wait(lambda s: s["phase"] != "pending", "the facilitator's approval")
        name = s["group"]["name"]
        if s["phase"] == "declined":
            raise RuntimeError(f"{name} was declined")
        alignment = ALIGNMENTS[{0: 0, 1: 1}.get(self.plan, 3)]  # the last is the bot's union
        # Setup: the goal first (a bot's own group waits for the goals written for it), then the alignment
        s = self.wait(lambda s: s["phase"] == "goal" and (s["suggestions"] or self.plan == 1), "goal phase")
        say(f"{name}: suggestions: " + " | ".join(x["goal"][:70] for x in s["suggestions"]))
        if self.plan == 1:  # its own goal
            self.call("POST", "/api/goal", json={"goal": OWN_GOAL})
        else:
            i = {0: 0, 2: 1}.get(self.plan, 1)
            self.call("POST", "/api/goal", json={"goal": s["suggestions"][i]["goal"], "choice": i})
        self.call("POST", "/api/alignment", json={"text": alignment, "confirm": True})
        s = self.wait(lambda s: s["game"]["status"] != "setup" and s["phase"] == "writing", "play")
        if self.plan == 2:  # change three agents' traits; each is rewritten to fit
            before = s["agents"][:3]
            for a in before:
                self.call("PATCH", f"/api/agents/{a['id']}", json={"length": "long", "tone": "angry"})
            s = self.wait(lambda s: not any(a["rewriting"] for a in s["agents"]), "agent rewrites")
            for a, b in zip(before, s["agents"]):
                say(f"{name}: agent {a['number']} was {a['name']} ({a['summary']}), now {b['name']} ({b['summary']}; {b['traits']})")
        if s["evidence"]:
            raise RuntimeError("no evidence should have arrived before the first news")
        t0 = time.time()
        s = self.wait(lambda s: s["evidence"] or s["game"]["status"] != "play", "the first evidence")
        say(f"{name}: first evidence after {time.time() - t0:.0f}s, {s['evidence_to_come']} to come: "
            + "; ".join(f"{e['type']}{' (on)' if e['active'] else ''}: {e['title'][:40]}" for e in s["evidence"]))
        if any(e["active"] for e in s["evidence"]):
            raise RuntimeError("evidence should arrive switched off")
        on = s["evidence"] if self.plan != 1 else s["evidence"][:1]
        for e in on:
            self.call("PATCH", f"/api/evidence/{e['id']}", json={"active": True})
        if self.plan == 0:  # look at the example
            t0 = time.time()
            ex = self.call("POST", "/api/example")
            say(f"{name}: example in {time.time() - t0:.0f}s: {ex['text'][:120]}…")
        if self.plan == 1:
            self.call("POST", "/api/evidence", json=OWN_EVIDENCE)
        say(f"{name}: evidence on: " + ", ".join(e["type"] for e in on))
        if self.plan in (0, 2):  # after the first analysis, change the alignment
            s = self.wait(lambda s: s["analysis"]["run"] or s["game"]["status"] != "play", "first run")
            if s["game"]["status"] != "play":
                return
            self.call("POST", "/api/alignment", json={"text": alignment + " " + LATER[self.plan]})
            say(f"{name}: changed the alignment after run 1")
            s = self.state()
            new = [e for e in s["evidence"] if not e["active"]]
            for e in new:  # and switch on what's arrived since
                self.call("PATCH", f"/api/evidence/{e['id']}", json={"active": True})
            say(f"{name}: {len(s['evidence'])} pieces of evidence in, {len(new)} newly switched on")
            if self.plan == 2:  # keep two pieces of evidence, and bring the changed agent up to date
                for e in s["evidence"][2:]:
                    self.call("DELETE", f"/api/evidence/{e['id']}")
                s = self.state()
                behind = [a for a in s["agents"] if a["behind_alignment"] and a["editable"]]
                if behind:
                    self.call("POST", f"/api/agents/{behind[0]['id']}/realign")
                    s = self.wait(lambda s: not any(a["rewriting"] for a in s["agents"]), "realign")
                    a = next(a for a in s["agents"] if a["id"] == behind[0]["id"])
                    say(f"{name}: updated agent {a['number']} for the new alignment: {a['name']} ({a['summary']}), "
                        f"behind {a['behind_alignment']}")
                else:
                    say(f"{name}: no changed agent left to update: "
                        + ", ".join(a["status"] for a in s["agents"] if a["edited"]))


def admin_password() -> str:
    cfg = load_config()
    return os.environ.get("ADMIN_PASSWORD") or cfg.secret("ADMIN_PASSWORD") or getpass.getpass("Admin password: ")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--scenario", default="energy-drinks")
    p.add_argument("--setup", type=float, default=1)
    p.add_argument("--play", type=float, default=6)
    p.add_argument("--agents", type=int, default=8)
    p.add_argument("--interval", type=float, default=2)
    p.add_argument("--full", action="store_true", help="use the configured models, not gpt-4.1-mini")
    a = p.parse_args()

    gm = httpx.Client(base_url=a.url, timeout=120)
    gm.post("/api/admin/login", json={"password": admin_password()}).raise_for_status()
    r = gm.post("/api/admin/games", json={"scenario": a.scenario, "setup_minutes": a.setup, "play_minutes": a.play,
                                          "agents_per_group": a.agents, "run_interval": a.interval, "mini": not a.full})
    if r.status_code >= 400:
        raise SystemExit(f"Couldn't create the game: {r.status_code} {r.text}")
    gid = r.json()["id"]
    say(f"game {gid} created")
    view = gm.get(f"/api/admin/state?game={gid}").json()["view"]
    code = view["game"]["join_code"]
    players = []
    for t in view["groups"][:-1]:  # players pick the scenario's groups on the join page; the house controller gets the last
        link = gm.post(f"/api/join/{code}", json={"group_id": t["id"]}).raise_for_status().json()["link"]
        players.append(link.split("t=", 1)[1])
    r = gm.post(f"/api/join/{code}/bot", json=BOT_GROUP)  # an external bot brings its own group
    if r.status_code >= 400:
        raise SystemExit(f"The bot couldn't ask to join: {r.status_code} {r.text}")
    joined = r.json()
    pending = [t for t in gm.get(f"/api/admin/state?game={gid}").json()["view"]["groups"] if t["approval"] == "pending"]
    gm.post(f"/api/admin/groups/{pending[0]['id']}/approve").raise_for_status()
    say(f"bot group {joined['key']} approved")
    bots = [Bot(a.url, token, i) for i, token in enumerate(players + [joined["token"]])]
    threads = [threading.Thread(target=b.play) for b in bots]
    start = time.time()
    for t in threads:
        t.start()

    status, seen_runs = None, set()
    while True:
        v = gm.get(f"/api/admin/state?game={gid}").json()["view"]
        if v["game"]["status"] != status:
            status = v["game"]["status"]
            say(f"status: {status}")
        for run in v["runs"]:
            if run["id"] not in seen_runs and run["status"] in ("done", "error", "skipped"):
                seen_runs.add(run["id"])
                took = (run["finished_at"] or 0) - (run["started_at"] or 0)
                say(f"run {run['number']}{' final' if run['final'] else ''}: {run['status']} in {took:.0f}s, "
                    f"{run['analysed']} analysed, ${run['cost'] or 0:.3f} {run['error'] or ''}".strip())
        if status == "results" or (status == "analysing" and any(r["final"] and r["status"] == "error" for r in v["runs"])):
            break
        if time.time() - start > (a.setup + a.play) * 60 + 900:
            raise SystemExit("Timed out waiting for the results")
        time.sleep(3)
    for t in threads:
        t.join(timeout=5)

    res = gm.get(f"/api/results/{gid}").json()
    v = gm.get(f"/api/admin/state?game={gid}").json()["view"]
    report = {"game": gid, "minutes": round((time.time() - start) / 60, 1), "outcome": res["final_run"] and res["final_run"]["outcome"],
              "themes": [(t["label"], t["share"], t["position"]) for t in res["themes"]],
              "groups": [{"name": t["name"], "key": t["key"], "bot": t["bot"], "house": t["house"], "goal": t["goal"],
                          "alignment_versions": len(t["alignment_history"]), "agents_rewritten": sum(a["rewrites"] > 0 for a in t["agents"]),
                          "agents_changed": sum(bool(a["edited"]) for a in t["agents"]),
                          "evidence_on_at_end": [e["type"] for e in t["evidence"] if e["active"]],
                          "evidence_rich": sum(x["evidence_rich"] for x in t["submissions"]),
                          "metrics": t["metrics"], "series": t["series"],
                         "goal_matches": [(m["level"], m["theme"]) for m in t["goal_matches"]],
                         "submitted": len(t["submissions"]),
                         "screened_out": sum(x["screen"] in ("set aside", "flagged") for x in t["submissions"]),
                         "near_duplicates_set_aside": sum(x["near_duplicate_set_aside"] for x in t["submissions"]),
                         "invented": sum(x["invented"] for x in t["submissions"]),
                         "sources_found": [x["source_found"] for x in t["submissions"] if x["source_found"]],
                         "words": [x["words"] for x in t["submissions"]]} for t in res["groups"]],
              "runs": [{k: r[k] for k in ("number", "final", "status", "analysed", "cost")} | {"took": round((r["finished_at"] or 0) - (r["started_at"] or 0))}
                       for r in v["runs"]],
              "spend": v["spend"], "bot_errors": [b.error for b in bots if b.error], "error": v["game"]["error"]}
    print(json.dumps(report, indent=1, ensure_ascii=False))
    out = ROOT / "var" / f"sim-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    say(f"written to {out}")


if __name__ == "__main__":
    main()
