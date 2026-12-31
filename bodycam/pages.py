"""The site's HTML. Plain pages that work without script; only the map uses it."""

from __future__ import annotations

from datetime import date
from html import escape
from urllib.parse import urlencode

from cals.courts import STATE_NAMES

from .classify import TOPICS
from .evidence import PROOFS

PERIODS = {"7": "Past week", "30": "Past month", "90": "Past 3 months", "365": "Past year", "0": "All time"}


def _day(value: str) -> str:
    d = date.fromisoformat(value[:10])
    return f"{d:%b} {d.day}, {d.year}"


def _date(v: dict) -> str:
    """The day it came out, or the month or year when only its age is known."""
    if v["dated"] or v["published"][:10] == v["incident_date"]:
        return _day(v["published"])
    d = date.fromisoformat(v["published"][:10])
    return f"{d:%b} {d.year}" if (date.today() - d).days < 330 else str(d.year)


def _link(href: str, text: str) -> str:
    # Sources are other people's data: anything but a web address stays text.
    if not href.startswith(("https://", "http://", "/")):
        return escape(text)
    return f'<a href="{escape(href)}">{escape(text)}</a>'


def _where(v: dict) -> str:
    return f"{v['city']}, {v['state']}" if v["located"] else v["state"]


def _views(n: int) -> str:
    return f"{n:,} view{'' if n == 1 else 's'}" if n else ""


def _page(title: str, body: str, head: str = "") -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<link rel="icon" href="data:,">
{head}<link rel="stylesheet" href="/static/style.css">
</head>
<body>
{body}
</body>
</html>
"""


def _header(name: str = '<a href="/">Bodycam Map</a>', feed: str = "/feed.xml") -> str:
    return f'<header>{name}<nav>{_link("/sources", "Sources")} {_link(feed, "RSS")}</nav></header>'


def _options(choices: dict[str, str], chosen: str) -> str:
    return "".join(
        f'<option value="{escape(k)}"{" selected" if k == chosen else ""}>{escape(v)}</option>'
        for k, v in choices.items()
    )


def index(query: dict, videos: list[dict], total: int, page: int, size: int, error: str = "", channels=(), hidden: int = 0) -> str:
    kept = {k: v for k, v in query.items() if v}
    rows = "\n".join(
        f"<tr><td>{_date(v)}</td>"
        f"<td class=\"main\">{_link('/release?' + urlencode({'id': v['id']}), v['title'])}{'' if v['proof'] else ' <span class="quiet">Not confirmed</span>'}</td>"
        f"<td>{escape(_where(v))}</td><td>{_views(v['views'])}</td></tr>"
        for v in videos
    )
    results = (
        f"<table>\n<thead><tr><th>Date</th><th>Release</th><th>Place</th><th>Views</th></tr></thead>\n"
        f"<tbody>\n{rows}\n</tbody>\n</table>"
        if videos
        else ""
    )
    turns = []
    if page > 1:
        turns.append(_link("/?" + urlencode({**kept, "page": page - 1}), "Newer"))
    if page * size < total:
        turns.append(_link("/?" + urlencode({**kept, "page": page + 1}), "Older"))
    if turns and videos:
        first = (page - 1) * size + 1
        turns.insert(0, f'<span class="quiet">{first:,} to {first + len(videos) - 1:,}</span>')
    channel_list = (
        "<h2>Official channels</h2>\n<ul>\n"
        + "\n".join(f"<li>{_link('/channel?' + urlencode({'id': a.id}), a.name)}</li>" for a in channels)
        + "\n</ul>"
        if channels
        else ""
    )
    count = f"{total:,} release{'' if total == 1 else 's'}" if total else "No releases found"
    count = f"<span>{escape(error or count)}</span>"
    if query["location"] or query["q"] or query["topic"]:
        count += ' <a href="/">Clear search</a>'
    if query["unproven"]:
        kept.pop("unproven")
        count += f' <a href="/?{escape(urlencode(kept))}">Hide unconfirmed</a>'
    elif hidden:
        count += f' <a href="/?{escape(urlencode({**kept, "unproven": 1}))}">Show {hidden:,} unconfirmed</a>'
    return _page(
        "Bodycam Map",
        f"""{_header('<h1><a href="/">Bodycam Map</a></h1>', '/feed.xml?' + urlencode(kept))}
