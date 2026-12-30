"""The site's HTML. Plain pages that work without script; only the map uses it."""

from __future__ import annotations

from datetime import date
from html import escape
from urllib.parse import urlencode

from .classify import TOPICS

PERIODS = {"7": "Past week", "30": "Past month", "90": "Past 3 months", "365": "Past year", "0": "All time"}


def _day(value: str) -> str:
    d = date.fromisoformat(value[:10])
    return f"{d:%b} {d.day}, {d.year}"


def _link(href: str, text: str) -> str:
    # Sources are other people's data: anything but a web address stays text.
    if not href.startswith(("https://", "http://", "/")):
        return escape(text)
    return f'<a href="{escape(href)}">{escape(text)}</a>'


def _where(v: dict) -> str:
    return f"{v['city']}, {v['state']}" if v["located"] else v["state"]


def _page(title: str, body: str, head: str = "") -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<link rel="stylesheet" href="/static/style.css">
{head}</head>
<body>
{body}
</body>
</html>
"""


def _options(choices: dict[str, str], chosen: str) -> str:
    return "".join(
        f'<option value="{escape(k)}"{" selected" if k == chosen else ""}>{escape(v)}</option>'
        for k, v in choices.items()
    )


def index(query: dict, videos: list[dict], total: int, page: int, size: int, error: str = "") -> str:
    kept = {k: v for k, v in query.items() if v}
    rows = "\n".join(
        f"<tr><td>{_day(v['published'])}</td>"
        f"<td>{_link('/release?' + urlencode({'id': v['id']}), v['title'])}</td>"
        f"<td>{escape(_where(v))}</td></tr>"
        for v in videos
    )
    results = (
        f"<table>\n<thead><tr><th>Date</th><th>Release</th><th>Place</th></tr></thead>\n"
        f"<tbody>\n{rows}\n</tbody>\n</table>"
        if videos
        else ""
    )
    turns = []
    if page > 1:
        turns.append(_link("/?" + urlencode({**kept, "page": page - 1}), "Newer"))
    if page * size < total:
        turns.append(_link("/?" + urlencode({**kept, "page": page + 1}), "Older"))
    count = escape(error) if error else f"{total:,} release{'' if total == 1 else 's'}"
    return _page(
        "Bodycam Map",
        f"""<h1><a href="/">Bodycam Map</a></h1>
<p>Police body camera footage, published by the agencies themselves.</p>
<form action="/">
<label>Place <input type="search" name="location" value="{escape(query['location'])}" placeholder="City, state or ZIP"></label>
<label>Keyword <input type="search" name="q" value="{escape(query['q'])}"></label>
<label>Type <select name="topic">{_options({'': 'Any', **TOPICS}, query['topic'])}</select></label>
<label>Date <select name="days">{_options(PERIODS, query['days'])}</select></label>
<button>Search</button>
</form>
<div id="map"></div>
<p>{count}</p>
{results}
<p>{' '.join(turns)}</p>
<hr>
<p>{_link('/sources', 'Sources')} {_link('/feed.xml?' + urlencode(kept), 'RSS')}</p>
<script src="/static/vendor/leaflet.js"></script>
<script src="/static/map.js"></script>""",
        '<link rel="stylesheet" href="/static/vendor/leaflet.css">\n',
    )


def release(v: dict) -> str:
    facts = [("Place", ", ".join(x for x in (v["place"], _where(v)) if x))]
    if v["incident_date"]:
        facts.append(("Incident", _day(v["incident_date"])))
    if v["dated"]:
        facts.append(("Released", _day(v["published"])))
    facts.append(("Published by", v["agency"]))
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
        f"""<p><a href="/">Bodycam Map</a></p>
<h1>{escape(v['title'])}</h1>
<p>This footage may show serious injury or death.</p>
{player}
<p>{_link(v['url'], 'Watch at the source' if not player else 'Source page')}</p>
<dl>
{details}
</dl>
<p>{escape(v['description'])}</p>""",
    )


def sources(agencies: list[dict]) -> str:
    items = "\n".join(
        f"<li>{_link(a['home'], a['name'])}, {escape(a['state'])}"
        + (f"<br>Last check failed: {escape(a['error'])}" if a["error"] else "")
        + "</li>"
        for a in agencies
    )
    return _page(
        "Sources",
        f"""<p><a href="/">Bodycam Map</a></p>
<h1>Sources</h1>
<p>Every source is run by a public agency. Channels that re-cut or narrate footage are not used.</p>
<ul>
{items}
</ul>""",
    )


def missing() -> str:
    return _page("Not found", '<p><a href="/">Bodycam Map</a></p>\n<h1>Not found</h1>')
