"""The site's HTML. Every page works without script, except saving and following."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import lru_cache
from hashlib import sha256
from html import escape
from pathlib import Path
from urllib.parse import urlencode, urlparse

from cals.courts import STATE_NAMES

from .catalog import SORTS, Incident, Place, Publisher, _plain, miles, player
from .classify import TOPICS
from .evidence import PROOFS
from .models import is_file, poster
from .places import one_place
from .recordings import KINDS
from .sites import kept_by_hand
from .story import tidy

STATIC_DIR = Path(__file__).with_name("static")
PERIODS = {"": "Any date", "7": "Past week", "30": "Past month", "365": "Past year"}
REASONS = {
    "not-bodycam": "It is not body camera footage",
    "wrong": "The place, date or grouping is wrong",
    "broken": "The video does not play",
    "privacy": "It shows me or my family",
    "other": "Something else",
}


def _day(value: str) -> str:
    d = date.fromisoformat(value[:10])
    return f"{d:%b} {d.day}, {d.year}"


def released(v: dict, happened: str | None = None) -> str:
    """When a video came out, only as exactly as it is known."""
    if v["dated"]:
        return _day(v["published"])
    if v["published"][:10] == v["incident_date"]:
        return ""  # Its source gives the day of the incident and nothing else.
    age = datetime.fromisoformat(v["first_seen"]) - datetime.fromisoformat(v["published"])
    if age < timedelta(days=2) and not v["by_month"]:
        return _day(v["published"])
    d = date.fromisoformat(max(v["published"][:10], happened or ""))  # an estimate can lie before the day the video shows
    return f"{d:%b} {d.year}" if v["by_month"] or age < timedelta(days=330) else str(d.year)


def _when(i: Incident) -> str:
    out = released(i.release, i.happened)
    # Some agencies add recordings years later.
    known = [v["published"][:10] for v in i.videos if v["published"][:10] != v["incident_date"]]
    if known and (date.fromisoformat(max(known)) - date.fromisoformat(min(known))).days > 365:
        out = f"{min(known)[:4]} to {max(known)[:4]}"
    if not i.happened:
        return f"Released {out}" if out else ""
    happened = _day(i.happened)
    return f"Happened {happened}, released {out}" if out and out != happened else f"Happened {happened}"


def clock(seconds: int) -> str:
    minutes, s = divmod(seconds, 60)
    h, m = divmod(minutes, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def count(n: int, thing: str) -> str:
    return f"{n:,} {thing}{'' if n == 1 else 's'}"


def _all(i: Incident) -> str:
    """How many there are. Calls and radio traffic are no videos."""
    return count(len(i.videos), "recording" if any(v["camera"] == "audio" for v in i.videos) else "video")


def _long(i: Incident) -> str:
    if len(i.videos) == 1:
        return clock(i.length) if i.length else ""
    total = i.length if all(v["length"] for v in i.videos) else 0
    hours, minutes = total / 3600, round(total / 60)
    return _all(i) + (f", {hours:,.0f} hours" if hours >= 1.5 else f", {minutes} min" if minutes else "")


def _short(n: int) -> str:
    for size, letter in ((1_000_000, "M"), (1000, "K")):
        if n >= size:
            return f"{n / size:.1f}".removesuffix(".0") + letter if n < 10 * size else f"{n // size}{letter}"
    return str(n)


def _views(n: int) -> str:
    return f"{_short(n)} view{'' if n == 1 else 's'}" if n else ""


def _link(href: str, text: str, extra: str = "") -> str:
    # Sources are other people's data: anything but a web address stays text.
    if not href.startswith(("https://", "http://", "/", "#")):
        return escape(text)
    return f'<a href="{escape(href)}"{extra}>{escape(text)}</a>'


def _dots(*parts: str) -> str:
    return " \u00b7 ".join(p for p in parts if p)


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").removeprefix("www.")


def _page_of(i: Incident, v: dict) -> str:
    """The agency's own page with this video, which for a recording is not the
    address of its player."""
    page = next((p["url"] for p in i.papers if p["id"] == v["part_of"]), v["url"])
    return v["url"] if v["youtube_id"] else page


@lru_cache(maxsize=None)
def _static(name: str) -> str:
    """The file's address changes with its content, so no browser keeps an old one."""
    return f"/static/{name}?v={sha256((STATIC_DIR / name).read_bytes()).hexdigest()[:8]}"


def _script(name: str) -> str:
    return f'<script src="{_static(name)}" defer></script>'


