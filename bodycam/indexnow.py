"""Tell search engines which pages are new, have changed or are gone.

IndexNow (https://www.indexnow.org/documentation) needs no account. The site has a
file named after its key with the key in it, and that shows the message is from it.
One engine passes a message on to the others that take part, such as Bing and
Yandex. Google does not take part.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import httpx

from .catalog import Catalog, Incident
from .models import FeedError
from .store import Store, stamp

log = logging.getLogger(__name__)

ENGINES = "https://api.indexnow.org/indexnow"
MOST = 10_000  # addresses in one message
LISTED = 50    # incidents on the first page of a list


def key(store: Store) -> str | None:
    """What the site's key file says, or None before the first message."""
    return store.setting("indexnow_key")


def _own_key(store: Store) -> str:
    kept = key(store)
    if not kept:
        kept = secrets.token_hex(16)
        store.set_setting("indexnow_key", kept)
    return kept


def _says(path: str, about: list[Incident]) -> str:
    """Another text when the page would read differently. How often a video was
    seen, and whether it plays here today, is no news for a search engine."""
    if len(about) == 1 and about[0].path == path:
        i = about[0]
        says = [i.headline, i.story, i.happened, i.where, i.publisher.name, sorted(v["key"] for v in i.videos)]
    else:
        says = [i.path for i in about[:LISTED]]
    return hashlib.sha256(json.dumps(says).encode()).hexdigest()[:16]


def tell_engines(catalog: Catalog, store: Store, site: str, client: httpx.Client | None = None) -> int | None:
    """Send the addresses of what changed since the last time. Returns how many
    that were, or None where there is no public site or the engines said no today."""
    now = datetime.now(timezone.utc)
    if not site.startswith("https://") or stamp(now) < (store.setting("indexnow_pause") or ""):
        return None
    says, told = {path: _says(path, about) for path, about in catalog.addresses().items()}, store.indexed()
    changed = [path for path in says if says[path] != told.get(path)]
    gone = [path for path in told if path not in says]
    left = paths = changed + gone
    with client or httpx.Client(timeout=30) as http:
        while left:
            # An engine looks at a new key's file only after the first message and
            # answers 403 until it has. So that message is a single address.
            size = MOST if told else 1
            part, left = left[:size], left[size:]
            own = _own_key(store)
            message = {"host": urlparse(site).netloc, "key": own, "keyLocation": f"{site}/{own}.txt", "urlList": [site + path for path in part]}
            try:
                answer = http.post(ENGINES, json=message)
            except httpx.HTTPError as exc:
                raise FeedError(f"IndexNow could not be reached: {type(exc).__name__}") from exc
            if answer.status_code not in (200, 202):
                said = f"IndexNow answered {answer.status_code}: {' '.join(answer.text.split())[:200]}"
                if answer.status_code == 403 or answer.status_code >= 500:
                    raise FeedError(said)
                store.set_setting("indexnow_pause", stamp(now + timedelta(days=1)))
                raise FeedError(f"{said} (left alone for a day)")
            if answer.status_code == 202:
                log.info("IndexNow has yet to look at this site's key")
            told = {path: says.get(path) for path in part}
            store.set_indexed(told)
    return len(paths)
