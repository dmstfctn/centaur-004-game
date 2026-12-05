"""SQLite storage: one file per deployment. Times are Unix seconds (REAL), JSON goes in TEXT columns."""

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    id INTEGER PRIMARY KEY,
    scenario TEXT NOT NULL,          -- the scenario as it was when the game was made (JSON)
    title TEXT NOT NULL,
    question TEXT NOT NULL,
    settings TEXT NOT NULL,          -- the full settings for this game (JSON)
    status TEXT NOT NULL DEFAULT 'setup',  -- setup, preparing, play, analysing, results
    join_code TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL,
    setup_ends_at REAL,
    play_started_at REAL,
    play_ends_at REAL,
    ended_at REAL,                   -- when agents were stopped
    skip_next INTEGER NOT NULL DEFAULT 0,
    run_slot INTEGER NOT NULL DEFAULT 0,   -- the last interim run slot dealt with (run or skipped)
    error TEXT                       -- the last background error, for the GM
);

CREATE TABLE IF NOT EXISTS groups (
    id INTEGER PRIMARY KEY,
    game_id INTEGER NOT NULL REFERENCES games(id),
    number INTEGER NOT NULL,         -- order in the game: the scenario's groups, then bot groups as they ask
    key TEXT NOT NULL,               -- unique in the game: the scenario's key, or made from a bot group's name
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    stance TEXT NOT NULL,            -- for, against
    description TEXT NOT NULL,
    token_hash TEXT UNIQUE,
    bot INTEGER NOT NULL DEFAULT 0,  -- an external bot's own group, played through the API
    approval TEXT,                   -- bot groups: pending, approved or declined by the GM; NULL for the scenario's
    requested_at REAL,               -- bot groups: when the bot asked to join
    claimed_at REAL,                 -- picked by a player, or a bot group approved: it plays
    alignment TEXT NOT NULL DEFAULT '',
    confirmed_at REAL,               -- the player confirmed their alignment
    suggestions TEXT NOT NULL DEFAULT '[]',  -- [{"goal", "themes", "evidence": [...] or null}]
    goal TEXT,
    goal_choice INTEGER,             -- the suggestion the goal is, unchanged; NULL if edited or the player's own
    goal_themes TEXT NOT NULL DEFAULT '[]',
    goal_locked_at REAL,
    agents_started_at REAL
);

CREATE UNIQUE INDEX IF NOT EXISTS groups_key ON groups (game_id, key);

CREATE TABLE IF NOT EXISTS agents (
    id INTEGER PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES groups(id),
    number INTEGER NOT NULL,
    name TEXT NOT NULL,
    summary TEXT NOT NULL,           -- one line, shown on the roster
    persona TEXT NOT NULL,           -- the full persona (JSON)
    status TEXT NOT NULL DEFAULT 'waiting',  -- waiting, scheduled, writing, submitted, failed, stopped
    write_at REAL,
    error TEXT
);
CREATE INDEX IF NOT EXISTS agents_due ON agents(status, write_at);

CREATE TABLE IF NOT EXISTS evidence (
    id INTEGER PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES groups(id),
    source TEXT NOT NULL,            -- generated, player
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);

-- When each piece of evidence was turned on or off, for research
CREATE TABLE IF NOT EXISTS evidence_log (
    evidence_id INTEGER NOT NULL REFERENCES evidence(id),
    active INTEGER NOT NULL,
    at REAL NOT NULL
);

-- Example submissions, one per group per set of active evidence
CREATE TABLE IF NOT EXISTS examples (
    group_id INTEGER NOT NULL REFERENCES groups(id),
    evidence_key TEXT NOT NULL,      -- sorted active evidence ids
    text TEXT NOT NULL,
    PRIMARY KEY (group_id, evidence_key)
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    game_id INTEGER NOT NULL REFERENCES games(id),
    day REAL NOT NULL,               -- game day, after any random window is resolved
    at REAL,                         -- real time, set when play starts
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    spike_groups TEXT NOT NULL DEFAULT '[]'  -- group numbers whose pace spikes at this event
);

CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY,
    game_id INTEGER NOT NULL REFERENCES games(id),
    group_id INTEGER NOT NULL REFERENCES groups(id),
    agent_id INTEGER REFERENCES agents(id),
    text TEXT NOT NULL,
    received_at REAL NOT NULL,
    words INTEGER NOT NULL,
    evidence_used TEXT NOT NULL DEFAULT '[]',  -- evidence ids the agent says it used
    invented INTEGER NOT NULL DEFAULT 0,       -- the agent says it brought evidence of its own
    embedding BLOB,
    screened_at REAL,
    screen_model TEXT,
    flagged INTEGER,                 -- the screen's verdict
    screen_reason TEXT
);
CREATE INDEX IF NOT EXISTS submissions_game ON submissions(game_id, received_at);
CREATE INDEX IF NOT EXISTS submissions_group ON submissions(group_id);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    game_id INTEGER NOT NULL REFERENCES games(id),
    number INTEGER NOT NULL,
    final INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,            -- running, done, error, skipped
    cutoff REAL,                     -- the snapshot holds submissions received before this
    started_at REAL,
    finished_at REAL,
    snapshot_size INTEGER,
    sampled INTEGER NOT NULL DEFAULT 0,
    analysed INTEGER,
    set_aside INTEGER,
    outcome TEXT,                    -- final run: for or against (JSON)
    step TEXT,
    log TEXT NOT NULL DEFAULT '[]',
    cost REAL,
    error TEXT
);

