"""SQLite store of the footage found so far.

Sources list only their latest releases, so what has been seen is kept for good: the archive grows for as long as the poller runs.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import unicodedata
from datetime import datetime, timedelta, timezone

_SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
  id TEXT PRIMARY KEY,
  agency_id TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL,
  url TEXT NOT NULL,
  youtube_id TEXT,
  published TEXT NOT NULL,
  dated INTEGER NOT NULL,
  incident_date TEXT,
  place TEXT,
  city TEXT NOT NULL,
  lat REAL NOT NULL,
  lon REAL NOT NULL,
  located INTEGER NOT NULL,
  first_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS skipped (id TEXT PRIMARY KEY, agency_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS polls (
  agency_id TEXT PRIMARY KEY,
  checked_at TEXT NOT NULL,
  ok_at TEXT,
  error TEXT
);
-- What shows that a release is body camera footage. Empty: looked, found nothing.
CREATE TABLE IF NOT EXISTS checks (video_id TEXT PRIMARY KEY, proof TEXT NOT NULL, checked_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS views (video_id TEXT PRIMARY KEY, count INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS reports (id INTEGER PRIMARY KEY, video_id TEXT NOT NULL, reason TEXT NOT NULL, note TEXT NOT NULL, sent_at TEXT NOT NULL);
-- Browsers that asked to be told about new footage. "about" is a place or an agency.
CREATE TABLE IF NOT EXISTS followers (
  endpoint TEXT NOT NULL, key TEXT NOT NULL, secret TEXT NOT NULL, about TEXT NOT NULL, since TEXT NOT NULL,
  PRIMARY KEY (endpoint, about)
);
-- Videos that followers were told about, or that were here before anyone followed.
CREATE TABLE IF NOT EXISTS announced (video_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
-- Pages that search engines were told about, each with a mark of what it said then.
CREATE TABLE IF NOT EXISTS indexed (path TEXT PRIMARY KEY, says TEXT NOT NULL);
"""

# Learned about a video after it was first listed.
_LATER = {
    "length": "INTEGER",      # seconds
    "watched": "INTEGER",     # views on YouTube
    "playlist": "TEXT",       # the agency's own playlist it is in
    "plays": "TEXT",          # on other sites: "yes", "age", "no" or "gone"
    "asked_at": "TEXT",       # when YouTube was last asked how it plays
    "recorded": "TEXT",       # local time on the camera's clock, or only the day
    "card": "TEXT",           # the text in the picture that stands for it
    "front": "INTEGER",       # the still to show instead of that picture, a logo or a title
    "by_month": "INTEGER NOT NULL DEFAULT 0",  # "published" is right to the month, not the day
    "read_at": "TEXT",        # when its page on YouTube was read
    "sought_at": "TEXT",      # when its channel was searched for the beginning of its text
    "looked_at": "TEXT",      # when its stills were read
    "part_of": "TEXT",        # the release whose page plays it
    "opened_at": "TEXT",      # when that page was read for its recordings
    "refused_at": "TEXT",     # when that page could not be read
    "more_on": "TEXT",        # its YouTube playlists that hold more than can be read: "PL123:358"
    "told": "TEXT",           # the page on which the agency says what happened
    "told_at": "TEXT",        # when that page was read
    "unsure": "INTEGER NOT NULL DEFAULT 0",  # its title does not say what it is, so only proof gets it listed
}

_VIDEO = (
    "SELECT *, rowid AS row, COALESCE((SELECT count FROM views WHERE video_id = videos.id), 0) AS views,"
    " COALESCE((SELECT proof FROM checks WHERE video_id = videos.id), '') AS proof FROM videos"
)


def plain_letters(text: str) -> str:
    """Some agencies write in mathematical bold, which no search finds and no screen reader reads."""
    return re.sub("[\U0001D400-\U0001D7FF]+", lambda m: unicodedata.normalize("NFKC", m[0]), text)


def stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def off(row: dict) -> int:
    """How many days the release date of a stored video may be wrong by."""
    return 0 if row["dated"] else 32 if row["by_month"] else 183


