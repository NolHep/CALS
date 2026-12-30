from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from bodycam.app import create_app
from bodycam.classify import classify, incident_date, incident_place
from bodycam.feeds import (
    FeedError, Fetcher, parse_page, parse_rss,
)
from bodycam.models import youtube_id
from bodycam.sites import chicago_copa, dc_police, new_york
from bodycam.places import find_city
from bodycam.poller import poll_agency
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
                kind="youtube", source="@x", home="https://example.com")
    return Agency(**{**base, **kw})


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "b.sqlite3"))
    yield s
    s.close()


def fetcher(handler, **kw):
    kw.setdefault("youtube_key", "k")
    return Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), **kw)


@pytest.mark.parametrize("title,keep", [
    ("SLCPD Releases Body-Worn Camera Footage in Officer Involved Critical Incident", True),
    ("Critical Incident Briefing - April 24, 2020", True),
    ("Harbor Area OIS 11/23/25 (NRF052-25)", True),
    ("Bodycam: deputies pull driver from burning car", True),
    ("We are now hiring! Bodycam ride-along", False),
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


def test_youtube_without_a_key_says_so(store):
    poll_agency(agency(), fetcher(lambda r: httpx.Response(500), youtube_key=None), store)
    assert "YOUTUBE_API_KEY" in store.polls()["x"]["error"]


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


def test_a_changed_layout_is_reported(store):
    a = agency(kind="new_york", source="https://ag.ny.gov/list")
    poll_agency(a, fetcher(lambda r: httpx.Response(200, text="<p>new site</p>")), store)
    assert "layout" in store.polls()["x"]["error"]


def test_shipped_registry_loads():
    for a in load():
        if a.kind == "youtube":
            assert a.source.startswith("@") and a.group == "official youtube"