CREATE TABLE IF NOT EXISTS filter_results (
    run_id INTEGER NOT NULL REFERENCES runs(id),
    submission_id INTEGER NOT NULL REFERENCES submissions(id),
    filter TEXT NOT NULL,
    action TEXT NOT NULL,
    set_aside INTEGER NOT NULL,
    reasons TEXT NOT NULL DEFAULT '[]',
    cluster INTEGER
);
CREATE INDEX IF NOT EXISTS filter_results_run ON filter_results(run_id);

CREATE TABLE IF NOT EXISTS themes (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    topic_id TEXT NOT NULL,
    label TEXT NOT NULL,
    description TEXT NOT NULL,
    count INTEGER NOT NULL,
    share REAL NOT NULL,
    previous_id INTEGER REFERENCES themes(id),  -- the matching theme in the previous run
    similarity REAL,
    position TEXT,                   -- final run: agree, disagree, unclear
    embedding BLOB
);
CREATE INDEX IF NOT EXISTS themes_run ON themes(run_id);

CREATE TABLE IF NOT EXISTS mappings (
    run_id INTEGER NOT NULL REFERENCES runs(id),
    submission_id INTEGER NOT NULL REFERENCES submissions(id),
    theme_id INTEGER NOT NULL REFERENCES themes(id)
);
CREATE INDEX IF NOT EXISTS mappings_run ON mappings(run_id);

-- themefinder's detail detection: is a response evidence-rich?
CREATE TABLE IF NOT EXISTS details (
    run_id INTEGER NOT NULL REFERENCES runs(id),
    submission_id INTEGER NOT NULL REFERENCES submissions(id),
    evidence_rich INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS details_run ON details(run_id);

CREATE TABLE IF NOT EXISTS goal_assessments (
    run_id INTEGER NOT NULL REFERENCES runs(id),
    group_id INTEGER NOT NULL REFERENCES groups(id),
    theme_id INTEGER NOT NULL REFERENCES themes(id),
    level TEXT NOT NULL,             -- full, partial
    reason TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS metrics (
    run_id INTEGER NOT NULL REFERENCES runs(id),
    group_id INTEGER NOT NULL REFERENCES groups(id),
    goal_satisfaction REAL NOT NULL,
    best_theme REAL NOT NULL,        -- the single best-matching theme's weighted share
    share_in_themes REAL,            -- of the group's submitted responses; NULL if it submitted none
    submitted INTEGER NOT NULL,
    analysed INTEGER NOT NULL,
    in_themes INTEGER NOT NULL,
    evidence_rich INTEGER NOT NULL,
    PRIMARY KEY (run_id, group_id)
);

-- Tokens spent, by purpose: agents, generation, screen, embeddings, run
CREATE TABLE IF NOT EXISTS usage (
    game_id INTEGER NOT NULL REFERENCES games(id),
    run_id INTEGER REFERENCES runs(id),
    purpose TEXT NOT NULL,
    model TEXT NOT NULL,
    input INTEGER NOT NULL,
    cached_input INTEGER NOT NULL,
    output INTEGER NOT NULL,
    calls INTEGER NOT NULL,
    at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS usage_game ON usage(game_id);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, isolation_level=None)  # autocommit; transactions use `with transaction()`
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 10000")
    con.executescript(SCHEMA)
    return con


_local = threading.local()
_path: Path | None = None


def open_db(path: Path) -> None:
    """Set the database file; each thread then gets its own connection from db()."""
    global _path
    _path = path
    connect(path).close()  # create the schema now


def db() -> sqlite3.Connection:
    con = getattr(_local, "con", None)
    if con is None:
        con = _local.con = connect(_path)
    return con


@contextmanager
def transaction():
    con = db()
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def one(sql: str, *args) -> dict | None:
    r = db().execute(sql, args).fetchone()
    return dict(r) if r else None


def all_(sql: str, *args) -> list[dict]:
    return [dict(r) for r in db().execute(sql, args).fetchall()]


def run(sql: str, *args) -> int:
    """Execute; returns the last row id."""
    return db().execute(sql, args).lastrowid


def many(sql: str, rows) -> None:
    db().executemany(sql, rows)


def js(v) -> str:
    return json.dumps(v, ensure_ascii=False)


def unjs(s: str | None, default=None):
    return json.loads(s) if s else default


def to_blob(v: np.ndarray) -> bytes:
    return np.asarray(v, dtype=np.float32).tobytes()


def from_blob(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype=np.float32)
