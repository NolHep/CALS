import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from bodycam import pages
from bodycam.app import create_app
from bodycam import evidence, stills
from bodycam.classify import classify, incident_date, incident_place
from bodycam.feeds import (
    Fetcher, parse_page, parse_rss, parse_youtube_page,
)
from bodycam.models import FeedError, youtube_id
from bodycam.sites import _LISTS, READERS, chicago_copa, dc_police, new_york, single_releases
from bodycam.places import find_city
from bodycam.poller import check_new, check_stored, poll_agency
from bodycam.registry import Agency, load
from bodycam.store import Store

NOW = datetime.now(timezone.utc)


def feed(*entries):
    """A YouTube API answer for both calls: the channel, then its uploads."""
    return {
        "items": [
            {
                "contentDetails": {
                    "videoId": vid, "videoPublishedAt": when.isoformat(),
                    "relatedPlaylists": {"uploads": "UUx"},
                },
                "snippet": {"title": title, "description": text},
            }
            for vid, title, when, text in entries
        ]
    }


def agency(**kw):
    base = dict(id="x", name="X Police", city="Austin", state="TX", lat=30.0, lon=-97.0,
                kind="youtube", source="UUx", home="https://example.com")
    return Agency(**{**base, **kw})


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "b.sqlite3"))
    yield s
    s.close()


def fetcher(handler, **kw):
    kw.setdefault("youtube_key", "k")
    kw.setdefault("pause", 0)
    return Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), **kw)


@pytest.mark.parametrize("title,keep", [
    ("SLCPD Releases Body-Worn Camera Footage in Officer Involved Critical Incident", True),
    ("Critical Incident Briefing - April 24, 2020", True),
    ("Harbor Area OIS 11/23/25 (NRF052-25)", True),
    ("Bodycam: deputies pull driver from burning car", True),
    ("We are now hiring! Bodycam ride-along", False),
    ("Officer Involved Shooting: 911 call audio", False),
    ("Chief's statement on the OIS 3300 Leopard St.", False),
    ("Press Conference: OIS Body-Worn Camera Footage Release", True),
    ("New body-worn camera program announced", False),
    ("Holiday message from the Chief", False),
    ("Trois fois en danger", False),
])
def test_classify_titles(title, keep):
    assert classify(title).keep is keep


def test_boilerplate_in_a_description_is_not_enough():
    assert not classify("Coffee with a cop", "All officers wear body cameras.").keep
    assert classify("Media release", "Body camera video of the officer-involved shooting").keep


def test_incident_date_ignores_impossible_and_future_dates():
    released = datetime(2025, 11, 10, tzinfo=timezone.utc)
    assert incident_date("Incident October 29, 2025", "", released) == date(2025, 10, 29)
    assert incident_date("OIS 10/9/25", "", released) == date(2025, 10, 9)
    assert incident_date("13/45/2025 and Dec 1, 2025", "", released) is None


def test_incident_place():
    assert incident_place("", "Officers went to the 1200 block of Main Street.") == "1200 block of Main Street"


@pytest.mark.parametrize("state,text,city", [
    ("NY", "investigation into the death of Akintunde Campbell in Rochester, Monroe County", "Rochester"),
    ("NY", "who died following an encounter in the Bronx", "The Bronx"),
    ("NJ", "shot by Fort Lee Police Officer Tony Pickens", "Fort Lee"),
    ("NJ", "the shooting of Victoria Lee", None),
    ("NY", "Death of Hilton Spokony", None),
    ("NY", "New York State Police in Cairo, Greene County, New York", "Cairo"),
    ("NY", "members of the New York State Police", None),
    ("NY", "in Gates, Monroe County", "Monroe County"),
    ("NJ", "shot in the City of Newark", "Newark"),
])
def test_find_city(state, text, city):
    assert find_city(state, text) == city


def test_youtube_id_only_accepts_youtube():
    assert youtube_id("https://youtu.be/Pb50dMOex2o?t=3") == "Pb50dMOex2o"
    assert youtube_id("https://www.youtube.com/embed/Pb50dMOex2o") == "Pb50dMOex2o"
    assert youtube_id("https://youtube.com.evil.example/watch?v=Pb50dMOex2o") is None


def test_feeds_refuse_html_and_dtds():
    with pytest.raises(FeedError):
        parse_rss(b"<!doctype html><html></html>")
    with pytest.raises(FeedError):
        parse_rss(b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY b "c">]><rss/>')


def test_rss_and_page():
    rss = b"""<rss><channel><item><title>AG &amp;amp; footage</title><link>https://a.gov/1</link>
      <pubDate>Fri, 30 Oct 2026 14:00:00 -0400</pubDate><description>&lt;p&gt;Hi&lt;/p&gt;</description></item>
      <item><title>bad</title><link>javascript:alert(1)</link><pubDate>Fri, 30 Oct 2026 14:00:00 -0400</pubDate></item>
      </channel></rss>"""
    [item] = parse_rss(rss)
    assert (item.title, item.description, item.published.hour) == ("AG & footage", "Hi", 18)
    page = b'<a href="https://youtu.be/Pb50dMOex2o">Shooting on March 3, 2025</a><a href="/x">other</a>'
    [video] = parse_page(page, "https://a.gov/", NOW)
    assert video.published.date() == date(2025, 3, 3) and not video.dated


