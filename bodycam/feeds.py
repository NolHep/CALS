"""Read what each source has published.

YouTube is read through its Data API, which needs a free key. Its RSS feeds
need none, but YouTube's robots.txt asks programs to stay off them.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree as ET

import httpx

from .classify import incident_date
from .models import FeedError, Upload, as_utc, watch_url, youtube_id
from .registry import Agency
from .sites import READERS

YOUTUBE_API = "https://www.googleapis.com/youtube/v3"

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
        api_pages: int = 4,
    ) -> None:
        self._client = client or httpx.Client(
            timeout=30,
            follow_redirects=True,
            headers={"User-Agent": "bodycam-map/0.1"},
        )
        self._key = youtube_key
        self._api_pages = api_pages
        self._uploads: dict[str, str] = {}

    def _get(self, url: str, params: dict | None = None, headers: dict | None = None):
        host = urlparse(url).hostname
        try:
            response = self._client.get(url, params=params, headers=headers)
        except httpx.HTTPError as exc:
            raise FeedError(f"could not reach {host}: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise FeedError(f"{host} answered HTTP {response.status_code}")
        return response

    def fetch(self, agency: Agency, known: set[str] = frozenset()) -> Iterator[Upload]:
        """Yield releases as they are read, so a late failure keeps the early ones."""
        if agency.kind == "youtube":
            yield from self._youtube(agency.source)
        elif agency.kind == "rss":
            yield from parse_rss(self._get(agency.source).content)
        elif agency.kind == "page":
            body = self._get(agency.source).content
            yield from parse_page(body, agency.source, datetime.now(timezone.utc))
        else:
            yield from READERS[agency.kind](agency.source, lambda u: self._get(u).text, known)

    def _youtube(self, handle: str) -> Iterator[Upload]:
        if not self._key:
            raise FeedError("needs a YouTube API key (YOUTUBE_API_KEY)")
        # A header keeps the key out of URLs, and so out of logs and errors.
        headers = {"X-Goog-Api-Key": self._key}
        if handle not in self._uploads:
            found = self._get(
                f"{YOUTUBE_API}/channels", {"part": "contentDetails", "forHandle": handle}, headers
            ).json().get("items")
            if not found:
                raise FeedError(f"YouTube has no channel {handle}")
            self._uploads[handle] = found[0]["contentDetails"]["relatedPlaylists"]["uploads"]
        params = {"part": "snippet,contentDetails", "playlistId": self._uploads[handle], "maxResults": 50}
        for _ in range(self._api_pages):
            payload = self._get(f"{YOUTUBE_API}/playlistItems", params, headers).json()
            yield from parse_youtube_api(payload)
            token = payload.get("nextPageToken")
            if not token:
                return
            params["pageToken"] = token