@dataclass
class Head:
    """What search engines and link previews are told about a page."""

    site: str = ""  # https://example.org, without a slash
    path: str = ""
    about: str = ""
    image: str = ""
    index: bool = True
    feed: str = ""
    data: dict = field(default_factory=dict)


def _page(title: str, body: str, head: Head | None = None, kind: str = "", scripts: tuple[str, ...] = ()) -> str:
    head = head or Head(index=False)
    full = title if title == "Bodycam Map" else f"{title} \u2013 Bodycam Map"
    tags = [f"<title>{escape(full)}</title>"]
    if head.about:
        tags.append(f'<meta name="description" content="{escape(head.about)}">')
    if not head.index:
        tags.append('<meta name="robots" content="noindex">')
    if head.path:
        tags.append(f'<link rel="canonical" href="{escape(head.site + head.path)}">')
        shown = {"site_name": "Bodycam Map", "type": "video.other" if "@type" in head.data else "website", "title": title, "description": head.about, "url": head.site + head.path, "image": head.image}
        tags += [f'<meta property="og:{k}" content="{escape(v)}">' for k, v in shown.items() if v]
        if head.image:
            tags.append('<meta name="twitter:card" content="summary_large_image">')
    if head.feed:
        tags.append(f'<link rel="alternate" type="application/rss+xml" href="{escape(head.feed)}">')
    if "@type" in head.data:
        tags.append('<script type="application/ld+json">' + json.dumps(head.data).replace("</", "<\\/") + "</script>")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{chr(10).join(tags)}