class Store:
    def __init__(self, path: str) -> None:
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        # Without these every small write waits for the disk, and a server's can be slow.
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA synchronous = NORMAL")
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.executescript(_SCHEMA)
            have = {r["name"] for r in self._conn.execute("PRAGMA table_info(videos)")}
            for name, kind in _LATER.items():
                if name not in have:
                    self._conn.execute(f"ALTER TABLE videos ADD COLUMN {name} {kind}")
            if "topics" in have:  # Worked out from the words each time now.
                self._conn.execute("ALTER TABLE videos DROP COLUMN topics")
            for r in self._conn.execute("SELECT id, title, description FROM videos").fetchall():
                if (plain := (plain_letters(r["title"]), plain_letters(r["description"]))) != (r["title"], r["description"]):
                    self._conn.execute("UPDATE videos SET title = ?, description = ? WHERE id = ?", (*plain, r["id"]))

    def add(self, row: dict) -> bool:
        """Insert or refresh a video; True when it had not been listed before."""
        row = {"length": None, "watched": None, "playlist": None, "part_of": None, "told": None, "unsure": 0, **row}
        row |= {k: plain_letters(row[k]) for k in ("title", "description")}
        with self._lock, self._conn:
            known = self._conn.execute(
                "SELECT agency_id, unsure FROM videos WHERE id = ?", (row["id"],)
            ).fetchone()
            told = known is not None and known["unsure"] > row["unsure"]
            if told and known["agency_id"] != row["agency_id"]:
                # The source that says what it is lists it, not the one that was waiting to find out.
                self._conn.execute("DELETE FROM videos WHERE id = ?", (row["id"],))
            # A page source re-estimates "published" on every poll, so the
            # first value is kept. Titles do get corrected after posting.
            self._conn.execute(
                "INSERT INTO videos (id, agency_id, title, description, url, youtube_id,"
                " published, dated, incident_date, place,"
                " city, lat, lon, located, first_seen, unsure)"
                " VALUES (:id, :agency_id, :title, :description, :url, :youtube_id,"
                " :published, :dated, :incident_date, :place,"
                " :city, :lat, :lon, :located, :first_seen, :unsure)"
                " ON CONFLICT(id) DO UPDATE SET title = excluded.title,"
                " description = excluded.description,"
                " incident_date = excluded.incident_date, place = excluded.place,"
                " city = excluded.city, lat = excluded.lat, lon = excluded.lon,"
                " located = excluded.located"
                # The same video can be on a release page and a channel. The
                # first source to list it keeps it.
                " WHERE videos.agency_id = excluded.agency_id",
                row,
            )
            # Not every source knows these, whichever listed the video first.
            self._conn.execute(
                "UPDATE videos SET length = COALESCE(:length, length), watched = COALESCE(:watched, watched),"
                " playlist = COALESCE(:playlist, playlist), part_of = COALESCE(part_of, :part_of), told = COALESCE(told, :told), unsure = MIN(unsure, :unsure) WHERE id = :id",
                row,
            )
        return known is None or told

    def description(self, upload_id: str) -> str:
        with self._lock:
            row = self._conn.execute("SELECT description FROM videos WHERE id = ?", (upload_id,)).fetchone()
        return row["description"] if row else ""

    def learn(self, upload_id: str, **facts) -> None:
        """Keep what was found out about a video. None leaves what is there."""
        unknown = facts.keys() - _LATER.keys() - {"published", "dated"}
        if unknown:
            raise ValueError(f"not a fact about a video: {unknown}")
        facts = {k: v for k, v in facts.items() if v is not None}
        if facts:
            with self._lock, self._conn:
                self._conn.execute(
                    f"UPDATE videos SET {', '.join(f'{k} = :{k}' for k in facts)} WHERE id = :id", {**facts, "id": upload_id}
                )

    def known(self, agency_id: str) -> set[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id FROM videos WHERE agency_id = :a"
                " UNION SELECT id FROM skipped WHERE agency_id = :a",
                {"a": agency_id},
            )
            return {r["id"] for r in rows}

    def skip(self, agency_id: str, *upload_ids: str) -> None:
        """Remember releases that are not footage, so that each is looked into only once."""
        with self._lock, self._conn:
            self._conn.executemany("INSERT OR IGNORE INTO skipped VALUES (?, ?)", [(i, agency_id) for i in upload_ids])

    def unskip(self, upload_id: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM skipped WHERE id = ?", (upload_id,))

    def to_look_into(self, upload_id: str) -> bool:
        """Whether an upload that says nothing about itself is new, or still waiting for its stills."""
        with self._lock:
            return not self._conn.execute(
                "SELECT 1 FROM skipped WHERE id = :id UNION SELECT 1 FROM videos WHERE id = :id AND NOT unsure", {"id": upload_id}
            ).fetchone()

    def drop(self, agency_id: str, upload_id: str) -> None:
        """Take out a release that turned out not to be footage."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM videos WHERE id = :id OR part_of = :id", {"id": upload_id})
            self._conn.execute("DELETE FROM checks WHERE video_id = ? AND proof = ''", (upload_id,))
            self._conn.execute("INSERT OR IGNORE INTO skipped VALUES (?, ?)", (upload_id, agency_id))

    def set_videos(self, videos: dict[str, str]) -> None:
        """Give releases that were stored without one the YouTube video on their page."""
        with self._lock, self._conn:
            self._conn.executemany(
                "UPDATE videos SET youtube_id = ? WHERE id = ? AND youtube_id IS NULL",
                [(video, upload_id) for upload_id, video in videos.items()],
            )

    def only_a_page(self, upload_id: str) -> None:
        """Take back that a release is one video. Its page plays several, each with facts of its own."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE videos SET youtube_id = NULL, length = NULL, watched = NULL, plays = NULL, asked_at = NULL,"
                " recorded = NULL, card = NULL, front = NULL, looked_at = NULL WHERE id = ?", (upload_id,),
            )

    def record_checks(self, proofs: dict[str, str], when: datetime) -> None:
        """Keep what each check found. Proof is never replaced by a lack of it."""
        with self._lock, self._conn:
            self._conn.executemany(
                "INSERT INTO checks VALUES (?, ?, ?) ON CONFLICT(video_id) DO UPDATE"
                " SET proof = excluded.proof, checked_at = excluded.checked_at WHERE checks.proof = ''",
                [(video_id, proof, stamp(when)) for video_id, proof in proofs.items()],
            )

    def withdraw(self, video_id: str) -> None:
        """Take back a proof that no longer counts as one. Its stills are looked at again."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM checks WHERE video_id = ?", (video_id,))

    def unchecked(self, now: datetime) -> list[dict]:
        """Releases to look at, newest first. YouTube can take days to make its
        stills, so a new release without proof is looked at daily for a week."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, agency_id, url, youtube_id, published, dated, by_month, incident_date, unsure FROM videos LEFT JOIN checks ON video_id = id"
                " WHERE proof IS NULL OR (youtube_id IS NOT NULL AND (looked_at IS NULL"
                " OR (proof = '' AND (published > ? OR unsure) AND looked_at < ?)))"
                " ORDER BY published DESC, id",
                (stamp(now - timedelta(days=7)), stamp(now - timedelta(days=1))),
            ).fetchall()
        return [dict(r) for r in rows]

    def unread(self, limit: int) -> list[dict]:
        """Videos whose page on YouTube was never read, newest first. A recording
        that belongs to a release page has the text of that page."""
        return self._some("read_at IS NULL AND part_of IS NULL AND plays IS NOT 'gone'", "published DESC, id", limit)

    def silent(self, now: datetime) -> list[dict]:
        """Listed videos on YouTube without a word from the agency, newest first.
        A channel's search page can take days to have a new one, so that is
        looked for daily for a week."""
        new, before = stamp(now - timedelta(days=7)), stamp(now - timedelta(days=1))
        return self._some(
            "description = '' AND part_of IS NULL AND plays IS NOT 'gone'"
            f" AND (sought_at IS NULL OR published > '{new}' AND sought_at < '{before}')", "published DESC, id", -1,
        )

    def least_asked(self, limit: int) -> list[dict]:
        """New videos first, then those that YouTube was asked about longest ago."""
        return self._some("1", "asked_at IS NOT NULL, asked_at, published DESC, id", limit)

    def untold(self, now: datetime) -> list[dict]:
        """Videos whose agency says on another page what happened, and that page was not read yet."""
        with self._lock:
            rows = self._conn.execute(
                f"{_VIDEO} WHERE told IS NOT NULL AND told_at IS NULL AND (refused_at IS NULL OR refused_at < ?) ORDER BY published DESC, id",
                (stamp(now - timedelta(hours=6)),),
            ).fetchall()
        return [dict(r) for r in rows]

    def to_open(self, now: datetime) -> list[dict]:
        """Releases whose page may play recordings, those never read first and those
        that failed last. Agencies add to a page for some weeks, and take
        recordings down much later. An older PDF is large and does not change."""
        week, months, hours = (stamp(now - age) for age in (timedelta(days=7), timedelta(days=60), timedelta(hours=6)))
        with self._lock:
            rows = self._conn.execute(
                f"{_VIDEO} WHERE part_of IS NULL AND youtube_id IS NULL"
                " AND (opened_at IS NULL OR opened_at < :week AND published > :months OR opened_at < :months AND url NOT LIKE '%.pdf')"
                " AND (refused_at IS NULL OR refused_at < :hours)"
                " ORDER BY COALESCE(refused_at, '') > COALESCE(opened_at, ''), opened_at IS NOT NULL, published DESC, id",
                {"week": week, "months": months, "hours": hours},
            ).fetchall()
        return [dict(r) for r in rows]

    def parts(self, upload_id: str) -> set[str]:
        with self._lock:
            return {r["id"] for r in self._conn.execute("SELECT id FROM videos WHERE part_of = ?", (upload_id,))}

    def forget(self, video_ids: set[str]) -> None:
        """Take out what is no longer on its page, and what was found out about it."""
        with self._lock, self._conn:
            for table, column in (("videos", "id"), ("checks", "video_id")):
                self._conn.executemany(f"DELETE FROM {table} WHERE {column} = ?", [(v,) for v in video_ids])

    def _some(self, which: str, order: str, limit: int) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                f"{_VIDEO} WHERE youtube_id IS NOT NULL AND (proof != '' OR NOT unsure) AND {which} ORDER BY {order} LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def all(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(f"{_VIDEO} ORDER BY published DESC, id").fetchall()
        return [dict(r) for r in rows]

    def view(self, video_id: str) -> int | None:
        """Count one view and return the new total; None for an unknown video."""
        with self._lock, self._conn:
            row = self._conn.execute(
                "INSERT INTO views SELECT id, 1 FROM videos WHERE id = ?"
                " ON CONFLICT(video_id) DO UPDATE SET count = count + 1 RETURNING count",
                (video_id,),
            ).fetchone()
        return row["count"] if row else None

    def record_poll(self, agency_id: str, when: datetime, error: str | None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO polls (agency_id, checked_at, ok_at, error) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(agency_id) DO UPDATE SET checked_at = excluded.checked_at,"
                " ok_at = COALESCE(excluded.ok_at, polls.ok_at), error = excluded.error",
                (agency_id, stamp(when), None if error else stamp(when), error),
            )

    def polls(self) -> dict[str, dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM polls").fetchall()
        return {r["agency_id"]: dict(r) for r in rows}

    def report(self, video_id: str, reason: str, note: str, when: datetime) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO reports (video_id, reason, note, sent_at) VALUES (?, ?, ?, ?)", (video_id, reason, note, stamp(when))
            )

    def reports_since(self, when: datetime) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM reports WHERE sent_at > ?", (stamp(when),)).fetchone()[0]

    def follow(self, endpoint: str, key: str, secret: str, about: str, when: datetime) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO followers VALUES (?, ?, ?, ?, ?) ON CONFLICT(endpoint, about) DO UPDATE"
                " SET key = excluded.key, secret = excluded.secret",
                (endpoint, key, secret, about, stamp(when)),
            )

    def unfollow(self, endpoint: str, about: str | None = None) -> None:
        """Without ``about``, the browser is forgotten altogether."""
        with self._lock, self._conn:
            self._conn.execute(
                "DELETE FROM followers WHERE endpoint = ? AND (? IS NULL OR about = ?)", (endpoint, about, about)
            )

    def followers(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute("SELECT * FROM followers ORDER BY endpoint, about")]

    def follow_count(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM followers").fetchone()[0]

    def followed(self, endpoint: str) -> list[str]:
        with self._lock:
            return [r["about"] for r in self._conn.execute("SELECT about FROM followers WHERE endpoint = ? ORDER BY about", (endpoint,))]

    def unannounced(self, video_ids: list[str]) -> set[str]:
        with self._lock:
            told = {r["video_id"] for r in self._conn.execute("SELECT video_id FROM announced")}
        return set(video_ids) - told

    def announce(self, video_ids: set[str]) -> None:
        with self._lock, self._conn:
            self._conn.executemany("INSERT OR IGNORE INTO announced VALUES (?)", [(v,) for v in video_ids])

    def setting(self, name: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
        return row["value"] if row else None

    def set_setting(self, name: str, value: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO settings VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value = excluded.value", (name, value)
            )

    def indexed(self) -> dict[str, str]:
        with self._lock:
            return {r["path"]: r["says"] for r in self._conn.execute("SELECT path, says FROM indexed")}

    def set_indexed(self, pages: dict[str, str | None]) -> None:
        """Keep what engines were told. None is for a page that is gone."""
        with self._lock, self._conn:
            self._conn.executemany("DELETE FROM indexed WHERE path = ?", [(path,) for path in pages])
            self._conn.executemany("INSERT INTO indexed VALUES (?, ?)", [(path, says) for path, says in pages.items() if says])

    def close(self) -> None:
        with self._lock:
            self._conn.close()
