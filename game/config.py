"""Operator settings from config.toml, and per-game settings: the [game] defaults with overrides applied."""

import copy
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ACTIONS = ("exclude", "collapse", "flag", "off")
MODELS = ("gpt-4.1", "gpt-4.1-mini")
MODEL_ROLES = ("analysis", "filters", "judges", "agents", "generation")


@dataclass(frozen=True)
class Config:
    host: str
    port: int
    database: Path
    env_file: Path
    defaults: dict  # the [game] table
    prices: dict  # model → {"input", "cached_input", "output"} in US$ per million tokens

    def secret(self, name: str) -> str | None:
        """An environment variable, or the line NAME=... in the env file."""
        if os.environ.get(name):
            return os.environ[name]
        if self.env_file.exists():
            for line in self.env_file.read_text(encoding="utf-8").splitlines():
                if line.startswith(f"{name}="):
                    return line.split("=", 1)[1].strip().strip("'\"") or None
        return None


def load_config(path: Path = ROOT / "config.toml") -> Config:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    server, defaults = raw["server"], raw["game"]
    check_settings(defaults, defaults)
    return Config(
        host=server["host"],
        port=int(server["port"]),
        # GAME_DATABASE and GAME_ENV_FILE override, e.g. for tests or on the server
        database=ROOT / os.environ.get("GAME_DATABASE", server["database"]),
        env_file=ROOT / os.environ.get("GAME_ENV_FILE", server["env_file"]),
        defaults=defaults,
        prices=raw.get("prices", {}),
    )


def merge(base: dict, overrides: dict) -> dict:
    """Deep copy of `base` with `overrides` applied, nested tables merged key by key."""
    out = copy.deepcopy(base)
    for k, v in (overrides or {}).items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def check_settings(settings: dict, defaults: dict, where: str = "game") -> None:
    """Raise ValueError if a setting is unknown or has the wrong type, or an action or model isn't allowed."""
    for k, v in settings.items():
        if k not in defaults:
            raise ValueError(f"Unknown setting {where}.{k}")
        d = defaults[k]
        if isinstance(d, dict):
            if not isinstance(v, dict):
                raise ValueError(f"{where}.{k} must be a table")
            check_settings(v, d, f"{where}.{k}")
            continue
        # An int will do where the default is a float; a bool never stands in for a number
        expected = (int, float) if isinstance(d, float) else type(d)
        if isinstance(v, bool) != isinstance(d, bool) or not isinstance(v, expected):
            raise ValueError(f"{where}.{k} must be {type(d).__name__}, not {v!r}")
        if isinstance(d, list) and not v:
            raise ValueError(f"{where}.{k} must not be empty")
        if k == "action" and v not in ACTIONS:
            raise ValueError(f"{where}.{k} must be one of {', '.join(ACTIONS)}")
        if where == "game.models" and k in MODEL_ROLES and v not in MODELS:
            raise ValueError(f"{where}.{k} must be one of {', '.join(MODELS)}")


def game_settings(cfg: Config, *overrides: dict | None) -> dict:
    """The defaults with each set of overrides applied in turn, checked."""
    settings = cfg.defaults
    for o in overrides:
        settings = merge(settings, o or {})
    check_settings(settings, cfg.defaults)
    return copy.deepcopy(settings)


def all_mini(settings: dict) -> dict:
    """Every model role on gpt-4.1-mini: for tests."""
    return merge(settings, {"models": {r: "gpt-4.1-mini" for r in MODEL_ROLES}})
