"""Read YouTube's pages about one video.

A playlist leaves out what the agency wrote under the video, the day it was
posted, and whether YouTube lets it play on other sites.
"""

from __future__ import annotations

import json
import re
from datetime import datetime

from .models import as_utc

_TEXT = r'"((?:[^"\\]|\\.)*)"'


def _text(name: str, page: str) -> str:
    m = re.search(name + _TEXT, page)
    return json.loads(f'"{m[1]}"', strict=False) if m else ""


def player(page: str) -> tuple[str | None, int | None]:
    """How the video plays on another site, and its length, from its embed page.

    "yes", "age" (only on YouTube, for signed-in adults), "no" (only on
    YouTube) or "gone". None when the page does not say.
    """
    page = page.replace('\\"', '"')
    start = page.find('"previewPlayabilityStatus":')
    if start < 0:
        return None, None
    said = page[start : start + 1500]
    status, reason = _text(r'"status":', said), _text(r'"reason":', said)
    if status == "OK":
        plays = "yes"
    elif "age" in reason:
        plays = "age"
    elif status == "UNPLAYABLE":
        plays = "no"
    else:
        plays = "gone" if "private" in reason or status == "ERROR" else None
    length = re.search(r'"videoDurationSeconds":"(\d+)"', page)
    return plays, int(length[1]) or None if length else None


def post(page: str) -> tuple[str, datetime | None] | None:
    """The agency's description and the day it was posted, from the watch page.

    None when YouTube asked for proof of a person instead of answering.
    """
    if '"playabilityStatus":' not in page or "not a bot" in page:
        return None
    posted = _text(r'"publishDate":', page)
    text = _text(r'"attributedDescription":\{"content":', page) or _text(r'"shortDescription":', page)
    return text, as_utc(datetime.fromisoformat(posted)) if posted else None
