"""Games, groups and what players do (design §2, §7, §8): the state each phase moves through, and every action a
player, a bot or the GM takes. Slow work (generation, writing, analysis) is the engine's; this only records.

Game status: setup → preparing (personas and goals being written) → play → analysing (the final run) → results.
A group's phase: open (unclaimed), alignment, ready (confirmed), goal, briefing (goal locked), writing (agents
started), out (the game moved on without it). A bot's own group is pending until the GM approves it, or declined.

The scenario's groups are picked by players on the join page. External bots can't take those: a bot asks to join
with its own group (name, type, stance, description), gets the group's key and its own token at once, and plays once
the GM approves. A group only counts as claimed (plays) once it's picked or approved.
"""

import hashlib
import hmac
import random
import re
import secrets
import time

from .config import Config, all_mini, game_settings
from .db import all_, js, one, run, transaction, unjs
from .scenarios import STANCES, load_scenario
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
    settings["agents"]["per_group"] = min(settings["agents"]["per_group"], settings["agents"]["group_cap"])
    now = time.time()
    with transaction():
        gid = run("INSERT INTO games (scenario, title, question, settings, join_code, created_at, setup_ends_at) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?)", js(scenario), scenario["title"], scenario["question"], js(settings),
                  secrets.token_urlsafe(6), now, now + settings["timing"]["setup_minutes"] * 60)
        for i, t in enumerate(scenario["groups"]):
            run("INSERT INTO groups (game_id, number, key, name, type, stance, description) VALUES (?, ?, ?, ?, ?, ?, ?)",
                gid, i + 1, t["key"], t["name"], t["type"], t["stance"], t["description"])
        rng = random.Random()
        numbers = {t["key"]: i + 1 for i, t in enumerate(scenario["groups"])}
        for e in resolve_events(scenario.get("events", []), rng):
            run("INSERT INTO events (game_id, day, title, text, spike_groups) VALUES (?, ?, ?, ?, ?)",
                gid, e["day"], e["title"], e["text"], js([numbers[k] for k in e["spikes"]]))
    return gid


def groups_of(game_id: int) -> list[dict]:
    return [group_dict(t) for t in all_("SELECT * FROM groups WHERE game_id = ? ORDER BY number", game_id)]


def group_dict(row: dict) -> dict:
    t = dict(row)
    t["suggestions"] = unjs(t["suggestions"], [])
    t["goal_themes"] = unjs(t["goal_themes"], [])
    return t


def get_group(group_id: int) -> dict:
    t = one("SELECT * FROM groups WHERE id = ?", group_id)
    if not t:
        raise GameError(404, "No such group")
    return group_dict(t)


def group_by_token(token: str | None) -> dict | None:
    t = token and one("SELECT * FROM groups WHERE token_hash = ?", hash_token(token))
    return group_dict(t) if t else None


def phase(game: dict, group: dict) -> str:
    """Where a group is (see the module docstring)."""
    if group["approval"] in ("pending", "declined"):
        return group["approval"]
    if not group["claimed_at"]:
        return "open"
    if game["status"] == "setup":
        return "ready" if group["confirmed_at"] else "alignment"
    if game["status"] == "preparing":
        return "ready"
    if group["agents_started_at"]:
        return "writing"
    if game["status"] in ("analysing", "results"):
        return "out"
    return "briefing" if group["goal_locked_at"] else "goal"


# ---------------------------------------------------------------- setup

def claim_group(game_id: int, group_id: int) -> str:
    """A player takes one of the scenario's groups. Returns the group's token."""
    game = get_game(game_id)
    if game["status"] != "setup":
        raise GameError(409, "Groups can only be picked during setup")
    token, token_hash = new_token()
    with transaction():
        # Atomic: only one player gets a group, however close together they click. Bots' own groups aren't for picking.
        run("UPDATE groups SET token_hash = ?, claimed_at = ? "
            "WHERE id = ? AND game_id = ? AND claimed_at IS NULL AND approval IS NULL",
            token_hash, time.time(), group_id, game_id)
        if not one("SELECT 1 FROM groups WHERE id = ? AND token_hash = ?", group_id, token_hash):
            raise GameError(409, "Someone else has just picked that group")
    return token