def test_poll_keeps_footage_and_records_failures(store):
    body = feed(("a" * 11, "Bodycam: traffic stop", NOW, ""), ("b" * 11, "Holiday message", NOW, ""))
    ok = fetcher(lambda r: httpx.Response(200, json=body))
    assert poll_agency(agency(), ok, store) == 1
    assert poll_agency(agency(), ok, store) == 0
    assert poll_agency(agency(), fetcher(lambda r: httpx.Response(404)), store) == 0
    poll = store.polls()["x"]
    assert "404" in poll["error"] and poll["ok_at"]
    assert len(store.search()) == 1


def playlist_page(*videos, start="<script>var ytInitialData = "):
    items = [{"lockupViewModel": {
        "contentId": vid, "contentType": "LOCKUP_CONTENT_TYPE_VIDEO",
        "metadata": {"lockupMetadataViewModel": {"title": {"content": title}, "metadata": {
            "metadataRows": [{"metadataParts": [{"text": {"content": "3 minutes with"}}]},
                             {"metadataParts": [{"text": {"content": "13K"}}, {"text": {"content": age}}]}]}}},
    }} for vid, title, age in videos]
    return start + json.dumps({"contents": [{"deep": items}]}) + ";</script>"


@pytest.mark.parametrize("age,days,dated", [
    ("5h ago", 0, True), ("2d ago", 2, True), ("3 days ago", 3, True), ("Streamed 40min ago", 0, True),
    ("2w ago", 17, False), ("1mo ago", 45, False), ("2 months ago", 76, False), ("3y ago", 1278, False),
])
def test_playlist_page_ages(age, days, dated):
    (u,) = parse_youtube_page(playlist_page(("a" * 11, "Bodycam: crash", age)), NOW)
    assert abs((NOW - u.published).days - days) <= 1 and u.dated is dated and u.youtube_id == "a" * 11


def test_playlist_page_release_is_never_before_the_incident():
    title = f"Officer Involved Shooting {NOW - timedelta(days=35):%B %d, %Y}"
    (u,) = parse_youtube_page(playlist_page(("a" * 11, title, "1mo ago")), NOW)
    assert u.published.date() == u.incident == (NOW - timedelta(days=35)).date()


def test_playlist_page_skips_private_videos_and_reports_a_new_layout():
    assert parse_youtube_page(playlist_page(("a" * 11, "[Private video]", "")), NOW) == []
    with pytest.raises(FeedError):
        parse_youtube_page("<html>Before you continue</html>", NOW)


def test_youtube_without_a_key_reads_the_public_page(store):
    page = playlist_page(("a" * 11, "Bodycam: crash", "2d ago"), ("b" * 11, "Holiday show", "3d ago"))

    def answer(request):
        assert request.url.host == "www.youtube.com" and request.url.path == "/playlist"
        return httpx.Response(200, text=page)
    assert poll_agency(agency(), fetcher(answer, youtube_key=None), store) == 1
    # A playlist picked for its footage keeps everything in it.
    assert poll_agency(agency(id="y", source="UUx PLx"), fetcher(answer, youtube_key=None), store) == 1
    assert {v["agency_id"] for v in store.search(unproven=True)} == {"x", "y"}


def test_later_playlists_are_read_once_a_day():
    asked = []

    def answer(request):
        asked.append(request.url.params["list"])
        return httpx.Response(200, text=playlist_page())
    f = fetcher(answer, youtube_key=None)
    for _ in range(3):
        list(f.fetch(agency(source="UUx PLx")))
    assert asked == ["UUx", "PLx", "UUx", "UUx"]


@pytest.mark.parametrize("no", [
    httpx.Response(429), httpx.Response(403), httpx.Response(302, headers={"location": "https://consent.example/"}),
])
def test_youtube_is_left_alone_after_it_says_no(store, no):
    asked = []

    def answer(request):
        asked.append(request.url.host)
        return no if request.url.host == "www.youtube.com" else httpx.Response(200, text="Consent")
    f = Fetcher(httpx.Client(transport=httpx.MockTransport(answer), follow_redirects=True), pause=0)
    poll_agency(agency(), f, store)
    poll_agency(agency(id="y"), f, store)
    assert asked.count("www.youtube.com") == 1
    assert "turned" in store.polls()["y"]["error"]


def test_api_key_never_reaches_an_error(store):
    def down(request):
        raise httpx.ConnectError(f"failed {request.url}")
    poll_agency(agency(), fetcher(down, youtube_key="sekrit"), store)
    assert "sekrit" not in store.polls()["x"]["error"]


