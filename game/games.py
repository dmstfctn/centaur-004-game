"""Games, groups and what players do (design §2, §7, §8): the state each phase moves through, and every action a
player, a bot or the GM takes. Slow work (generation, writing, analysis) is the engine's; this only records.

Game status: setup → preparing (personas and goals being written) → play → analysing (the final run) → results.
A group's phase: open (unclaimed); in setup, goal (no goal yet), then alignment (goal saved), then ready (confirmed);
in play, writing (or goal, if setup ended before it saved one); out (the game moved on without it). Every playing
group's agents are given their writing times when play starts, so agents write from the start. Evidence is written
at the end of setup, one piece per world event for each group, and shown when its event happens. A bot's own group is pending until the GM approves it, or declined.
A scenario group nobody claims by the end of setup is played by the house controller (the engine's).

The alignment can change in setup and through play: each change is a new version. Agents still to write are
rewritten from it (by the engine), except those whose traits the player changed: they offer an update instead.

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

from functools import cache

from .config import Config, all_mini, game_settings, load_config, merge
from .db import all_, js, one, run, transaction, unjs
from .scenarios import STANCES, load_scenario
from .timeline import day_at, resolve_events, time_of_day, write_times

TRAITS = ("register", "length", "tone", "evidence_habit")  # an agent's traits the player can change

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

@cache
def _defaults() -> dict:
    return load_config().defaults


def game_dict(row: dict | None) -> dict | None:
    if row is None:
        return None
    g = dict(row)
    g["scenario"] = unjs(g["scenario"])
    # A game keeps the settings it was created with; any added since (a game from an earlier version) come from
    # config.toml's defaults, so older games still open
    g["settings"] = merge(_defaults(), unjs(g["settings"]))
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
            run("INSERT INTO groups (game_id, number, key, name, type, stance, description, suggestions) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", gid, i + 1, t["key"], t["name"], t["type"], t["stance"],
                t["description"], js([{"goal": x["goal"], "themes": x.get("themes", [])} for x in t.get("goals", [])]))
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
        if not group["goal_locked_at"]:
            return "goal"
        return "ready" if group["confirmed_at"] else "alignment"
    if game["status"] == "preparing":
        return "ready"
    if game["status"] in ("analysing", "results"):
        return "writing" if group["agents_started_at"] else "out"
    return "writing" if group["goal_locked_at"] else "goal"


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


ALIGNMENT_PHASES = {"setup": ("alignment", "ready"), "play": ("goal", "writing")}


def set_alignment(group: dict, text: str, confirm: bool) -> None:
    """Write or change the alignment: in setup (confirm says the player is done) and through play."""
    game = get_game(group["game_id"])
    if phase(game, group) not in ALIGNMENT_PHASES.get(game["status"], ()):
        raise GameError(409, "The alignment can change during setup and play, but not while your agents are being created"
                        + (" (and only once the facilitator has approved your group)" if group["approval"] == "pending" else ""))
    text = text.strip()
    if len(text) > 4000:
        raise GameError(413, "Keep the alignment under 4,000 characters")
    with transaction():
        store_alignment(group["id"], text)
        if game["status"] == "setup" and (confirm or not group["confirmed_at"]):
            run("UPDATE groups SET confirmed_at = ? WHERE id = ?", time.time() if confirm else None, group["id"])


def store_alignment(group_id: int, text: str) -> bool:
    """A new version of the alignment, if the text changed; logged. Returns whether it changed. Call in a transaction."""
    current = one("SELECT alignment, alignment_version FROM groups WHERE id = ?", group_id)
    if current["alignment"] == text:
        return False
    version, now = current["alignment_version"] + 1, time.time()
    run("UPDATE groups SET alignment = ?, alignment_version = ?, alignment_saved_at = ? WHERE id = ?",
        text, version, now, group_id)
    run("INSERT INTO alignment_log (group_id, version, text, at) VALUES (?, ?, ?, ?)", group_id, version, text, now)
    return True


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
        now = time.time()
        run("UPDATE games SET status = 'preparing', setup_ends_at = MIN(COALESCE(setup_ends_at, ?), ?) WHERE id = ?",
            now, now, game_id)
        # Bot groups the GM didn't get to sit out
        run("UPDATE groups SET approval = 'declined' WHERE game_id = ? AND approval = 'pending'", game_id)
        # The scenario's groups nobody picked: the house controller plays them
        run("UPDATE groups SET house = 1, claimed_at = ?, confirmed_at = ? "
            "WHERE game_id = ? AND claimed_at IS NULL AND approval IS NULL AND bot = 0", now, now, game_id)
    return True


def store_preparation(group_id: int, personas: list[dict], evidence: list[dict], alignment_version: int) -> None:
    """The group's agents, and its evidence to come (one piece per world event, switched off)."""
    with transaction():
        run("DELETE FROM agents WHERE group_id = ?", group_id)
        for i, p in enumerate(personas):
            run("INSERT INTO agents (group_id, number, name, summary, persona, alignment_version) VALUES (?, ?, ?, ?, ?, ?)",
                group_id, i + 1, p["name"], p.get("summary", ""), js(p), alignment_version)
        run("DELETE FROM evidence WHERE group_id = ? AND event_id IS NOT NULL", group_id)
    add_evidence(group_id, evidence, "event", active=False)


