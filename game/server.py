"""Web server: pages, the group API (players and bots alike, design §13), the results, and the GM's admin API."""

import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response

from . import games as G
from . import views as V
from .bots import bot_instructions
from .config import ROOT, load_config, merge
from .db import one, open_db
from .db import run as db_run
from .engine import Engine
from .games import GameError
from .scenarios import list_scenarios

log = logging.getLogger("game")
STATIC = ROOT / "static"
GROUP_COOKIE, ADMIN_COOKIE = "group", "admin"

cfg = load_config()
open_db(cfg.database)
engine = Engine(cfg)


@asynccontextmanager
async def lifespan(app):
    engine.start()
    yield
    engine.flush_usage(force=True)


app = FastAPI(title="Centaur Consultation", docs_url=None, redoc_url=None, lifespan=lifespan)


@app.middleware("http")
async def headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Referrer-Policy"] = "no-referrer"  # group links carry a token; don't leak it to other sites
    # Pages and scripts are small: revalidate every time, so nobody plays on a stale page after a deploy
    response.headers.setdefault("Cache-Control", "no-cache")
    return response


@app.exception_handler(GameError)
async def game_error(request: Request, e: GameError):
    headers = {"Retry-After": str(int(e.retry_after))} if e.retry_after else None
    return JSONResponse({"error": e.message}, status_code=e.status, headers=headers)


@app.exception_handler(ValueError)
async def value_error(request: Request, e: ValueError):
    return JSONResponse({"error": str(e)}, status_code=422)


def secure(request: Request) -> bool:
    return request.url.scheme == "https"


def base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def group_link(request: Request, token: str) -> str:
    return f"{base_url(request)}/play?t={token}"


def set_group_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(GROUP_COOKIE, token, max_age=2 * 86400, httponly=True, samesite="lax", secure=secure(request))


async def body(request: Request) -> dict:
    try:
        data = await request.json()
    except Exception:
        raise GameError(400, "Send a JSON body")
    if not isinstance(data, dict):
        raise GameError(400, "Send a JSON object")
    return data


def text_field(data: dict, key: str, required: bool = True) -> str:
    v = data.get(key, "")
    if not isinstance(v, str) or (required and not v.strip()):
        raise GameError(422, f"{key} must be {'a non-empty ' if required else 'a '}string")
    return v


# ---------------------------------------------------------------- pages

@app.get("/")
def home():
    return RedirectResponse("/admin", status_code=303)


@app.get("/admin")
def admin_page():
    return FileResponse(STATIC / "admin.html")


@app.get("/join/{code}")
def join_page(code: str):
    return FileResponse(STATIC / "join.html")


@app.get("/play")
def play_page(request: Request, t: str | None = None):
    if t:
        # Swap the token in the link for a cookie, and take it out of the address bar
        response = RedirectResponse("/play", status_code=303)
        if G.group_by_token(t):
            set_group_cookie(response, request, t)
        return response
    return FileResponse(STATIC / "play.html")


@app.get("/results/{game_id}")
def results_page(game_id: int):
    return FileResponse(STATIC / "results.html")


@app.get("/bots")
def bots_page(request: Request, game: int | None = None):
    """Instructions for bots playing a group, as Markdown: public, with no secrets."""
    g = G.get_game(game) if game else None
    return Response(bot_instructions(base_url(request), g), media_type="text/plain; charset=utf-8")


@app.get("/styleguide")
def styleguide_page():
    return FileResponse(STATIC / "styleguide.html")


@app.get("/static/{name}")
def static(name: str):
    path = (STATIC / name).resolve()
    if path.parent != STATIC.resolve() or not path.is_file():
        raise GameError(404, "Not found")
    return FileResponse(path)


ROBOTS = """# Search engines stay out; everything else (LLMs reading /bots, bots playing through the API) is welcome
User-agent: Googlebot
User-agent: Bingbot
User-agent: DuckDuckBot
Disallow: /
"""


@app.get("/robots.txt")
def robots():
    return Response(ROBOTS, media_type="text/plain; charset=utf-8")


@app.get("/health")
def health():
    one("SELECT 1")
    return {"ok": True, "time": time.time()}


# ---------------------------------------------------------------- joining

@app.get("/api/join/{code}")
def lobby(code: str):
    return G.lobby_view(G.game_by_code(code))


@app.post("/api/join/{code}")
async def join(code: str, request: Request):
    data = await body(request)
    g = G.game_by_code(code)
    if not isinstance(data.get("group_id"), int):
        raise GameError(422, "Choose a group (group_id)")
    token = G.claim_group(g["id"], data["group_id"])
    link = group_link(request, token)
    response = JSONResponse({"link": link})
    set_group_cookie(response, request, token)
    return response