@pytest.fixture
def client(store):
    agencies = [
        agency(),
        agency(id="nyag", name="NY Attorney General", city="Albany", state="NY", lat=42.65, lon=-73.75,
               kind="rss", source="https://ag.example/feed", group="oversight", statewide=True),
    ]
    old = NOW - timedelta(days=200)

    def answer(request):
        if request.url.host == "ag.example":
            when = NOW.strftime("%a, %d %b %Y %H:%M:%S +0000")
            return httpx.Response(200, content=f"""<rss><channel><item><title>Body camera footage: death in Rochester</title>
              <link>https://ag.example/r</link><pubDate>{when}</pubDate></item></channel></rss>""".encode())
        return httpx.Response(200, json=feed(
            ("a" * 11, "Bodycam: 100% real shooting", NOW, ""), ("c" * 11, "Bodycam: pursuit", old, "")))
    for a in agencies:
        poll_agency(a, fetcher(answer), store)
    return TestClient(create_app(agencies, store, poll_minutes=0))


def titles(client, **params):
    response = client.get("/api/videos", params=params)
    assert response.status_code == 200, response.text
    return [v["title"] for v in response.json()["videos"]]


def test_search_filters(client):
    assert len(titles(client, days=90)) == 2
    assert len(titles(client)) == len(titles(client, days=0)) == 3
    assert titles(client, topic="shooting") == ["Bodycam: 100% real shooting"]
    assert titles(client, q="100%") == ["Bodycam: 100% real shooting"]
    assert titles(client, location="NY") == titles(client, location="14604") == titles(client, location="rochester, ny")
    assert len(titles(client, location="Austin")) == 2
    assert titles(client, location="Buffalo, NY") == []
    assert client.get("/api/videos", params={"location": "Nowhereville"}).status_code == 400
    assert client.get("/api/videos", params={"topic": "nope"}).status_code == 400


def test_statewide_release_is_pinned_to_its_town(client):
    [v] = [v for v in client.get("/api/videos").json()["videos"] if v["state"] == "NY"]
    assert (v["city"], v["located"]) == ("Rochester", True) and round(v["lat"]) == 43


def test_pages(client):
    home = client.get("/", params={"q": '"><script>alert(1)</script>'})
    assert home.status_code == 200 and "<script>alert" not in home.text
    home = client.get("/").text
    assert "3 releases" in home and "Rochester, NY" in home
    assert client.get("/", params={"location": "Nowhereville"}).status_code == 400
    page = client.get("/release", params={"id": "yt:" + "a" * 11})
    assert "youtube-nocookie.com/embed/" + "a" * 11 in page.text
    assert client.get("/release", params={"id": "nope"}).status_code == 404
    assert "NY Attorney General" in client.get("/sources").text
    assert client.get("/feed.xml", params={"location": "NY"}).text.count("<item>") == 1
    assert {p["city"]: p["releases"] for p in client.get("/api/places").json()["places"]} == {"Austin": 2, "Rochester": 1}


def test_views_are_counted_and_survive_a_reread(client, store):
    video = {"id": "yt:" + "a" * 11}
    assert '<dd id="views">0</dd>' in client.get("/release", params=video).text
    assert "1 view" not in client.get("/").text
    assert client.post("/api/view", params=video).json() == {"views": 1}
    assert "<td>1 view</td>" in client.get("/").text
    assert client.post("/api/view", params=video).json() == {"views": 2}
    row = store.get(video["id"])
    store.add(row)
    assert '<dd id="views">2</dd>' in client.get("/release", params=video).text
    assert [v["views"] for v in client.get("/api/videos").json()["videos"]].count(2) == 1
    assert client.post("/api/view", params={"id": "nope"}).status_code == 404
    assert client.get("/api/view", params=video).status_code == 405  # a crawler following links adds nothing


NY_INDEX = """<table><tr><td><strong>Hilton Smith</strong></td><td>October 4, 2026</td>
<td>Town of Gates Police Department</td><td>Monroe</td><td>
<a href="https://ag.ny.gov/press-release/2026/x-releases-footage-y">Video announcement</a>
<a href="https://ag.ny.gov/osi/footage/hilton-smith">Video footage</a></td></tr></table>"""


def ny_article(name, slug, camera):
    return f"""<h1>Title</h1><time datetime="2026-10-29T12:00:00Z">x</time>
      <p>Released {camera} <a href="/osi/footage/{slug}">footage</a> of the death of {name},
      who died on October 4, 2026 in Gates, Monroe County.</p>"""


@pytest.mark.parametrize("camera,kept", [("body-worn camera", 2), ("security camera", 0)])
def test_new_york_reader(store, camera, kept):
    """One case is in the table; a newer one is only in the press releases."""
    asked = []
    site = {
        "/list": NY_INDEX,
        "/press-releases": """<a href="/press-release/new">Attorney General James Releases Footage from
          Investigation into Death of Ann Jones</a><a href="/press-release/other">Lawsuit</a>""",
        "/press-release/new": ny_article("Ann Jones", "ann-jones", camera),
        "/press-release/2026/x-releases-footage-y": ny_article("Hilton Smith", "hilton-smith", camera),
    }

    def answer(request):
        asked.append(request.url.path)
        return httpx.Response(200, text=site[request.url.path])

    a = agency(id="ny", state="NY", city="Albany", kind="new_york", source="https://ag.ny.gov/list",
               curated=True, statewide=True)
    assert poll_agency(a, fetcher(answer), store) == kept
    for v in store.search():
        assert (v["published"][:10], v["incident_date"], v["city"]) == ("2026-10-29", "2026-10-04", "Monroe County")
    asked.clear()
    assert poll_agency(a, fetcher(answer), store) == 0
    assert sorted(asked) == ["/list", "/press-releases"]


