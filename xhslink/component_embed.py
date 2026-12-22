import json
import re

from .rednote import Note

ACCENT_COLOR = 0xFF2442
# Discord's documented cap is 3,000 bytes of serialized JSON, and over it Discord silently falls
# back to the OG card. The margin covers measuring differences on Discord's side.
MAX_BYTES = 2990
MAX_GALLERY_ITEMS = 10
MARKDOWN_PATTERN = re.compile(r"([\\*_~`|\[\]<])")
LINE_START_PATTERN = re.compile(r"^([>#-])", re.MULTILINE)


def escape_markdown(text: str) -> str:
    return LINE_START_PATTERN.sub(r"\\\1", MARKDOWN_PATTERN.sub(r"\\\1", text))


def serialize(payload: dict) -> str:
    # `<` is escaped so the JSON can't close the <script> it sits in
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")


def build(note: Note, description: str) -> dict:
    header = f"### [{escape_markdown(note.author)}]({note.author_url})"
    if note.title:
        header += f"\n**{escape_markdown(note.title)}**"
    texts = [{"type": 10, "content": header}]
    if description:
        texts.append({"type": 10, "content": escape_markdown(description)})
    header_section: dict = {"type": 9, "components": texts}
    if note.author_avatar:
        header_section["accessory"] = {"type": 11, "media": {"url": note.author_avatar}}
    else:
        # A section needs an accessory
        header_section = {"type": 10, "content": "\n".join(text["content"] for text in texts)}

    images = [image.url for image in note.images[:MAX_GALLERY_ITEMS]]
    media = [note.video.url] if note.video else images
    stats = " · ".join(
        f"{emoji} **{count}**"
        for emoji, count in (
            ("❤️", note.likes),
            ("⭐", note.collects),
            ("💬", note.comments),
            ("🔁", note.shares),
        )
    )
    footer = f"{stats} · <t:{note.time}:f>" if note.time else stats

    components = [header_section]
    if media:
        components += [
            {"type": 14, "divider": False, "spacing": 2},
            {"type": 12, "items": [{"media": {"url": url}} for url in media]},
        ]
    components += [
        {"type": 14, "divider": True, "spacing": 2},
        {"type": 10, "content": footer},
        {"type": 14, "divider": False, "spacing": 1},
        {
            "type": 1,
            "components": [
                {"type": 2, "style": 5, "label": "Open on rednote", "url": note.url},
                {"type": 2, "style": 5, "label": "Author profile", "url": note.author_url},
            ],
        },
    ]
    return {"component": {"type": 17, "accent_color": ACCENT_COLOR, "components": components}}


def note_to_component_embed(note: Note) -> str | None:
    """Serialized payload, with the description cut to fit; None if even no description is too big"""

    def render(length: int) -> str:
        description = note.description
        if length < len(description):
            description = description[:length].rstrip() + "…"
        return serialize(build(note, description))

    def fits(length: int) -> bool:
        return len(render(length).encode()) <= MAX_BYTES

    if fits(len(note.description)):
        return render(len(note.description))
    if not fits(0):
        return None

    low, high = 0, len(note.description) - 1
    while low < high:
        middle = (low + high + 1) // 2
        if fits(middle):
            low = middle
        else:
            high = middle - 1
    return render(low)