<link rel="icon" href="{_static('icon.svg')}">
<link rel="apple-touch-icon" href="{_static('icon-192.png')}">
<link rel="manifest" href="/site.webmanifest">
<link rel="stylesheet" href="{_static('style.css')}">
</head>
<body{f' class="{kind}"' if kind else ''}>
<header><a href="/">Bodycam Map</a><nav><a href="/saved">Saved</a> <a href="/sources">Sources</a> <a href="/about">About</a></nav></header>
{body}
<footer>
<p>All footage was published by the agency named with it. People shown may not have been charged with or convicted of anything.</p>
</footer>
{chr(10).join(_script(s) for s in ('site.js', *scripts))}
</body>
</html>
"""


# Lists of incidents

def _still(v: dict, size: str) -> str:
    """The picture that stands for a video, or "" where there is none."""
    if not v["youtube_id"]:
        return poster(v["url"], {"mq": 320, "hq": 640}[size])
    return "" if v["plays"] == "gone" else f"https://i.ytimg.com/vi/{v['youtube_id']}/{size}{v['front'] or 'default'}.jpg"


def _picture(i: Incident) -> str:
    if still := _still(i.lead, "mq"):
        return f'<img src="{escape(still)}" alt="" width="320" height="180" loading="lazy">'
    return f"<span>{escape(_host(_page_of(i, i.lead)))}</span>"


def rows(incidents: list[Incident], near: tuple[float, float] | None = None, here: str = "") -> str:
    """One row for each incident. ``here`` is the place that goes without saying.
    The links show in purple once they were opened."""
    out = []
    for i in incidents:
        distance = ""
        if near:
            n = round(miles(near, (i.lat, i.lon)))
            distance = f"{n:,} mile{'' if n == 1 else 's'} away" if n else ""
        href = escape(i.path)
        out.append(
            f'<li data-key="{i.key}"{f' data-seen="{escape(i.first_seen)}"' if i.fresh else ""}>'
            f'<a class="still" href="{href}" tabindex="-1" aria-hidden="true">{_picture(i)}</a>'
            f'<div><h3><a href="{href}">{escape(i.headline)}</a></h3>'
            f'<p>{escape(_dots(i.where if i.where != here else "", distance, _when(i)))}</p>'
            + (f"<p>{escape(i.story)}</p>" if i.story else "")
            + f'<p class="quiet">{escape(_dots(_long(i), _views(i.watched + i.views), "" if i.plays else _only(i), "" if i.confirmed else "Not confirmed"))}</p>'
            "</div></li>"
        )
    return '<ul class="rows">\n' + "\n".join(out) + "\n</ul>" if out else ""


def _only(i: Incident) -> str:
    """Why nothing of it plays here."""
    if i.lead["youtube_id"]:
        return {"age": "Only on YouTube, for signed-in adults", "gone": "No longer on YouTube"}.get(i.lead["plays"], "Only on YouTube")
    return "On the agency's site"


@dataclass
class Listing:
    """One page of results and everything around it."""

    title: str
    path: str
    asked: dict                   # the filters in the address
    incidents: list[Incident]
    total: int
    page: int = 1
    size: int = 50
    hidden: int = 0               # unconfirmed ones that match too
    kinds: dict = field(default_factory=dict)
    lead: str = ""                # HTML under the heading
    note: str = ""                # HTML above the results
    box: str = ""                 # what stands in the search box
    follow: tuple[str, str] | None = None
    near: tuple[float, float] | None = None
    spot: tuple[float, float] | None = None  # what the map shows the surroundings of
    after: str = ""               # HTML below the results
    scope: dict = field(default_factory=dict)  # what the address stands for, for the feed and the map
    instead: dict = field(default_factory=dict)  # what was looked for in place of what was asked


def _to(listing: Listing, **changes) -> str:
    query = {k: v for k, v in {**listing.asked, "page": "", **changes}.items() if v}
    return listing.path + ("?" + urlencode(query) if query else "")


def _choices(listing: Listing, name: str, choices: dict[str, str]) -> str:
    chosen = listing.asked.get(name, "")
    return " ".join(f"<b>{escape(text)}</b>" if key == chosen else _link(_to(listing, **{name: key}), text) for key, text in choices.items())


def _options(choices: dict[str, str], chosen: str) -> str:
    return "".join(f'<option value="{escape(k)}"{" selected" if k == chosen else ""}>{escape(v)}</option>' for k, v in choices.items())


def listing(it: Listing, head: Head) -> str:
    asked = it.asked
    scope = {k: v for k, v in {**asked, **it.scope, **it.instead}.items() if v and k not in ("sort", "page", "near")}
    feed = "/feed.xml" + ("?" + urlencode(scope) if scope else "")
    pins = {k: v for k, v in scope.items() if not it.spot or k not in it.scope}
    middle = it.near or it.spot
    head.feed = feed
    kinds = {"": "All"} | {k: f"{TOPICS[k]} {n:,}" for k, n in it.kinds.items()}
    turns = []
    if it.page > 1:
        turns.append(_link(_to(it, page=it.page - 1 if it.page > 2 else ""), "Previous", ' rel="prev"'))
    if it.page * it.size < it.total:
        turns.append(_link(_to(it, page=it.page + 1), "Next", ' rel="next"'))
    first = (it.page - 1) * it.size + 1
    where = f'<span class="quiet">{first:,}\u2013{first + len(it.incidents) - 1:,} of {it.total:,}</span>' if turns and it.incidents else ""
    extra = []
    if asked.get("unproven"):
        extra.append(_link(_to(it, unproven=""), "Hide unconfirmed"))
    elif it.hidden:
        extra.append(_link(_to(it, unproven="1"), f"Show {it.hidden:,} unconfirmed"))
    follow = f'\n<p class="actions"><button data-follow="{escape(it.follow[0])}" data-name="{escape(it.follow[1])}" hidden>Follow {escape(it.follow[1])}</button></p>' if it.follow else ""
    if not it.near:
        extra.append(_link(feed, "RSS"))
    here = _link(_to(it, here=""), "Show all") if asked.get("here") else _link(_to(it, here="1"), "Only what plays here")
    kept = "".join(f'<input type="hidden" name="{k}" value="1">' for k in ("unproven",) if asked.get(k))
    found = count(it.total, "incident") if it.total else "Nothing found"
    options = (
        f"""<p class="bar"><span>{found}</span> {here}{' <span class="choices">' + _choices(it, "sort", SORTS) + "</span>" if not it.near else ""}</p>"""
        if it.total or asked.get("here")
        else ""
    )
    return _page(
        it.title,
        f"""<main>
{it.lead}{follow}
<form action="/" role="search">
<input type="search" name="q" value="{escape(it.box)}" placeholder="City, ZIP, agency, case or what happened" aria-label="Search" maxlength="200">
<select name="days" aria-label="Released">{_options(PERIODS, asked.get('days', ''))}</select>
{kept}<button>Search</button>
<button type="button" id="near" hidden>Near me</button>
</form>
{f'<nav class="kinds" aria-label="Kind">{_choices(it, "topic", kinds)}</nav>' if len(kinds) > 1 else ''}
<div class="split">
<section aria-label="Results">
{it.note}
{options}
{rows(it.incidents, it.near, it.scope.get("location", ""))}
<nav class="turns">{where} {' '.join(turns)} {' '.join(extra)}</nav>
</section>
<aside{' class="around"' if it.spot else ''}>
<div id="map" data-places="/api/places?{escape(urlencode(pins))}"{f' data-near="{middle[0]},{middle[1]}"' if middle else ' data-zoom' if it.scope else ''}></div>
</aside>
</div>
{it.after}
</main>""",
        head,
        "list",
        ("vendor/leaflet.js", "map.js"),
    ).replace('<link rel="stylesheet" href="/static/style', f'<link rel="stylesheet" href="{_static("vendor/leaflet.css")}">\n<link rel="stylesheet" href="/static/style', 1)


def home_lead(incidents: int, videos: int, agencies: int) -> str:
    return (
        "<h1>Police body camera footage</h1>\n"
        f"<p>{videos:,} videos of {incidents:,} incidents, published by {agencies:,} US agencies themselves. Checked for new releases every hour. "
        '<a href="/random">Play one at random</a></p>'
    )


def cases_lead(found: list[Incident]) -> str:
    """Every well-known case by name, for those who would rather look through names than pictures."""
    years: dict[str, dict[str, Incident]] = {}
    for i in sorted(found, key=lambda i: _plain(i.known_as)):
        years.setdefault((i.happened or "")[:4], {}).setdefault(i.known_as, i)
    rows = "\n".join(f"<dt>{year or 'Undated'}</dt><dd>{', '.join(_link(i.path, name) for name, i in names.items())}</dd>" for year, names in sorted(years.items(), reverse=True))
    index = f'\n<details class="places"><summary>All names, by year</summary>\n<dl>\n{rows}\n</dl>\n</details>' if found else ""
    return f"<h1>Well-known cases</h1>\n<p>Footage of cases that were in the news across the country, under the name they are known by.</p>{index}"


def states(counts: dict[str, int]) -> str:
    links = " ".join(f'<span>{_link("/" + s.lower(), STATE_NAMES[s])} {n:,}</span>' for s, n in sorted(counts.items(), key=lambda x: STATE_NAMES[x[0]]))
    return f'<h2>By state</h2>\n<p class="columns">{links}</p>'


def towns(counts: list[tuple[Place, int]]) -> str:
    """The places of a state, most footage first. Of many, the rest are folded away."""
    def names(some: list[tuple[Place, int]]) -> str:
        return f'<p class="columns">{" ".join(f"<span>{_link(p.path, p.city)} {n:,}</span>" for p, n in some)}</p>'

    counts = sorted(counts, key=lambda x: (-x[1], x[0].city))
    if len(counts) <= 12:
        return names(counts) if counts else ""
    rest = sorted(counts[8:], key=lambda x: x[0].city)
    return f'{names(counts[:8])}\n<details class="places"><summary>{len(rest)} more places</summary>\n{names(rest)}\n</details>'


def nearby(places: list[tuple[Place, int]]) -> str:
    links = " ".join(f"<span>{_link(p.path, p.name)} {n:,}</span>" for p, n in places)
    return f'<h2>Nearby</h2>\n<p class="columns">{links}</p>' if places else ""


def agency_links(publishers: list[Publisher]) -> str:
    return ", ".join(_link(p.path, p.name) for p in publishers)


def agency_lead(p: Publisher, place: Place | None) -> str:
    homes = {a.home: a.kind for a in p.agencies}
    channels = sum(kind == "youtube" for kind in homes.values())

    def called(home: str, kind: str) -> str:
        if kind != "youtube":
            return "Internet Archive copy" if kind == "internet_archive" else "Website"
        handle = home.rpartition("/")[2]
        if not handle.startswith("@"):
            return "YouTube playlist"
        return f"{handle} on YouTube" if channels > 1 else "YouTube channel"

    where = _link(place.path, place.name) if place else _link(f"/{p.state.lower()}", STATE_NAMES[p.state])
    sources = ", ".join(_link(home, called(home, kind)) for home, kind in homes.items())
    by_hand = '\n<p class="quiet">Its releases are added by hand, so a new one can be missing here.</p>' if set(homes.values()) == {"single"} else ""
    return f"<h1>{escape(p.name)}</h1>\n<p>{where} \u00b7 {sources}</p>{by_hand}"


def channel(p: Publisher) -> str:
    """The agency's own list of videos, played from YouTube."""
    lists = next((a.source.split() for a in p.agencies if a.kind == "youtube"), None)
    if not lists:
        return ""
    picked = [x for x in lists if not x.startswith("UU")]
    # Several playlists usually means one per incident, so none stands for the rest.
    shown = picked[0] if len(picked) == 1 else lists[0]
    note = "Everything it posts, newest first. Not all of it is body camera footage." if shown.startswith("UU") else "Its own playlist of released footage."
    return (
        f'<h2 id="channel">On its channel</h2>\n<p class="quiet">{note}</p>\n'
        f'<iframe class="player" src="https://www.youtube-nocookie.com/embed/videoseries?list={escape(shown)}" title="{escape(p.name)}"'
        ' allow="fullscreen" loading="lazy" referrerpolicy="strict-origin-when-cross-origin"></iframe>'
    )


