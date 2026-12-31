"""Check every agency and keep whatever is incident footage."""

from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

from . import clock, stills
from .classify import classify, incident_date, incident_place, up_to_street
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
# What was read about each video before the server did so itself: its length,
# the camera's clock, the agency's description, whether it plays on other sites.
READ = Path(__file__).with_name("read.json")


def _row(agency: Agency, u: Upload, now: datetime) -> dict:
    """What the store keeps, with the date and place read out of the agency's words."""
    happened = u.incident or incident_date(u.title, u.description, u.published)
    spot = locate(agency, u.title, f"in {u.place}\n{u.description}" if u.place else u.description)
    return {
        "id": u.id,
        "agency_id": agency.id,
        "title": u.title,
        "description": u.description[:4000],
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
        "first_seen": stamp(now),
        "length": u.length,
        "watched": u.watched,
        "playlist": u.playlist,
    }


def _keep(agency: Agency, u: Upload, store: Store, now: datetime) -> bool:
    # A playlist has titles only. What the video's own page said is stored.
    u = replace(u, description=u.description or store.description(u.id))
    if not classify(u.title, u.description, curated=agency.curated or u.curated).keep or u.bodycam is False:
        store.skip(agency.id, u.id)
        return False
    new = store.add(_row(agency, u, now))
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


def _stored(row: dict, **changes) -> Upload:
    """A stored video as its source would list it again."""
    row = row | changes
    happened = date.fromisoformat(row["incident_date"]) if row["incident_date"] else None
    return Upload(
        row["id"], row["title"], row["description"], row["url"], datetime.fromisoformat(row["published"]), row["youtube_id"],
        dated=bool(row["dated"]), incident=happened, place=row["place"],
    )


def check_stored(agencies: list[Agency], store: Store) -> None:
    """Apply today's rules, and what was already read, to what earlier versions stored."""
    now, by_id = datetime.now(timezone.utc), {a.id: a for a in agencies}
    checked, read = json.loads(CHECKED.read_text()), json.loads(READ.read_text())
    store.set_videos(checked["videos"])
    proofs = checked["proofs"]
    for row in store.all():
        facts = dict(read["videos"].get(row["id"], {})) if not row["looked_at"] else {}
        said = facts.pop("description", "")
        text = row["description"] or said
        # Whether its source is curated is not stored, so only the rules that
        # hold for every source are applied.
        if not classify(row["title"], text, curated=True).keep:
            store.drop(row["agency_id"], row["id"])
            continue
        if facts:
            store.learn(row["id"], **facts, looked_at=read["when"], asked_at=read["when"] if "plays" in facts else None)
        if row["agency_id"] in by_id:
            place = row["place"]
            if ". " in (place or ""):  # Earlier versions could read on into the next sentence.
                place = up_to_street(place)
            today = _row(by_id[row["agency_id"]], _stored(row | facts, description=text, place=place), now)
            if any(today[k] != row[k] for k in ("description", "place", "city", "lat", "lon", "located")):
                store.add(today)
        if proof := in_words(row["title"], text):
            proofs[row["id"]] = proof
    store.record_checks(proofs, now)


def check_new(agencies: list[Agency], store: Store, read=stills.read) -> int:
    """Look inside new videos, for proof that a body camera filmed them and for
    the camera's clock. Returns how many were proven."""
    now, state = datetime.now(timezone.utc), {a.id: a.state for a in agencies}
    waiting = store.unchecked(now)
    # Only YouTube offers stills. The rest has no more to look at.
    store.record_checks({row["id"]: "" for row in waiting if not row["youtube_id"]}, now)
    videos: dict[str, list[dict]] = {}  # two sources can link the same video
    for row in waiting:
        if row["youtube_id"]:
            videos.setdefault(row["youtube_id"], []).append(row)
    proven, ids = 0, list(videos)
    for start in range(0, len(ids), 25):
        found = read(ids[start : start + 25])
        if not found:
            break  # Not one could be read, so something is wrong. Try at the next poll.
        for video, (_, corners, card) in found.items():
            for row in videos[video]:
                slack = 2 if row["dated"] else 32 if row["by_month"] else 200
                when = clock.recorded(corners, state.get(row["agency_id"], ""), datetime.fromisoformat(row["published"]), slack)
                store.learn(row["id"], recorded=when and when.isoformat(), card="\n".join(card) or None, looked_at=stamp(datetime.now(timezone.utc)))
        store.record_checks({row["id"]: proof or "" for v, (proof, *_) in found.items() for row in videos[v]}, now)
        proven += sum(bool(proof) for proof, *_ in found.values())
    return proven


def ask_player(fetcher: Fetcher, store: Store, site: str, limit: int = 60) -> int:
    """Find out which videos YouTube lets play here. Every video comes up again
    after some days, because agencies take videos down and settings change."""
    rows = store.least_asked(limit)
    for row in rows:
        store.learn(row["id"], **fetcher.player(row["youtube_id"], site), asked_at=stamp(datetime.now(timezone.utc)))
    return len(rows)


def read_posts(agencies: list[Agency], fetcher: Fetcher, store: Store, limit: int = 20) -> int:
    """Read what agencies wrote under their videos, newest first."""
    by_id = {a.id: a for a in agencies}
    rows = store.unread(limit)
    for row in rows:
        text, posted = fetcher.post(row["youtube_id"])
        now = datetime.now(timezone.utc)
        known = {"published": stamp(posted), "dated": 1} if posted else {}
        store.learn(row["id"], **known, read_at=stamp(now))
        if text and not row["description"] and row["agency_id"] in by_id:
            store.add(_row(by_id[row["agency_id"]], _stored(row | known, description=text), now))
            if proof := in_words(row["title"], text):
                store.record_checks({row["id"]: proof}, now)
    return len(rows)


class Poller(threading.Thread):
    def __init__(self, agencies, fetcher, store, minutes: int, site: str = "", changed=lambda: None, tell=lambda: 0) -> None:
        super().__init__(name="bodycam-poller", daemon=True)
        self._agencies, self._fetcher, self._store = agencies, fetcher, store
        self._seconds, self._site, self._changed, self._tell = minutes * 60, site, changed, tell
        self._stopping = threading.Event()

    def _step(self, say: str, do, *args) -> None:
        """One failure must not stop what comes after it."""
        try:
            done = do(*args)
            if done is not None:
                log.info(say, done)
            self._changed()
        except FeedError as exc:
            log.warning("%s", exc)
        except Exception:
            log.exception("%s failed", do.__name__)

    def run(self) -> None:
        self._step("", check_stored, self._agencies, self._store)
        if stills.works():
            log.info("stills can be read")
        while not self._stopping.is_set():
            self._step("poll found %d new video(s)", poll_all, self._agencies, self._fetcher, self._store)
            self._step("stills proved %d video(s)", check_new, self._agencies, self._store)
            if self._site:
                self._step("asked how %d video(s) play", ask_player, self._fetcher, self._store, self._site)
            self._step("read the text under %d video(s)", read_posts, self._agencies, self._fetcher, self._store)
            self._step("told followers in %d message(s)", self._tell)
            self._stopping.wait(self._seconds)

    def stop(self) -> None:
        self._stopping.set()
        self.join(timeout=5)