def test_dc_reader():
    pages = {
        "https://dc/": '<a href="/2026">Community Briefing Videos 2026</a>',
        "https://dc/2026": """<div class="field-name-body"><h3>Community Briefing: Officer Involved Death</h3>
          <p>December 16, 2026 // 3200 block of 4th Street, SE</p>
          <iframe src="https://www.youtube.com/embed/mHplw-Inv4k?si=L"></iframe>
          <h4>October 17, 2025 // 3900 block of Benning Road, NE</h4>
          <iframe src="https://www.youtube.com/embed/M-dnYpqlOIk"></iframe></div>""",
    }
    first, second, marker = dc_police("https://dc/", pages.__getitem__, set())
    assert marker.bodycam is False
    assert (first.title, first.place) == ("Officer Involved Death, 3200 block of 4th Street, SE", "3200 block of 4th Street, SE")
    assert second.title == "Use of force by another agency, 3900 block of Benning Road, NE"


def test_dc_reader_takes_split_dates_and_files_not_on_youtube():
    pages = {
        "https://dc/": '<a href="/2021">Community Briefing Videos 2021</a>',
        "https://dc/2021": """<div class="field-name-body">
          <h3>Community Briefing Video: Serious Use of Force</h3><p>October 5,&nbsp;<b>2021</b> // Unit Block of McDonald Place, NE</p>
          <a href="https://app.box.com/s/abc">Community Briefing Video</a>
          <h3>Community Briefing Video: Serious Use of Force</h3><p>October 20, 2021 // 7400 block of Georgia Avenue, NW</p>
          <p>NOTE: This video has been removed at the request of next of kin.</p></div>""",
    }
    boxed, marker = dc_police("https://dc/", pages.__getitem__, set())
    assert boxed.id == "mpd:2021-10-05:unit-block-of-mcdonald-place-ne" and boxed.youtube_id is None
    assert boxed.incident == date(2021, 10, 5) and marker.bodycam is False


def copa_row(log, released):
    return f"""<tr><th><a href="https://www.chicagocopa.org/case/{log}/">{log}</a></th><td>04/07/2025 1:00 am</td>
      <td>01</td><td>04/07/2025</td><td>{released}</td><td></td><td></td></tr>"""


def test_copa_reader():
    site = "https://www.chicagocopa.org"
    link = f"{site}/press/copa-releases-video-near-x/"

    def case(clips):
        return f"<h1>Log</h1>Incident Type(s): Firearm Discharge, Body-Worn Camera Violation --> {clips} Toggle Search BWC"

    pages = {
        f"{site}/press-sitemap.xml": f"<loc>{link}</loc><lastmod>2026-10-01</lastmod><loc>{site}/press/job-fair/</loc><lastmod>2026</lastmod>",
        link: """<h1>COPA Releases Video &#038; Materials Related to Officer-Involved Shooting Near 30 E. Hubbard St</h1>
          <time class="entry-date published" datetime="2026-10-01T10:15:36-05:00">x</time>
          <p>Pursuant to a court order entered on May 29th, 2025, COPA was prohibited from releasing materials here. On April 7, 2025, CPD notified COPA of a shooting.</p>
          <p>COPA has released body-worn footage, which can be viewed at https://www.chicagocopa.org/case/2025-0001636/ by anyone.</p>""",
        f"{site}/case-portal": copa_row("2025-1636", "10/01/2026") + copa_row("2025-0000002", "")
        + '<a href="?sf_paged=2">2</a>',
        f"{site}/case-portal?sf_paged=2": copa_row("2025-0000003", "06/06/2025") + copa_row("2025-0000004", "06/06/2025")
        + copa_row("1085331-2", "07/31/2019"),
        f"{site}/case/2025-0000003/": case("BWC 1 | Shows OIS"),
        f"{site}/case/2025-0000004/": case("POD 1 | Shows OIS"),
        f"{site}/case/1085331-2/": case("BWC 2"),
    }
    uploads = list(chicago_copa(f"{site}/case-portal", pages.__getitem__, set()))
    press, listed, old = [u for u in uploads if u.bodycam]
    assert old.id == "copa:1085331-2"
    # The press release wins, and court order dates are not the incident's.
    assert (press.title, press.place) == ("Officer-Involved Shooting Near 30 E. Hubbard St", "30 E. Hubbard St")
    assert press.incident == date(2025, 4, 7) and press.url.endswith("/2025-0001636/")
    assert listed.id == "copa:2025-3" and listed.published.date() == date(2025, 6, 6)

    known = {u.id for u in uploads}
    for url in (link, f"{site}/case/2025-0000003/", f"{site}/case/2025-0000004/", f"{site}/case/1085331-2/"):
        del pages[url]
    assert [u.id for u in chicago_copa(f"{site}/case-portal", pages.__getitem__, known)] == ["copa-archive"]


