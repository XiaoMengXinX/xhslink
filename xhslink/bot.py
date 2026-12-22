import asyncio
import hashlib
import logging
import time

import httpx
from cachetools import TTLCache

from . import GITHUB_LINK, rednote
from .instant_view import title_of
from .notes import Notes
from .rednote import Note, NoteLink, NoteNotFoundError, ShortLink

# Anyone can write to the bot. These keep it from being used to flood rednote, which would get
# this server blocked, or to fill the database.
REQUESTS_PER_MINUTE_PER_SENDER = 10
REQUESTS_PER_MINUTE = 60
MAX_CONCURRENT_FETCHES = 4

INLINE_PLACEHOLDER = "粘贴小红书分享链接"
SHORT_DESCRIPTION = f"""把小红书分享链接变成不含分享者信息的链接，并用 Instant View 显示完整内容。
{GITHUB_LINK}"""
USAGE = """把小红书的分享链接发给我，我会回复一条不含分享者信息的链接，在 Telegram 里点 Instant View 就能看完整内容。

在任意聊天中输入 @{username} 加链接，可以直接发出转换后的链接。"""
GUEST_USAGE = "\n\n也可以回复别人发的链接并 @{username}，由我来回复。"
NOT_A_NOTE = "这个短链接指向的不是笔记"
TOKEN_REQUIRED = "链接缺少 xsec_token，请重新复制分享链接"
FETCH_FAILED = "没有取到内容，请重试或重新复制分享链接"

log = logging.getLogger("uvicorn.error")


class TelegramError(Exception):
    pass


class UnavailableError(Exception):
    """There is no note to show; the message is for the user"""


def text_of(message: dict) -> str:
    return message.get("text") or message.get("caption") or ""


