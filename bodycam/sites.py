"""Readers for agencies whose release pages need their own parser.

Each reader takes a ``get`` function and the IDs already stored, and yields
releases newest first. Pages for releases already stored are not fetched again.
"""

from __future__ import annotations

import html
import json
import re
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode, urljoin

from .accounts import account, has_account
from .classify import incident_date
from .evidence import BODY, says_so
from .models import FeedError, Upload, as_utc, watch_url, youtube_id
from .pdf import PAGE_ENDS
from .recordings import called, camera, on_page, said_of
from .story import sentences

Get = Callable[[str], str]


_POLICE_CAMERA = re.compile(r"\bbody[\s-]*(?:worn|cam)|\bBWC|\bdash|\bin-car", re.I)


def _worn(text: str, stated: Callable[[str], bool] = says_so) -> bool | None:
    """True for body camera footage, None for in-car only, False for neither."""
    return True if stated(text) else None if _POLICE_CAMERA.search(text) else False


def text_of(fragment: str) -> str:
    # Some editors leave zero-width spaces inside words: "F\u200batal".
    text = html.unescape(re.sub(r"<[^>]+>", " ", fragment)).replace("\u200b", "")
    return re.sub(r"\s+", " ", text).strip()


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
            bodycam=_worn(text),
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
            bodycam=_worn(text) if text else None,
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
        stated = says_so(text_of(body)) or None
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
                bodycam=stated,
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


def _copa_case(page: str) -> tuple[str, bool | None]:
    """(its text, whether it holds body camera video) for a case page."""
    text = text_of(re.sub(r"<script.*?</script>", " ", page[page.find("<h1"):], flags=re.S))
    text = text.split("Toggle Search")[0]
    # "Body-Worn Camera Violation" is a type of complaint, not a clip.
    clips = re.sub(r"Body[- ]Worn Camera Violation", "", text, flags=re.I)
    if re.search(r"\bICC \d", clips) and not BODY.search(clips):
        return text, None  # in-car camera only
    return text, _worn(clips, BODY.search)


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
                bodycam = says_so(text) or _copa_case(get(case_url))[1]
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


# Pages that list every incident at once. Each rule turns one item of the list
# into (date, title, place, link to the footage), or None when it has none. An
# item with several links gives a list.

Item = tuple[str, str, str | None, str] | tuple[str, str, str | None, str, str | None]


def _cells(row: str) -> list[str]:
    row = re.sub(r"</?sup\b[^>]*>", "", row)  # 46<sup>th</sup> Street
    return [text_of(c) for c in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S)]


def _videos(fragment: str, label: str = "") -> list[str]:
    """The YouTube links, or those whose text matches ``label``."""
    if not label:
        urls = [html.unescape(u) for u in re.findall(r"""(?:src|href)=["']([^"']+)""", fragment)]
    else:
        urls = [href for href, text in _links(fragment) if re.search(label, text, re.I)]
    return [u for u in urls if youtube_id(u)]


def _video(fragment: str) -> str | None:
    return next(iter(_videos(fragment)), None)


def _announcement(row: str) -> str | None:
    """The first link to a page that says what happened."""
    return next((href for href, _ in _links(row) if href.startswith("/") or has_account(href)), None)


def _maryland(row: str) -> Item | None:
    cells, video = _cells(row), _video(row)
    if len(cells) < 6 or not video or "footage" not in cells[5].lower():
        return None
    day, county, agency, kind, name = cells[:5]
    county, agency = (re.sub(r"\b(George|Anne|Mary|Sheriff)s\b", r"\1's", text) for text in (county.removesuffix(" City"), agency))
    kind = re.sub(r"\bcollison\b", "collision", kind.removesuffix(" Update"), flags=re.I)
    people = [one for part in re.split(r"[, ]+\d{1,3}\b", name) if (one := part.strip(" ,"))]  # "Pat Doe, 45 Jo Doe, 48"
    who = "" if not people or re.search(r"not yet|withheld", name, re.I) else f" of {' and '.join(people)}"
    return day, f"{kind}{who}: {agency}", county, video, _announcement(row)


_LAPD_TYPES = {"OIS": "Officer-involved shooting", "ICD": "In-custody death", "MCIT": "Traffic collision",
               "LERI": "Injury during an arrest", "CUOF": "Use of force"}


def _los_angeles(row: str) -> Item | None:
    cells, video = _cells(row), _video(row)
    if len(cells) < 6 or not video:
        return None
    code = re.sub(r"[^A-Z]", "", cells[2].split("/")[0].upper())
    return cells[1], f"{_LAPD_TYPES.get(code, 'Critical incident')}, {cells[4]}", cells[4], video, _announcement(row)


def _san_diego(row: str) -> Item | None:
    cells, video = _cells(row), _video(row)
    return (cells[0], f"Critical incident, {cells[2]}", cells[2], video) if video and len(cells) > 2 else None


def _san_jose(row: str) -> Item | None:
    cells, video = _cells(row), _video(row)
    return (cells[1], f"Critical incident, case {cells[2]}", None, video) if video and len(cells) > 2 else None


