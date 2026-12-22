import hmac
import os
import re
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from . import rednote
from .bot import Bot
from .embed import note_to_html
from .instant_view import note_to_instant_view
from .notes import Notes
from .rednote import Note

GITHUB_LINK = "https://github.com/XiaoMengXinX/xhslink"
WEBHOOK_PATH = "/telegram"
# A page address has the time its note was fetched at, so what it shows never changes
PAGE_CACHE_CONTROL = "public, max-age=31536000, immutable"
NOTE_ID_PATTERN = re.compile(r"[0-9a-f]{24}")
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; img-src https:; media-src https:; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Robots-Tag": "noindex",
}

base_url: str
notes: Notes
bot: Bot


@asynccontextmanager
async def lifespan(_: FastAPI):
    global base_url, notes, bot
    base_url = os.environ["BASE_URL"]
    notes = Notes(Path(os.environ.get("DATABASE_PATH", "data/notes.db")))
    async with httpx.AsyncClient(
        headers={"User-Agent": rednote.MOBILE_USER_AGENT}, timeout=10
    ) as client:
        bot = Bot(os.environ["BOT_TOKEN"], base_url, client, notes)
        await bot.set_up(WEBHOOK_PATH)
        yield
    notes.close()


# The web side only reads stored notes. Fetching from rednote is left to the bot, which limits it.
app = FastAPI(
    lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False
)


@app.middleware("http")
async def add_headers(request: Request, call_next: Callable) -> Response:
    response = await call_next(request)
    response.headers.update(SECURITY_HEADERS)
    # Only pages that are the same for everyone opt in to caching
    response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.get("/")
async def index() -> Response:
    return RedirectResponse(GITHUB_LINK)


@app.get("/robots.txt")
async def robots() -> Response:
    return Response("User-agent: *\nDisallow: /", media_type="text/plain")


@app.post(WEBHOOK_PATH)
async def telegram_update(request: Request, tasks: BackgroundTasks) -> Response:
    secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not hmac.compare_digest(secret.encode(), bot.secret.encode()):
        return Response(status_code=403)
    # Answered right away, because Telegram resends updates that take too long
    tasks.add_task(bot.handle_update, await request.json())
    return Response()


@app.get("/{note_id}")
@app.get("/explore/{note_id}")
@app.get("/discovery/item/{note_id}")
async def note(request: Request, note_id: str) -> Response:
    """Sends crawlers to their preview and people to the clean rednote link"""
    if not NOTE_ID_PATTERN.fullmatch(note_id):
        return Response(status_code=404)
    user_agent = request.headers.get("User-Agent", "").lower()
    version = notes.fetched_at(note_id) if "bot" in user_agent else None
    if version is not None:
        kind = "iv" if "telegrambot" in user_agent else "embed"
        return RedirectResponse(f"/{kind}/{note_id}/{version}")
    return RedirectResponse(rednote.note_url(note_id))


@app.get("/iv/{note_id}/{version}")
async def instant_view(note_id: str, version: str) -> Response:
    return page(note_id, version, lambda note: note_to_instant_view(note, f"{base_url}/{note_id}"))


@app.get("/embed/{note_id}/{version}")
async def embed(note_id: str, version: str) -> Response:
    return page(note_id, version, note_to_html)


def page(note_id: str, version: str, render: Callable[[Note], str]) -> Response:
    if version != str(notes.fetched_at(note_id)):
        return Response(status_code=404)
    return HTMLResponse(render(notes.get(note_id)), headers={"Cache-Control": PAGE_CACHE_CONTROL})
