"""Check every agency and keep whatever is incident footage."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from . import clock, stills
from .classify import classify, incident_date, incident_place, read_again
from .evidence import in_picture, in_words
from .feeds import Fetcher
from .models import FeedError, Upload, is_file, watch_url
from .places import locate
from .recordings import Recording, at, camera, readable
from .registry import Agency
from .sites import kept_by_hand, single_releases
from .store import Store, off, stamp
from .story import repeats, summary

log = logging.getLogger(__name__)

# What reading and looking at every release found before this check was added.
# An empty proof means it was looked at and nothing was found.
CHECKED = Path(__file__).with_name("checked.json")
# What was read about each video before the server did so itself: its length,
# the camera's clock, the agency's description, whether it plays on other sites.
READ = Path(__file__).with_name("read.json")
# The recordings on each release page, read the same way and before the server did.
RECORDED = Path(__file__).with_name("recorded.json")
# What a channel's list does not show by itself: footage older than its newest 100
# videos, and footage whose title does not say so. Under "nothing" are the uploads
# that were looked into in vain.
FOUND = Path(__file__).with_name("found.json")
# What agencies' announcements say happened, read once for the cases of the past.
ACCOUNTS = Path(__file__).with_name("accounts.json")


def _row(agency: Agency, u: Upload, now: datetime) -> dict:
    """What the store keeps, with the date and place read out of the agency's words."""
    happened = u.incident or incident_date(u.title, u.description, u.published, u.off)
    spot = locate(agency, u.title, f"in {u.place}\n{u.description}" if u.place else u.description)
    return {
        "id": u.id,
        "agency_id": agency.id,
        "title": u.title,
        "description": u.description[:12000],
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
        "told": u.told,
    }


def _vouched(u: Upload) -> str | None:
    """Proof in what the source says. The words of a release that is listed by
    hand are not the agency's own, so they are no proof."""
    hand = kept_by_hand()
    if u.id in hand:
        return "page" if hand[u.id] else None
    return in_words(u.title, u.description) or ("page" if u.bodycam else None)


@lru_cache(maxsize=4)
def _thrown_out(found: Path) -> frozenset[str]:
    """Videos that somebody looked at and saw something else in, whatever their titles say."""
    return frozenset(_id(v) for videos in json.loads(found.read_text())["not_footage"].values() for v in videos.split())


def _id(name: str) -> str:
    """found.json names a video on YouTube by its ID there, and a release page as the store does."""
    return name if name.startswith("link:") else f"yt:{name}"


@lru_cache(maxsize=4)
def _seen(checked: Path) -> dict[str, str]:
    """What somebody found out about releases, some of which a source brings only later."""
    return json.loads(checked.read_text())["proofs"]


@lru_cache(maxsize=4)
def _accounts(path: Path) -> dict:
    """What agencies' announcements said, for the releases whose announcement was read already."""
    return json.loads(path.read_text())


def _keep(agency: Agency, u: Upload, store: Store, now: datetime) -> bool:
    # A playlist has titles only. What the video's own page said is stored.
    said, told = store.description(u.id), _accounts(ACCOUNTS)["texts"].get(u.id)
    fresh = bool(told) and not said
    u = replace(u, description=_with_account(u.description, told[1]), told=told[0]) if fresh else replace(u, description=u.description or said)
    verdict = classify(u.title, u.description, curated=agency.curated or u.curated)
    # Agencies post many arrests and rescues without a word about the camera.
    # Such a video is taken in to be looked into, and is not listed before that.
    look = verdict.unsure and u.youtube_id is not None and store.to_look_into(u.id)
    if not (verdict.keep or look) or u.bodycam is False or u.id in _thrown_out(FOUND):
        store.skip(agency.id, u.id)
        return False
    new = store.add({**_row(agency, u, now), "unsure": int(look)})
    if fresh:
        store.learn(u.id, told_at=_accounts(ACCOUNTS)["when"])
    if look:
        return False
    if proof := _vouched(u):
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


def _worn(r: Recording, page: dict, alone: bool) -> str:
    """Proof that a recording on a release page is from a body camera."""
    if page["id"] not in kept_by_hand() and (said := in_words(r.label, "")):
        return said
    kind, _ = camera(r.label)
    if r.worn or kind == "body":
        return "page"
    # An officer's name says whose camera it is, and the page says of what sort.
    # The page also says what a briefing shows. A recording without a name is
    # what the page is about, if it is the only one.
    if not (kind in ("person", "") and r.label or alone and not r.label):
        return ""
    proof = page["proof"] or ""
    return proof if proof.startswith("https:") else proof and "page"