def make_key(name: str, taken: set[str]) -> str:
    """A short key from a group's name, unique among the game's keys: 'Teachers' Union' → 'teachers-union'."""
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-") or "group"
    key, n = base, 2
    while key in taken:
        key, n = f"{base}-{n}", n + 1
    return key


def request_bot_group(game: dict, d: dict) -> tuple[dict, str]:
    """An external bot asks to join with its own group. Returns the group (pending until the GM approves) and the
    bot's token, which works at once for reading the group's state but for nothing else until approved."""
    if game["status"] != "setup":
        raise GameError(409, "Bots can only ask to join during setup")
    fields = {}
    for k, limit in (("name", 80), ("type", 120), ("description", 2000)):
        v = d.get(k)
        if not isinstance(v, str) or not v.strip():
            raise GameError(422, f"Give your group a {k}")
        if len(v.strip()) > limit:
            raise GameError(413, f"Keep the {k} under {limit:,} characters")
        fields[k] = " ".join(v.split()) if k != "description" else v.strip()
    if d.get("stance") not in STANCES:
        raise GameError(422, f"stance must be one of {', '.join(STANCES)}")
    token, token_hash = new_token()
    with transaction():
        groups = all_("SELECT key, name, bot, approval FROM groups WHERE game_id = ?", game["id"])
        live = [t for t in groups if t["approval"] != "declined"]
        if sum(1 for t in live if t["bot"]) >= game["settings"]["bots"]["max_groups"]:
            raise GameError(409, "This game has as many bot groups as it allows")
        if any(t["name"].casefold() == fields["name"].casefold() for t in live):
            raise GameError(409, "A group with that name is already in the game")
        key = make_key(fields["name"], {t["key"] for t in groups})
        number = one("SELECT COALESCE(MAX(number), 0) + 1 AS n FROM groups WHERE game_id = ?", game["id"])["n"]
        gid = run("INSERT INTO groups (game_id, number, key, name, type, stance, description, token_hash, bot, approval, "
                  "requested_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 'pending', ?)", game["id"], number, key,
                  fields["name"], fields["type"], d["stance"], fields["description"], token_hash, time.time())
    return get_group(gid), token


def decide_bot_group(group_id: int, approve: bool) -> None:
    """The GM approves (the group plays) or declines a bot's group, during setup."""
    group = get_group(group_id)
    if group["approval"] != "pending":
        raise GameError(409, "That isn't a bot group waiting for approval")
    if get_game(group["game_id"])["status"] != "setup":
        raise GameError(409, "Bot groups can only be approved during setup")
    if approve:
        run("UPDATE groups SET approval = 'approved', claimed_at = ? WHERE id = ? AND approval = 'pending'",
            time.time(), group_id)
    else:
        run("UPDATE groups SET approval = 'declined' WHERE id = ? AND approval = 'pending'", group_id)


def reissue_token(group_id: int) -> str:
    group = get_group(group_id)
    if not group["claimed_at"]:
        raise GameError(409, "Nobody has picked that group yet")
    token, token_hash = new_token()
    run("UPDATE groups SET token_hash = ? WHERE id = ?", token_hash, group_id)
    return token


def set_alignment(group: dict, text: str, confirm: bool) -> None:
    game = get_game(group["game_id"])
    if phase(game, group) != "alignment":
        raise GameError(409, "Alignment can only change during setup, before you confirm" +
                        (" (and once the GM has approved your group)" if group["approval"] == "pending" else ""))
    text = text.strip()
    if len(text) > 4000:
        raise GameError(413, "Keep the alignment under 4,000 characters")
    run("UPDATE groups SET alignment = ?, confirmed_at = ? WHERE id = ?", text, time.time() if confirm else None, group["id"])


