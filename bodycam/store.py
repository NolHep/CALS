"""SQLite store of the footage found so far.

Sources list only their latest releases, so what has been seen is kept for good: the archive grows for as long as the poller runs.
"""

from __future__ import annotations

import json
import sqlite3
import threading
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
  topics TEXT NOT NULL,
  first_seen TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS videos_published ON videos (published DESC);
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
"""

_VIDEO = (
    "SELECT *, COALESCE((SELECT count FROM views WHERE video_id = videos.id), 0) AS views,"
    " COALESCE((SELECT proof FROM checks WHERE video_id = videos.id), '') AS proof FROM videos"
)
_PROVEN = "id IN (SELECT video_id FROM checks WHERE proof != '')"


def stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row(r: sqlite3.Row) -> dict:
    return {
        **dict(r),
        "topics": json.loads(r["topics"]),
        "dated": bool(r["dated"]),
        "located": bool(r["located"]),
    }


def _where(
    agency_ids: list[str] | None = None,
    city: str = "",
    text: str = "",
    topic: str = "",
    days: int | None = None,
    unproven: bool = False,
) -> tuple[str, list]:
    """``unproven`` also lets in releases nothing shows to be body camera footage."""
    where, args = ["1=1" if unproven else _PROVEN], []
    if agency_ids is not None:
        where.append(f"agency_id IN ({','.join('?' * len(agency_ids))})")
        args += agency_ids
    if city:
        where.append("city = ? COLLATE NOCASE")
        args.append(city)
    for word in text.split():
        escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append("(title || ' ' || description) LIKE ? ESCAPE '\\'")
        args.append(f"%{escaped}%")
    if topic:
        where.append("topics LIKE ?")
        args.append(f'%"{topic}"%')
    if days:
        where.append("published >= ?")
        args.append(stamp(datetime.now(timezone.utc) - timedelta(days=days)))
    return " AND ".join(where), args


class Store:
    def __init__(self, path: str) -> None:
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)

    def add(self, row: dict) -> bool:
        """Insert or refresh a video; True when it had not been seen before."""
        with self._lock, self._conn:
            known = self._conn.execute(
                "SELECT 1 FROM videos WHERE id = ?", (row["id"],)
            ).fetchone()
            # A page source re-estimates "published" on every poll, so the
            # first value is kept. Titles do get corrected after posting.
            self._conn.execute(
                "INSERT INTO videos (id, agency_id, title, description, url, youtube_id,"
                " published, dated, incident_date, place,"
                " city, lat, lon, located, topics, first_seen)"
                " VALUES (:id, :agency_id, :title, :description, :url, :youtube_id,"
                " :published, :dated, :incident_date, :place,"
                " :city, :lat, :lon, :located, :topics, :first_seen)"
                " ON CONFLICT(id) DO UPDATE SET title = excluded.title,"
                " description = excluded.description, topics = excluded.topics,"
                " incident_date = excluded.incident_date, place = excluded.place,"
                " city = excluded.city, lat = excluded.lat, lon = excluded.lon,"
                " located = excluded.located"
                # The same video can be on a release page and a channel. The
                # first source to list it keeps it.
                " WHERE videos.agency_id = excluded.agency_id",
                {**row, "topics": json.dumps(row["topics"])},
            )
        return known is None

    def known(self, agency_id: str) -> set[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id FROM videos WHERE agency_id = :a"
                " UNION SELECT id FROM skipped WHERE agency_id = :a",
                {"a": agency_id},
            )
            return {r["id"] for r in rows}

    def skip(self, agency_id: str, upload_id: str) -> None:
        """Remember a release that is not footage, so its page is read only once."""
        with self._lock, self._conn:
            self._conn.execute("INSERT OR IGNORE INTO skipped VALUES (?, ?)", (upload_id, agency_id))

    def drop(self, agency_id: str, upload_id: str) -> None:
        """Take out a release that turned out not to be footage."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM videos WHERE id = ?", (upload_id,))
            self._conn.execute("INSERT OR IGNORE INTO skipped VALUES (?, ?)", (upload_id, agency_id))

    def set_videos(self, videos: dict[str, str]) -> None:
        """Give releases that were stored without one the YouTube video on their page."""
        with self._lock, self._conn:
            self._conn.executemany(
                "UPDATE videos SET youtube_id = ? WHERE id = ? AND youtube_id IS NULL",
                [(video, upload_id) for upload_id, video in videos.items()],
            )

    def titles(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT id, agency_id, title, description FROM videos").fetchall()
        return [dict(r) for r in rows]

    def record_checks(self, proofs: dict[str, str], when: datetime) -> None:
        """Keep what each check found. Proof is never replaced by a lack of it."""
        with self._lock, self._conn:
            self._conn.executemany(
                "INSERT INTO checks VALUES (?, ?, ?) ON CONFLICT(video_id) DO UPDATE"
                " SET proof = excluded.proof, checked_at = excluded.checked_at WHERE checks.proof = ''",
                [(video_id, proof, stamp(when)) for video_id, proof in proofs.items()],
            )

    def unchecked(self, now: datetime) -> list[dict]:
        """Releases to look at, newest first. YouTube can take days to make its
        stills, so a new release without proof is looked at daily for a week."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, youtube_id FROM videos LEFT JOIN checks ON video_id = id"
                " WHERE proof IS NULL OR (proof = '' AND youtube_id IS NOT NULL AND published > ? AND checked_at < ?)"
                " ORDER BY published DESC, id",
                (stamp(now - timedelta(days=7)), stamp(now - timedelta(days=1))),
            ).fetchall()
        return [dict(r) for r in rows]

    def get(self, video_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(f"{_VIDEO} WHERE id = ?", (video_id,)).fetchone()
        return _row(row) if row else None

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

    def search(self, *, limit: int = 200, offset: int = 0, **filters) -> list[dict]:
        where, args = _where(**filters)
        with self._lock:
            rows = self._conn.execute(
                f"{_VIDEO} WHERE {where} ORDER BY published DESC, id LIMIT ? OFFSET ?",
                [*args, limit, offset],
            ).fetchall()
        return [_row(r) for r in rows]

    def count(self, **filters) -> int:
        where, args = _where(**filters)
        with self._lock:
            return self._conn.execute(f"SELECT COUNT(*) FROM videos WHERE {where}", args).fetchone()[0]

    def places(self, **filters) -> list[dict]:
        """How many matching releases there are at each point on the map."""
        where, args = _where(**filters)
        with self._lock:
            rows = self._conn.execute(
                "SELECT agency_id, city, lat, lon, located, COUNT(*) AS releases FROM videos"
                f" WHERE {where} GROUP BY lat, lon, city, located ORDER BY releases DESC",
                args,
            ).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