def _not_before(happened: date, posted: str) -> str:
    """The middle of a year ("9 years ago") can lie before the incident. The video
    then came out in what was left of that year."""
    day = date.fromisoformat(posted[:10])
    if day >= happened:
        return posted
    return f"{happened + (max(day + timedelta(days=183), happened) - happened) / 2}T00:00:00Z"


def attach(store: Store, page: dict, found: list[Recording], now: datetime, known: dict[str, dict] | None = None) -> int:
    """List what a release page plays as part of that release. Returns how many
    recordings are new. ``known`` has what was found out about some already."""
    known, before = known or {}, store.parts(page["id"])
    # What the page had when it was first read is as old here as the page.
    since = stamp(now) if before else page["first_seen"]
    # Followers who were told of the release do not hear of each recording.
    told = len(store.unannounced([page["id"], *before])) <= len(before)
    new = set()
    for r in found:
        own = r.published and not page["dated"]
        facts = {"published": stamp(r.published) if own else page["published"], "by_month": 0 if own else page["by_month"], **known.get(r.id, {})}
        if page["incident_date"] and not page["dated"]:
            facts["published"] = _not_before(date.fromisoformat(page["incident_date"]), facts["published"])
        row = {
            **{k: page[k] for k in ("agency_id", "incident_date", "place", "city", "lat", "lon", "located")},
            "id": r.id, "title": r.label or page["title"], "description": "", "url": r.url, "youtube_id": r.youtube_id,
            "published": facts["published"], "dated": r.dated if own else page["dated"],
            "first_seen": since, "length": r.length, "watched": r.watched, "part_of": page["id"],
        }
        if store.add(row):
            new.add(r.id)
        if r.id in new or r.id in known:  # "8 years ago" is no better the second time
            store.learn(r.id, **facts)
    proofs = {r.id: _worn(r, page, len(found) == 1) or _seen(CHECKED).get(r.id, None if is_file(r.url) else "") for r in found}
    store.record_checks({i: proof for i, proof in proofs.items() if proof is not None}, now)  # The rest is looked into next.
    # Agencies take recordings down. If none is left the page has changed its
    # look instead. YouTube's are not always all in its list.
    here = {r.id for r in found}
    if any(i.startswith("vimeo:") for i in here):
        store.forget({i for i in before - here if i.startswith("vimeo:")})
    if told:
        store.announce(new)
    return len(new)


def read_pages(fetcher: Fetcher, store: Store, limit: int = 40) -> int:
    """Find the recordings that play on agencies' own release pages."""
    now, new, refused, read = datetime.now(timezone.utc), 0, set(), 0
    opened_before = json.loads(RECORDED.read_text())["pages"]
    for page in store.to_open(now):
        host = urlparse(page["url"]).hostname
        if not readable(page["url"]) or host in refused:
            continue
        if read == limit:
            break
        read += 1
        try:
            found, more_on = fetcher.recordings(page["url"], page["title"])
        except FeedError as exc:
            log.warning("%s: %s", page["id"], exc)
            refused.add(host)
            store.learn(page["id"], refused_at=stamp(now))
            continue
        known = opened_before.get(page["id"], {}).get("known", {})
        new += attach(store, page, found, now, {i: known[i] for i in known.keys() - store.parts(page["id"])})
        store.learn(page["id"], opened_at=stamp(now), more_on=more_on)
    return new


def _cut(text: str) -> bool:
    """A channel's search page gives only the beginning of what stands under a video."""
    return not text or text.endswith("\u2026")


def read_accounts(agencies: list[Agency], fetcher: Fetcher, store: Store, limit: int = 20) -> int:
    """Read what happened where an agency's list only links to it."""
    by_id, refused, read = {a.id: a for a in agencies}, set(), 0
    for row in store.untold(datetime.now(timezone.utc)):
        host, now = urlparse(row["told"]).hostname, datetime.now(timezone.utc)
        if read == limit or host in refused or row["agency_id"] not in by_id or _tells(row["description"]):
            continue
        try:
            text = fetcher.account(row["told"])
        except FeedError as exc:
            log.warning("%s: %s", row["id"], exc)
            refused.add(host)
            store.learn(row["id"], refused_at=stamp(now))
            continue
        store.learn(row["id"], told_at=stamp(now))
        if text:
            store.add(_row(by_id[row["agency_id"]], _stored(row, description=_with_account(row["description"], text)), now))
            read += 1
    return read


def _tells(text: str) -> bool:
    return bool(summary(text, sure=True)) and not _cut(text)


