"""Read what each source has published.

YouTube playlists are read from their public pages, which YouTube's robots.txt
allows, unlike its RSS feeds. A page lists 100 videos and gives rough ages, not
dates. Older ones are in found.json. With a key, YouTube's Data API is used
instead: more videos, exact dates.
"""

from __future__ import annotations

import html
import json
import re
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree as ET

import httpx

from . import details
from .accounts import account
from .classify import incident_date
from .models import FeedError, Upload, as_utc, watch_url, youtube_id
from .pdf import as_html
from .recordings import Recording, behind, called, on_page
from .registry import Agency
from .sites import READERS, single_releases

YOUTUBE_API = "https://www.googleapis.com/youtube/v3"
YOUTUBE_PLAYLIST = "https://www.youtube.com/playlist"


def _iso(value: str) -> datetime:
    return as_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))


def _root(body: bytes) -> ET.Element:
    # Feeds never need a DTD; refusing one rules out entity expansion attacks.
    if b"<!DOCTYPE" in body[:2000].upper() or b"<!ENTITY" in body.upper():
        raise FeedError("source returned a web page or a DTD instead of a feed")
    try:
        return ET.fromstring(body)
    except ET.ParseError as exc:
        raise FeedError(f"source returned a malformed feed: {exc}") from exc


def parse_youtube_api(payload: dict) -> list[Upload]:
    uploads = []
    for item in payload.get("items", []):
        details, snippet = item.get("contentDetails", {}), item.get("snippet", {})
        vid = details.get("videoId")
        # Missing on private and deleted videos, which cannot be watched anyway.
        published = details.get("videoPublishedAt")
        if not (vid and published):
            continue
        uploads.append(
            Upload(
                id=f"yt:{vid}",
                title=snippet.get("title", "").strip(),
                description=snippet.get("description", "").strip(),
                url=watch_url(vid),
                published=_iso(published),
                youtube_id=vid,
            )
        )
    return uploads


_DATA = re.compile(r"\bytInitialData\s*=\s*")
_AGE = re.compile(r"(\d+)\s*(s|min|mo|m|h|d|w|y)[a-z]*\s+ago\b", re.I)
_UNIT = {"s": 1 / 86400, "m": 1 / 1440, "min": 1 / 1440, "h": 1 / 24, "d": 1, "w": 7, "mo": 30.4, "y": 365.25}


def _find(node, key: str) -> Iterator[dict]:
    """Every value stored under ``key``, however deep."""
    if isinstance(node, dict):
        if key in node:
            yield node[key]
        for value in node.values():
            yield from _find(value, key)
    elif isinstance(node, list):
        for value in node:
            yield from _find(value, key)


_LENGTH = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d\d)")
_COUNT = re.compile(r"([\d.,]+)\s*([KMB]?)(?:\s+views?)?", re.I)


def _seconds(badges: Iterator[dict]) -> int | None:
    """The length in a thumbnail's corner: "7:09" or "1:02:33"."""
    for badge in badges:
        if m := _LENGTH.fullmatch(str(badge.get("text", "")).strip()):
            return int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3])
    return None


def _views(texts: list[str]) -> int | None:
    """"2.8K" stands on its own among the texts under a title."""
    for text in texts:
        if m := _COUNT.fullmatch(text.strip()):
            return round(float(m[1].replace(",", "")) * {"": 1, "K": 1e3, "M": 1e6, "B": 1e9}[m[2].upper()])
    return None


def _youtube_data(body: str) -> dict:
    start = _DATA.search(body)
    if not start:
        raise FeedError("YouTube returned a page without a video list")
    return json.JSONDecoder().raw_decode(body, start.end())[0]


def videos_in(body: str) -> int | None:
    """How many videos a playlist has, by its own count."""
    texts = (t.get("content", "") for t in _find(_youtube_data(body).get("header"), "text") if isinstance(t, dict))
    return next((int(m[1].replace(",", "")) for t in texts if (m := re.fullmatch(r"([\d,]+) videos?", t.strip()))), None)


