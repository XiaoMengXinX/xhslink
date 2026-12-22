import json
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import httpx

# rednote serves the whole note to mobile browsers without login; desktop browsers get a login wall
MOBILE_USER_AGENT = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
)
# rednote's risk control randomly sends about half of the valid requests to /404/sec_...
FETCH_ATTEMPTS = 6
# xhslink.com usually takes seconds to answer, and now and then doesn't answer at all
RESOLVE_ATTEMPTS = 3
BLOCKED_PATH = "/404/sec_"
STATE_PATTERN = re.compile(r"window\.__INITIAL_STATE__=(.*?)</script>", re.DOTALL)
# The state is a JS object literal, not JSON: missing values are written as a bare `undefined`
UNDEFINED_PATTERN = re.compile(r"(?<=[:\[,])undefined(?=[,}\]])")
NOTE_LINK_PATTERN = re.compile(
    r"\b(?:xiaohongshu|rednote)\.com/(?:explore|discovery/item)/([0-9a-f]{24})/?(\?[!-~]*)?"
)
# Both domains resolve the same codes
SHORT_LINK_PATTERN = re.compile(r"\bxhslink\.(?:com|cn)(/[a-z]/[A-Za-z0-9]+)")
# Topics are stored as "#name[话题]#" in the description
TOPIC_PATTERN = re.compile(r"#([^#\[\]]+)\[话题\]#")
# Authors separate paragraphs with lines holding only a tab
BLANK_LINES_PATTERN = re.compile(r"\n[ \t]*(?:\n[ \t]*)+")
# Signed image URLs in the page expire (403 after a while), this one doesn't. Originals can be
# HEIC, hence the conversion. The other hosts (qc, hw, bd) serve many JPEGs as
# application/octet-stream.
IMAGE_URL = "https://sns-img-ak.xhscdn.com/{file_id}?imageMogr2/thumbnail/1080x/format/jpg"
# H.265 is smaller and has no watermark. Only www.xiaohongshu.com offers it; servers outside
# mainland China mostly get redirected to www.rednote.com, which has just H.264.
VIDEO_CODECS = ("h265", "h264")
# Video URLs in the page are signed too and expire within days, this host needs no signature
VIDEO_URL = "https://sns-bak-v1.xhscdn.com{path}"


class NoteNotFoundError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class NoteLink:
    id: str
    xsec_token: str | None


@dataclass(frozen=True, slots=True)
class ShortLink:
    path: str


@dataclass(frozen=True, slots=True)
class Video:
    url: str
    width: int
    height: int
    # Bytes
    size: int


@dataclass(frozen=True, slots=True)
class Image:
    url: str
    # The moving part of a Live Photo
    live_video: Video | None


@dataclass(frozen=True, slots=True)
class Note:
    id: str
    title: str
    description: str
    author: str
    author_id: str
    author_avatar: str
    images: list[Image]
    video: Video | None
    likes: str
    collects: str
    comments: str
    shares: str
    # Unix seconds
    time: int

    @property
    def url(self) -> str:
        return note_url(self.id)

    @property
    def author_url(self) -> str:
        return f"https://www.xiaohongshu.com/user/profile/{self.author_id}"


def note_url(note_id: str) -> str:
    """The note's address without share parameters, all of which can identify who shared it"""
    return f"https://www.xiaohongshu.com/discovery/item/{note_id}"


def https(url: str) -> str:
    return "https://" + url.removeprefix("http://").removeprefix("https://").removeprefix("//")


def find_link(text: str) -> NoteLink | ShortLink | None:
    """The first note link in a text, or else the first short link"""
    if match := NOTE_LINK_PATTERN.search(text):
        token = parse_qs((match.group(2) or "").removeprefix("?")).get("xsec_token")
        return NoteLink(match.group(1), token[0] if token else None)
    if match := SHORT_LINK_PATTERN.search(text):
        return ShortLink(match.group(1))
    return None


async def resolve_short_link(client: httpx.AsyncClient, link: ShortLink) -> NoteLink | None:
    """The note behind a short link, None when it leads anywhere else"""
    for attempt in range(1, RESOLVE_ATTEMPTS + 1):
        try:
            response = await client.get(f"https://xhslink.com{link.path}", follow_redirects=False)
            break
        except httpx.TimeoutException:
            if attempt == RESOLVE_ATTEMPTS:
                raise
    target = find_link(response.headers.get("Location", ""))
    return target if isinstance(target, NoteLink) else None


async def fetch_note_data(note_id: str, xsec_token: str) -> dict:
    """The note as rednote describes it, for parse_note"""
    for _ in range(FETCH_ATTEMPTS):
        # Requests carrying cookies from earlier ones get blocked more often
        async with httpx.AsyncClient(
            headers={"User-Agent": MOBILE_USER_AGENT}, timeout=5, follow_redirects=True
        ) as client:
            response = await client.get(note_url(note_id), params={"xsec_token": xsec_token})
        if not response.url.path.startswith(BLOCKED_PATH):
            break

    match = STATE_PATTERN.search(response.text)
    if match is None:
        raise NoteNotFoundError(note_id)
    state = json.loads(UNDEFINED_PATTERN.sub("null", match.group(1)))
    data = ((state.get("noteData") or {}).get("data") or {}).get("noteData")
    if not data:
        raise NoteNotFoundError(note_id)
    return data


def parse_note(data: dict) -> Note:
    interact = data.get("interactInfo") or {}
    user = data.get("user") or {}
    description = TOPIC_PATTERN.sub(r"#\1", data.get("desc") or "")
    return Note(
        id=data["noteId"],
        title=data.get("title") or "",
        description=BLANK_LINES_PATTERN.sub("\n\n", description).strip(),
        author=user.get("nickName") or "",
        author_id=user.get("userId") or "",
        author_avatar=https(user["avatar"]) if user.get("avatar") else "",
        images=[parse_image(image) for image in data.get("imageList") or []],
        video=parse_video(((data.get("video") or {}).get("media") or {}).get("stream")),
        likes=interact.get("likedCount") or "0",
        collects=interact.get("collectedCount") or "0",
        comments=interact.get("commentCount") or "0",
        shares=interact.get("shareCount") or "0",
        time=int(data.get("time") or 0) // 1000,
    )


def parse_image(image: dict) -> Image:
    if image.get("fileId"):
        url = IMAGE_URL.format(file_id=image["fileId"])
    else:
        url = https(image["url"])
    return Image(url=url, live_video=parse_video(image.get("stream")))


def parse_video(streams_by_codec: dict | None) -> Video | None:
    streams = next(filter(None, map((streams_by_codec or {}).get, VIDEO_CODECS)), None)
    if not streams:
        return None
    best = max(streams, key=lambda stream: int(stream.get("videoBitrate") or 0))
    return Video(
        url=VIDEO_URL.format(path=urlsplit(best["masterUrl"]).path),
        width=best["width"],
        height=best["height"],
        size=best["size"],
    )