def start_play(game_id: int) -> None:
    """The consultation opens: the play clock starts, world events get their real times, and every playing group's
    agents get their writing times."""
    game = get_game(game_id)
    now = time.time()
    ends = now + game["settings"]["timing"]["play_minutes"] * 60
    days = game["scenario"].get("consultation_days", 30)
    with transaction():
        run("UPDATE games SET status = 'play', play_started_at = ?, play_ends_at = ? WHERE id = ?", now, ends, game_id)
        for e in all_("SELECT id, day FROM events WHERE game_id = ?", game_id):
            run("UPDATE events SET at = ? WHERE id = ?", time_of_day(e["day"], now, ends, days), e["id"])
    game = get_game(game_id)
    for group in groups_of(game_id):
        if group["claimed_at"] and group["approval"] not in ("pending", "declined"):
            schedule_agents(game, group, now)


# ---------------------------------------------------------------- play: goal, evidence, agents

def lock_goal(group: dict, goal: str, choice: int | None) -> dict:
    """The player confirms a goal: a suggestion as it was (choice), edited, or their own. Returns the suggestion it
    came from unchanged, if any, so its pre-written evidence can be used."""
    game = get_game(group["game_id"])
    if phase(game, group) != "goal":
        raise GameError(409, "You can set your goal once, in setup (or as play starts, if setup ended before you did)")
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
            raise GameError(409, "Your goal is already saved")
        run("UPDATE groups SET goal = ?, goal_choice = ?, goal_themes = ?, goal_locked_at = ? WHERE id = ?",
            goal, choice if suggestion else None, js(suggestion["themes"] if suggestion else []), time.time(), group["id"])
    return suggestion


def evidence_of(group_id: int, active_only: bool = False, arrived_only: bool = True) -> list[dict]:
    """The group's evidence: by default only what has arrived (a piece that comes with a world event arrives when the
    event happens), in the order it arrived."""
    return all_("SELECT v.id, v.source, v.type, v.title, v.content, v.active, v.created_at, v.event_id, "
                "e.title AS event, COALESCE(e.at, v.created_at) AS arrived_at "
                "FROM evidence v LEFT JOIN events e ON e.id = v.event_id WHERE v.group_id = ?"
                + (" AND v.active = 1" if active_only else "")
                + (" AND (v.event_id IS NULL OR (e.at IS NOT NULL AND e.at <= ?))" if arrived_only else "")
                + " ORDER BY arrived_at, v.id", group_id, *([time.time()] if arrived_only else []))