def parse_youtube_page(body: str, now: datetime) -> list[Upload]:
    """The videos on a public playlist page. It gives ages such as "2mo ago"."""
    data = _youtube_data(body)
    playlist = next(_find(data.get("metadata"), "playlistMetadataRenderer"), {}).get("title")
    uploads = []
    for item in _find(data, "lockupViewModel"):
        meta = next(_find(item, "lockupMetadataViewModel"), {})
        title = meta.get("title", {}).get("content", "").strip()
        texts = [t["content"] for t in _find(meta.get("metadata"), "text") if "content" in t]
        age = _AGE.search(" | ".join(texts))
        # Private and deleted videos have no age.
        if item.get("contentType") != "LOCKUP_CONTENT_TYPE_VIDEO" or not (title and age):
            continue
        vid, count, unit = item["contentId"], int(age.group(1)), _UNIT[age.group(2).lower()]
        # "1y ago" is anything from one year to two, so take the middle, but
        # never before the incident itself.
        off = 0 if unit <= 1 else unit / 2
        published = now - timedelta(days=count * unit + off)
        happened = incident_date(title, "", published, round(off))
        # Videos of one age keep the order the list has them in.
        published -= timedelta(seconds=len(uploads))
        if happened:
            published = max(published, datetime(happened.year, happened.month, happened.day, tzinfo=timezone.utc))
        uploads.append(
            Upload(
                f"yt:{vid}", title, "", watch_url(vid), published, vid, dated=unit <= 1, off=round(off), incident=happened,
                length=_seconds(_find(item, "thumbnailBadgeViewModel")), watched=_views(texts), playlist=playlist,
            )
        )
    return uploads


def parse_channel_search(body: str) -> dict[str, str] | None:
    """How the text under each video begins that a channel's own search page lists. None if the channel has no such page."""
    def words(node: dict | None) -> str:
        return "".join(run.get("text", "") for run in (node or {}).get("runs", [])) or (node or {}).get("simpleText", "")

    tabs = list(_find(_youtube_data(body), "expandableTabRenderer"))
    if not tabs:
        return None
    return {
        video["videoId"]: re.sub(r"\s*\.\.\.$", "\u2026", (words(video.get("descriptionSnippet")) or " ".join(words(s.get("snippetText")) for s in video.get("detailedMetadataSnippets", []))).strip())
        for tab in tabs if tab.get("selected") for video in _find(tab, "videoRenderer")
    }