# One incident

def _screen(i: Incident, v: dict) -> str:
    source = player(v)
    if source:
        # Vimeo says only to the visitor's browser whether a video plays here.
        there = _page_of(i, v)
        away = f'<p class="quiet">If it does not play here, {_link(there, f"watch it on {_host(there)}")}.</p>' if "vimeo.com" in source else ""
        if is_file(source):
            still = f' poster="{escape(p)}"' if (p := poster(source, 1280)) else ""
            return f'<video class="player" src="{escape(source)}"{still} title="{escape(v["title"])}" controls playsinline preload="metadata"></video>'
        return (
            f'<iframe class="player" src="{escape(source)}" title="{escape(v["title"])}" allow="fullscreen; picture-in-picture; encrypted-media"'
            f' allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe>{away}'
        )
    if v["youtube_id"]:
        why = {
            "age": "YouTube shows this video only on its own site, to adults who are signed in.",
            "gone": "The agency has taken this video off YouTube.",
        }.get(v["plays"], "The agency lets this video play only on YouTube.")
        link = "" if v["plays"] == "gone" else f"<p>{_link(v['url'], 'Watch on YouTube')}</p>"
        still = f'<img src="{escape(image)}" alt="">' if (image := _still(v, "hq")) else ""
        return f'<div class="player away">{still}<div><p>{why}</p>{link}</div></div>'
    where, do = ("The agency links this video in a document.", "Open it") if urlparse(v["url"]).path.endswith(".pdf") else ("This one is on the agency's own page.", "Watch")
    return f'<div class="player away"><div><p>{where}</p><p>{_link(v["url"], f"{do} on {_host(v["url"])}")}</p></div></div>'