<p>Police body camera footage, published by the agencies themselves.</p>
<form action="/">
<label>Place <input type="search" name="location" value="{escape(query['location'])}" placeholder="City, state or ZIP"></label>
<label>Keyword <input type="search" name="q" value="{escape(query['q'])}"></label>
<label>Type <select name="topic">{_options({'': 'Any', **TOPICS}, query['topic'])}</select></label>
<label>Date <select name="days">{_options(PERIODS, query['days'])}</select></label>
{'<input type="hidden" name="unproven" value="1">' if query['unproven'] else ''}<button>Search</button>
</form>
<div id="map"></div>
<p class="quiet">Numbers are releases. Small dots are agencies with their own video channel.</p>
<p class="count">{count}</p>
{results}
<nav>{' '.join(turns)}</nav>
{channel_list}
<script src="/static/vendor/leaflet.js"></script>
<script src="/static/map.js"></script>""",
        '<link rel="stylesheet" href="/static/vendor/leaflet.css">\n<noscript><style>#map { display: none; }</style></noscript>\n',
    )


def release(v: dict) -> str:
    facts = [("Place", ", ".join(x for x in (v["place"], _where(v)) if x))]
    if v["incident_date"]:
        facts.append(("Incident", _day(v["incident_date"])))
    if v["dated"]:
        facts.append(("Released", _day(v["published"])))
    elif v["published"][:10] != v["incident_date"]:
        facts.append(("Released", "About " + _date(v)))
    facts.append(("Published by", v["agency"]))
    facts.append(("Body camera", PROOFS.get(v["proof"], "Not confirmed")))
    player = ""
    if v["youtube_id"]:
        player = (
            f'<iframe src="https://www.youtube-nocookie.com/embed/{escape(v["youtube_id"])}"'
            f' title="{escape(v["title"])}" allow="fullscreen"'
            ' referrerpolicy="strict-origin-when-cross-origin"></iframe>'
        )
    details = "\n".join(f"<dt>{k}</dt><dd>{escape(x)}</dd>" for k, x in facts)
    return _page(
        v["title"],
        f"""{_header()}
<h1>{escape(v['title'])}</h1>
<p class="quiet">This footage may show serious injury or death.</p>
{player}
<p>{_link(v['url'], 'Watch at the source' if not player else 'Source page')}</p>
<dl>
{details}
<dt>Views</dt><dd id="views">{v['views']:,}</dd>
</dl>
<p>{escape(v['description'])}</p>
<script src="/static/views.js"></script>""",
    )


def channel(a) -> str:
    lists = a.source.split()
    picked = [x for x in lists if not x.startswith("UU")]
    # Several playlists usually means one per incident, so none stands for the rest.
    shown = picked[0] if len(picked) == 1 else lists[0]
    everything = shown.startswith("UU")
    note = (
        "Everything this agency posts, newest first. Not all of it is body camera footage."
        if everything
        else "The agency's own playlist of released footage."
    )
    return _page(
        a.name,
        f"""{_header()}
<h1>{escape(a.name)}</h1>
<p>{escape(a.city)}, {escape(a.state)}</p>
<p class="quiet">{note} It may show serious injury or death.</p>
<iframe src="https://www.youtube-nocookie.com/embed/videoseries?list={escape(shown)}" title="{escape(a.name)}" allow="fullscreen" referrerpolicy="strict-origin-when-cross-origin"></iframe>
<p>{_link(a.home, 'Open on YouTube')}</p>""",
    )


READ_FROM = {"youtube": "YouTube", "internet_archive": "Internet Archive"}


def sources(agencies: list[dict]) -> str:
    def row(a: dict) -> str:
        watch = a["kind"] == "youtube"
        href = "/channel?" + urlencode({"id": a["id"]}) if watch else a["home"]
        if a["error"]:
            checked = "Failed"
        elif a["checked_at"]:
            checked = _day(a["checked_at"])
        else:
            checked = "Not yet"
        problem = f'<br><span class="quiet">{escape(a["error"])}</span>' if a["error"] else ""
        state = escape(STATE_NAMES.get(a["state"], a["state"]))
        return f'<tr><td class="main">{_link(href, a["name"])}{problem}</td><td>{READ_FROM.get(a["kind"], "Website")}</td><td>{state}</td><td>{checked}</td></tr>'

    rows = "\n".join(row(a) for a in agencies)
    return _page(
        "Sources",
        f"""{_header()}
<h1>Sources</h1>
<p>Footage comes from public agencies, plus a few court exhibits, records-request releases and archive copies of city channels. Channels that re-cut or narrate footage are not used.</p>
<table>
<thead><tr><th>Agency</th><th>Read from</th><th>State</th><th>Last checked</th></tr></thead>
<tbody>
{rows}
</tbody>
</table>""",
    )


def missing() -> str:
    return _page("Not found", f"{_header()}\n<h1>Not found</h1>")