def _jacksonville(row: str) -> Item | None:
    cells = _cells(row)
    video = _video(row) or next((h for h, t in _links(row.replace("'", '"')) if "Briefing" in t), None)
    if not video or len(cells) < 4:
        return None
    place = re.sub(r"\s*Jacksonville, Florida$", "", cells[3])
    return cells[0], f"{cells[2]}, {place}", place, video


def _las_vegas(part: str) -> list[Item]:
    # The "initial briefing" is a statement at the scene. The later one shows the footage.
    # Some links are cut in two: "Media Briefin", "g".
    videos = _videos(part, r"media briefin|body")
    found = re.match(r"([A-Z][a-z]+ \d+, \d{4})\s*[-\u2013]\s*(.+?)(?:, (?:North )?Las Vegas\b|, NV\b|\s*[-\u2013]\s*LLV)", text_of(part))
    return [(found[1], f"Use of deadly force, {found[2]}", found[2], v) for v in videos] if found else []


def _bakersfield(part: str) -> Item | None:
    video = _video(part)
    found = re.match(r"([A-Z][a-z]+ \d+, \d{4}):\s*(.+)", text_of(part.split("</a>")[0]))
    return (found[1], found[2], None, video) if found and video else None


def _mesa(part: str) -> Item | None:
    video, name = _video(part), re.search(r'\btitle="([^"]+)"', part)
    found = name and re.search(r"[A-Z][a-z]+ \d+, \d{4}", name[1])
    if not found or not video:
        return None
    place = html.unescape(name[1].replace(found[0], "")).strip(" -")
    return found[0], f"Critical incident, {place}", place, video


def _anchorage(part: str) -> list[Item]:
    found = re.search(r"-\s+([A-Z][a-z]+ \d+, \d{4})", text_of(part))
    return [(found[1], "Officer-involved shooting", None, v) for v in _videos(part)] if found else []


def _denver(part: str) -> list[Item]:
    """Most incidents have one folder, and some one more with the briefing."""
    found = re.match(r"([\d/]+)\s*[-\u2013]\s*(.+?)\s+[-\u2013]\s+(.+)", text_of(re.split(r"</(?:h\d|p)>", part)[0]))
    folders = [(h, t) for h, t in _links(part) if h.startswith("https://drive.google.com/") and re.search(r"Video|BWC|Footage", t)]
    return [(found[1], f"{found[3]}{' briefing' if 'Briefing' in t else ''}, {found[2]}", found[2], h) for h, t in folders] if found else []


def _glendale(part: str) -> Item | None:
    link = re.search(r'href="([^"]+/(\d\d)(\d\d)(\d{4})-Critical-Incident-Briefing)"', part)
    if not link:
        return None
    where = re.search(r"\bnear (?:the )?(?:intersection of )?(.+?)\.(?:\s|$)", text_of(part))
    place = where[1] if where else None
    return f"{link[2]}/{link[3]}/{link[4]}", f"Critical incident{f', {place}' if place else ''}", place, link[1]


def _colorado_springs(part: str) -> Item | None:
    link = re.search(r'href="([^"]*/significant-event-briefing[^"]*)"', part)
    found = re.match(r"Significant Event Briefing(?: Video)?: ([^,]+?)(?:,| on) ([A-Z][a-z]+ \d+)(?:st|nd|rd|th)?, (\d{4})", text_of(part))
    return (f"{found[2]}, {found[3]}", found[1], None, link[1]) if link and found else None


def _minneapolis(part: str) -> Item | None:
    link = re.search(r'href="([^"]+/critical-incidents/\w[^"]*)"', part)
    found = re.match(r"([A-Z][a-z]+ \d+, \d{4})\s*-?\s*(.+)", text_of(part.split("</a>")[0]))
    return (found[1], found[2], None, link[1]) if link and found else None


def _vancouver(row: str) -> Item | None:
    cells, video = _cells(row), _video(row)
    if not video or len(cells) < 2:
        return None
    place = cells[1].replace(" Block ", " block ")
    return cells[0], f"Critical incident, {place}", place, video


def _sacramento(part: str) -> Item | None:
    link = re.search(r'href="([^"]+/officer-involved-shootings/[^"]+)"', part)
    found = re.match(r"(\d{4}-\d\d-\d\d):\s*(.+)", text_of(part.split("</a>")[0]))
    return (found[1], f"Officer-involved shooting, {found[2]}", found[2], link[1]) if link and found else None


def _tempe(part: str) -> Item | None:
    link = re.search(r'href="([^"]+/News/News/[^"]+)"', part)
    found = re.match(r"Critical Incident Briefing ([\d/]+)\s+(.+?)\s+\d+/\d+/\d{4}", text_of(part))
    return (found[1], f"Critical incident, {found[2]}", found[2], link[1]) if link and found else None


def _springfield(part: str) -> Item | None:
    heading = text_of(re.split(r"</h[1-6]>", part)[0])
    video = _vimeo(part)
    title = re.sub(r"\s*[-\u2013]?\s*(?:from )?\d\d/\d\d/\d{4}$|^[A-Z][a-z]+ \d+(?:st|nd|rd|th)?,? \d{4}\s*", "", heading)
    title = title.replace("Juvenille", "Juvenile")
    return (heading, title, None, video) if video and _when(heading) else None