def _turn(i: Incident, v: dict) -> str:
    """Which of its videos this is, and the way to the next one."""
    if len(i.videos) < 2:
        return ""
    at = i.videos.index(v)
    after = i.videos[at + 1] if at + 1 < len(i.videos) else None
    following = f"Next: {_link(i.path_to(after), after['label'], ' rel=\"next\"')}" if after else ""
    return f'<p class="turn"><span><b>{escape(v["label"])}</b> <small>{at + 1:,} of {len(i.videos):,}</small></span> <span>{following}</span></p>\n'


MANY = 150  # names that still read as a list


def _cameras(i: Incident, v: dict) -> str:
    if len(i.videos) < 2:
        return ""

    def one(x: dict) -> str:
        name = escape(x["label"]) if x is v else _link(i.path_to(x), x["label"])
        more = clock(x["length"]) if x["length"] else ""
        if player(x) is None:
            more = _dots(more, "YouTube" if x["youtube_id"] else "agency's site")
        return f'<li{" aria-current=true" if x is v else ""}>{name}{f" <small>{escape(more)}</small>" if more else ""}</li>'

    def names(some: list[dict]) -> str:
        return '<ul class="cameras">\n' + "\n".join(map(one, some)) + "\n</ul>"

    head = f"<h2>{_all(i)} of this incident</h2>\n"
    kinds = {k: [x for x in i.videos if x["camera"] == k] for k in KINDS} if i.papers else {}
    kinds = {k: some for k, some in kinds.items() if some}
    if len(i.videos) > MANY:
        head += f'<p><input type="search" id="among" placeholder="Name or camera" aria-label="Find among these {len(i.videos):,}" hidden> <small role="status"></small></p>\n'
    if len(kinds) < 2:
        return head + (names(i.videos) if len(i.videos) <= MANY else f"<details><summary>Show all {len(i.videos):,}</summary>\n{names(i.videos)}\n</details>")
    # Of a long list, only the kind of camera that is playing is open.
    opened = {k for k in kinds if len(i.videos) <= MANY or k == v["camera"] and len(kinds[k]) <= MANY}
    return head + "\n".join(
        f'<details{" open" if k in opened else ""}><summary>{KINDS[k] if len(some) > 1 or k else "Briefing"} <small>{len(some):,}</small></summary>\n{names(some)}\n</details>'
        for k, some in kinds.items()
    )