def _with_account(text: str, account: str) -> str:
    """The account goes before a mere warning. Words that already say what happened stay as they are."""
    return text if _tells(text) else account if _cut(text) else f"{account}\n\n{text}".strip()


def _stored(row: dict, **changes) -> Upload:
    """A stored video as its source would list it again."""
    row = row | changes
    happened = date.fromisoformat(row["incident_date"]) if row["incident_date"] else None
    return Upload(
        row["id"], row["title"], row["description"], row["url"], datetime.fromisoformat(row["published"]), row["youtube_id"],
        dated=bool(row["dated"]), off=off(row), incident=happened, place=row["place"],
    )


def _clock(recorded: str) -> datetime | date:
    return datetime.fromisoformat(recorded) if len(recorded) > 10 else date.fromisoformat(recorded)


def take_in(agencies: list[Agency], store: Store) -> None:
    """List what was found on the channels before the server looked for it itself."""
    now, found = datetime.now(timezone.utc), json.loads(FOUND.read_text())
    for agency in agencies:  # First, because recordings and proof that were found for them are added next.
        for upload in single_releases(agency.id):
            _keep(agency, upload, store, now)
    rows = store.all()
    here = {row["id"] for row in rows if row["proof"] or not row["unsure"]}
    guessed = {row["id"] for row in rows if not row["dated"]}
    for agency in agencies:
        for video in found["not_footage"].get(agency.id, "").split():  # Somebody looked.
            store.drop(agency.id, _id(video))
        store.skip(agency.id, *({f"yt:{v}" for v in found["nothing"].get(agency.id, "").split()} - here))
        for video, facts in found["videos"].get(agency.id, {}).items():
            if f"yt:{video}" in here:
                if facts.get("dated") and f"yt:{video}" in guessed:  # Somebody has since found the day.
                    store.learn(f"yt:{video}", published=stamp(datetime.fromisoformat(facts["published"])), dated=1, by_month=0)
                continue
            upload = Upload(
                f"yt:{video}", facts["title"], facts.get("said", ""), watch_url(video), datetime.fromisoformat(facts["published"]), video,
                dated=bool(facts.get("dated")), off=off({"dated": 0, "by_month": 0, **facts}), length=facts.get("length"), watched=facts.get("watched"), playlist=facts.get("playlist"),
                curated=bool(facts.get("curated")),
            )
            store.unskip(upload.id)  # An earlier version went by its title.
            _keep(agency, upload, store, now)
            known = {k: facts.get(k) for k in ("by_month", "recorded", "card", "plays")}
            store.learn(upload.id, **known, looked_at=found["when"], asked_at=known["plays"] and found["when"])
            store.record_checks({upload.id: facts.get("proof", "")}, now)
            store.announce({upload.id})  # It is new here, but it is not news.