def _boulder(part: str) -> Item | None:
    heading, video = text_of(part.split("</h3>")[0]), _vimeo(part)
    found = re.match(r"Critical Incident: ([A-Z][a-z]+ \d+, \d{4}), (.+)", heading)
    return (found[1], f"Critical incident, {found[2]}", None, video) if found and video else None


def _orlando(part: str) -> Item | None:
    day, clips = _when(text_of(part.split("</strong>")[0])), part.count(".box.com/s/")
    return (day.isoformat(), f"2020 demonstrations, {clips} recordings", None, f"#{day}") if day and clips else None


def _vimeo(fragment: str) -> str | None:
    """The first Vimeo video, as a link a person can open."""
    found = re.search(r"vimeo\.com/(?:video/)?(\d+)(?:(?:/|\?h=)([0-9a-f]{8,}))?", fragment)
    return f"https://vimeo.com/{found[1]}" + (f"/{found[2]}" if found[2] else "") if found else None


_ROW = r"(?=<tr\b)"
_LISTS: dict[str, tuple[str, Callable[[str], Item | list[Item] | None]]] = {
    "maryland_ag": (_ROW, _maryland),
    "los_angeles": (_ROW, _los_angeles),
    "san_diego": (_ROW, _san_diego),
    "san_jose": (_ROW, _san_jose),
    "jacksonville": (_ROW, _jacksonville),
    "las_vegas": (r"(?=<h3\b)", _las_vegas),
    "bakersfield": (r"(?=<li\b)", _bakersfield),
    "mesa": (r"(?=<iframe\b)", _mesa),
    "anchorage": (r"(?=<article\b)", _anchorage),
    "denver": (r"(?<![\d/])(?=\d{1,2}/\d{1,2}/\d{4}\s*(?:&nbsp;|\s)*(?:[-\u2013]|&ndash;))", _denver),
    "glendale": (r"(?=<article\b)", _glendale),
    "colorado_springs": (r"(?=<h[2-4]\b)", _colorado_springs),
    "minneapolis": (r"(?=<a\b)", _minneapolis),
    "sacramento": (r"(?=<a\b)", _sacramento),
    "vancouver": (_ROW, _vancouver),
    "tempe": (r"(?=<a\b)", _tempe),
    "springfield": (r"(?=<h[1-6]\b[^>]*>(?:(?!</h\d).)*\d{4})", _springfield),
    "boulder": (r"(?=<h3\b)", _boulder),
    "orlando": (r"(?=<strong>[A-Z][a-z]+ \d+, \d{4}</strong>)", _orlando),
}


# Some lists link to a page per incident, and not every page has footage.
def _embedded(page: str) -> str | None:
    urls = [html.unescape(u) for u in re.findall(r"""(?:src|href)=["']([^"']+)""", page)]
    return next((v for v in map(youtube_id, urls) if v), None)


# Lists whose items link to a page of their own. Each rule reads that page and
# gives (what Upload.bodycam should say, its YouTube video).
_DETAILS: dict[str, Callable[[str], tuple[bool | None, str | None]]] = {
    # Some pages hold documents only. The others can hold a video from every officer.
    "minneapolis": lambda page: (_worn(text_of(page), BODY.search) if _embedded(page) else False, None),
    "sacramento": lambda page: (_worn(text_of(page), BODY.search), None),
    "tempe": lambda page: (None, _embedded(page)),
    "glendale": lambda page: (None, _embedded(page)),
}

# The whole page is body camera footage, and says so once.
_ALL_WORN = {"orlando", "boulder"}