def _rest(i: Incident) -> str:
    """YouTube's page of a long playlist shows its first 100 videos."""
    cut = [x.split(":") for p in i.papers for x in (p["more_on"] or "").split()]
    links = " and ".join(_link(f"https://www.youtube.com/playlist?list={k}", f"playlist of {int(n):,}") for k, n in cut)
    return f'<p class="quiet">Not every recording is listed here. The rest are in the agency\'s {links} on YouTube.</p>' if cut else ""


def _by_hand(i: Incident, v: dict) -> bool:
    """Whether the release was listed by hand, so that its words are not the agency's."""
    return v["id"] in kept_by_hand() or any(p["id"] in kept_by_hand() for p in i.papers if p["id"] == v["part_of"])


def _facts(i: Incident, v: dict) -> str:
    # The place and the days stand above the video already.
    facts = []
    if i.place and _plain(i.place) not in _plain(f"{i.headline}\n{i.city}") and not one_place(i.place, i.city):
        facts.append(("Place", escape(i.place)))
    if v["recorded"]:
        at = datetime.fromisoformat(v["recorded"])
        time = f", {at:%I:%M %p}" if len(v["recorded"]) > 10 else ""  # of some, only the day can be read
        facts.append(("Camera's clock", f"{at:%b} {at.day}, {at.year}{time}".replace(", 0", ", ")))
    if (out := released(v, i.happened)) and out != released(i.release, i.happened):
        facts.append(("Released", out))
    name, path = v["by"]
    facts.append(("Published by", _link(path, name)))
    if i.named and i.named.get("source"):
        facts.append(("Name from", _link(i.named["source"], i.named["by"])))
    if day := next((x["day"] for x in [i.named or {}, v, *i.papers, *i.videos] if x.get("day")), None):
        facts.append(("Day from", _link(day["source"], day["by"])))
    if town := next((x["town"] for x in [v, *i.papers, *i.videos] if x.get("town")), None):
        facts.append(("Town from", _link(town["source"], town["by"])))
    if i.report and i.report.get("source"):
        facts.append(("Headline from", _link(i.report["source"], i.report["by"])))
    if i.topics:
        facts.append(("Kind", ", ".join(_link(f"/?topic={k}", TOPICS[k]) for k in i.topics)))
    if v["length"]:
        facts.append(("Length", clock(v["length"])))
    facts.append(("Body camera", _link(v["proof"], "Described in a news report") if v["proof"].startswith("https:") else escape(PROOFS.get(v["proof"], "Not confirmed"))))
    watched = f", {_short(v['watched'])} on YouTube" if v["watched"] else ""
    facts.append(("Views", f'<span id="views">{v["views"]:,}</span> here{watched}'))
    if i.papers:
        facts.append(("Release page", "<br>".join(_link(p["url"], p["title"]) for p in i.papers)))
    if told := next((x["told"] for x in [v, *i.videos] if x.get("told") and x["told"] != x["url"]), None):
        facts.append(("Announcement", _link(told, _host(told))))
    if _by_hand(i, v):
        facts.append(("Source", _link(_page_of(i, v), _host(_page_of(i, v)))))
    elif not v.get("recording") or v["title"] not in [p["title"] for p in i.papers]:
        facts.append(("Agency's title", _link(_page_of(i, v), v["title"])))
    return "<dl>\n" + "\n".join(f"<dt>{k}</dt><dd>{x}</dd>" for k, x in facts) + "\n</dl>"


def watch(i: Incident, v: dict, head: Head, more: list[tuple[str, str, list[Incident]]]) -> str:
    about, whose = next(((text, x) for x in [v, *i.papers, *i.videos] if (text := tidy(x["description"]))), ("", v))
    rest = f' {_link(whose["url"], "Continue on YouTube")}' if about.endswith("...") and whose["description"].rstrip().endswith("\u2026") and whose["youtube_id"] else ""
    said = f'<h2>{"About this release" if _by_hand(i, whose) else "What the agency wrote"}</h2>\n<p class="said">{escape(about)}{rest}</p>' if about else ""
    others = "\n".join(f"<h2>{_link(href, title)}</h2>\n{rows(some, here=i.where if href == i.place_path else '')}" for title, href, some in more if some)
    follow = i.place_path[1:]
    return _page(
        head.data.get("name") or i.headline,
        f"""<main>
<h1>{escape(i.headline)}</h1>
<p>{_link(i.place_path, i.where)} \u00b7 {escape(_when(i))}</p>
{_screen(i, v)}
{_turn(i, v)}<p class="actions"><button data-save="{escape(i.key)}" hidden>Save</button> <button data-share hidden>Share</button> <button data-follow="{escape(follow)}" data-name="{escape(i.city if i.located else i.where)}" hidden>Follow {escape(i.city if i.located else i.where)}</button> {_link(f"/report?id={v['key']}", "Report a problem")}</p>
<p class="quiet">It may show serious injury or death.</p>
{f"<p>{escape(i.story)}</p>" if i.story else ""}
{_cameras(i, v)}
{_rest(i)}
{_facts(i, v)}
{said}
{others}
</main>""",
        head,
        "watch",
        ("watch.js",),
    ).replace("<body ", f'<body data-video="{escape(v["key"])}" ', 1)


