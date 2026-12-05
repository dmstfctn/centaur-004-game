"""Command-line tools.

    uv run python -m game.cli check            # settings, scenarios, database and the OpenAI key (one tiny call on mini)
    uv run python -m game.cli export --out DIR # every game as JSON and a CSV zip
"""

import argparse
import asyncio
import json
from pathlib import Path

from pydantic import BaseModel

from .config import load_config
from .db import all_, open_db, one
from .llm import AI
from .scenarios import list_scenarios, load_scenario


class Ok(BaseModel):
    ok: bool


def check() -> None:
    cfg = load_config()
    print(f"config: ok ({cfg.database})")
    for s in list_scenarios():
        load_scenario(cfg, s["id"])
        print(f"scenario {s['id']}: ok ({s['groups']} groups)")
    open_db(cfg.database)
    print(f"database: ok ({one('SELECT COUNT(*) AS n FROM games')['n']} games)")
    if not cfg.secret("ADMIN_PASSWORD"):
        raise SystemExit("ADMIN_PASSWORD isn't set")

    async def ping():
        async with AI(cfg, {**cfg.defaults["models"], "filters": "gpt-4.1-mini"}) as ai:
            return await ai.parse("filters", "Reply with ok = true.", Ok)

    print(f"OpenAI key: {'ok' if asyncio.run(ping()).ok else 'unexpected reply'}")


def export(out: Path) -> None:
    from .views import export_tables, export_zip
    cfg = load_config()
    open_db(cfg.database)
    out.mkdir(parents=True, exist_ok=True)
    for g in all_("SELECT id FROM games ORDER BY id"):
        tables = export_tables(g["id"])
        (out / f"game-{g['id']}.json").write_text(json.dumps(tables, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / f"game-{g['id']}.zip").write_bytes(export_zip(g["id"]))
        print(f"game {g['id']}: {out / f'game-{g['id']}.json'} and .zip")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    e = sub.add_parser("export")
    e.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    check() if a.command == "check" else export(a.out)


if __name__ == "__main__":
    main()
