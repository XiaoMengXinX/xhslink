import re
from datetime import UTC, datetime
from html import escape

from .rednote import Image, Note, Video

SENTENCE_END = re.compile(r"[。！？!?；;\n]")
MAX_TITLE_LENGTH = 72
# Telegram drops larger videos from an Instant View
MAX_VIDEO_SIZE = 20 * 1024 * 1024


def title_of(note: Note) -> str:
    """The note's title or, as many notes have none, its first sentence"""
    if note.title:
        return note.title
    sentence = SENTENCE_END.split(note.description, maxsplit=1)[0].strip()
    if len(sentence) > MAX_TITLE_LENGTH:
        sentence = sentence[: MAX_TITLE_LENGTH - 1].rstrip() + "…"
    return sentence or note.author


def paragraphs(text: str) -> str:
    return "\n".join(
        f"<p>{escape(paragraph).replace('\n', '<br>')}</p>"
        for paragraph in text.split("\n\n")
        if paragraph
    )


def figure(image: Image, video: Video | None, link_text: str) -> str:
    """The image, with a link to a video under it if there is one"""
    caption = ""
    if video:
        caption = f'<figcaption><a href="{escape(video.url)}">{link_text}</a></figcaption>'
    return f'<figure><img src="{escape(image.url)}">{caption}</figure>'


def note_to_instant_view(note: Note, page_url: str) -> str:
    """A page Telegram builds an Instant View from.

    Telegram only has templates for sites it approved, so the page claims to be a Medium article:
    https://nikstar.me/post/instant-view/. That template requires a publish time and turns an
    image right after the title into the cover.
    """
    title = title_of(note)
    stats = f"❤️ {note.likes} ⭐ {note.collects} 💬 {note.comments}"
    published = datetime.fromtimestamp(note.time, UTC).isoformat()
    meta = [
        ("property", "al:android:app_name", "Medium"),
        ("property", "article:published_time", published),
        ("name", "author", note.author),
        ("property", "og:url", page_url),
        ("property", "og:site_name", "小红书"),
        ("property", "og:title", title),
        ("property", "og:description", note.description),
        *(("property", "og:image", image.url) for image in note.images[:1]),
    ]
    playable = note.video if note.video and note.video.size <= MAX_VIDEO_SIZE else None
    if playable:
        # With these the link preview plays the video, above the Instant View button
        meta += [
            ("property", "og:video", playable.url),
            ("property", "og:video:secure_url", playable.url),
            ("property", "og:video:type", "video/mp4"),
            ("property", "og:video:width", str(playable.width)),
            ("property", "og:video:height", str(playable.height)),
            ("name", "twitter:card", "player"),
        ]
    else:
        meta += [
            ("property", "og:type", "article"),
            ("name", "twitter:card", "summary_large_image"),
        ]
    tags = "\n".join(
        f'<meta {kind}="{name}" content="{escape(content)}">' for kind, name, content in meta
    )
    if playable:
        media = f'<figure><video src="{escape(playable.url)}"></video></figure>'
    elif note.video:
        media = figure(note.images[0], note.video, "观看视频")
    else:
        media = "\n".join(figure(image, image.live_video, "实况视频") for image in note.images)

    # Telegram leaves a larger gap between the byline and a paragraph than before a footer
    return f"""<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<title>{escape(title)}</title>
<link rel="canonical" href="{escape(page_url)}">
{tags}
</head>
<body>
<article>
<h1>{escape(title)}</h1>
<section>
<footer><a href="{escape(note.url)}">查看原文</a></footer>
{paragraphs(note.description)}
{media}
<p>{escape(stats)}</p>
</section>
</article>
</body>
</html>
"""