def check_stored(agencies: list[Agency], store: Store) -> None:
    """Apply today's rules, and what was already read, to what earlier versions stored."""
    now, by_id = datetime.now(timezone.utc), {a.id: a for a in agencies}
    checked, read, recorded = (json.loads(path.read_text()) for path in (CHECKED, READ, RECORDED))
    accounts = _accounts(ACCOUNTS)
    store.set_videos(checked["videos"])
    proofs = checked["proofs"]
    fronts = {video: int(n) for n, videos in read["fronts"].items() for video in videos.split()}
    silent = set(read["silent"].split())  # Their agencies wrote nothing under them, or the same as under all.
    ours = {r.id for page in recorded["pages"].values() for r in (at(**r) for r in page["recordings"])} | recorded["pages"].keys()
    store.record_checks({i: proof for i, proof in proofs.items() if i in ours}, now)
    for row in store.all():
        # Once the server has read a page itself it knows better.
        if row["id"] in recorded["pages"] and row["opened_at"] in (None, recorded["when"]):
            shipped = recorded["pages"][row["id"]]
            found = [at(**r) for r in shipped["recordings"]]
            if row["opened_at"] and {r.id for r in found} <= store.parts(row["id"]):
                continue
            if row["youtube_id"]:  # An earlier version took the page for the first of its videos.
                store.only_a_page(row["id"])
            attach(store, row, found, now, shipped["known"])
            store.learn(row["id"], opened_at=recorded["when"], more_on=shipped["more_on"])
    for row in store.all():
        if row["part_of"]:
            continue
        # Misread by an earlier version: folders without their own title, and a playlist taken for a video.
        if row["agency_id"] == "denver-pd" and "Briefing Video" in row["title"] or row["youtube_id"] == "videoseries":
            store.forget({row["id"]})
            continue
        facts = dict(read["videos"].get(row["id"], {})) if not row["looked_at"] else {}
        said = facts.pop("description", "") or read["said"].get(row["youtube_id"], "")
        if not row["sought_at"] and (row["youtube_id"] in read["said"] or row["youtube_id"] in silent):
            store.learn(row["id"], sought_at=read["when"])
        text = row["description"] or said
        cut = len(text) == 4000  # Earlier versions kept no more of it.
        if row["id"] in accounts["texts"] and (cut or not row["told_at"]):
            page, account = accounts["texts"][row["id"]]
            store.learn(row["id"], told=page, told_at=accounts["when"])
            text = account if cut else _with_account(text, account)
        # Whether its source is curated is not stored, so only the rules that
        # hold for every source are applied.
        verdict = classify(row["title"], text, curated=True)
        if not (verdict.keep or verdict.unsure and (row["unsure"] or row["proof"])):
            store.drop(row["agency_id"], row["id"])
            continue
        if facts:
            store.learn(row["id"], **facts, looked_at=read["when"], asked_at=read["when"] if "plays" in facts else None)
        if row["front"] is None and (front := fronts.get(row["youtube_id"])):
            store.learn(row["id"], front=front)
        if row["agency_id"] in by_id:
            place = row["place"] and read_again(row["place"], row["title"], text)
            agency, again = by_id[row["agency_id"]], _stored(row | facts, description=text, place=place)
            if agency.kind in ("youtube", "internet_archive"):  # The day was read out of the same words.
                again = replace(again, incident=incident_date(again.title, text, again.published, again.off) or again.incident)
            today = _row(agency, again, now)
            if any(today[k] != row[k] for k in ("description", "incident_date", "place", "city", "lat", "lon", "located")):
                store.add(today | {"unsure": row["unsure"]})
            # Earlier versions took universal time for local time on some cameras.
            shown = checked.get("clocks", {}).get(row["id"], (row | facts)["recorded"])
            if shown and (when := clock.settle(_clock(shown), again.incident).isoformat()) != (row | facts)["recorded"]:
                store.learn(row["id"], recorded=when)
        proof = None if row["unsure"] else _vouched(_stored(row, description=text))
        if row["proof"] in ("title", "description") and proof not in ("title", "description"):
            store.withdraw(row["id"])  # The words are the same, but they no longer count as proof.
        if proof and row["id"] in kept_by_hand():
            proofs.setdefault(row["id"], proof)
        elif proof:
            proofs[row["id"]] = proof
    store.record_checks(proofs, now)


def check_new(agencies: list[Agency], store: Store, read=stills.read, limit: int = 500, seconds: int = 1200) -> int:
    """Look inside new videos, for proof that a body camera filmed them and for
    the camera's clock. Returns how many were proven. What does not fit in the
    time is left for the next poll, which must not come late."""
    began = time.monotonic()
    now, state = datetime.now(timezone.utc), {a.id: a.state for a in agencies}
    videos: dict[str, list[dict]] = {}  # two sources can link the same video
    nothing_more = {}
    for row in store.unchecked(now):
        known = _seen(CHECKED).get(row["id"])
        if video := row["youtube_id"] or (known is None and is_file(row["url"]) and row["url"]):
            videos.setdefault(video, []).append(row)
        else:  # Only YouTube's stills and a file can be looked at.
            nothing_more[row["id"]] = known or ""
    store.record_checks(nothing_more, now)
    proven, ids = 0, list(videos)[:limit]
    for start in range(0, len(ids), 25):
        if start and time.monotonic() - began > seconds:
            break
        found = read(ids[start : start + 25])
        if not found:
            break  # Not one could be read, so something is wrong. Try at the next poll.
        for video, (_, corners, card, *front) in found.items():
            # The picture that stands for a video is often one more still from the camera.
            shown = [*corners, card] if in_picture([card]) == "overlay" else corners
            for row in videos[video]:
                said = row["incident_date"] and date.fromisoformat(row["incident_date"])
                when = clock.recorded(shown, state.get(row["agency_id"], ""), datetime.fromisoformat(row["published"]), off(row) or 2, said)
                store.learn(row["id"], recorded=when and when.isoformat(), card="\n".join(card) or None, front=front[0] if front else None, looked_at=stamp(datetime.now(timezone.utc)))
        store.record_checks({row["id"]: proof or "" for v, (proof, *_) in found.items() for row in videos[v]}, now)
        proven += sum(bool(proof) for proof, *_ in found.values())
        for video, (proof, corners, *_) in found.items():
            for row in videos[video]:
                # YouTube may still be making the stills of a new video.
                complete = len(corners) >= 3 or datetime.fromisoformat(row["published"]) < now - timedelta(days=7)
                if row["unsure"] and not proof and complete:
                    store.drop(row["agency_id"], row["id"])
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
        # What a channel's search page says is cut short.
        if text and _cut(row["description"]) and row["agency_id"] in by_id:
            _say(by_id[row["agency_id"]], row | known, text, store, now)
    return len(rows)


