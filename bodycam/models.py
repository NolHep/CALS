"""What a source yields, and the small helpers every reader shares."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from urllib.parse import parse_qs, urlparse


class FeedError(RuntimeError):
    """A source could not be read. The message is safe to show."""


@dataclass(frozen=True)
class Upload:
    id: str
    title: str
    description: str
    url: str
    published: datetime
    youtube_id: str | None = None
    # False when the source gave no release date and ``published`` is an
    # estimate (the incident date, or the moment we first saw it).
    dated: bool = True
    off: int = 0  # how many days ``published`` may be wrong by, if it is known not to be exact
    incident: date | None = None  # when the source states it outright
    place: str | None = None      # street or block, when the source states it
    curated: bool = False         # from a playlist that holds only incident footage
    # True when the source says it is body camera footage, False when it is
    # something else, None when the source does not say.
    bodycam: bool | None = None
    length: int | None = None     # seconds
    watched: int | None = None    # views on YouTube
    playlist: str | None = None   # name of the hand-made playlist it is in
    told: str | None = None       # the agency's own account of it, when that is on another page


# Adobe's servers give a video file no ending: ".../is/content/isp/name-0x720-3000k".
# At ".../is/image/" they make pictures of it in any size.
_ADOBE = "https://s7d1.scene7.com/is/content/"


def is_file(url: str) -> bool:
    """Whether an address is a video file, which a browser plays without YouTube or Vimeo."""
    return url.endswith(".mp4") or url.startswith(_ADOBE)


def poster(url: str, width: int) -> str:
    """The picture that stands for a video file, or "" where its server has none."""
    return f"{url.replace('/is/content/', '/is/image/', 1)}?wid={width}" if url.startswith(_ADOBE) else ""


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def youtube_id(url: str) -> str | None:
    """The video ID in any of YouTube's link shapes, or None."""
    parts = urlparse(url)
    host = (parts.hostname or "").removeprefix("www.").removeprefix("m.")
    candidate = None
    if host == "youtu.be":
        candidate = parts.path.strip("/").split("/")[0]
    elif host in {"youtube.com", "youtube-nocookie.com"}:
        if parts.path == "/watch":
            candidate = parse_qs(parts.query).get("v", [None])[0]
        else:
            m = re.match(r"/(?:embed|shorts|live|v)/([^/]+)", parts.path)
            candidate = m.group(1) if m else None
    # "videoseries" is how an embedded playlist is written.
    if candidate and candidate != "videoseries" and re.fullmatch(r"[\w-]{11}", candidate):
        return candidate
    return None


def watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"