YT = "https://youtu.be/" + "v" * 11
LISTS = {
    "maryland_ag": (
        f'<tr><td>09/30/2025</td><td>Prince Georges County</td><td>Cheverly Police Department</td><td>Fatal Shooting</td>'
        f'<td>Pat Doe, 45</td><td><a href="{YT}">Body-worn Camera footage\u200b</a></td></tr>',
        "Fatal Shooting of Pat Doe: Cheverly Police Department", "Prince George's County", date(2025, 9, 30)),
    "los_angeles": (
        f'<tr><td>44</td><td>11/5/26</td><td>O.I.S./H</td><td>Olympic</td><td>Berendo St.</td><td>N/A</td><td>NRF</td><td><a href="{YT}">VID</a></td></tr>',
        "Officer-involved shooting, Berendo St.", "Berendo St.", date(2026, 11, 5)),
    "san_diego": (
        f'<tr><td>9/16/2026</td><td>Mid-City</td><td>4000 Block of 30th St.</td><td><a href="{YT}">Watch</a></td></tr>',
        "Critical incident, 4000 Block of 30th St.", "4000 Block of 30th St.", date(2026, 9, 16)),
    "san_jose": (
        f'<tr><td><a href="{YT}">Video</a></td><td>10/19/2026</td><td>26-292-0082</td><td>Withheld</td></tr>',
        "Critical incident, case 26-292-0082", None, date(2026, 10, 19)),
    "jacksonville": (
        f"<tr><td>11/01/2026</td><td>1</td><td>Assault</td><td>13000 Broxton Bay Drive<br>Jacksonville, Florida</td><td><a href='{YT}'>Briefing</a></td></tr>",
        "Assault, 13000 Broxton Bay Drive", "13000 Broxton Bay Drive", date(2026, 11, 1)),
    "las_vegas": (
        f'<h3>August 4, 2026- 5100 Block of Boulder Highway, Las Vegas, NV 89122- LLV26</h3><a href="https://youtu.be/{"x" * 11}">Video: Initial Briefing</a>'
        f'<a href="{YT}">Video: Media Briefing</a>',
        "Use of deadly force, 5100 Block of Boulder Highway", "5100 Block of Boulder Highway", date(2026, 8, 4)),
    "bakersfield": (
        f'<li><a href="{YT}">July 3, 2025: Officer Involved Shooting on Gosford Road</a></li>',
        "Officer Involved Shooting on Gosford Road", None, date(2025, 7, 3)),
    "mesa": (
        f'<iframe src="https://www.youtube-nocookie.com/embed/{"v" * 11}?si=1" title="September 18, 2025 - Pasadena"></iframe>',
        "Critical incident, Pasadena", "Pasadena", date(2025, 9, 18)),
    "anchorage": (
        f'<article><h1>Body Worn Camera Video OIS - June 1, 2024 - APD Case</h1><a href="{YT}">Video 1 of 2</a></article>',
        "Officer-involved shooting", None, date(2024, 6, 1)),
    "denver": (
        '<p>8/30/2020 - 100 block E. Colfax Avenue - Arrest</p><a href="https://drive.google.com/drive/folders/1">Audio/Video Files</a>',
        "Arrest, 100 block E. Colfax Avenue", "100 block E. Colfax Avenue", date(2020, 8, 30)),
    "glendale": (
        '<article><a href="/x/09162026-Critical-Incident-Briefing"></a>It began near the 61-hundred block of West Bloomfield Road.</article>',
        "Critical incident, 61-hundred block of West Bloomfield Road", "61-hundred block of West Bloomfield Road", date(2026, 9, 16)),
    "colorado_springs": (
        '<h3>Significant Event Briefing: Officer-Involved Shooting, April 4, 2026</h3><a href="/significant-event-briefing-1">Watch</a>',
        "Officer-Involved Shooting", None, date(2026, 4, 4)),
    "minneapolis": (
        '<a href="/x/critical-incidents/june/">June 12, 2024 - Officer-involved shooting</a>',
        "Officer-involved shooting", None, date(2024, 6, 12)),
    "sacramento": (
        '<a href="/x/officer-involved-shootings/1">2026-03-10: 3100 block of Northstead Drive</a>',
        "Officer-involved shooting, 3100 block of Northstead Drive", "3100 block of Northstead Drive", date(2026, 3, 10)),
    "tempe": (
        '<a href="/x/News/News/1">Critical Incident Briefing 12/13/24</a> Lamplighter Lane 5/5/2026 4:00:00 PM',
        "Critical incident, Lamplighter Lane", "Lamplighter Lane", date(2024, 12, 13)),
    "springfield": (
        '<h5>2026 Schedule</h5><h3><b>Use of Force Incident - 09/06/2025</b></h3><iframe src="https://player.vimeo.com/video/11?h=e75dfadc69&amp;title=0"></iframe>'
        '<h5>Body camera</h5><a href="https://player.vimeo.com/video/12?h=e75dfadc69">Officer 1</a>',
        "Use of Force Incident", None, date(2025, 9, 6)),
    "boulder": (
        '<h3><button>Critical Incident: December 17, 2023, officer-involved shooting</button></h3>'
        '<iframe src="https://b.gov/media/oembed?url=https%3A//vimeo.com/923026465/e6a313c46b%3Fshare"></iframe>',
        "Critical incident, officer-involved shooting", None, date(2023, 12, 17)),
    "orlando": (
        '<p><strong>May 31, 2020</strong></p><a href="https://x.box.com/s/1">Clip 1</a><a href="https://x.box.com/s/2">Clip 2</a>',
        "2020 demonstrations, 2 recordings", None, date(2020, 5, 31)),
}


