"""Check every agency and keep whatever is incident footage."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .classify import classify, incident_date, incident_place
from .feeds import Fetcher
from .models import FeedError, Upload
from .places import locate
from .registry import Agency
from .store import Store, stamp

log = logging.getLogger(__name__)


def _keep(agency: Agency, u: Upload, store: Store, now: datetime) -> bool:
    verdict = classify(u.title, u.description, curated=agency.curated or u.curated)
    if not (verdict.keep and u.bodycam):
        store.skip(agency.id, u.id)
        return False
    happened = u.incident or incident_date(u.title, u.description, u.published)
    spot = locate(agency, u.title, f"in {u.place}\n{u.description}" if u.place else u.description)
    return store.add(
        {
            "id": u.id,
            "agency_id": agency.id,
            "title": u.title,
            "description": u.description[:2000],
            "url": u.url,
            "youtube_id": u.youtube_id,
            "published": stamp(u.published),
            "dated": u.dated,
            "incident_date": happened.isoformat() if happened else None,
            "place": u.place or incident_place(u.title, u.description),
            "city": spot.city,
            "lat": spot.lat,
            "lon": spot.lon,
            "located": spot.exact,
            "topics": list(verdict.topics),
            "first_seen": stamp(now),
        }
    )


def poll_agency(agency: Agency, fetcher: Fetcher, store: Store) -> int:
    """Returns how many new videos were found; a failure is recorded, not raised."""
    now = datetime.now(timezone.utc)
    new, error = 0, None
    try:
        for upload in fetcher.fetch(agency, store.known(agency.id)):
            new += _keep(agency, upload, store, now)
    except FeedError as exc:
        error = str(exc)
        log.warning("%s: %s", agency.id, error)
    except Exception:
        # A layout change at one source must not stop the others.
        error = "its page could not be understood"
        log.exception("%s: reader failed", agency.id)
    store.record_poll(agency.id, now, error)
    return new


def poll_all(agencies: list[Agency], fetcher: Fetcher, store: Store) -> int:
    with ThreadPoolExecutor(max_workers=4) as pool:
        return sum(pool.map(lambda a: poll_agency(a, fetcher, store), agencies))


class Poller(threading.Thread):
    def __init__(self, agencies, fetcher, store, minutes: int) -> None:
        super().__init__(name="bodycam-poller", daemon=True)
        self._args = (agencies, fetcher, store)
        self._seconds = minutes * 60
        self._stopping = threading.Event()

    def run(self) -> None:
        while not self._stopping.is_set():
            try:
                log.info("poll found %d new video(s)", poll_all(*self._args))
            except Exception:
                log.exception("poll failed; trying again next time")
            self._stopping.wait(self._seconds)

    def stop(self) -> None:
        self._stopping.set()
        self.join(timeout=5)
