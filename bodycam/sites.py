"""Readers for agencies whose release pages need their own parser.

Each reader takes a ``get`` function and the IDs already stored, and yields
releases newest first. Pages for releases already stored are not fetched again.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Iterator
from datetime import date, datetime, timezone
from urllib.parse import urljoin

from .classify import incident_date
from .models import FeedError, Upload, as_utc, watch_url, youtube_id

Get = Callable[[str], str]


_POLICE_CAMERA = re.compile(r"\bbody[\s-]*(?:worn|cam)|\bBWC|\bdash|\bin-car", re.I)


def text_of(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def _links(fragment: str) -> list[tuple[str, str]]:
    """(href, text) for every link in a piece of HTML."""
    return [
        (html.unescape(href), text_of(label))
        for href, label in re.findall(r'<a\b[^>]*?\bhref="([^"]+)"[^>]*>(.*?)</a>', fragment, re.S)
    ]


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


def _marker(name: str, link: str = "") -> Upload:
    """Never shown. The store remembers its ID, so the work is not repeated."""
    return Upload(name, "", "", link, datetime.now(timezone.utc), bodycam=False)


def _slug(url: str) -> str:
    return url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]


def _new_york_article(page: str) -> tuple[datetime | None, str, str]:
    """(release date, the sentence saying what happened, all text) of an announcement."""
    body = page[page.find("<h1"):].split("Social Media Contact")[0]
    when = re.search(r'<time datetime="([^"]+)"', body)
    released = as_utc(datetime.fromisoformat(when.group(1).replace("Z", "+00:00"))) if when else None
    paragraphs = [text_of(p) for p in re.findall(r"<p\b[^>]*>(.*?)</p>", body, re.S)]
    summary = next((p for p in paragraphs if re.search(r"\bdied\b|\bdeath\b", p)), "")
    return released, summary, text_of(body)


def new_york(url: str, get: Get, known: set[str]) -> Iterator[Upload]:
    """Attorney General's Office of Special Investigation.

    The case table has everything but is updated late, so the newest releases
    are read from the press release list first.
    """
    seen = set(known)
    news = get(urljoin(url, "/press-releases"))
    for href, headline in dict(_links(news)).items():
        name = re.search(r"Releases .*Footage .*Death of (.+)$", headline)
        if not name:
            continue
        link = urljoin(url, href)
        # The announcement is remembered too, so it is opened only once.
        if f"nyosi-news:{_slug(link)}" in seen:
            continue
        page = get(link)
        released, summary, text = _new_york_article(page)
        footage = next((h for h, _ in _links(page) if "/osi/footage/" in h), None)
        if not (released and footage):
            continue
        yield _marker(f"nyosi-news:{_slug(link)}", link)
        case = f"nyosi:{_slug(footage)}"
        if case in seen:
            continue
        seen.add(case)
        died = re.search(r"\bdied on ([A-Z][a-z]+ \d{1,2}, \d{4})", summary)
        yield Upload(
            id=case,
            title=f"Death of {name.group(1)}",
            description=summary,
            url=urljoin(url, footage),
            published=released,
            incident=incident_date(died.group(1), "", released) if died else None,
            bodycam=bool(_POLICE_CAMERA.search(text)),
        )

    rows = [r for r in re.findall(r"<tr\b.*?</tr>", get(url), re.S) if "/osi/footage/" in r]
    if not rows:
        raise FeedError("ag.ny.gov: no footage rows found; the page layout may have changed")
    for row in rows:
        links = [urljoin(url, href) for href, _ in _links(row)]
        footage = next((h for h in links if "/osi/footage/" in h), None)
        cells = [text_of(c) for c in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S)]
        if not footage or len(cells) < 4 or f"nyosi:{_slug(footage)}" in seen:
            continue
        name, happened, force, county = cells[:4]
        incident = incident_date(happened, "", datetime.now(timezone.utc))
        notice = next((h for h in links if re.search(r"releases-(?:footage|body)", h)), None)
        try:
            released, summary, text = _new_york_article(get(notice or footage))
        except FeedError:
            released, summary, text = None, "", ""  # The footage itself still counts.
        if not notice:
            released = None  # The footage page's own date is not a release date.
        if not (released or incident):
            continue
        yield Upload(
            id=f"nyosi:{_slug(footage)}",
            title=f"Death of {name}: {force}",
            description=f"{summary} {county} County.".strip(),
            url=footage,
            published=released or _midnight(incident),
            dated=released is not None,
            incident=incident,
            # Prison and transit cases are often fixed security cameras only.
            bodycam=not text or bool(_POLICE_CAMERA.search(text)),
        )


def dc_police(url: str, get: Get, known: set[str]) -> Iterator[Upload]:
    """Metropolitan Police Department: an index page linking to a page per year."""
    index = get(url)
    years = sorted(
        {
            (int(m.group(1)), urljoin(url, href))
            for href, label in _links(index)
            if (m := re.search(r"Community Briefing Videos (?:\d{4}-)?(\d{4})$", label))
        },
        reverse=True,
    )
    if not years:
        raise FeedError("mpdc.dc.gov: no yearly pages found; the page layout may have changed")
    pages = [href for _, href in (years[:2] if "dc-archive" in known else years)]
    pages += [urljoin(url, h) for h, _ in _links(index) if "outside-agency" in h]
    for page_url in dict.fromkeys(pages):
        page = get(page_url)
        body = page[page.find("field-name-body"):].split("<footer")[0]
        # A briefing starts at a heading and runs to the next one.
        for section in re.split(r"(?=<h[34]\b)", body)[1:]:
            heading, _, rest = re.sub(r"</h[34]>", "</h>", section, count=1).partition("</h>")
            kind = re.sub(r"^.*Community Briefing(?: Video)?:?\s*", "", text_of(heading)).strip()
            lines = html.unescape(re.sub(r"<[^>]+>", "\n", heading + "\n" + rest))
            where = re.search(r"([A-Z][a-z]+\s+\d{1,2},?\s+\d{4})\s*//\s*([^\n]+)", lines)
            urls = [html.unescape(u) for u in re.findall(r'(?:src|href)="([^"]+)"', section)]
            video = next((v for v in map(youtube_id, urls) if v), None)
            # Much of 2021 is on file-sharing sites instead of YouTube.
            shared = any(re.search(r"//(?:\w+\.)*(?:box|articulate)\.com/", u) for u in urls)
            if not where or not (video or shared):
                continue
            incident = incident_date(" ".join(where.group(1).split()), "", datetime.now(timezone.utc))
            if incident is None:
                continue
            if "//" in kind or not kind:
                kind = "Use of force by another agency"
            place = text_of(where.group(2))
            yield Upload(
                id=f"yt:{video}" if video else f"mpd:{incident}:{re.sub(r'[^a-z0-9]+', '-', place.lower())}",
                title=f"{kind}, {place}",
                description=" ".join(label for href, label in _links(section) if youtube_id(href)),
                url=page_url,
                published=_midnight(incident),
                youtube_id=video,
                dated=False,
                incident=incident,
                place=place,
            )
    yield _marker("dc-archive")


def _copa_id(log: str) -> str:
    # 2021-4309 is also written 2021-0004309. Logs before 2019 have no year: 1085331-2.
    if year := re.fullmatch(r"(\d{4})-(\d+)", log):
        log = f"{year.group(1)}-{int(year.group(2))}"
    return f"copa:{log}"


def _copa_title(title: str) -> str:
    title = re.sub(r"^COPA Releases .*?(?:From|Related To|Of)\s+(?:an?\s+)?", "", title, flags=re.I) or title
    if title.isupper():  # keep "S." and "75th", lower the rest
        title = re.sub(r"[A-Z][A-Z']+", lambda m: m.group().capitalize(), title)
        title = re.sub(r"(?<=\d)(St|Nd|Rd|Th)\b", lambda m: m.group().lower(), title)
    return title


def _copa_case(page: str) -> tuple[str, bool]:
    """(its text, whether it holds police camera video) for a case page."""
    text = text_of(re.sub(r"<script.*?</script>", " ", page[page.find("<h1"):], flags=re.S))
    text = text.split("Toggle Search")[0]
    # "Body-Worn Camera Violation" is a type of complaint, not a clip.
    clips = re.sub(r"Body[- ]Worn Camera Violation", "", text, flags=re.I)
    return text, bool(_POLICE_CAMERA.search(clips) or re.search(r"\bICC \d", clips))


def chicago_copa(url: str, get: Get, known: set[str]) -> Iterator[Upload]:
    """Civilian Office of Police Accountability.

    Press releases say where and what happened, but cover only some cases. The
    case portal has them all, so whatever is left is read from there.
    """
    seen = set(known)
    complete = True
    entries = re.findall(r"<loc>([^<]+)</loc>\s*<lastmod>([^<]+)", get(urljoin(url, "/press-sitemap.xml")))
    for link, _ in sorted(entries, key=lambda e: e[1], reverse=True):
        slug = _slug(link)
        if f"copa-press:{slug}" in seen or not re.search(
            r"(?<!to-)(?<!will-)releases?-.*(?:video|footage|materials|body)", slug
        ):
            continue
        try:
            page = get(link)
            page = page[page.find("<h1"):].split('class="download-docs"')[0]
            when = re.search(r'<time[^>]*published"[^>]*datetime="([^"]+)"', page)
            paragraphs = [text_of(p) for p in re.findall(r"<p\b[^>]*>(.*?)</p>", page, re.S)]
            text = " ".join(p for p in paragraphs if len(p) > 80)
            # Statements and policy news share these words but link to no case.
            case = re.search(r"chicagocopa\.org/(?:case/)?(\d{4}-\d+)", text)
            if when and case and _copa_id(case.group(1)) not in seen:
                case_url = f"https://www.chicagocopa.org/case/{case.group(1)}/"
                # Many posts say only "video". The case page labels each clip.
                bodycam = bool(_POLICE_CAMERA.search(text)) or _copa_case(get(case_url))[1]
                seen.add(_copa_id(case.group(1)))
                title = text_of(page.split("</h1>")[0])
                published = as_utc(datetime.fromisoformat(when.group(1)))
                # Court orders and extensions carry dates of their own.
                facts = " ".join(
                    x for x in re.split(r"(?<=[.])\s+(?=[A-Z])", text)
                    if not re.search(r"court order|extension|vacated", x, re.I)
                )
                near = re.search(r"\b(?:near|in)\s+(?:the\s+)?(.+)$", title, re.I)
                yield Upload(
                    id=_copa_id(case.group(1)),
                    title=_copa_title(title),
                    description=text,
                    url=case_url,
                    published=published,
                    incident=incident_date("", facts, published),
                    place=near.group(1) if near else None,
                    bodycam=bodycam,
                )
        except FeedError:
            complete = False
            continue
        yield _marker(f"copa-press:{slug}", link)

    first = get(url)
    last = max([int(n) for n in re.findall(r"sf_paged=(\d+)", first)], default=1)
    if "copa-archive" in known:
        last = min(last, 3)  # new cases are listed first
    found = False
    for number in range(1, last + 1):
        try:
            listing = first if number == 1 else get(f"{url}?sf_paged={number}")
        except FeedError:
            complete = False
            continue
        for row in re.findall(r"<tr\b.*?</tr>", listing, re.S):
            link = re.search(r'href="([^"]+/case/(\d[\d-]*)/?)"', row)
            cells = [text_of(c) for c in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S)]
            if not link or len(cells) < 4:
                continue
            found = True
            released = re.fullmatch(r"(\d\d)/(\d\d)/(\d{4})", cells[3])
            if not released or _copa_id(link.group(2)) in seen:
                continue
            try:
                text, bodycam = _copa_case(get(link.group(1)))
            except FeedError:
                complete = False
                continue
            month, day, year = map(int, released.groups())
            published = _midnight(date(year, month, day))
            kind = re.search(r"Incident Type\(s\):\s*(.+?)\s*-->", text)
            kinds = [k for k in (kind.group(1).split(", ") if kind else []) if "Camera" not in k]
            note = re.search(r"(This post includes .+?)\s*(?:Documents|$)", text)
            seen.add(_copa_id(link.group(2)))
            yield Upload(
                id=_copa_id(link.group(2)),
                title=f"{kinds[0] if kinds else 'Use of force'}, log {link.group(2)}",
                description=note.group(1) if note else "",
                url=link.group(1),
                published=published,
                incident=incident_date(cells[0], "", published),
                bodycam=bodycam,
            )
    if not found:
        raise FeedError("chicagocopa.org: no cases found; the page layout may have changed")
    if complete:
        yield _marker("copa-archive")


READERS = {"new_york": new_york, "dc_police": dc_police, "chicago_copa": chicago_copa}
