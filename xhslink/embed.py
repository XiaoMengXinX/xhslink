from html import escape

from .component_embed import note_to_component_embed
from .rednote import Note

THEME_COLOR = "#ff2442"
# Discord shows up to 4 og:image tags as a gallery
MAX_IMAGES = 4


def note_to_html(note: Note) -> str:
    title = f"{note.author} - {note.title}" if note.title else note.author
    stats = f"❤️ {note.likes} ⭐ {note.collects} 💬 {note.comments}"

    meta = [
        ("og:title", title),
        ("og:site_name", stats),
        ("og:url", note.url),
        ("og:description", note.description),
        ("theme-color", THEME_COLOR),
        ("twitter:title", title),
        ("twitter:description", note.description),
    ]
    if note.video:
        video = note.video
        meta += [
            ("og:type", "video.other"),
            ("og:video", video.url),
            ("og:video:secure_url", video.url),
            ("og:video:type", "video/mp4"),
            ("og:video:width", str(video.width)),
            ("og:video:height", str(video.height)),
            ("twitter:card", "player"),
            *(("og:image", image.url) for image in note.images[:1]),
        ]
    else:
        meta += [
            ("og:type", "article"),
            ("twitter:card", "summary_large_image"),
            *(("og:image", image.url) for image in note.images[:MAX_IMAGES]),
        ]

    tags = "\n".join(
        f'<meta {"property" if name.startswith("og:") else "name"}="{escape(name)}" '
        f'content="{escape(content)}">'
        for name, content in meta
    )
    component_embed = note_to_component_embed(note)
    if component_embed:
        tags += (
            '\n<script id="discord:component-embed" type="application/json">'
            f"{component_embed}</script>"
        )
    return (
        '<!DOCTYPE html>\n<html lang="zh">\n<head>\n<meta charset="utf-8">\n'
        f"{tags}\n<title>{escape(title)}</title>\n</head>\n</html>\n"
    )