def test_every_list_reader_has_a_sample():
    assert set(LISTS) == set(_LISTS)


@pytest.mark.parametrize("name", LISTS)
def test_list_readers(name):
    page, title, place, incident = LISTS[name]
    pages = lambda url: page if url == "https://list/" else 'a body-worn camera video <iframe src="https://www.youtube.com/embed/eeeeeeeeeee">'
    (upload,) = READERS[name]("https://list/", pages, set())
    assert (upload.title, upload.place, upload.incident) == (title, place, incident)
    assert upload.bodycam is not False and not upload.dated and upload.url.startswith("https://")
    assert upload.youtube_id in (None, "v" * 11, "e" * 11)
    assert list(READERS[name]("https://list/", pages, set()))  # a second read still finds the list
    assert not [u for u in READERS[name]("https://list/", pages, {upload.id})]


def test_linked_pages_without_footage_are_left_out():
    page = LISTS["minneapolis"][0]
    (upload,) = READERS["minneapolis"]("https://list/", lambda u: page if u == "https://list/" else "no video", set())
    assert upload.bodycam is False


def test_channels_stop_at_a_familiar_page_but_playlists_do_not():
    asked = []

    def answer(request):
        asked.append(request.url.params["playlistId"])
        return httpx.Response(200, json={**feed(("a" * 11, "Bodycam: shooting", NOW, "")), "nextPageToken": "n"})

    known = {"yt:" + "a" * 11}
    for source in ("UUx", "PLx"):
        list(fetcher(answer).fetch(agency(source=source), known))
    assert asked.count("UUx") == 1 and asked.count("PLx") > 1


def test_channels_can_be_watched_without_a_key(client):
    page = client.get("/channel?id=x").text
    assert "https://www.youtube-nocookie.com/embed/videoseries?list=UUx" in page
    assert client.get("/channel?id=nyag").status_code == 404
    assert "list=PLx" in pages.channel(agency(source="UUx PLx"))
    assert "list=UUx" in pages.channel(agency(source="UUx PLx PLy"))
    assert "/channel?id=x" in client.get("/?location=Austin, TX").text
    assert "/channel?id=x" not in client.get("/?location=NY").text
    assert [c["city"] for c in client.get("/api/places").json()["channels"]] == ["Austin"]


def test_customs_rows_go_to_their_own_state(store):
    row = '<tr><th>{}</th><td>{}</td><td>{}</td><td><iframe src="https://www.dvidshub.net/video/embed/{}"></iframe></td></tr>'
    page = row.format("5/13/2025", "Brownsville, TX", "x" * 201, 1) + row.format("4/2/2023", "Blaine, WA", "Agent-involved shooting", 2)
    read = lambda states: list(READERS["customs"](f"https://cbp/#{states}", lambda url: page, set()))
    (texas,), (rest,) = read("TX"), read("-TX,AZ")
    assert (texas.title, texas.id) == ("Use of force, Brownsville, TX", "dvids:1")
    assert (rest.title, rest.incident) == ("Agent-involved shooting, Blaine, WA", date(2023, 4, 2))
    assert read("NM") == []  # an empty state is not a changed layout
    a = agency(kind="customs", state="TX", city="Laredo", source="https://cbp/#TX", statewide=True, curated=True)
    poll_agency(a, fetcher(lambda r: httpx.Response(200, text=page)), store)
    assert store.get("dvids:1")["city"] == "Brownsville"


def test_internet_archive_copies_match_the_youtube_original():
    docs = [
        {"identifier": "a-1", "title": "Bodycam: arrest", "date": "2025-08-18T00:00:00Z", "youtube-id": "v" * 11},
        {"identifier": "a-2", "title": ["Dashcam"], "date": "2025-08-17T00:00:00Z", "description": ["<b>x</b>"]},
    ]
    asked = []

    def answer(request):
        asked.append(request.url.params["q"])
        return httpx.Response(200, json={"response": {"docs": docs}})

    f, a = fetcher(answer), agency(kind="internet_archive", source="worma")
    one, two = f.fetch(a)
    assert (one.id, one.youtube_id, one.url) == ("yt:" + "v" * 11, "v" * 11, "https://archive.org/details/a-1")
    assert (two.id, two.title, two.description) == ("archive:a-2", "Dashcam", "x")
    assert list(f.fetch(a)) == [] and len(asked) == 1 and "collection:worma" in asked[0]


def test_single_releases_belong_to_a_source_and_load():
    ids = {a.id for a in load()}
    rows = json.loads((Path(pages.__file__).parent / "single_releases.json").read_text())
    assert set(rows) <= ids
    assert {a.id for a in load() if a.kind == "single"} <= set(rows)
    for agency_id in rows:
        uploads = list(single_releases(agency_id))
        assert len({u.id for u in uploads}) == len(rows[agency_id])
        assert all(u.title and u.url.startswith("https://") and u.published for u in uploads)