class Bot:
    def __init__(self, token: str, base_url: str, client: httpx.AsyncClient, notes: Notes) -> None:
        self._api = f"https://api.telegram.org/bot{token}"
        self._base_url = base_url
        self._client = client
        self._notes = notes
        self._username = ""
        self._usage = ""
        self._fetching = asyncio.Semaphore(MAX_CONCURRENT_FETCHES)
        self._counts = TTLCache[tuple, int](maxsize=10_000, ttl=120)
        # Telegram sends it back with every update, which proves the update is Telegram's
        self.secret = hashlib.sha256(token.encode()).hexdigest()

    async def set_up(self, webhook_path: str) -> None:
        await self._call(
            "setMySettings",
            supports_inline_queries=True,
            inline_query_placeholder=INLINE_PLACEHOLDER,
        )
        try:
            await self._call("setMySettings", supports_guest_queries=True)
        except TelegramError as error:
            # Only bots with a username bought on Fragment can have guest mode
            log.warning("Guest mode is off: %s", error)
        me = await self._call("getMe")
        self._usage = USAGE.format(username=me["username"])
        if me.get("supports_guest_queries"):
            self._usage += GUEST_USAGE.format(username=me["username"])
        self._username = me["username"]
        await self._call(
            "setMyCommands", commands=[{"command": "start", "description": "查看使用方法"}]
        )
        await self._call("setMyDescription", description=self._usage)
        await self._call("setMyShortDescription", short_description=SHORT_DESCRIPTION)
        await self._call(
            "setWebhook",
            url=f"{self._base_url}{webhook_path}",
            secret_token=self.secret,
            allowed_updates=["message", "inline_query", "guest_message"],
        )

    async def handle_update(self, update: dict) -> None:
        if query := update.get("inline_query"):
            await self._answer_inline_query(query)
        elif message := update.get("guest_message"):
            await self._answer_guest_message(message)
        elif message := update.get("message"):
            await self._answer_message(message)

    async def _answer_message(self, message: dict) -> None:
        link = self._find_link(message)
        addressed = message["chat"]["type"] == "private" or self._is_mentioned(message)
        if (link or addressed) and self._within_limits(message):
            await self._call(
                "sendMessage",
                chat_id=message["chat"]["id"],
                reply_parameters={"message_id": message["message_id"]},
                **await self._reply_to(link),
            )

    async def _answer_guest_message(self, message: dict) -> None:
        """Answers in a chat the bot isn't in, where someone mentioned it or replied to it"""
        link = self._find_link(message)
        if (link or self._is_mentioned(message)) and self._within_limits(message):
            content = await self._reply_to(link)
            await self._call(
                "answerGuestQuery",
                guest_query_id=message["guest_query_id"],
                result=self._article("reply", "小红书", content),
            )

    async def _answer_inline_query(self, query: dict) -> None:
        link = rednote.find_link(query["query"])
        if link is None:
            await self._answer_inline(query, [], INLINE_PLACEHOLDER)
        elif self._within_limits(query):
            try:
                note = await self._load(link)
            except UnavailableError as error:
                await self._answer_inline(query, [], str(error))
                return
            article = self._article(note.id, title_of(note), self._link_message(note))
            article["description"] = note.description[:200]
            if note.images:
                article["thumbnail_url"] = note.images[0].url
            await self._answer_inline(query, [article])

    async def _answer_inline(
        self, query: dict, results: list[dict], button: str | None = None
    ) -> None:
        params: dict = {"cache_time": 300 if results else 0}
        if button:
            # Shown above the results, and opens the chat with the bot
            params["button"] = {"text": button, "start_parameter": "help"}
        await self._call(
            "answerInlineQuery", inline_query_id=query["id"], results=results, **params
        )

    async def _reply_to(self, link: NoteLink | ShortLink | None) -> dict:
        if link is None:
            return {"text": self._usage, "link_preview_options": {"is_disabled": True}}
        try:
            return self._link_message(await self._load(link))
        except UnavailableError as error:
            return {"text": f"{error}。", "link_preview_options": {"is_disabled": True}}

    def _link_message(self, note: Note) -> dict:
        url = f"{self._base_url}/{note.id}"
        return {"text": url, "link_preview_options": {"url": url, "prefer_large_media": True}}

    @staticmethod
    def _article(result_id: str, title: str, message: dict) -> dict:
        content = {
            "message_text": message["text"],
            "link_preview_options": message["link_preview_options"],
        }
        return {
            "type": "article",
            "id": result_id,
            "title": title,
            "input_message_content": content,
        }

    async def _load(self, link: NoteLink | ShortLink) -> Note:
        async with self._fetching:
            try:
                note_link = (
                    await rednote.resolve_short_link(self._client, link)
                    if isinstance(link, ShortLink)
                    else link
                )
                if note_link is None:
                    raise UnavailableError(NOT_A_NOTE)
                if note_link.xsec_token:
                    await self._notes.fetch(note_link.id, note_link.xsec_token)
            except (NoteNotFoundError, httpx.HTTPError) as error:
                log.info(
                    "Failed to load %s: %r",
                    link.path if isinstance(link, ShortLink) else link.id,
                    error,
                )
                raise UnavailableError(FETCH_FAILED) from error
        try:
            return self._notes.get(note_link.id)
        except NoteNotFoundError as error:
            raise UnavailableError(TOKEN_REQUIRED) from error

    def _find_link(self, message: dict) -> NoteLink | ShortLink | None:
        """The link in the message, or in the one it replies to if it mentions the bot"""
        link = rednote.find_link(text_of(message))
        if link is None and self._is_mentioned(message):
            link = rednote.find_link(text_of(message.get("reply_to_message") or {}))
        return link

    def _is_mentioned(self, message: dict) -> bool:
        return f"@{self._username}".lower() in text_of(message).lower()

    def _within_limits(self, request: dict) -> bool:
        """Counts the request; those over a limit are ignored, not even answered"""
        sender = request.get("sender_chat") or request.get("from") or request["chat"]
        minute = int(time.time() // 60)
        for who, limit in (
            (sender["id"], REQUESTS_PER_MINUTE_PER_SENDER),
            ("everyone", REQUESTS_PER_MINUTE),
        ):
            count = self._counts[who, minute] = self._counts.get((who, minute), 0) + 1
            if count > limit:
                log.warning("Over the limit of %d requests per minute: %s", limit, who)
                return False
        return True

    async def _call(self, method: str, **params: object) -> dict:
        response = await self._client.post(f"{self._api}/{method}", json=params)
        result = response.json()
        if not result["ok"]:
            # Not raise_for_status(): its message has the URL, and the URL has the bot token
            raise TelegramError(f"{method} failed: {result['description']}")
        return result["result"]