def add_evidence(group_id: int, pieces: list[dict], source: str, active: bool) -> list[int]:
    now, ids = time.time(), []
    with transaction():
        for p in pieces:
            eid = run("INSERT INTO evidence (group_id, source, type, title, content, active, created_at, event_id) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", group_id, source, p["type"], p["title"], p["content"],
                      int(active), now, p.get("event_id"))
            run("INSERT INTO evidence_log (evidence_id, active, at) VALUES (?, ?, ?)", eid, int(active), now)
            ids.append(eid)
    return ids


def player_evidence(group: dict, title: str, content: str) -> int:
    game = get_game(group["game_id"])
    if phase(game, group) != "writing":
        raise GameError(409, "You can add evidence once your goal is saved, until play ends")
    content = content.strip()
    if not content:
        raise GameError(422, "Write the evidence")
    if len(content) > 3000:
        raise GameError(413, "Keep evidence under 3,000 characters")
    return add_evidence(group["id"], [{"type": "player", "title": title.strip()[:200] or "Added by the player",
                                      "content": content}], "player", active=True)[0]


def set_evidence_active(group: dict, evidence_id: int, active: bool) -> None:
    game = get_game(group["game_id"])
    if phase(game, group) != "writing":
        raise GameError(409, "Evidence can change once your goal is saved, until play ends")
    if not any(e["id"] == evidence_id for e in evidence_of(group["id"])):
        raise GameError(404, "No such evidence (or it hasn't arrived yet)")
    with transaction():
        run("UPDATE evidence SET active = ? WHERE id = ?", int(active), evidence_id)
        run("INSERT INTO evidence_log (evidence_id, active, at) VALUES (?, ?, ?)", evidence_id, int(active), time.time())


def evidence_key(group_id: int) -> str:
    return ",".join(str(e["id"]) for e in evidence_of(group_id, active_only=True))


def example_key(group_id: int) -> str:
    """What the example submission depends on: the active evidence, the alignment, and the first agent's persona."""
    g = one("SELECT alignment_version FROM groups WHERE id = ?", group_id)
    a = one("SELECT alignment_version, edited_at FROM agents WHERE group_id = ? ORDER BY number LIMIT 1", group_id)
    persona = f"{a['alignment_version']}-{a['edited_at'] or 0}" if a else "-"
    return f"{evidence_key(group_id)}|a{g['alignment_version']}|p{persona}"


# ---------------------------------------------------------------- play: the player's changes to agents

def editable_agent(group: dict, agent_id: int) -> dict:
    """An agent of the group that can still be changed: play is on and it hasn't started writing."""
    game = get_game(group["game_id"])
    if phase(game, group) not in ("goal", "writing"):
        raise GameError(409, "You can change your agents during play")
    a = one("SELECT * FROM agents WHERE id = ? AND group_id = ?", agent_id, group["id"])
    if not a:
        raise GameError(404, "No such agent")
    if a["status"] not in ("waiting", "scheduled"):
        raise GameError(409, "That agent has already written, or is writing")
    if a["persona_pending"]:
        raise GameError(409, "That agent is being rewritten: try again in a moment", retry_after=3)
    a["persona"] = unjs(a["persona"])
    return a


def set_agent_traits(group: dict, agent_id: int, changes: dict, settings: dict) -> dict:
    """The player changes some of an agent's four traits. They take effect at once; the engine then rewrites the rest
    of the persona to fit (the agent waits to write until it's done). Returns the new traits."""
    a = editable_agent(group, agent_id)
    options = {k: list(dict.fromkeys(settings["personas"][k])) for k in TRAITS}
    if not changes:
        raise GameError(422, "Send at least one of " + ", ".join(options))
    for k, v in changes.items():
        if k not in options:
            raise GameError(422, f"Unknown trait {k}: send any of " + ", ".join(options))
        if v not in options[k]:
            raise GameError(422, f"{k} must be one of: " + "; ".join(options[k]))
    traits = {k: changes.get(k, a["persona"][k]) for k in TRAITS}
    persona = {**a["persona"], **traits, "words": list(settings["personas"][f"{traits['length']}_words"])}
    with transaction():
        run("UPDATE agents SET persona = ?, persona_pending = 1, edited_at = ? WHERE id = ? AND persona_pending = 0 "
            "AND status IN ('waiting', 'scheduled')", js(persona), time.time(), agent_id)
        if not one("SELECT 1 FROM agents WHERE id = ? AND persona_pending = 1", agent_id):
            raise GameError(409, "That agent can't be changed now")
    return traits