def _strip_tags(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


def parse_rss(body: bytes) -> list[Upload]:
    uploads = []
    for item in _root(body).iter("item"):
        link = item.findtext("link", "").strip()
        when = item.findtext("pubDate", "").strip()
        if not (link.startswith(("https://", "http://")) and when):
            continue
        try:
            published = as_utc(parsedate_to_datetime(when))
        except ValueError:
            continue
        uploads.append(
            Upload(
                id=f"url:{link}",
                title=_strip_tags(item.findtext("title", "")),
                description=_strip_tags(item.findtext("description", "")),
                url=link,
                published=published,
            )
        )
    return uploads


class _VideoLinks(HTMLParser):
    """Collect (text, href) for links to a video, plus embedded players."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []
        self._recent: list[str] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("href"):
            self._href, self._text = attrs["href"], []
        elif tag == "iframe" and attrs.get("src"):
            label = attrs.get("title") or " ".join(self._recent[-3:])
            self.found.append((label, attrs["src"]))

    def handle_data(self, data):
        if data.strip():
            self._recent.append(data.strip())
            if self._href is not None:
                self._text.append(data.strip())

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.found.append((" ".join(self._text), self._href))
            self._href = None


def parse_page(body: bytes, base_url: str, now: datetime) -> list[Upload]:
    """Video links on a release page. These pages carry no machine dates."""
    parser = _VideoLinks()
    parser.feed(body.decode("utf-8", "replace"))
    uploads: dict[str, Upload] = {}
    for text, href in parser.found:
        url = urljoin(base_url, href)
        vid = youtube_id(url)
        is_vimeo = (urlparse(url).hostname or "").endswith("vimeo.com")
        if not (vid or is_vimeo):
            continue
        title = re.sub(r"\s+", " ", text).strip()
        if not title:
            continue
        key = f"yt:{vid}" if vid else f"url:{url}"
        happened = incident_date(title, "", now)
        published = (
            datetime(happened.year, happened.month, happened.day, tzinfo=timezone.utc)
            if happened
            else now
        )
        uploads.setdefault(
            key,
            Upload(key, title, "", watch_url(vid) if vid else url, published, vid, dated=False),
        )
    return list(uploads.values())


class Fetcher:
    def __init__(
        self,
        client: httpx.Client | None = None,
        youtube_key: str | None = None,
        api_pages: int = 20,
        pause: float = 1.0,
    ) -> None:
        self._client = client or httpx.Client(
            timeout=30,
            follow_redirects=True,
            headers={"User-Agent": "bodycam-map/0.1"},
        )
        self._key = youtube_key
        self._api_pages = api_pages
        self._pause = pause
        self._youtube_turn = threading.Lock()
        self._youtube_closed_until = 0.0
        self._empty_pages = 0
        self._pages_closed_until = 0.0
        self._search_closed_until = 0.0
        self._reread: dict[str, float] = {}

    def _get(self, url: str, params: dict | None = None, headers: dict | None = None, ok=(200,)):
        host = urlparse(url).hostname
        try:
            response = self._client.get(url, params=params, headers=headers)
        except httpx.HTTPError as exc:
            raise FeedError(f"could not reach {host}: {type(exc).__name__}") from exc
        if response.status_code not in ok:
            raise FeedError(f"{host} answered HTTP {response.status_code}")
        return response

    def _page(self, url: str) -> str:
        """A page's HTML. Some agencies release a case as a PDF with links in it."""
        answer = self._get(url)
        return as_html(answer.content) if answer.content[:5] == b"%PDF-" else answer.text

    def fetch(self, agency: Agency, known: set[str] = frozenset()) -> Iterator[Upload]:
        """Yield releases as they are read, so a late failure keeps the early ones."""
        entered = {u.id: u for u in single_releases(agency.id)}
        yield from entered.values()
        if agency.kind == "youtube":
            read = self._youtube_api if self._key else self._youtube_page
            for n, playlist in enumerate(agency.source.split()):
                # The first is where new videos turn up. The rest are mostly
                # finished incidents, so once a day is enough.
                if n and time.monotonic() < self._reread.get(playlist, 0):
                    continue
                # UU lists hold everything a channel posts. The others were
                # picked because they hold only incidents.
                picked = not playlist.startswith("UU")
                for upload in read(playlist, known):
                    if by_hand := entered.get(upload.id):  # says more than the channel does
                        yield replace(by_hand, length=upload.length, watched=upload.watched)
                    else:
                        yield replace(upload, curated=picked, playlist=upload.playlist if picked else None)
                self._reread[playlist] = time.monotonic() + 86400
        elif agency.kind == "rss":
            yield from parse_rss(self._get(agency.source).content)
        elif agency.kind == "page":
            body = self._get(agency.source).content
            yield from parse_page(body, agency.source, datetime.now(timezone.utc))
        elif agency.kind == "internet_archive" and time.monotonic() < self._reread.get(agency.source, 0):
            return  # Copies arrive slowly, so once a day is enough.
        else:
            yield from READERS[agency.kind](agency.source, self._page, known)
            if agency.kind == "internet_archive":
                self._reread[agency.source] = time.monotonic() + 86400

    def account(self, url: str) -> str:
        """What an agency's announcement says happened."""
        return account(url, self._page(url))

    def recordings(self, url: str, title: str = "") -> tuple[list[Recording], str]:
        """What a release page plays, and which of its YouTube playlists hold
        more than can be read: "PL123:358" has 358 videos."""
        page = self._page(url)
        if files := behind(url, page):
            page = self._page(files)
        found, playlists = on_page(url, page)
        lists = [(p, self._playlist(p)) for p in playlists]
        read = {p: parse_youtube_page(body, datetime.now(timezone.utc)) for p, body in lists}
        # Sacramento put another incident's playlist on one page.
        words = set(re.findall(r"[a-z]{4,}", title.lower())) - {"officer", "involved", "shooting", "block"}
        ours = {p for p, uploads in read.items() if words & set(re.findall(r"[a-z]{4,}", " ".join(u.title for u in uploads).lower()))}
        cut, have = [], {r.id for r in found}
        for p, body in lists:
            if ours and p not in ours:
                continue
            if (total := videos_in(body)) and total > max(100, len(read[p])):
                cut.append(f"{p}:{total}")
            for u in read[p]:
                recording = Recording(u.id, u.url, u.title, u.youtube_id, u.length, u.watched, u.published, u.dated)
                if u.id in have:  # Also on the page itself, where it has no name.
                    found = [recording if r.id == u.id else r for r in found]
                else:
                    have.add(u.id)
                    found.append(recording)
        named = (replace(r, label=self._title(r.youtube_id)) if r.youtube_id and not r.label else r for r in found)
        return [replace(r, label=called(url, page, r)) for r in named], " ".join(cut)

    def _ask_youtube(self) -> None:
        """Wait for a request's turn. None is made for a while once YouTube says no."""
        if time.monotonic() < self._youtube_closed_until:
            raise FeedError("waiting because YouTube turned down an earlier request")
        time.sleep(self._pause)

    def _title(self, video_id: str) -> str:
        """What YouTube calls a video that a page shows without a name."""
        with self._youtube_turn:
            self._ask_youtube()
            answer = self._get("https://www.youtube.com/oembed", {"url": watch_url(video_id), "format": "json"}, ok=(200, 400, 401, 403, 404))
        return answer.json().get("title", "") if answer.status_code == 200 else ""

    def _youtube_page(self, playlist: str, known: set[str]) -> list[Upload]:
        return parse_youtube_page(self._playlist(playlist), datetime.now(timezone.utc))

    def _playlist(self, playlist: str) -> str:
        # One page at a time with a pause between, and none for six hours once
        # YouTube says no.
        with self._youtube_turn:
            self._ask_youtube()
            response = self._get(YOUTUBE_PLAYLIST, {"list": playlist, "hl": "en"}, ok=(200, 403, 429))
            if response.status_code != 200 or response.url.host != "www.youtube.com":
                self._youtube_closed_until = time.monotonic() + 6 * 3600
                raise FeedError("YouTube turned the request down")
            # To a server that asks too much it can also send pages with nothing
            # on them. Three in a row are not three broken channels.
            self._empty_pages = 0 if _DATA.search(response.text) else self._empty_pages + 1
            if self._empty_pages >= 3:
                self._youtube_closed_until = time.monotonic() + 3000
                raise FeedError("YouTube sends empty pages, so it is left alone until the next hour")
        return response.text

    def player(self, video_id: str, site: str) -> dict:
        """How a video plays on ``site``. YouTube answers for a site, not in general."""
        with self._youtube_turn:
            self._ask_youtube()
            page = self._get(f"https://www.youtube.com/embed/{video_id}", {"hl": "en"}, {"Referer": site})
        plays, length = details.player(page.text)
        return {"plays": plays, "length": length}

    def post(self, video_id: str) -> tuple[str, datetime | None]:
        """What the agency wrote under a video, and when it was posted."""
        with self._youtube_turn:
            if time.monotonic() < self._pages_closed_until:
                raise FeedError("waiting because YouTube turned down an earlier request for a video's page")
            self._ask_youtube()
            page = self._get("https://www.youtube.com/watch", {"v": video_id, "hl": "en"}, ok=(200, 403, 429))
            said = details.post(page.text) if page.status_code == 200 and page.url.host == "www.youtube.com" else None
            if said is None:
                self._pages_closed_until = time.monotonic() + 86400
                raise FeedError("YouTube turned down a request for a video's page")
        return said

    def openings(self, channel: str, title: str) -> dict[str, str] | None:
        """How the texts begin under the video with this title and under those
        that a channel's search page lists with it. None if it has no such page."""
        with self._youtube_turn:
            if time.monotonic() < self._search_closed_until:
                raise FeedError("waiting because YouTube turned down an earlier search of a channel")
            self._ask_youtube()
            words = " ".join(re.findall(r"[\w']+", title))
            page = self._get(f"https://www.youtube.com/channel/{channel}/search", {"query": words, "hl": "en"}, ok=(200, 403, 404, 429))
            if page.status_code in (403, 429) or page.url.host != "www.youtube.com":
                self._search_closed_until = time.monotonic() + 86400
                raise FeedError("YouTube turned down a search of a channel")
        return parse_channel_search(page.text) if page.status_code == 200 else None

    def _youtube_api(self, playlist: str, known: set[str]) -> Iterator[Upload]:
        # A header keeps the key out of URLs, and so out of logs and errors.
        headers = {"X-Goog-Api-Key": self._key}
        params = {"part": "snippet,contentDetails", "playlistId": playlist, "maxResults": 50}
        for _ in range(self._api_pages):
            payload = self._get(f"{YOUTUBE_API}/playlistItems", params, headers).json()
            uploads = list(parse_youtube_api(payload))
            yield from uploads
            # All uploads (UU) come newest first, so one familiar page means the
            # rest is familiar too. Hand-made playlists can be in any order.
            if playlist.startswith("UU") and uploads and all(u.id in known for u in uploads):
                return
            token = payload.get("nextPageToken")
            if not token:
                return
            params["pageToken"] = token
