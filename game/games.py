"""Games, teams and what players do (design §2, §7, §8): the state each phase moves through, and every action a
player, a bot or the GM takes. Slow work (generation, writing, analysis) is the engine's; this only records.

Game status: setup → preparing (personas and goals being written) → play → analysing (the final run) → results.
A team's phase: open (unclaimed), alignment, ready (confirmed), goal, briefing (goal locked), writing (agents
started), out (the game moved on without it).
"""

import hashlib
import hmac
import random
import secrets
import time

from .config import Config, all_mini, game_settings
from .db import all_, js, one, run, transaction, unjs
from .scenarios import load_scenario
from .timeline import day_at, resolve_events, time_of_day, write_times

ALIGNMENT_QUESTIONS = [
    "Good or evil, lawful or chaotic: where does your group sit, and why?",
    "How cohesive is your group? Do its members agree, or argue among themselves?",
    "What are its political leanings?",
    "What class or classes do its members come from?",
    "What resources can it call on: money, people, places, connections, political influence?",
]


class GameError(Exception):
    def __init__(self, status: int, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.status, self.message, self.retry_after = status, message, retry_after


# ---------------------------------------------------------------- tokens and the admin password

def new_token() -> tuple[str, str]:
    """(token, its hash). Only the hash is stored, so a token is shown once, when issued."""
    token = secrets.token_urlsafe(24)
    return token, hash_token(token)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def admin_cookie(cfg: Config) -> str | None:
    """The admin cookie's value: derived from the admin password, so it survives restarts and dies with a new password."""
    password = cfg.secret("ADMIN_PASSWORD")
    return hmac.new(password.encode(), b"centaur-consultation admin", "sha256").hexdigest() if password else None


def check_admin_password(cfg: Config, password: str) -> bool:
    real = cfg.secret("ADMIN_PASSWORD")
    return bool(real) and hmac.compare_digest(real.encode(), password.encode())


# ---------------------------------------------------------------- games

def game_dict(row: dict | None) -> dict | None:
    if row is None:
        return None
    g = dict(row)
    g["scenario"] = unjs(g["scenario"])
    g["settings"] = unjs(g["settings"])
    return g


def get_game(game_id: int) -> dict:
    g = game_dict(one("SELECT * FROM games WHERE id = ?", game_id))
    if not g:
        raise GameError(404, "No such game")
    return g


def game_by_code(code: str) -> dict:
    g = game_dict(one("SELECT * FROM games WHERE join_code = ?", code))
    if not g:
        raise GameError(404, "No game with that join code")
    return g


def list_games() -> list[dict]:
    return all_("SELECT id, title, status, join_code, created_at FROM games ORDER BY id DESC")


def create_game(cfg: Config, scenario_id: str, overrides: dict | None = None, mini: bool = False) -> int:
    scenario = load_scenario(cfg, scenario_id)
    settings = game_settings(cfg, scenario.get("overrides"), overrides)
    if mini:
        settings = all_mini(settings)
    settings["agents"]["per_team"] = min(settings["agents"]["per_team"], settings["agents"]["team_cap"])
    now = time.time()
    with transaction():
        gid = run("INSERT INTO games (scenario, title, question, settings, join_code, created_at, setup_ends_at) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?)", js(scenario), scenario["title"], scenario["question"], js(settings),
                  secrets.token_urlsafe(6), now, now + settings["timing"]["setup_minutes"] * 60)
        for i, t in enumerate(scenario["teams"]):
            run("INSERT INTO teams (game_id, number, name, type, stance, description) VALUES (?, ?, ?, ?, ?, ?)",
                gid, i + 1, t["name"], t["type"], t["stance"], t["description"])
        rng = random.Random()
        numbers = {t["key"]: i + 1 for i, t in enumerate(scenario["teams"])}
        for e in resolve_events(scenario.get("events", []), rng):
            run("INSERT INTO events (game_id, day, title, text, spike_teams) VALUES (?, ?, ?, ?, ?)",
                gid, e["day"], e["title"], e["text"], js([numbers[k] for k in e["spikes"]]))
    return gid


def teams_of(game_id: int) -> list[dict]:
    return [team_dict(t) for t in all_("SELECT * FROM teams WHERE game_id = ? ORDER BY number", game_id)]


def team_dict(row: dict) -> dict:
    t = dict(row)
    t["suggestions"] = unjs(t["suggestions"], [])
    t["goal_themes"] = unjs(t["goal_themes"], [])
    return t


def get_team(team_id: int) -> dict:
    t = one("SELECT * FROM teams WHERE id = ?", team_id)
    if not t:
        raise GameError(404, "No such team")
    return team_dict(t)


def team_by_token(token: str | None) -> dict | None:
    t = token and one("SELECT * FROM teams WHERE token_hash = ?", hash_token(token))
    return team_dict(t) if t else None


def phase(game: dict, team: dict) -> str:
    """Where a team is (see the module docstring)."""
    if not team["claimed_at"]:
        return "open"
    if game["status"] == "setup":
        return "ready" if team["confirmed_at"] else "alignment"
    if game["status"] == "preparing":
        return "ready"
    if team["agents_started_at"]:
        return "writing"
    if game["status"] in ("analysing", "results"):
        return "out"
    return "briefing" if team["goal_locked_at"] else "goal"


# ---------------------------------------------------------------- setup

def claim_team(game_id: int, team_id: int, bot: bool = False) -> str:
    """A player (or the GM, for a bot) takes a team. Returns the team's token."""
    game = get_game(game_id)
    if game["status"] != "setup":
        raise GameError(409, "Teams can only be picked during setup")
    token, token_hash = new_token()
    with transaction():
        # Atomic: only one player gets a team, however close together they click
        run("UPDATE teams SET token_hash = ?, claimed_at = ?, bot = ? WHERE id = ? AND game_id = ? AND claimed_at IS NULL",
                token_hash, time.time(), int(bot), team_id, game_id)
        if not one("SELECT 1 FROM teams WHERE id = ? AND token_hash = ?", team_id, token_hash):
            raise GameError(409, "Someone else has just picked that team")
    return token


def reissue_token(team_id: int) -> str:
    team = get_team(team_id)
    if not team["claimed_at"]:
        raise GameError(409, "Nobody has picked that team yet")
    token, token_hash = new_token()
    run("UPDATE teams SET token_hash = ? WHERE id = ?", token_hash, team_id)
    return token


def set_alignment(team: dict, text: str, confirm: bool) -> None:
    game = get_game(team["game_id"])
    if game["status"] != "setup" or team["confirmed_at"]:
        raise GameError(409, "Alignment can only change during setup, before you confirm")
    text = text.strip()
    if len(text) > 4000:
        raise GameError(413, "Keep the alignment under 4,000 characters")
    run("UPDATE teams SET alignment = ?, confirmed_at = ? WHERE id = ?", text, time.time() if confirm else None, team["id"])


def setup_done(game: dict) -> bool:
    """Every claimed team has confirmed (and at least one team is claimed)."""
    teams = teams_of(game["id"])
    claimed = [t for t in teams if t["claimed_at"]]
    return bool(claimed) and all(t["confirmed_at"] for t in claimed)


def end_setup(game_id: int) -> bool:
    """Move to preparing. Returns False if the game had already moved on."""
    with transaction():
        n = one("SELECT status FROM games WHERE id = ?", game_id)
        if not n or n["status"] != "setup":
            return False
        run("UPDATE games SET status = 'preparing', setup_ends_at = MIN(COALESCE(setup_ends_at, ?), ?) WHERE id = ?",
            time.time(), time.time(), game_id)
    return True


def store_preparation(team_id: int, personas: list[dict], suggestions: list[dict]) -> None:
    with transaction():
        run("DELETE FROM agents WHERE team_id = ?", team_id)
        for i, p in enumerate(personas):
            run("INSERT INTO agents (team_id, number, name, summary, persona) VALUES (?, ?, ?, ?, ?)",
                team_id, i + 1, p["name"], p.get("summary", ""), js(p))
        run("UPDATE teams SET suggestions = ? WHERE id = ?", js(suggestions), team_id)


def start_play(game_id: int) -> None:
    """The consultation opens: the play clock starts and world events get their real times."""
    game = get_game(game_id)
    now = time.time()
    ends = now + game["settings"]["timing"]["play_minutes"] * 60
    days = game["scenario"].get("consultation_days", 30)
    with transaction():
        run("UPDATE games SET status = 'play', play_started_at = ?, play_ends_at = ? WHERE id = ?", now, ends, game_id)
        for e in all_("SELECT id, day FROM events WHERE game_id = ?", game_id):
            run("UPDATE events SET at = ? WHERE id = ?", time_of_day(e["day"], now, ends, days), e["id"])


# ---------------------------------------------------------------- play: goal, evidence, agents

def lock_goal(team: dict, goal: str, choice: int | None) -> dict:
    """The player confirms a goal: a suggestion as it was (choice), edited, or their own. Returns the suggestion it
    came from unchanged, if any, so its pre-written evidence can be used."""
    game = get_game(team["game_id"])
    if phase(game, team) != "goal":
        raise GameError(409, "You can choose a goal once play has started, and only once")
    goal = goal.strip()
    if not goal:
        raise GameError(422, "Write or choose a goal")
    if len(goal) > 1000:
        raise GameError(413, "Keep the goal under 1,000 characters")
    suggestion = None
    if choice is not None and 0 <= choice < len(team["suggestions"]) and team["suggestions"][choice]["goal"].strip() == goal:
        suggestion = team["suggestions"][choice]
    with transaction():
        if one("SELECT goal_locked_at FROM teams WHERE id = ?", team["id"])["goal_locked_at"]:
            raise GameError(409, "Your goal is already locked")
        run("UPDATE teams SET goal = ?, goal_choice = ?, goal_themes = ?, goal_locked_at = ? WHERE id = ?",
            goal, choice if suggestion else None, js(suggestion["themes"] if suggestion else []), time.time(), team["id"])
    return suggestion


def evidence_of(team_id: int, active_only: bool = False) -> list[dict]:
    return all_("SELECT id, source, type, title, content, active, created_at FROM evidence WHERE team_id = ?"
                + (" AND active = 1" if active_only else "") + " ORDER BY id", team_id)


def add_evidence(team_id: int, pieces: list[dict], source: str) -> list[int]:
    now, ids = time.time(), []
    with transaction():
        for p in pieces:
            eid = run("INSERT INTO evidence (team_id, source, type, title, content, active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                      team_id, source, p["type"], p["title"], p["content"], now)
            run("INSERT INTO evidence_log (evidence_id, active, at) VALUES (?, 1, ?)", eid, now)
            ids.append(eid)
    return ids


def player_evidence(team: dict, title: str, content: str) -> int:
    game = get_game(team["game_id"])
    if phase(game, team) not in ("briefing", "writing"):
        raise GameError(409, "You can add evidence once your goal is locked, until play ends")
    content = content.strip()
    if not content:
        raise GameError(422, "Write the evidence")
    if len(content) > 3000:
        raise GameError(413, "Keep evidence under 3,000 characters")
    return add_evidence(team["id"], [{"type": "player", "title": title.strip()[:200] or "Added by the player",
                                      "content": content}], "player")[0]


def set_evidence_active(team: dict, evidence_id: int, active: bool) -> None:
    game = get_game(team["game_id"])
    if phase(game, team) not in ("briefing", "writing"):
        raise GameError(409, "Evidence can change once your goal is locked, until play ends")
    if not one("SELECT 1 FROM evidence WHERE id = ? AND team_id = ?", evidence_id, team["id"]):
        raise GameError(404, "No such evidence")
    with transaction():
        run("UPDATE evidence SET active = ? WHERE id = ?", int(active), evidence_id)
        run("INSERT INTO evidence_log (evidence_id, active, at) VALUES (?, ?, ?)", evidence_id, int(active), time.time())


def evidence_key(team_id: int) -> str:
    return ",".join(str(e["id"]) for e in evidence_of(team_id, active_only=True))


def start_agents(team: dict) -> int:
    """The player sends their agents to write: each gets a time on the team's pace curve. Returns how many."""
    game = get_game(team["game_id"])
    if phase(game, team) != "briefing":
        raise GameError(409, "Start your agents after choosing a goal, once")
    if not one("SELECT 1 FROM evidence WHERE team_id = ?", team["id"]):
        raise GameError(409, "Your evidence is still being prepared")
    s = game["settings"]
    now = time.time()
    end = game["play_ends_at"] - s["timing"]["write_margin_seconds"]
    spikes = [e["at"] for e in all_("SELECT at, spike_teams FROM events WHERE game_id = ?", game["id"])
              if team["number"] in unjs(e["spike_teams"], [])]
    agents = all_("SELECT id FROM agents WHERE team_id = ? AND status = 'waiting' ORDER BY number", team["id"])
    rng = random.Random()
    times = write_times(len(agents), now, max(end, now), game["play_started_at"], game["play_ends_at"], s["pace"],
                        spikes, s["agents"]["rate_per_second"], rng)
    rng.shuffle(agents)  # who writes when is random
    with transaction():
        if one("SELECT agents_started_at FROM teams WHERE id = ?", team["id"])["agents_started_at"]:
            raise GameError(409, "Your agents are already writing")
        run("UPDATE teams SET agents_started_at = ? WHERE id = ?", now, team["id"])
        for a, t in zip(agents, times):
            run("UPDATE agents SET status = 'scheduled', write_at = ? WHERE id = ?", t, a["id"])
    return len(agents)


def end_play(game_id: int) -> bool:
    """Play ends: agents that haven't written stop. Returns False if the game had already moved on."""
    with transaction():
        g = one("SELECT status FROM games WHERE id = ?", game_id)
        if not g or g["status"] != "play":
            return False
        now = time.time()
        run("UPDATE games SET status = 'analysing', ended_at = ?, play_ends_at = MIN(play_ends_at, ?) WHERE id = ?",
            now, now, game_id)
        run("UPDATE agents SET status = 'stopped' WHERE status IN ('waiting', 'scheduled') "
            "AND team_id IN (SELECT id FROM teams WHERE game_id = ?)", game_id)
    return True


def store_submission(team: dict, agent_id: int, written: dict) -> int | None:
    """An agent's response arrives. Refused (None) once play has ended or past the team's cap."""
    game = get_game(team["game_id"])
    if game["status"] != "play":
        return None
    with transaction():
        n = one("SELECT COUNT(*) AS n FROM submissions WHERE team_id = ?", team["id"])["n"]
        if n >= game["settings"]["agents"]["team_cap"]:
            return None
        sid = run("INSERT INTO submissions (game_id, team_id, agent_id, text, received_at, words, evidence_used, invented) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", game["id"], team["id"], agent_id, written["response"], time.time(),
                  len(written["response"].split()), js(written["evidence_ids"]), int(written["invented"]))
        run("UPDATE agents SET status = 'submitted' WHERE id = ?", agent_id)
    return sid


# ---------------------------------------------------------------- what each side sees

def clock(game: dict) -> dict:
    now = time.time()
    days = game["scenario"].get("consultation_days", 30)
    out = {"now": now, "status": game["status"], "setup_ends_at": game["setup_ends_at"],
           "play_started_at": game["play_started_at"], "play_ends_at": game["play_ends_at"], "days": days, "day": None}
    if game["play_started_at"]:
        out["day"] = round(day_at(min(now, game["play_ends_at"]), game["play_started_at"], game["play_ends_at"], days), 1)
    return out


def events_so_far(game_id: int, before: float | None = None) -> list[dict]:
    before = before or time.time()
    return all_("SELECT id, day, at, title, text FROM events WHERE game_id = ? AND at IS NOT NULL AND at <= ? ORDER BY at",
                game_id, before)


def scenario_public(game: dict) -> dict:
    s = game["scenario"]
    return {"title": s["title"], "context": s["context"], "question": s["question"], "source": s.get("source"),
            "consultation_days": s.get("consultation_days", 30)}


def lobby_view(game: dict) -> dict:
    """The join page: the scenario and which teams are free."""
    return {"game": game["id"], "status": game["status"], "clock": clock(game), "scenario": scenario_public(game),
            "teams": [{"id": t["id"], "name": t["name"], "type": t["type"], "description": t["description"],
                       "taken": bool(t["claimed_at"])} for t in teams_of(game["id"])]}


def own_submissions(team_id: int) -> list[dict]:
    rows = all_("SELECT s.id, s.agent_id, a.name AS agent, s.text, s.received_at, s.words, s.evidence_used, s.invented, "
                "s.screened_at, s.flagged, s.screen_reason FROM submissions s LEFT JOIN agents a ON a.id = s.agent_id "
                "WHERE s.team_id = ? ORDER BY s.received_at DESC", team_id)
    for r in rows:
        r["evidence_used"] = unjs(r["evidence_used"], [])
        r["screen"] = "pending" if r["screened_at"] is None else ("set aside" if r["flagged"] else "passed")
    return rows