def start_realign(group: dict, agent_id: int) -> dict:
    """The player asks for an edited agent to be rewritten from the current alignment, keeping its traits."""
    a = editable_agent(group, agent_id)
    if not a["edited_at"]:
        raise GameError(409, "That agent follows the alignment already: only agents you've changed need updating")
    current = one("SELECT alignment_version FROM groups WHERE id = ?", group["id"])["alignment_version"]
    if a["alignment_version"] >= current:
        raise GameError(409, "That agent is already up to date with your alignment")
    run("UPDATE agents SET persona_pending = 1 WHERE id = ? AND persona_pending = 0", agent_id)
    return {k: a["persona"][k] for k in TRAITS}


def store_persona(agent_id: int, persona: dict, alignment_version: int, kind: str) -> bool:
    """A rewritten persona, if the agent still hasn't started writing. Logged. Returns whether it was stored."""
    with transaction():
        a = one("SELECT status, persona FROM agents WHERE id = ?", agent_id)
        ok = a and a["status"] in ("waiting", "scheduled")
        if ok:
            run("UPDATE agents SET name = ?, summary = ?, persona = ?, alignment_version = ?, persona_pending = 0 "
                "WHERE id = ?", persona["name"], persona.get("summary", ""), js(persona), alignment_version, agent_id)
            run("INSERT INTO agent_edits (agent_id, kind, traits, persona, alignment_version, at) VALUES (?, ?, ?, ?, ?, ?)",
                agent_id, kind, js({k: persona[k] for k in TRAITS}), js(persona),
                alignment_version, time.time())
        else:
            run("UPDATE agents SET persona_pending = 0 WHERE id = ?", agent_id)
    return bool(ok)


def schedule_agents(game: dict, group: dict, now: float) -> int:
    """At the start of play, each of the group's agents gets a time on its pace curve. Returns how many."""
    s = game["settings"]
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
            return 0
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
        sid = run("INSERT INTO submissions (game_id, group_id, agent_id, text, received_at, words, evidence_used, invented, "
                  "source_found) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", game["id"], group["id"], agent_id, written["response"],
                  time.time(), len(written["response"].split()), js(written["evidence_ids"]), int(written["invented"]),
                  written.get("source_found", ""))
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


def latest_details(game_id: int) -> dict[int, bool]:
    """submission id → evidence-rich, from the latest done run."""
    r = one("SELECT id FROM runs WHERE game_id = ? AND status = 'done' ORDER BY id DESC LIMIT 1", game_id)
    return {d["submission_id"]: bool(d["evidence_rich"]) for d in all_("SELECT * FROM details WHERE run_id = ?", r["id"])} if r else {}


def own_submissions(group_id: int) -> list[dict]:
    rows = all_("SELECT s.id, s.agent_id, a.name AS agent, s.text, s.received_at, s.words, s.evidence_used, s.invented, "
                "s.source_found, "
                "s.screened_at, s.flagged, s.screen_reason FROM submissions s LEFT JOIN agents a ON a.id = s.agent_id "
                "WHERE s.group_id = ? ORDER BY s.received_at DESC", group_id)
    for r in rows:
        r["evidence_used"] = unjs(r["evidence_used"], [])
        r["screen"] = "pending" if r["screened_at"] is None else ("set aside" if r["flagged"] else "passed")
    return rows