@app.post("/api/join/{code}/bot", status_code=201)
async def join_bot(code: str, request: Request):
    """An external bot asks to join with its own group. It gets the group's key and its token now; the token plays
    once the GM approves (GET /api/group shows the phase: pending, then alignment, or declined)."""
    data = await body(request)
    group, token = G.request_bot_group(G.game_by_code(code), data)
    return {"key": group["key"], "token": token, "phase": "pending",
            "instructions": f"{base_url(request)}/bots?game={group['game_id']}"}


# ---------------------------------------------------------------- the group API: players and bots

def group_token(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.cookies.get(GROUP_COOKIE)


def the_group(request: Request) -> dict:
    group = G.group_by_token(group_token(request))
    if not group:
        raise GameError(401, "Unknown or revoked group token")
    return group


@app.get("/api/group")
def group_info(group: dict = Depends(the_group)):
    return V.group_view(group)


@app.post("/api/alignment")
async def alignment(request: Request, group: dict = Depends(the_group)):
    data = await body(request)
    G.set_alignment(group, text_field(data, "text", required=False), bool(data.get("confirm", False)))
    return {"ok": True}


@app.post("/api/goal")
async def goal(request: Request, group: dict = Depends(the_group)):
    data = await body(request)
    choice = data.get("choice")
    if choice is not None and not isinstance(choice, int):
        raise GameError(422, "choice must be the number of a suggestion (0 or 1) or left out")
    G.lock_goal(group, text_field(data, "goal"), choice)
    return {"ok": True}


@app.post("/api/evidence", status_code=201)
async def add_evidence(request: Request, group: dict = Depends(the_group)):
    data = await body(request)
    return {"id": G.player_evidence(group, text_field(data, "title", required=False), text_field(data, "content"))}


@app.patch("/api/evidence/{evidence_id}")
async def toggle_evidence(evidence_id: int, request: Request, group: dict = Depends(the_group)):
    data = await body(request)
    if not isinstance(data.get("active"), bool):
        raise GameError(422, "active must be true or false")
    G.set_evidence_active(group, evidence_id, data["active"])
    return {"ok": True}


@app.delete("/api/evidence/{evidence_id}")
def remove_evidence(evidence_id: int, group: dict = Depends(the_group)):
    """Removing a piece turns it off; it can be turned back on."""
    G.set_evidence_active(group, evidence_id, False)
    return {"ok": True}


@app.post("/api/example")
async def example(group: dict = Depends(the_group)):
    if not group["goal_locked_at"]:
        raise GameError(409, "Choose a goal first")
    return {"text": await engine.example(G.get_group(group["id"])), "example_key": G.example_key(group["id"])}


@app.patch("/api/agents/{agent_id}")
async def agent_traits(agent_id: int, request: Request, group: dict = Depends(the_group)):
    """Change an agent's traits (any of register, length, tone, evidence_habit), until it starts writing. The rest of
    its persona is rewritten to fit, in the background: the agent shows `rewriting` until it's done."""
    data = await body(request)
    g = G.get_game(group["game_id"])
    traits = G.set_agent_traits(group, agent_id, data, g["settings"])
    engine.rewrite_agent(g, group["id"], agent_id, "traits")
    return {"traits": traits, "rewriting": True}


@app.post("/api/agents/{agent_id}/realign")
async def agent_realign(agent_id: int, group: dict = Depends(the_group)):
    """Rewrite an agent the player changed from the current alignment, keeping its traits."""
    traits = G.start_realign(group, agent_id)
    engine.rewrite_agent(G.get_game(group["game_id"]), group["id"], agent_id, "realign")
    return {"traits": traits, "rewriting": True}


@app.get("/api/themes")
def themes(group: dict = Depends(the_group)):
    return V.public_themes(group["game_id"])


# ---------------------------------------------------------------- results and export

def is_admin(request: Request) -> bool:
    expected = G.admin_cookie(cfg)
    return bool(expected) and request.cookies.get(ADMIN_COOKIE) == expected


def results_or_admin(request: Request, game_id: int) -> None:
    """Results are everyone's once the final run is done; the GM sees them any time."""
    if G.get_game(game_id)["status"] != "results" and not is_admin(request):
        raise GameError(403, "The results appear when the final analysis is done")


@app.get("/api/results/{game_id}")
def results(game_id: int, request: Request):
    results_or_admin(request, game_id)
    return V.results_view(game_id)


@app.get("/api/export/{game_id}.json")
def export_json(game_id: int, request: Request):
    results_or_admin(request, game_id)
    return JSONResponse(V.export_tables(game_id),
                        headers={"Content-Disposition": f'attachment; filename="centaur-game-{game_id}.json"'})


@app.get("/api/export/{game_id}.zip")
def export_zip(game_id: int, request: Request):
    results_or_admin(request, game_id)
    return Response(V.export_zip(game_id), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="centaur-game-{game_id}.zip"'})


# ---------------------------------------------------------------- admin API

def admin(request: Request) -> None:
    if not is_admin(request):
        raise GameError(401, "Log in as the facilitator")


@app.post("/api/admin/login")
async def admin_login(request: Request):
    data = await body(request)
    if not cfg.secret("ADMIN_PASSWORD"):
        raise GameError(503, "No ADMIN_PASSWORD is set in .env")
    if not G.check_admin_password(cfg, str(data.get("password", ""))):
        await asyncio.sleep(1)  # slow down guessing
        raise GameError(401, "Wrong password")
    response = JSONResponse({"ok": True})
    response.set_cookie(ADMIN_COOKIE, G.admin_cookie(cfg), max_age=86400, httponly=True, samesite="strict",
                        secure=secure(request))
    return response


@app.post("/api/admin/logout")
def admin_logout():
    response = JSONResponse({"ok": True})
    response.delete_cookie(ADMIN_COOKIE)
    return response


@app.get("/api/admin/state", dependencies=[Depends(admin)])
def admin_state(request: Request, game: int | None = None):
    games = G.list_games()
    gid = game or (games[0]["id"] if games else None)
    out = {"games": games, "scenarios": list_scenarios(), "defaults": cfg.defaults, "now": time.time(),
           "base_url": base_url(request), "view": None}
    if gid:
        out["view"] = V.admin_view(cfg, gid, engine.active_run.get(gid), engine.busy("summary", gid))
    return out


@app.post("/api/admin/games", dependencies=[Depends(admin)])
async def admin_create_game(request: Request):
    d = await body(request)
    overrides: dict = {}
    for key, (table, name) in {"setup_minutes": ("timing", "setup_minutes"), "play_minutes": ("timing", "play_minutes"),
                               "agents_per_group": ("agents", "per_group"), "run_interval": ("runs", "interval_minutes")}.items():
        if d.get(key) not in (None, ""):
            v = d[key]
            if not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0:
                raise GameError(422, f"{key} must be a positive number")
            overrides.setdefault(table, {})[name] = float(v) if name.endswith("minutes") else int(v)
    if isinstance(d.get("settings"), dict):  # any other setting, as a nested table
        overrides = merge(overrides, d["settings"])
    return {"id": G.create_game(cfg, text_field(d, "scenario"), overrides, mini=bool(d.get("mini")))}


# async, so it runs on the event loop: "run" and "summary" start background tasks there
@app.post("/api/admin/games/{game_id}/action/{action}", dependencies=[Depends(admin)])
async def admin_action(game_id: int, action: str):
    g = G.get_game(game_id)
    if action == "end_setup":
        if not G.end_setup(game_id):
            raise GameError(409, "Setup is already over")
    elif action == "end_play":
        if not G.end_play(game_id):
            raise GameError(409, "Play isn't running")
    elif action in ("skip", "unskip"):
        db_run("UPDATE games SET skip_next = ? WHERE id = ?", int(action == "skip"), game_id)
    elif action == "run":
        engine.trigger(game_id)
    elif action == "summary":
        engine.rewrite_summary(game_id)
    elif action == "clear_error":
        db_run("UPDATE games SET error = NULL WHERE id = ?", game_id)
    else:
        raise GameError(404, f"Unknown action {action}")
    return {"ok": True, "status": G.get_game(g["id"])["status"]}


@app.post("/api/admin/groups/{group_id}/approve", dependencies=[Depends(admin)])
def admin_approve(group_id: int):
    """Let a bot's group into the game."""
    G.decide_bot_group(group_id, True)
    return {"ok": True}


@app.post("/api/admin/groups/{group_id}/decline", dependencies=[Depends(admin)])
def admin_decline(group_id: int):
    G.decide_bot_group(group_id, False)
    return {"ok": True}


@app.post("/api/admin/groups/{group_id}/token", dependencies=[Depends(admin)])
def admin_reissue(group_id: int, request: Request):
    token = G.reissue_token(group_id)
    return {"token": token, "link": group_link(request, token)}


@app.get("/api/admin/runs/{run_id}", dependencies=[Depends(admin)])
def admin_run(run_id: int):
    return V.run_detail(run_id)