def _when(text: str) -> date | None:
    if re.fullmatch(r"\d{4}-\d\d-\d\d", text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None
    return incident_date(text, "", datetime.now(timezone.utc))


def _list_reader(name: str) -> Callable[[str, Get, set[str]], Iterator[Upload]]:
    split, rule = _LISTS[name]
    details = _DETAILS.get(name)

    def read(url: str, get: Get, known: set[str]) -> Iterator[Upload]:
        found, seen = False, set()
        for page_url in url.split():
            page = re.sub(r"<(script|style)\b.*?</\1>", "", get(page_url), flags=re.S)
            items = [(part, rule(part)) for part in re.split(split, page)[1:]]
            for part, item in [(part, x) for part, some in items for x in (some if isinstance(some, list) else [some])]:
                incident = _when(item[0]) if item else None
                if not item or not incident:
                    continue
                found = True
                _, title, place, link, *more = item
                video = youtube_id(link)
                link = urljoin(page_url, link)
                told = urljoin(page_url, more[0]) if more and more[0] else link
                key = f"yt:{video}" if video else f"link:{link}"
                # A known item is listed again, because lists get corrected and
                # names are added. Its own page is not read again.
                if key in seen or key in known and details and not video:
                    continue
                seen.add(key)
                bodycam = name in _ALL_WORN or says_so(text_of(part)) or None
                embedded = video
                if details and not video:
                    try:
                        bodycam, embedded = details(get(link))
                    except FeedError:
                        continue  # tried again at the next check
                yield Upload(
                    id=key,
                    title=title,
                    description="",
                    url=page_url if video else link,
                    published=_midnight(incident),
                    youtube_id=embedded,
                    dated=False,  # These lists give the incident's date, not the release's.
                    incident=incident,
                    place=place,
                    bodycam=bodycam,
                    told=told if has_account(told) else None,
                )
        if not found:
            raise FeedError("no footage found on the page; its layout may have changed")

    return read


def customs(source: str, get: Get, known: set[str]) -> Iterator[Upload]:
    """Customs and Border Protection: one table for the whole country.

    ``#TX`` after the address takes that state's rows, and ``#-TX,AZ`` takes
    everything but those.
    """
    url, _, states = source.partition("#")
    listed = set(states.lstrip("-").split(","))
    rows = 0
    for row in re.findall(r"<tr\b.*?</tr>", get(url), re.S):
        cells = [text_of(c) for c in re.findall(r"<t[hd]\b[^>]*>(.*?)</t[hd]>", row, re.S)]
        video = re.search(r"dvidshub\.net/video/(?:embed/)?(\d+)", row)
        incident = _when(cells[0]) if cells else None
        if len(cells) < 3 or not (video and incident):
            continue
        rows += 1
        place = cells[1]
        if (place[-2:] in listed) == states.startswith("-") or f"dvids:{video[1]}" in known:
            continue
        # Older rows link to a headline. Newer ones hold a standard paragraph.
        title = "Use of force" if len(cells[2]) > 200 else cells[2]
        yield Upload(
            id=f"dvids:{video[1]}",
            title=f"{title}, {place}",
            description=f"Recorded in {place}." + (f" {cells[2]}" if len(cells[2]) > 200 else ""),
            url=f"https://www.dvidshub.net/video/{video[1]}",
            published=_midnight(incident),
            dated=False,
            incident=incident,
            bodycam=True,  # The page is titled "Body-Worn Camera Video Releases".
        )
    if not rows:
        raise FeedError("cbp.gov: no videos found; the page layout may have changed")


_ARCHIVE_WORDS = (
    "bodycam", "body cam", "body camera", "body worn", "dashcam", "dash cam", "critical incident",
    "officer involved", "use of force", "in custody",
)


def internet_archive(collection: str, get: Get, known: set[str]) -> Iterator[Upload]:
    """The Internet Archive's copy of a city's own video channel.

    It goes back further than the channel's page, which lists 100 videos.
    """
    words = " OR ".join(f'"{w}"' for w in _ARCHIVE_WORDS)
    fields = ("identifier", "title", "description", "date", "youtube-id")
    query = [("q", f"collection:{collection} AND mediatype:movies AND title:({words})"), ("rows", "500"),
             ("sort[]", "date desc"), ("output", "json"), *(("fl[]", f) for f in fields)]
    for item in json.loads(get(f"https://archive.org/advancedsearch.php?{urlencode(query)}"))["response"]["docs"]:
        first = {k: v[0] if isinstance(v, list) else v for k, v in item.items()}
        video = first.get("youtube-id")
        if not (first.get("title") and first.get("date")):
            continue
        yield Upload(
            id=f"yt:{video}" if video else f"archive:{first['identifier']}",
            title=first["title"].strip(),
            description=text_of(first.get("description", "")),
            url=f"https://archive.org/details/{first['identifier']}",
            published=as_utc(datetime.fromisoformat(first["date"].replace("Z", "+00:00"))),
            youtube_id=video,
        )


@lru_cache(maxsize=1)
def _single_releases() -> dict[str, list[dict]]:
    return json.loads(Path(__file__).with_name("single_releases.json").read_text())


@lru_cache(maxsize=1)
def kept_by_hand() -> dict[str, bool | None]:
    """ID of every release listed by hand, and whether its source says that it is
    body camera footage. The titles of these releases are ours."""
    return {u.id: u.bodycam for agency_id in _single_releases() for u in single_releases(agency_id)}


def single_releases(agency_id: str) -> Iterator[Upload]:
    """Releases an agency put on a page of their own, listed by hand."""
    for row in _single_releases().get(agency_id, []):
        incident = date.fromisoformat(row["incident"]) if row.get("incident") else None
        released = date.fromisoformat(row["released"]) if row.get("released") else None
        video = youtube_id(row.get("video", ""))
        yield Upload(
            id=f"yt:{video}" if video else f"link:{row['url']}",
            title=row["title"],
            description=row.get("description", ""),
            url=row["url"],
            published=_midnight(released or incident),
            youtube_id=video,
            dated=released is not None,
            incident=incident,
            place=row.get("place"),
            curated=True,
            bodycam=row.get("bodycam", True),  # null where the page does not say
        )


def _without_news(page: str) -> str:
    """One piece of San Francisco's news without the list of others beside it.
    What was said at a town hall can stand below that list."""
    body = page[max(0, page.find("<main")) :].split("</main")[0]
    beside = body.find("Featured News")
    return body if beside < 0 else body[:beside] + body[body.rfind("</article>") :]


_TOWN_HALL = re.compile(
    r"\bvirtual town hall (?:for|on) (?:the )?(\w+\.? \d{1,2}\w*(?:,? \d{4})?),? officer-involved (\w+)(?: fatality)?"
    r"((?: (?:in|on|at|near) .*?)?)\s*(?:#?\d\d-\d\S*)?$", re.I
)


def san_francisco(url: str, get: Get, known: set[str]) -> Iterator[Upload]:
    """Within ten days of a shooting the police hold a town hall, play what the
    cameras recorded and publish the raw video. Their news has only recent ones."""
    articles = re.findall(r"<article\b(?:(?!<article\b).)*?</article>", get(url), re.S)  # the list is itself in one
    news = [(next(((urljoin(url, h), t) for h, t in _links(a) if "/news/" in h), None), re.search(r'<time datetime="([^"]+)"', a)) for a in articles]
    if not any(link and when for link, when in news):
        raise FeedError("sanfranciscopolice.org: no news found; the page layout may have changed")
    for link, when in news:
        held = link and when and _TOWN_HALL.search(link[1])
        if not held or f"link:{link[0]}" in known:
            continue
        released = _midnight(datetime.fromisoformat(when[1]).date())
        body = _without_news(get(link[0]))
        # What was shown is told in the remarks, often a page of their own.
        said = [body, *(get(urljoin(url, h)) for h, name in _links(body) if "remarks" in f"{h} {name}".lower() and "/news/" not in h)]
        yield Upload(
            id=f"link:{link[0]}",
            title=f"Officer-involved {held[2].lower()}{held[3]}",
            description=account(link[0], body),
            url=link[0],
            published=released,
            incident=incident_date(held[1], "", released),
            bodycam=any(says_so(text_of(t)) for t in said) or None,
        )


_DEPICTS = re.compile(r"\bdepicting the ([a-z][\w -]*?) that occurred (.{10,160}?\b20\d\d\b(?:,? in [A-Z][\w ]+)?)")


def orange_county(url: str, get: Get, known: set[str]) -> Iterator[Upload]:
    """The sheriff's videos of critical incidents are unlisted on YouTube. Only
    the news release has the address. The news has only recent ones."""
    cards = re.findall(r'<a href="([^"]+)" class="card-bordered-link">(.*?)</a>', get(url), re.S)
    if not cards:
        raise FeedError("ocsheriff.gov: no news found; the page layout may have changed")
    for link, card in cards:
        link, when = urljoin(url, link), re.search(r'<time datetime="([^"]+)"', card)
        name = f"ocsd-news:{_slug(link)}"
        if name in known or not when or "critical incident video" not in text_of(card).lower():
            continue
        page = get(link)
        video, told = _embedded(page[max(0, page.find("<main")) :]), _DEPICTS.search(text_of(page))
        if not video or not told:
            continue
        released = _midnight(datetime.fromisoformat(when[1]).date())
        town = re.search(r"\bcity of ([A-Z][a-z]+(?: [A-Z][a-z]+)*)", told[2]) or re.search(r"\bin ([A-Z][a-z]+(?: [A-Z][a-z]+)*)", told[2])
        yield Upload(
            id=f"yt:{video}",
            title=f"{told[1][0].upper()}{told[1][1:]}{f' in {town[1]}' if town else ''}",
            description="",
            url=link,
            published=released,
            youtube_id=video,
            incident=incident_date(told[2], "", released),
            place=town and town[1],
        )
        yield _marker(name, link)


# The list has pending cases as "October 16, 2026 - Bristol - Bristol Police
# Department - Investigation by ...", completed ones by the title of the report.
_PENDING = re.compile(r"([A-Z][a-z]+ \d{1,2}, 20\d\d) - (.+?) - (?:(.+?) - )?Investigation by\b")
_NAME = r"[A-Z][a-z]+(?: (?!Police)[A-Z][a-z]+)*"
_CT_TOWN = [re.compile(pattern) for pattern in (
    rf"\bin (?:the Town of )?({_NAME})(?= on [A-Z])", r"\bat the ([A-Z][a-z]+)/", rf"\bin ({_NAME})(?=,|$| -)", rf"\bthe ({_NAME}) Police Department",
)]
_CT_AT = re.compile(rf", ({_NAME}),? (?:Connecticut|CT)\b|\bin ({_NAME})\b")  # "at 197 Gifford Lane, Bozrah, Connecticut"
_CT_FORCE = re.compile(rf"\b((?!United |Connecticut ){_NAME}(?: and {_NAME})?) Police Departments?\b")
_SHOTS = re.compile(r"\b(?:fired|shot|shoots?|gunfire|discharg\w+ (?:from )?(?:his|her|their|its|a|an|one|two|three|four|five|six|seven|eight|nine|ten|\w+ rounds?|\w+ shots?)\b)")
_ACCOUNT_STARTS = re.compile(
    r"\bAccording to our preliminary investigation,|\bfollowing facts have been preliminarily determined:|\bBased (?:up)?on (?:my|our) preliminary investigation,"
    r"|(?=\bThe Office of (?:the )?Inspector General(?: \(OIG\))?,? (?:is|are|together|has|was)\b)"
)
_ACCOUNT_ENDS = re.compile(r"\n\s*[A-Z][A-Z ]{8,}\n|M\.E\. CASE NUMBER|\bOur investigation (?:is ongoing|remains)|\bA copy of the OCME")
_TO_VIEW = re.compile(r"\[[^\]]*(?:\bclick\b|\bWARNING\b|\bscreen ?shots?\b)[^\]]*\]|\bTo (?:view|see|watch|hear|listen)\b[^.]*?\bclick\s+here\b\.?", re.I)


def _account(page: str) -> str:
    """What happened, in the words of one of the inspector general's reports."""
    text, note = html.unescape(re.sub(r"<[^>]+>", "", page)), 1
    sheets = []
    for sheet in text.split(PAGE_ENDS):
        sheet = re.sub(r"^\s*(?:[A-Z][a-z]+ \d{1,2}, 20\d\d\s*\n\s*Page \d+|\d{1,3})\s*\n|\n\s*\d{1,3}\s*$", "\n", sheet)
        # "Officer Magnano1" points to a line "1 Magnano is a white male" at the foot
        # of the page. Some files have the numbers on lines of their own.
        mark = (
            r"(?:(?<=[A-Za-z][A-Za-z.,;:)\"\u2019\u201d])|(?<=[.,][\"\u201d])|(?<=\d{{4}}[.,])|(?<=\(\d\))){0}(?=[\s.,;]|$)"
            r"|(?<=[A-Za-z)\u201d][.,;])\s+{0}\s+(?=[A-Za-z])|(?<=[A-Za-z])\s*\n\s*{0}\s*\n(?=[a-z])"
        )
        line = r"(?:^\s*|(?<=[.)\u201d]) ){}\s+(?=[A-Z\u201c\u00a7])"
        for n in range(note, note + 4):
            here = re.search(mark.format(n), sheet)
            if feet := here and list(re.compile(line.format(n), re.M).finditer(sheet, here.end())):
                sheet, notes = sheet[: feet[-1].start()], sheet[feet[-1].start() :]
                while re.search(line.format(n), notes, re.M):
                    sheet, n = re.sub(mark.format(n), lambda m: " " if m[0][0].isspace() else "", sheet, count=1), n + 1
                note = n
                break
        sheets.append(sheet)
    text = "\n".join(sheets)
    heads = [m.end() for m in re.finditer(r"\bINTRODUCTION\b", text)][:2]  # The first is in the table of contents.
    start = heads[-1] if heads else m.end() if (m := _ACCOUNT_STARTS.search(text)) else 0
    text = _TO_VIEW.sub(" ", text[start:])
    if end := _ACCOUNT_ENDS.search(text, 200):
        text = text[: end.start()]
    text = re.sub(r" (?=[,.;](?:\s|$))", "", " ".join(text.split()))
    return text[:1].upper() + text[1:]


def _use_of_force(account: str) -> str:
    return "Officer-involved shooting" if _SHOTS.search(account) else "Use of deadly force"


def _shortened(account: str) -> str:
    """Up to the end of a sentence."""
    if len(account) <= 2000:
        return account
    ends = [m.end() for m in re.finditer(r"(?<=[\w)][\w)])(?<!\b[A-Z][a-z])[.\u201d]+(?= [A-Z\u201c])", account[:2000])]
    return account[: ends[-1] if ends else 2000] + " \u2026"


def connecticut(url: str, get: Get, known: set[str]) -> Iterator[Upload]:
    """Inspector General: a report on every case in which police used deadly
    force or somebody died in custody. The recordings open from the reports,
    which are PDFs. The oldest ones are web pages and are not read."""
    page = get(url)
    rows = re.findall(r"<p\b[^>]*>(.*?)</p>", page[max(0, page.find('id="mainContent"')) :], re.S)
    failed, found = None, False
    for row in rows:
        words, link = text_of(row), next((urljoin(url, href) for href, _ in _links(row) if "/dcj/" in href), "")
        name = f"ct-report:{_slug(link)}"
        if name in known or not (".pdf" in link or "/press-releases/inspector-general/" in link):
            continue
        found, cover = True, ""
        try:
            if ".pdf" not in link:  # a page that has nothing but a link to the report
                cover = link
                link = next((h for h, _ in _links(get(cover)) if "/dcj/-/media/" in h and ".pdf" in h), "")
            link = link.split("?")[0]
            if link and f"link:{link}" not in known:
                yield _connecticut_case(words, link, get(link), get)
            if link and cover:
                yield _marker(name, cover)
        except FeedError as exc:
            failed = exc  # tried again at the next check
    if not found and not any(k.startswith("link:https://portal.ct.gov/") for k in known):
        raise FeedError("portal.ct.gov: no reports found; the page layout may have changed")
    if failed:
        raise failed


def _connecticut_case(words: str, link: str, report: str, get: Get) -> Upload:
    pending, account = _PENDING.match(words), _account(report)
    if pending:
        town, force = pending[2], pending[3] or ""
    else:
        town, force = next((m[1] for pattern in _CT_TOWN if (m := pattern.search(words))), ""), words
        if not town and (m := _CT_AT.search(account[:700])):
            town = m[1] or m[2]
    if forces := _CT_FORCE.findall(force):
        force = f"{' and '.join(dict.fromkeys(forces))} police"
    elif "State Police" in force:
        force = "State Police"
    elif "Marshals" in force:
        force = "U.S. Marshals Service"
    elif m := re.search(r"\bby the ([A-Z][\w ]+ (?:SWAT Team|Task Force))\b", force):
        force = m[1]
    elif "Correction" in (force or town):
        force = "Department of Correction"
    else:
        force = ""
    if re.search(r"\bcustody\b|\bCorrectional\b", words, re.I):
        what = "In-custody death"
    else:
        what = _use_of_force(account)
    today = datetime.now(timezone.utc)
    incident = incident_date(words, "", today) or incident_date("", account, today)
    made, named = re.search(r'<time datetime="([^"]+)"', report), re.match(r"(\d\d)(\d\d)(20\d\d)", _slug(link))
    released = _when(f"{named[3]}-{named[1]}-{named[2]}") if named else None
    released = released or (date.fromisoformat(made[1]) if made else None)
    if released and incident and released < incident:
        released = None
    account = _shortened(account)
    return Upload(
        id=f"link:{link}",
        title=f"{what}, {force}" if force else what,
        description=f"Preliminary report: {account}" if pending else account,
        url=link,
        published=_midnight(released or incident or today.date()),
        dated=released is not None,
        incident=incident,
        place=town if town and "Correction" not in f"{town} {force}" else None,
        bodycam=_shows_body_camera(link, report, get),
    )


def _shows_body_camera(link: str, report: str, get: Get) -> bool | None:
    """Whether one of a report's recordings is from a body camera, as the report
    says or else the recording's name. None if a name cannot be read."""
    recordings, remarks = on_page(link, report)[0], said_of(report)
    if any(BODY.search(remarks.get(r.id, "")) for r in recordings):
        return True
    unread = False
    for r in recordings:
        try:
            about = json.loads(get(f"https://www.youtube.com/oembed?format=json&url={r.url}")) if r.youtube_id else {}
        except (FeedError, ValueError):
            unread = True
            continue
        if camera(called(link, report, replace(r, label=about.get("title", ""))))[0] in ("body", "person"):
            return True
    return None if unread else False


def delaware(url: str, get: Get, known: set[str]) -> Iterator[Upload]:
    """Department of Justice: a report on every case in which police used deadly
    force, with the recordings at its end. Those before 2019 are PDFs without any."""
    rows = [(row, link) for row in re.findall(r"<tr\b.*?</tr>", get(url), re.S) for href, _ in _links(row) if "report-of-the-" in (link := urljoin(url, href))]
    if not rows:
        raise FeedError("attorneygeneral.delaware.gov: no reports found; the page layout may have changed")
    failed = None
    for row, link in rows:
        cells = [text_of(c) for c in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S)]
        if f"dedoj:{_slug(link)}" in known or len(cells) < 5 or not (incident := _when(cells[3])):
            continue
        try:
            report = get(link)
        except FeedError as exc:
            failed = exc  # tried again at the next check
            continue
        force = re.sub(r"^Delaware (?=State)| Department\b.*| Task Force$", "", cells[0])
        facts = re.search(r"<h\d[^>]*>(?:\s|<[^>]+>)*Facts\b.*?</h\d>(.*?)(?=<h\d\b)", report, re.S)
        # Footnotes, but not the "th" of "11th Street"
        account = text_of(re.sub(r"<sup\b[^>]*>\s*(?:<[^>]+>\s*)*\W?\d+\W?\s*(?:<[^>]+>\s*)*</sup>|</?sup\b[^>]*>|\[(?:\d+|[ivx]+)\]", "", facts[1])) if facts else ""
        released = re.search(r'"datePublished":"(\d{4}-\d\d-\d\d)', report)
        town = re.fullmatch(rf"({_NAME}) Police", force)
        yield Upload(
            id=f"dedoj:{_slug(link)}",
            title=f"{_use_of_force(account)}, {force if 'State' in force else force.replace(' Police', ' police')}",
            description=_shortened(account),
            url=link,
            published=_midnight(date.fromisoformat(released[1]) if released else incident),
            dated=released is not None,
            incident=incident,
            place=town[1] if town and not re.search(r"\b(?:County|State)$", town[1]) else None,
            bodycam=any(camera(r.label)[0] == "body" for r in on_page(link, report)[0]),
        )
    if failed:
        raise failed


