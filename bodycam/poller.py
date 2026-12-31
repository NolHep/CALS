"""Check every agency and keep whatever is incident footage."""

from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from . import stills
from .classify import classify, incident_date, incident_place
from .evidence import in_words
from .feeds import Fetcher
from .models import FeedError, Upload
from .places import locate
from .registry import Agency
from .store import Store, stamp

log = logging.getLogger(__name__)

# What reading and looking at every release found before this check was added.
# An empty proof means it was looked at and nothing was found.
CHECKED = Path(__file__).with_name("checked.json")


def _keep(agency: Agency, u: Upload, store: Store, now: datetime) -> bool:
    verdict = classify(u.title, u.description, curated=agency.curated or u.curated)
    if not verdict.keep or u.bodycam is False:
        store.skip(agency.id, u.id)
        return False
    happened = u.incident or incident_date(u.title, u.description, u.published)
    spot = locate(agency, u.title, f"in {u.place}\n{u.description}" if u.place else u.description)
    new = store.add(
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
    proof = in_words(u.title, u.description) or ("page" if u.bodycam else None)
    if proof:
        store.record_checks({u.id: proof}, now)
    return new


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


def check_stored(store: Store) -> None:
    """Apply today's rules, and the checks already made, to what earlier versions stored."""
    now = datetime.now(timezone.utc)
    checked = json.loads(CHECKED.read_text())
    store.set_videos(checked["videos"])
    proofs = checked["proofs"]
    for row in store.titles():
        # Whether its source is curated is not stored, so only the rules that
        # hold for every source are applied.
        if not classify(row["title"], row["description"], curated=True).keep:
            store.drop(row["agency_id"], row["id"])
        elif proof := in_words(row["title"], row["description"]):
            proofs[row["id"]] = proof
    store.record_checks(proofs, now)


def check_new(store: Store, read=stills.read) -> int:
    """Look inside the videos nothing in writing vouches for. Returns how many were proven."""
    waiting = store.unchecked(datetime.now(timezone.utc))
    # Only YouTube offers stills. The rest has no more to look at.
    proofs = {row["id"]: "" for row in waiting if not row["youtube_id"]}
    videos: dict[str, list[str]] = {}  # two sources can link the same video
    for row in waiting:
        if row["youtube_id"]:
            videos.setdefault(row["youtube_id"], []).append(row["id"])
    store.record_checks(proofs, datetime.now(timezone.utc))
    proven, ids = 0, list(videos)
    for start in range(0, len(ids), 25):
        found = read(ids[start : start + 25])
        if not found:
            break  # Not one could be read, so something is wrong. Try at the next poll.
        proofs = {release: proof or "" for i, proof in found.items() for release in videos[i]}
        store.record_checks(proofs, datetime.now(timezone.utc))
        proven += sum(map(bool, found.values()))
    return proven


class Poller(threading.Thread):
    def __init__(self, agencies, fetcher, store, minutes: int) -> None:
        super().__init__(name="bodycam-poller", daemon=True)
        self._args = (agencies, fetcher, store)
        self._seconds = minutes * 60
        self._stopping = threading.Event()

    def run(self) -> None:
        store = self._args[2]
        try:
            check_stored(store)
        except Exception:
            log.exception("stored releases could not be checked")
        if stills.works():
            log.info("stills can be read")
        while not self._stopping.is_set():
            try:
                log.info("poll found %d new video(s)", poll_all(*self._args))
                log.info("stills proved %d video(s)", check_new(store))
            except Exception:
                log.exception("poll failed; trying again next time")
            self._stopping.wait(self._seconds)

    def stop(self) -> None:
        self._stopping.set()
        self.join(timeout=5)