def watch_head(i: Incident, v: dict, site: str) -> Head:
    title = f"{i.headline}, {i.where}"
    if i.happened:
        title += f", {_day(i.happened)}"
    if len(i.videos) > 1 and v is not i.lead:
        title += f" ({v['label']})"
    about = i.story or f"Body camera footage published by {v['by'][0]}. {_when(i)}."
    image = _still(v, "hq")
    data = {"name": title}
    if (source := player(v)) and image and v["proof"]:
        data |= {
            "@context": "https://schema.org", "@type": "VideoObject", "description": about, "thumbnailUrl": [image],
            # Where only the year of a release is known, its date would lie before the day it shows.
            "uploadDate": max(v["published"], f"{i.happened}T00:00:00Z" if i.happened else ""), "contentUrl" if is_file(source) else "embedUrl": source,
        }
        if v["length"]:
            data["duration"] = f"PT{v['length']}S"
    return Head(site=site, path=i.path, about=about, image=image, index=i.confirmed and v is i.lead, data=data)


# The rest

def saved(incidents: list[Incident], keys: list[str]) -> str:
    body = rows(incidents) if incidents else '<p id="empty">Nothing saved yet. Press Save under a video to keep it here.</p>'
    return _page(
        "Saved",
        f"""<main{' data-list' if keys else ''}>
<h1>Saved</h1>
<p class="quiet">Kept in this browser only. The address of this page can be sent to someone else.</p>
{body}
</main>""",
    )


def report(i: Incident, v: dict, error: str = "") -> str:
    label = f" ({v['label']})" if len(i.videos) > 1 else ""
    return _page(
        "Report a problem",
        f"""<main>
<h1>Report a problem</h1>
<p>{_link(i.path_to(v), i.headline + label)}, {escape(i.where)}</p>
{f'<p role="alert">{escape(error)}</p>' if error else ''}
<form method="post" action="/report" class="report">
<input type="hidden" name="id" value="{escape(v['key'])}">
<p><label for="reason">What is wrong?</label> <select id="reason" name="reason">{_options(REASONS, '')}</select></p>
<p><label for="note">Details, if they help</label> <textarea id="note" name="note" rows="5" maxlength="1000"></textarea></p>
<p><button>Send</button></p>
</form>
<p class="quiet">This site only links to the video. To have it taken down everywhere, ask {escape(v['by'][0])}, which published it.</p>
</main>""",
    )


def message(title: str, text: str, link: tuple[str, str] = ("/", "All footage")) -> str:
    return _page(title, f"<main>\n<h1>{escape(title)}</h1>\n<p>{escape(text)}</p>\n<p>{_link(*link)}</p>\n</main>")