def setup_done(game: dict) -> bool:
    """Every claimed group has confirmed (and at least one group is claimed), and the GM has decided on every bot
    group that asked to join."""
    groups = groups_of(game["id"])
    claimed = [t for t in groups if t["claimed_at"]]
    waiting = any(t["approval"] == "pending" for t in groups)
    return bool(claimed) and not waiting and all(t["confirmed_at"] for t in claimed)


def end_setup(game_id: int) -> bool:
    """Move to preparing. Returns False if the game had already moved on."""
    with transaction():
        n = one("SELECT status FROM games WHERE id = ?", game_id)
        if not n or n["status"] != "setup":
            return False
        run("UPDATE games SET status = 'preparing', setup_ends_at = MIN(COALESCE(setup_ends_at, ?), ?) WHERE id = ?",
            time.time(), time.time(), game_id)
        # Bot groups the GM didn't get to sit out
        run("UPDATE groups SET approval = 'declined' WHERE game_id = ? AND approval = 'pending'", game_id)
    return True


def store_preparation(group_id: int, personas: list[dict], suggestions: list[dict]) -> None:
    with transaction():
        run("DELETE FROM agents WHERE group_id = ?", group_id)
        for i, p in enumerate(personas):
            run("INSERT INTO agents (group_id, number, name, summary, persona) VALUES (?, ?, ?, ?, ?)",
                group_id, i + 1, p["name"], p.get("summary", ""), js(p))
        run("UPDATE groups SET suggestions = ? WHERE id = ?", js(suggestions), group_id)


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

def lock_goal(group: dict, goal: str, choice: int | None) -> dict:
    """The player confirms a goal: a suggestion as it was (choice), edited, or their own. Returns the suggestion it
    came from unchanged, if any, so its pre-written evidence can be used."""
    game = get_game(group["game_id"])
    if phase(game, group) != "goal":
        raise GameError(409, "You can choose a goal once play has started, and only once")
    goal = goal.strip()
    if not goal:
        raise GameError(422, "Write or choose a goal")
    if len(goal) > 1000:
        raise GameError(413, "Keep the goal under 1,000 characters")
    suggestion = None
    if choice is not None and 0 <= choice < len(group["suggestions"]) and group["suggestions"][choice]["goal"].strip() == goal:
        suggestion = group["suggestions"][choice]
    with transaction():
        if one("SELECT goal_locked_at FROM groups WHERE id = ?", group["id"])["goal_locked_at"]:
            raise GameError(409, "Your goal is already locked")
        run("UPDATE groups SET goal = ?, goal_choice = ?, goal_themes = ?, goal_locked_at = ? WHERE id = ?",
            goal, choice if suggestion else None, js(suggestion["themes"] if suggestion else []), time.time(), group["id"])
    return suggestion


def evidence_of(group_id: int, active_only: bool = False) -> list[dict]:
    return all_("SELECT id, source, type, title, content, active, created_at FROM evidence WHERE group_id = ?"
                + (" AND active = 1" if active_only else "") + " ORDER BY id", group_id)