_FACTS = re.compile(
    r"(?:(?:FACTUAL SUMMARY|Factual Summary|STATEMENT OF FACTS)[^\n]*|SUMMARY OF THE INVESTIGATION)\s*\n(.*?)(?=\n *(?:[A-Z][A-Z \u2019-]{9,}|(?:Body-Worn|Crime Scene|Legal|Conclusion)[\w -]{0,40})\n|\Z)", re.S
)
_ENDED = re.compile(r"[.!?][\"\u201d]?$")
_CAPTION = re.compile(
    r"(?:Aerial|Screenshot|Still (?:image|photo|frame)|(?:Photo(?:graph)?|Image|Map|Position|View)s? (?:of|from|showing|taken)|This (?:photo|image)|The (?:photo|image)s? (?:above|below))\b"
)


def _facts(letter: str, longest: int = 8000) -> str:
    """What happened, as a prosecutor's letter tells it, in paragraphs again: a PDF only
    has lines. Without page numbers, notes, and what stands under and in pictures."""
    # The press release in front is not counted.
    numbered = ((rf"\b(?:{n}|{n - 1})", page) for n, page in enumerate(letter.split(PAGE_ENDS), 1))
    if not (section := _FACTS.search("\n".join(re.sub(rf"^\s*{n}\s*\n|\s*{n}\s*$", "", page) for n, page in numbered))):
        return ""
    text = re.sub(r"(?<=[A-Za-z][.,]|[\w.,!?][\"\u201d\u2019])\d{1,2}(?=\s)", "", re.sub(r"(?m)^\d{1,2} Initials\b.*$", "", section[1]))
    lines = [line for raw in text.splitlines() if (line := text_of(raw))]
    wide = sorted(map(len, lines))[len(lines) * 4 // 5] if lines else 0
    told, paragraph = [], []
    for line in lines:
        paragraph.append(line)
        if len(line) < wide * (0.85 if _ENDED.search(line) else 0.6):
            told.append(" ".join(paragraph))
            paragraph = []
    told = [p for p in [*told, " ".join(paragraph)] if (len(p) > 40 or _ENDED.search(p)) and not (_CAPTION.match(p) and len(p) < 250)]
    told = [" ".join(s for s in sentences(p) if not _CAPTION.match(s)) for p in told]
    while len(told) > 1 and len("\n\n".join(told)) > longest:
        told[-2:] = [told[-2].removesuffix(" \u2026") + " \u2026"]
    return "\n\n".join(told)


def colorado_17th(url: str, get: Get, known: set[str]) -> Iterator[Upload]:
    """District Attorney for Adams and Broomfield counties: a letter on every police
    shooting. The press release in front of it links the body camera video, if
    there is any. The letters before 2021 are scans and link nothing."""
    letters = {urljoin(url, href): label for href, label in _links(get(url)) if re.search(r"/userfiles/.*\.pdf$", href, re.I) and "letter" in f"{href} {label}".lower()}
    if not letters:
        raise FeedError("da17colorado.gov: no letters found; the page layout may have changed")
    seen, failed = set(), None
    for link, label in letters.items():
        name, day = f"link:{link}", _when(label)
        if name in known or day and day.year < 2021:
            continue
        try:
            letter = get(link)
        except FeedError as exc:
            failed = exc  # tried again at the next check
            continue
        cover = re.search(r"Decision Letter:(.*?)#\s*#\s*#", letter, re.S)
        said = text_of(cover[1]) if cover else ""
        about = re.search(r"[^.]*\brelated to\b.*?\b20\d\d\b.*?\.(?=\s|$)(?: The incident involved .*?\.(?=\s))?", said)
        incident = _when(about[0]) if about else None
        # A letter is sometimes linked twice.
        if not incident or not BODY.search(said) or about[0] in seen:
            yield _marker(name, link)
            continue
        seen.add(about[0])
        where = re.search(rf"\bin (?:unincorporated )?({_NAME})|\b({_NAME}) Police\b", about[0])
        # The press release gave the wrong year once, and the letter behind it the right one.
        released = next((d for d in map(_when, re.findall(r"[A-Z][a-z]+ \d{1,2}, 20\d\d", letter)) if d and d > incident), None)
        yield Upload(
            id=name,
            title="Officer-involved shooting",
            description=_facts(letter) or about[0].strip(),
            url=link,
            published=_midnight(released or incident),
            youtube_id=next(filter(None, (youtube_id(href) for href, _ in _links(cover[1]))), None),
            dated=released is not None,
            incident=incident,
            place=next(filter(None, where.groups())) if where else None,
            bodycam=True,
        )
    if failed:
        raise failed


def illinois(url: str, get: Get, known: set[str]) -> Iterator[Upload]:
    """State Police: one video on every critical incident, its own and those it
    looks into for other forces. The page loads its two lists as data."""
    lists = [urljoin(url, html.unescape(address)) for address in re.findall(r'\bdata-api-url="([^"]+)"', get(url))]
    items = [item for address in lists for item in json.loads(get(address)).get("listItems", [])]
    # Everything released before this site existed carries the day it opened.
    together, found = Counter(item["date"] for item in items), False
    for item in items:
        town = re.match(r"\s*([A-Z][^,]*?)\s*,\s*IL\b", item["title"])
        incident, posted = _when(item["pageDate"]), _when(item["date"]) if together[item["date"]] < 5 else None
        if not town or not incident:
            continue
        found, town = True, " ".join(town[1].split())
        page = urljoin(url, re.sub(r"^/content/soi/ispvideos/en(?=/)", "", item["url"]))
        # "La Salle" is the county where the address of the page says so.
        if f"{town}county".replace(" ", "").lower() in re.sub(r"[^a-z]", "", _slug(page).lower()):
            town = f"{town} County"
        yield Upload(
            id=f"link:{page}",
            title=f"{town} critical incident",
            description="",
            url=page,
            published=_midnight(posted or incident),
            dated=posted is not None,
            incident=incident,
            place=town,
        )
    if not found:
        raise FeedError("ispvideos.illinois.gov: no videos found; the page layout may have changed")


def nothing_else(source: str, get: Get, known: set[str]) -> Iterator[Upload]:
    """For an agency whose releases are all in single_releases.json."""
    yield from ()


READERS = {
    "new_york": new_york,
    "dc_police": dc_police,
    "chicago_copa": chicago_copa,
    "customs": customs,
    "internet_archive": internet_archive,
    "san_francisco": san_francisco,
    "orange_county": orange_county,
    "connecticut": connecticut,
    "delaware": delaware,
    "colorado_17th": colorado_17th,
    "illinois": illinois,
    "single": nothing_else,
    **{name: _list_reader(name) for name in _LISTS},
}