def about(head: Head, numbers: dict) -> str:
    return _page(
        "About",
        f"""<main class="text">
<h1>About</h1>
<p>Police departments, sheriffs, prosecutors and oversight offices put a good deal of body camera footage online themselves. It is spread over hundreds of channels and web pages. This site finds it, puts every video of one incident together and shows where it happened.</p>
<p>Nobody has to file a records request to see any of it. Channels that cut, narrate or compile other people's footage are not used. The <a href="/sources">{numbers['sources']:,} sources</a> are channels and pages run by the agencies, checked every hour, copies of them at the Internet Archive, checked daily, and {numbers['by_hand']} pages that are looked through by hand, because they rarely put out footage or do not let a program read them.</p>
<p>Many agencies never mention the camera in a title. So every new video on their channels is looked into, and one that shows a body camera's stamp is listed even if its title says only "Burglary arrest".</p>

<h2>What "confirmed" means</h2>
<p>Agencies also post news conferences and briefings under the same titles. A video is listed only when something shows that a body camera filmed at least part of it: the agency says so, the camera's stamp can be read in the picture, or the picture itself shows it. Each video's page says which.</p>
<p>{numbers['hidden']:,} more incidents have no such sign yet. They are left out of the lists until you press "Show unconfirmed". Unconfirmed does not mean there is no footage. Many are briefings that may contain some.</p>

<h2>Every camera of an incident</h2>
<p>Some agencies put out the recordings themselves and not only a video about them. Chicago's Civilian Office of Police Accountability, the New York Attorney General and the Sacramento police do, and Judicial Watch did for January 6, 2021. Their recordings are sorted by whose camera it was: body cameras, car cameras, street cameras, calls to 911.</p>
<p>YouTube shows only the first 100 videos of a long playlist. Where an agency has more, the incident's page says so and links to the rest.</p>

<h2>What this does not cover</h2>
<ul>
<li>Footage that an agency only hands out on request.</li>
<li>Agencies that are not among the sources. The United States has about 18,000 police agencies.</li>
<li>Some older videos. YouTube shows a channel's newest 100. Earlier ones were looked up once, and what neither its title nor a readable stamp gave away is missing.</li>
<li>Recordings that an agency links to only in the text under another video, as Denver does. YouTube shows this site no more than how that text begins. Some were added by hand.</li>
<li>Recordings in Google Drive, Box and Dropbox folders, and the calls and radio traffic on Chicago's pages. The incident is listed and links to them.</li>
<li>What an agency chose to leave out. Many edit the footage into a briefing. Incidents with several videos are more often the recordings themselves.</li>
</ul>

<h2>Why some videos open on YouTube</h2>
<p>YouTube decides that a video is for adults only, or an agency turns off playing it elsewhere. Those can be watched on YouTube itself, where adults have to sign in. "Only what plays here" leaves them out.</p>

<h2>Places and dates</h2>
<p>A pin stands for a town, never for an exact address. Where a county's agency does not name the town, the pin stands for the county.</p>
<p>"Happened" is the day the agency gives. Without one, or when a title gives a different day than the body camera's own clock, it is the day on that clock, read from stills of the video. "Released" is a month or a year when that is all that is known.</p>
<p>The person in a well-known case is named only where the agency or another official document does it. The incident's page links to that document.</p>

<h2>People in the footage</h2>
<p>Somebody shown being stopped or arrested may never have been charged, or may have been found not guilty. If you are in a video, use "Report a problem" under it.</p>

<h2>What this site keeps about you</h2>
<ul>
<li>How often each video was opened. That is one number, with nothing about who opened it.</li>
<li>If you follow a place or an agency: the address your browser gives out for notifications, until you stop following.</li>
<li>If you report a problem: what you wrote.</li>
</ul>
<p>There are no accounts and no cookies. Your saved list is kept in your browser. "Near me" sends your position rounded to about seven miles, and it is not stored.</p>
<p>The company that runs the server logs which pages were opened from which internet address, for a week. Pictures and players come from YouTube, Vimeo, the Internet Archive and the Defense Department's DVIDS, which see that you loaded them.</p>
</main>""",
        head,
    )


READ_FROM = {"youtube": "YouTube", "internet_archive": "Internet Archive", "single": "Website, by hand"}


def sources(agencies: list[dict], head: Head) -> str:
    def row(a: dict) -> str:
        checked = "Failed" if a["error"] else "" if a["kind"] == "single" else _day(a["checked_at"]) if a["checked_at"] else "Not yet"
        problem = f'<br><span class="quiet">{escape(a["error"])}</span>' if a["error"] else ""
        return (
            f'<tr><td class="main">{_link(a["path"], a["name"])}{problem}</td><td>{READ_FROM.get(a["kind"], "Website")}</td>'
            f'<td>{escape(STATE_NAMES.get(a["state"], a["state"]))}</td><td>{a["incidents"] or ""}</td><td>{checked}</td></tr>'
        )

    return _page(
        "Sources",
        f"""<main>
<h1>Sources</h1>
<p>Footage comes from public agencies, plus a few court exhibits, records-request releases and archive copies of city channels. Channels that re-cut or narrate footage are not used.</p>
<table>
<thead><tr><th>Agency</th><th>Read from</th><th>State</th><th>Incidents</th><th>Last checked</th></tr></thead>
<tbody>
{chr(10).join(map(row, agencies))}
</tbody>
</table>
</main>""",
        head,
    )