def add_evidence(group_id: int, pieces: list[dict], source: str) -> list[int]:
    now, ids = time.time(), []
    with transaction():
        for p in pieces:
            eid = run("INSERT INTO evidence (group_id, source, type, title, content, active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                      group_id, source, p["type"], p["title"], p["content"], now)
            run("INSERT INTO evidence_log (evidence_id, active, at) VALUES (?, 1, ?)", eid, now)
            ids.append(eid)
    return ids


def player_evidence(group: dict, title: str, content: str) -> int:
    game = get_game(group["game_id"])
    if phase(game, group) not in ("briefing", "writing"):
        raise GameError(409, "You can add evidence once your goal is locked, until play ends")
    content = content.strip()
    if not content:
        raise GameError(422, "Write the evidence")
    if len(content) > 3000:
        raise GameError(413, "Keep evidence under 3,000 characters")
    return add_evidence(group["id"], [{"type": "player", "title": title.strip()[:200] or "Added by the player",
                                      "content": content}], "player")[0]


def set_evidence_active(group: dict, evidence_id: int, active: bool) -> None:
    game = get_game(group["game_id"])
    if phase(game, group) not in ("briefing", "writing"):
        raise GameError(409, "Evidence can change once your goal is locked, until play ends")
    if not one("SELECT 1 FROM evidence WHERE id = ? AND group_id = ?", evidence_id, group["id"]):
        raise GameError(404, "No such evidence")
    with transaction():
        run("UPDATE evidence SET active = ? WHERE id = ?", int(active), evidence_id)
        run("INSERT INTO evidence_log (evidence_id, active, at) VALUES (?, ?, ?)", evidence_id, int(active), time.time())


def evidence_key(group_id: int) -> str:
    return ",".join(str(e["id"]) for e in evidence_of(group_id, active_only=True))


def start_agents(group: dict) -> int:
    """The player sends their agents to write: each gets a time on the group's pace curve. Returns how many."""
    game = get_game(group["game_id"])
    if phase(game, group) != "briefing":
        raise GameError(409, "Start your agents after choosing a goal, once")
    if not one("SELECT 1 FROM evidence WHERE group_id = ?", group["id"]):
        raise GameError(409, "Your evidence is still being prepared")
    s = game["settings"]
    now = time.time()
    end = game["play_ends_at"] - s["timing"]["write_margin_seconds"]
    spikes = [e["at"] for e in all_("SELECT at, spike_groups FROM events WHERE game_id = ?", game["id"])
              if group["number"] in unjs(e["spike_groups"], [])]
    agents = all_("SELECT id FROM agents WHERE group_id = ? AND status = 'waiting' ORDER BY number", group["id"])
    rng = random.Random()
    times = write_times(len(agents), now, max(end, now), game["play_started_at"], game["play_ends_at"], s["pace"],
                        spikes, s["agents"]["rate_per_second"], rng)
    rng.shuffle(agents)  # who writes when is random
    with transaction():
        if one("SELECT agents_started_at FROM groups WHERE id = ?", group["id"])["agents_started_at"]:
            raise GameError(409, "Your agents are already writing")
        run("UPDATE groups SET agents_started_at = ? WHERE id = ?", now, group["id"])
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
            "AND group_id IN (SELECT id FROM groups WHERE game_id = ?)", game_id)
    return True


def store_submission(group: dict, agent_id: int, written: dict) -> int | None:
    """An agent's response arrives. Refused (None) once play has ended or past the group's cap."""
    game = get_game(group["game_id"])
    if game["status"] != "play":
        return None
    with transaction():
        n = one("SELECT COUNT(*) AS n FROM submissions WHERE group_id = ?", group["id"])["n"]
        if n >= game["settings"]["agents"]["group_cap"]:
            return None
        sid = run("INSERT INTO submissions (game_id, group_id, agent_id, text, received_at, words, evidence_used, invented) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", game["id"], group["id"], agent_id, written["response"], time.time(),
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
    """The join page: the scenario, which of its groups are free, and the bots' groups the GM has approved."""
    return {"game": game["id"], "status": game["status"], "clock": clock(game), "scenario": scenario_public(game),
            "groups": [{"id": t["id"], "key": t["key"], "name": t["name"], "type": t["type"],
                        "description": t["description"], "taken": bool(t["claimed_at"]), "bot": bool(t["bot"])}
                       for t in groups_of(game["id"]) if t["approval"] in (None, "approved")]}


def own_submissions(group_id: int) -> list[dict]:
    rows = all_("SELECT s.id, s.agent_id, a.name AS agent, s.text, s.received_at, s.words, s.evidence_used, s.invented, "
                "s.screened_at, s.flagged, s.screen_reason FROM submissions s LEFT JOIN agents a ON a.id = s.agent_id "
                "WHERE s.group_id = ? ORDER BY s.received_at DESC", group_id)
    for r in rows:
        r["evidence_used"] = unjs(r["evidence_used"], [])
        r["screen"] = "pending" if r["screened_at"] is None else ("set aside" if r["flagged"] else "passed")
    return rows