@pytest.mark.parametrize("title", ["APD Body-Worn Cameras", "How TPD's Body Worn Cameras Work", "Body Worn Cameras Community Meeting", "How to Use the Officer Involved Shooting Dashboard", "Body Worn and In Car Cameras",
                                   "Body Worn Cameras Can Now Auto-Translate 57 Languages", "BWC Introduction"])
def test_talk_about_cameras_is_not_footage(title):
    assert not classify(title).keep


def test_detail_pages_give_the_video_and_say_what_it_is():
    def read(name, detail):
        page = LISTS[name][0]
        (upload,) = READERS[name]("https://list/", lambda u: page if u == "https://list/" else detail, set())
        return upload.bodycam, upload.youtube_id

    video = '<iframe src="https://www.youtube.com/embed/eeeeeeeeeee"></iframe>'
    assert read("minneapolis", "<p>Body-worn camera video - Officer A</p>" + video) == (True, "e" * 11)
    assert read("tempe", video) == (None, "e" * 11)
    assert read("sacramento", "<p>In-car camera</p>") == (None, None)
    assert read("sacramento", "<p>Radio traffic</p>") == (False, None)


@pytest.mark.parametrize("text,yes", [
    ("Body-worn camera footage of the arrest", True),
    ("BWC Footage - P.O. Smith", True),
    ("No body camera footage exists. The report is attached.", False),
    ("Officer-involved shooting briefing", False),
    ("Dash camera video", False),
    ("BWC Release Letter.pdf", False),
    ("Links to the body worn footage can be found here", False),
    ("All body worn camera video will be released after the investigation.", False),
    ("Detectives have reviewed body camera footage.", False),
    ("The body-worn camera footage has been released to the family.", False),
    ("The agency has released to its website: body-worn cameras (BWC), 911 calls.", True),
    ("Body Worn Camera Footage - Deputy Smith - Incident No. 26-31729", True),
    ("There was no body camera footage.", False),
    ("Search near the high school, body and dash camera", True),
    ("Agency releases Body-Worn & Vehicle Dashboard Camera from the incident", True),
    ("Body Worn and In Car Cameras", True),
    ("All 3 body cameras from the arrest (without narration)", True),
    ("\u201cI Can\u2019t Even Do This Sober\u201d - traffic stop #bodycam", True),
    ("\"It's a Turkey, Not a Tiger!\" | BTS Body Cam", True),
    ("Dashcam of first responding officer", False),
    ("Subscribe to our channel for more police bodycam footage.", False),
    ("NOTE: Body Worn Cameras (BWCs) are worn in the middle of the officer's chest.", False),
])
def test_written_proof(text, yes):
    assert evidence.says_so(text) is yes


def test_a_press_conference_is_not_footage():
    assert evidence.in_words("Press Conference: Body-Worn Camera Footage Release", "") is None
    assert evidence.in_words("Press Conference: Shooting", "The video includes body-worn camera footage.") == "description"


@pytest.mark.parametrize("lines,proof", [
    (["2023-05-07 02:12:54 -0400", "AXON BODY 3 X6B33581N"], "overlay"),
    (["2822-12-1882:12:55-0680", "AXONB0DY3X68A8B38V"], "overlay"),  # as the reader sees it
    (["AXON FLEET 3 X81234567"], None),  # in-car
    (["AXON BODY 3 X6B33581N", "AXON FLEET 3 X81234567"], "overlay"),
    (["Body-Worn Camera: Officer Jones"], "caption"),
    (["MOTOROLA SOLUTIONS", "12/04/202509:01:34BWC2-062521"], "overlay"),
    (["MOTOROLA SOLUTIONS", "06/09/202508:55:24M500-028376"], None),  # in-car
    (["2020/06/27 18:04:53 GMT-6", "LE5-010018"], "overlay"),
    (["04-04-2025 22:37:05", "O.UTILITY"], "overlay"),
    (["PUBLIC UTILITY COMMISSION", "04-04-2025"], None),
    (["The police use body-worn cameras that are designed to self-activate"], None),
    (["State law prohibits the release of body-worn camera video taken inside a home"], None),
    (["Press conference", "Chief of Police"], None),
    ([], None),
])
def test_proof_in_a_still(lines, proof):
    assert evidence.in_picture([lines]) == proof


def video_row(upload_id, title, youtube=None, published=NOW):
    return dict(id=upload_id, agency_id="x", title=title, description="", url="https://e.com", youtube_id=youtube,
                published=published.strftime("%Y-%m-%dT%H:%M:%SZ"), dated=1, incident_date=None, place=None, city="Austin", state="TX",
                lat=30.0, lon=-97.0, located=0, topics="", first_seen=NOW.strftime("%Y-%m-%dT%H:%M:%SZ"))