def find_texts(agencies: list[Agency], fetcher: Fetcher, store: Store, limit: int = 20) -> int:
    """Look up how the texts under videos begin that came without one, newest
    first. YouTube can refuse a server the videos' own pages, and a channel's
    search page has that for up to thirty videos at once."""
    by_id, found = {a.id: a for a in agencies}, 0
    channels = {a.id: f"UC{uploads[2:]}" for a in agencies if a.kind == "youtube" and (uploads := next((p for p in a.source.split() if p.startswith("UU")), None))}
    left = {row["youtube_id"]: row for row in store.silent(datetime.now(timezone.utc)) if row["agency_id"] in channels}
    for _ in range(limit):
        if not left:
            break
        first = next(iter(left.values()))
        said, now = fetcher.openings(channels[first["agency_id"]], first["title"]), datetime.now(timezone.utc)
        said = said and _not_stock(said)
        answered = [v for v, row in left.items() if row["agency_id"] == first["agency_id"] and (said is None or v in said or row is first)]
        for video in answered:
            row = left.pop(video)
            store.learn(row["id"], sought_at=stamp(now))
            if said and (text := said.get(video)) and not repeats(text.rstrip("\u2026"), row["title"]):
                _say(by_id[row["agency_id"]], row, text, store, now)
                found += 1
    return found


def _not_stock(said: dict[str, str]) -> dict[str, str]:
    """Without what stands under many videos and says nothing about any of them."""
    under = Counter(text[:60] for text in said.values())
    return {video: text if under[text[:60]] < 6 or summary(text) else "" for video, text in said.items()}


def _say(agency: Agency, row: dict, text: str, store: Store, now: datetime) -> None:
    """Keep what an agency wrote under a stored video, and what follows from it."""
    store.add(_row(agency, _stored(row, description=text), now) | {"unsure": row["unsure"]})
    if not row["unsure"] and (proof := in_words(row["title"], text)):
        store.record_checks({row["id"]: proof}, now)


class Poller(threading.Thread):
    def __init__(self, agencies, fetcher, store, minutes: int, site: str = "", changed=lambda: None, tell=lambda: 0, index=lambda: None) -> None:
        super().__init__(name="bodycam-poller", daemon=True)
        self._agencies, self._fetcher, self._store = agencies, fetcher, store
        self._seconds, self._site, self._changed, self._tell, self._index = minutes * 60, site, changed, tell, index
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

    def _due(self) -> list[Agency]:
        """The sources to check now. A new version starts with what the last one
        found: it asks again only where that was a while ago or did not work."""
        polls, late = self._store.polls(), stamp(datetime.now(timezone.utc) - timedelta(seconds=0.6 * self._seconds))
        return [a for a in self._agencies if (polls.get(a.id) or {}).get("error") or ((polls.get(a.id) or {}).get("ok_at") or "") < late]

    def run(self) -> None:
        self._step("", take_in, self._agencies, self._store)
        self._step("", check_stored, self._agencies, self._store)
        if stills.works():
            log.info("stills can be read")
        while not self._stopping.is_set():
            began, due = time.monotonic(), self._due()
            if not due:
                self._stopping.wait(300)
                continue
            self._step("poll found %d new video(s)", poll_all, due, self._fetcher, self._store)
            self._step("release pages play %d new recording(s)", read_pages, self._fetcher, self._store)
            self._step("read what happened in %d case(s)", read_accounts, self._agencies, self._fetcher, self._store)
            self._step("stills proved %d video(s)", check_new, self._agencies, self._store)
            if self._site:
                self._step("asked how %d video(s) play", ask_player, self._fetcher, self._store, self._site)
            self._step("read the text under %d video(s)", read_posts, self._agencies, self._fetcher, self._store)
            self._step("found how the text under %d video(s) begins", find_texts, self._agencies, self._fetcher, self._store)
            self._step("told followers in %d message(s)", self._tell)
            self._step("told search engines of %d page(s)", self._index)
            self._stopping.wait(max(60, self._seconds - (time.monotonic() - began)))

    def stop(self) -> None:
        self._stopping.set()
        self.join(timeout=5)