def test_only_proven_releases_are_listed_until_asked(client, store):
    store.add(video_row("yt:" + "p" * 11, "Officer-involved shooting briefing", "p" * 11))
    assert len(titles(client)) == 3 and len(titles(client, unproven=1)) == 4
    home = client.get("/").text
    assert "3 releases" in home and "Show 1 unconfirmed" in home and "unproven=1" in home
    home = client.get("/", params={"unproven": 1}).text
    assert "4 releases" in home and "Hide unconfirmed" in home
    assert home.count("Not confirmed") == 1 and 'type="hidden" name="unproven"' in home
    assert client.get("/feed.xml").text.count("<item>") == 3
    assert sum(p["releases"] for p in client.get("/api/places").json()["places"]) == 3
    # Its own page always works, and says so.
    assert "Not confirmed" in client.get("/release", params={"id": "yt:" + "p" * 11}).text
    assert evidence.PROOFS["title"] in client.get("/release", params={"id": "yt:" + "a" * 11}).text


def test_new_videos_are_looked_into_and_looked_at_again_later(store):
    store.add(video_row("yt:" + "p" * 11, "Traffic stop", "p" * 11))
    store.add(video_row("yt:" + "q" * 11, "Foot chase", "q" * 11))
    store.add(video_row("link:z", "Shooting, Main St"))
    asked = []

    def read(ids):
        asked.append(set(ids))
        return {"p" * 11: "overlay", "q" * 11: None}
    assert check_new(store, read) == 1
    assert asked == [{"p" * 11, "q" * 11}]
    assert [v["proof"] for v in store.search()] == ["overlay"]
    assert check_new(store, read) == 0 and len(asked) == 1  # nothing left to do today
    assert [r["youtube_id"] for r in store.unchecked(NOW + timedelta(days=2))] == ["q" * 11]
    assert store.unchecked(NOW + timedelta(days=9)) == []


def test_an_old_video_is_looked_into_once(store):
    store.add(video_row("yt:" + "p" * 11, "Traffic stop", "p" * 11, published=NOW - timedelta(days=30)))
    assert store.unchecked(NOW)
    check_new(store, lambda ids: dict.fromkeys(ids))
    assert store.unchecked(NOW + timedelta(days=2)) == []


def test_two_releases_of_one_video_are_both_proven(store):
    store.add(video_row("yt:" + "p" * 11, "Traffic stop", "p" * 11))
    store.add(video_row("link:p", "Critical incident", "p" * 11))
    check_new(store, lambda ids: dict.fromkeys(ids, "overlay"))
    assert [v["proof"] for v in store.search()] == ["overlay", "overlay"]


def test_a_failed_reader_is_tried_again(store):
    store.add(video_row("yt:" + "p" * 11, "Traffic stop", "p" * 11))
    assert check_new(store, lambda ids: {}) == 0
    assert store.unchecked(NOW)


def test_a_broken_reader_process_harms_nothing(monkeypatch):
    monkeypatch.setattr(stills.sys, "executable", "/bin/false")
    assert stills.read(["p" * 11]) == {}
    assert not stills.works()


def test_stored_releases_are_judged_again(store, tmp_path, monkeypatch):
    checked = tmp_path / "checked.json"
    checked.write_text(json.dumps({"proofs": {"yt:" + "p" * 11: "viewed", "link:z": ""}, "videos": {"link:z": "z" * 11}}))
    monkeypatch.setattr("bodycam.poller.CHECKED", checked)
    store.add(video_row("yt:" + "p" * 11, "Traffic stop", "p" * 11))
    store.add(video_row("yt:" + "q" * 11, "Deputies Now Equipped with Body Worn Cameras", "q" * 11))
    store.add(video_row("yt:" + "r" * 11, "Body camera: foot chase", "r" * 11))
    store.add(video_row("link:z", "Critical incident"))
    check_stored(store)
    assert {v["title"]: v["proof"] for v in store.search(unproven=True)} == {
        "Traffic stop": "viewed", "Body camera: foot chase": "title", "Critical incident": ""}
    assert store.get("link:z")["youtube_id"] == "z" * 11
    assert store.unchecked(NOW) == []  # what was already looked at is not looked at again
    assert "yt:" + "q" * 11 in store.known("x")


@pytest.mark.parametrize("title", [
    "Officer-involved shooting captured on body worn cameras", "Body camera: fight at a town meeting",
    "Body camera footage: man now using a stolen car", "Bodycam: suspect begins using officer's radio",
])
def test_footage_is_not_mistaken_for_talk(title):
    assert classify(title).keep


def test_a_changed_layout_is_reported(store):
    a = agency(kind="new_york", source="https://ag.ny.gov/list")
    poll_agency(a, fetcher(lambda r: httpx.Response(200, text="<p>new site</p>")), store)
    assert "layout" in store.polls()["x"]["error"]


def test_shipped_registry_loads():
    for a in load():
        if a.kind == "youtube":
            assert a.source.startswith(("UU", "PL")) and a.group == "official youtube"


@pytest.mark.parametrize("title", ["OIS 2025-12-01 at Greens Rd", "OIS 12.01.25", "OIS 12-1-2025", "OIS December 1, 2025"])
def test_incident_date_shapes(title):
    assert incident_date(title, "", datetime(2026, 12, 1, tzinfo=timezone.utc)) == date(2025, 12, 1)
