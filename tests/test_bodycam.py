import json
import re
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from bodycam import evidence, pages, poller, stills
from bodycam.catalog import Catalog
from bodycam.classify import classify, incident_date, incident_place
from bodycam.feeds import (
    Fetcher, parse_page, parse_rss, parse_youtube_page,
)
from bodycam.models import FeedError, Upload, youtube_id
from bodycam.sites import _LISTS, READERS, chicago_copa, dc_police, new_york, single_releases
from bodycam.places import find_city, locate
from bodycam.poller import Poller, _keep, check_new, check_stored, find_texts, poll_agency, read_posts, take_in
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


def listed(store, unproven=False):
    return [v for v in store.all() if unproven or v["proof"]]


def fetcher(handler, **kw):
    kw.setdefault("youtube_key", "k")
    kw.setdefault("pause", 0)
    return Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), **kw)


@pytest.mark.parametrize("title,keep", [
    ("SLCPD Releases Body-Worn Camera Footage in Officer Involved Critical Incident", True),
    ("Critical Incident Briefing - April 24, 2020", True),
    ("Harbor Area OIS 11/23/25 (NRF052-25)", True),
    ("CICB-2026-2", True),
    ("LVMPD Use of Deadly Force REPORTS RELEASED", False),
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
    said = {
        "Officers went to the 1200 block of Main Street.": "1200 block of Main Street",
        "It began in the 1200 block of N. Main St. Officers saw a man.": "1200 block of N. Main St",
        "In the 3200 block of 4th Street SE. The man fled.": "3200 block of 4th Street SE",
        "In the 11300 block of South Avenue L. On August 6": "11300 block of South Avenue L",
        "In the 100 block of St. James Place near the park": "100 block of St. James Place",
        "On the 2500 block of South 7th Street seeking a man": "2500 block of South 7th Street",
        "In the 800 block of E.  Rector Drive": "800 block of E. Rector Drive",
        "In the 5800 block of SW 75th St. The man ran": "5800 block of SW 75th St",
        "In the 1500 block of Sierra Vista Plaza. The caller": "1500 block of Sierra Vista Plaza",
        "In the 1200 block of Northwood Drive": "1200 block of Northwood Drive",
        "In the 900 block of N.E. 5th Avenue. He ran": "900 block of N.E. 5th Avenue",
        "In the 500 block of E-470 on Monday": "500 block of E-470",
        "In the 2700 block of North\u2026": None,
        "Nowhere in particular": None,
    }
    for text, place in said.items():
        assert incident_place("", text) == place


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


@pytest.mark.parametrize("title,text,city", [
    ("Critical Incident Video: Thousand Oaks, CA - July 24, 2025", "", "Thousand Oaks"),
    ("Deputy-Involved Shooting | Camarillo, California | April 10, 2025", "", "Camarillo"),
    ("Officer Involved Shooting - Oxnard PD", "", "Oxnard"),
    ("Officer-involved shooting of Pat Doe, Simi Valley police", "", "Simi Valley"),
    ("Deputies help Oxnard police look for a driver", "", "Ventura County"),
    ("Deputy-involved shooting in south Moorpark", "", "Moorpark"),
    ("Deputy-involved shooting", "It happened in the city of Fillmore.", "Fillmore"),
    ("Deputy-involved shooting", "Deputies went to a store near Oxnard Boulevard.", "Ventura County"),  # a street
    ("Deputy-involved shooting", "It happened in Eureka.", "Ventura County"),  # at the other end of the state
    ("Deputy-involved shooting", "Deputies saw a car on the 101 freeway. " * 8 + "He was from the 900 block of Elm Street, Oxnard, California.", "Ventura County"),
])
def test_a_sheriffs_footage_goes_at_the_town_or_the_county(title, text, city):
    sheriff = agency(name="Ventura County Sheriff's Office", city="Ventura County", state="CA", lat=34.36, lon=-119.13)
    assert locate(sheriff, title, text).city == city
    assert locate(sheriff, title, text).exact


def test_county_agencies_are_not_at_the_county_seat():
    for a in load():
        if re.search(r"Sheriff|\bCounty\b", a.name) and not a.statewide and a.kind != "single":
            assert a.countywide or "Jacksonville" in a.name, a.name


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
    assert len(listed(store)) == 1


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
    assert {v["agency_id"] for v in listed(store, unproven=True)} == {"x", "y"}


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


def test_three_empty_pages_in_a_row_end_the_round(store):
    asked, good = [], playlist_page()
    answers = iter(["<html></html>", "<html></html>", good, "<html></html>", "<html></html>", "<html></html>"])

    def answer(request):
        asked.append(request.url.path)
        return httpx.Response(200, text=next(answers))
    f = fetcher(answer, youtube_key=None)
    for n in range(9):
        poll_agency(agency(id=f"a{n}"), f, store)
    assert len(asked) == 6 and "waiting" in store.polls()["a8"]["error"]
    with pytest.raises(FeedError, match="waiting"):
        f.player("a" * 11, "https://site.example")
    assert len(asked) == 6


def test_a_new_version_does_not_ask_everyone_again(store):
    now = datetime.now(timezone.utc)
    sources = [agency(id=i) for i in ("fresh", "old", "failed", "never")]
    store.record_poll("fresh", now - timedelta(minutes=5), None)
    store.record_poll("old", now - timedelta(minutes=50), None)
    store.record_poll("failed", now - timedelta(minutes=9), None)
    store.record_poll("failed", now - timedelta(minutes=5), "could not reach it")
    assert [a.id for a in Poller(sources, None, store, 60)._due()] == ["old", "failed", "never"]


def test_api_key_never_reaches_an_error(store):
    def down(request):
        raise httpx.ConnectError(f"failed {request.url}")
    poll_agency(agency(), fetcher(down, youtube_key="sekrit"), store)
    assert "sekrit" not in store.polls()["x"]["error"]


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
    for v in listed(store):
        assert (v["published"][:10], v["incident_date"], v["city"]) == ("2026-10-29", "2026-10-04", "Monroe County")
    asked.clear()
    assert poll_agency(a, fetcher(answer), store) == 0
    assert sorted(asked) == ["/list", "/press-releases"]


SF_NEWS = "https://www.sanfranciscopolice.org/news?search_news=town%20hall"
SF_PAGES = {
    # The list is itself inside an article.
    SF_NEWS: """<main><article><h1>News</h1>
      <article><time datetime="2026-12-21T12:00:00Z">December 21</time><a href="/news/one"> SFPD Concludes Virtual Town Hall for December 11, 2026, Officer-Involved Shooting on Central Avenue 26-131</a></article>
      <article><time datetime="2026-06-09T12:00:00Z">June 9</time><a href="/news/two">SFPD Concludes Virtual Town Hall on May 31st Officer-Involved Shooting Fatality</a></article>
      <article><time datetime="2026-06-01T12:00:00Z">June 1</time><a href="/news/three">SFPD to Hold Town Hall on Recruiting</a></article></article></main>""",
    "https://www.sanfranciscopolice.org/news/one": """<main><p>San Francisco</p><p>On December 11, 2026, officers saw a man with a gun.</p><p>He ran.</p><p>This incident is being investigated.</p><a href="/december-11-remarks">Remarks</a>
      <h2>Featured News</h2><article><p>On May 31, 2026, body-worn cameras recorded another shooting.</p></article></main>""",
    "https://www.sanfranciscopolice.org/december-11-remarks": "<main><p>You will now see video from the officers' body-worn cameras.</p></main>",
    "https://www.sanfranciscopolice.org/news/two": "<main><p>On May 31, 2026, a man was shot.</p></main>",
}


def test_san_francisco_reader():
    asked = []
    get = lambda url: asked.append(url) or SF_PAGES[url]
    one, two = READERS["san_francisco"](SF_NEWS, get, set())
    assert (one.title, one.incident, one.published.date(), one.bodycam) == ("Officer-involved shooting on Central Avenue", date(2026, 12, 11), date(2026, 12, 21), True)
    assert (one.id, one.description) == ("link:https://www.sanfranciscopolice.org/news/one", "On December 11, 2026, officers saw a man with a gun.\n\nHe ran.")
    assert (two.title, two.incident, two.published.date(), two.bodycam) == ("Officer-involved shooting", date(2026, 5, 31), date(2026, 6, 9), None)
    asked.clear()
    assert list(READERS["san_francisco"](SF_NEWS, get, {one.id, two.id})) == [] and asked == [SF_NEWS]
    with pytest.raises(FeedError):
        list(READERS["san_francisco"](SF_NEWS, lambda url: "<main>A new site</main>", set()))


def test_orange_county_reader():
    card = '<a href="/news/{}" class="card-bordered-link"><h2>{}</h2><time datetime="{}T12:00:00Z">x</time></a>'
    page = """<nav><iframe src="https://www.youtube.com/embed/aaaaaaaaaaa"></iframe></nav><main><p>Today, the Department released a
        Critical Incident Video depicting the deputy-involved {} that occurred {}. No conclusions will be drawn.</p>{}</main>"""
    embed = '<iframe src="https://www.youtube.com/embed/{}?si=x"></iframe>'
    news = "https://oc/news"
    pages = {
        news: card.format("one", "OC Sheriff releases Critical Incident Video", "2026-06-08")
        + card.format("two", "OC Sheriff Releases Critical Incident Video", "2023-10-03")
        + card.format("gone", "OC Sheriff releases Critical Incident Video", "2022-03-01")
        + card.format("talk", "Sheriff talks about traffic", "2026-06-01"),
        news + "/one": page.format("shooting", "on April 24, 2026, in Lake Forest, Calif", embed.format("rTk2Db9vy9A")),
        news + "/two": page.format("shooting", "in the city of San Juan Capistrano on August 20, 2023", embed.format("fvQf9bR6OSQ")),
        news + "/gone": page.format("shooting", "on January 19, 2022, in Lake Forest", ""),
    }
    one, read, two, _ = READERS["orange_county"](news, pages.__getitem__, set())
    assert (one.id, one.title, one.place) == ("yt:rTk2Db9vy9A", "Deputy-involved shooting in Lake Forest", "Lake Forest")
    assert (one.incident, one.published.date(), one.bodycam, one.url) == (date(2026, 4, 24), date(2026, 6, 8), None, news + "/one")
    assert (two.title, two.incident) == ("Deputy-involved shooting in San Juan Capistrano", date(2023, 8, 20))
    assert read.bodycam is False and [u.id for u in READERS["orange_county"](news, pages.__getitem__, {read.id})][0] == two.id
    with pytest.raises(FeedError):
        list(READERS["orange_county"](news, lambda url: "<main>A new site</main>", set()))


def test_words_of_a_release_kept_by_hand_prove_nothing(monkeypatch):
    monkeypatch.setattr(poller, "kept_by_hand", lambda: {"link:a": True, "link:b": None})
    said = lambda i: Upload(i, "Shooting, body camera video", "Body camera footage of a shooting", "https://x/", NOW)
    assert [poller._vouched(said(i)) for i in ("link:a", "link:b", "link:c")] == ["page", None, "title"]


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
        f'<td>Pat Doe, 45 Jo Doe, Jr. 48</td><td><a href="{YT}">Body-worn Camera footage\u200b</a></td></tr>',
        "Fatal Shooting of Pat Doe and Jo Doe, Jr.: Cheverly Police Department", "Prince George's County", date(2025, 9, 30)),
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
    "vancouver": (
        f'<tr><td>December 28, 2025</td><td>13200 Block of NE 46<sup>th</sup> St.</td><td><a href="{YT}">watch video</a></td></tr>',
        "Critical incident, 13200 block of NE 46th St.", "13200 block of NE 46th St.", date(2025, 12, 28)),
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


@pytest.mark.parametrize("heading,title,day", [
    ("Significant Event Briefing Video: Officer Involved Shooting, October 7, 2024", "Officer Involved Shooting", date(2024, 10, 7)),
    ("Significant Event Briefing: Tactical Vehicle Intervention, April 13th, 2023", "Tactical Vehicle Intervention", date(2023, 4, 13)),
    ("Significant Event Briefing: Officer-Involved Shooting on March 13, 2023", "Officer-Involved Shooting", date(2023, 3, 13)),
])
def test_headings_of_colorado_springs(heading, title, day):
    page = f'<h3>{heading}</h3><p>This briefing is about a shooting in Colorado Springs on May 1, 2020.</p><a href="/significant-event-briefing-1">Watch</a>'
    (upload,) = READERS["colorado_springs"]("https://list/", lambda url: page, set())
    assert (upload.title, upload.incident) == (title, day)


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
    # Later reads follow what the list says, but do not open an item's own page again.
    asked = []
    again = list(READERS[name]("https://list/", lambda url: asked.append(url) or pages(url), {upload.id}))
    assert again in ([], [upload]) and asked == ["https://list/"]


def test_an_incident_can_have_several_videos_on_the_page():
    """Anchorage's channel does not list every one of them, and Las Vegas' page cuts words in two."""
    a, b, c = "a" * 11, "b" * 11, "c" * 11
    page = f"""<article><h1>Body Worn Camera Videos - OIS - August 13, 2024</h1><a href="https://youtu.be/{a}">Video 1 of 2</a>
        <a href="https://youtu.be/{b}">Video 2 of 2</a><a href="https://youtu.be/{a}">again</a></article>"""
    uploads = list(READERS["anchorage"]("https://list/", lambda url: page, set()))
    assert [(u.youtube_id, u.incident) for u in uploads] == [(a, date(2024, 8, 13)), (b, date(2024, 8, 13))]
    page = f"""<h3>March 29, 2018 - 2000 Paradise Road, Las Vegas, NV 89104 \u2013 LLV180329001891</h3><a href="https://youtu.be/{a}">Video: Initial Briefing</a>
        <a href="https://youtu.be/{b}">Video: Media Briefin</a><a href="https://youtu.be/{b}">g</a><a href="https://youtu.be/{c}">Video: Media Briefing - 2</a>"""
    uploads = list(READERS["las_vegas"]("https://list/", lambda url: page, set()))
    assert [(u.youtube_id, u.title) for u in uploads] == [(b, "Use of deadly force, 2000 Paradise Road"), (c, "Use of deadly force, 2000 Paradise Road")]


def test_a_list_can_have_several_folders_for_one_incident(store):
    drive = "https://drive.google.com/drive/folders/"
    page = f"""<h2>7/17/2022 - 20th Street and Larimer Street - Officer-Involved Shooting</h2><p><a href="/release.pdf">Officer-Involved Shooting Release (PDF, 502KB)</a></p>
        <p><a href="{drive}1">BWC - HALO - Beer Hall Footage Folder</a></p><p><a href="{drive}2">Critical Incident Briefing Video Folder</a></p>"""
    denver = agency(id="denver-pd", kind="denver", source="https://denver/", city="Denver", state="CO", curated=True)
    # An earlier version took the names of the links for the title.
    old = Upload(f"link:{drive}2", "Officer-Involved Shooting Release (PDF, 502KB) BWC - HALO Briefing Video Folder, 20th Street", "", drive + "2", NOW, incident=date(2022, 7, 17))
    _keep(denver, old, store, NOW)
    check_stored([denver], store)
    assert store.all() == []
    poll_agency(denver, fetcher(lambda r: httpx.Response(200, text=page)), store)
    assert {v["url"]: v["title"] for v in store.all()} == {
        drive + "1": "Officer-Involved Shooting, 20th Street and Larimer Street", drive + "2": "Officer-Involved Shooting briefing, 20th Street and Larimer Street"}
    assert {v["proof"] for v in store.all()} == {"page"}


def test_a_name_that_is_added_to_a_list_later_is_taken_over(store):
    row = "<tr><td>7/3/2026</td><td>Baltimore County</td><td>Some Police</td><td>Fatal shooting</td><td>{}</td><td><a href='https://youtu.be/" + "v" * 11 + "'>Footage</a></td></tr>"
    maryland = agency(kind="maryland_ag", source="https://maryland/", state="MD", city="Baltimore", statewide=True, curated=True)
    for name in ("Not yet released", "John Doe"):
        poll_agency(maryland, fetcher(lambda r: httpx.Response(200, text=row.format(name))), store)
    assert [v["title"] for v in store.all()] == ["Fatal shooting of John Doe: Some Police"]


def test_linked_pages_without_footage_are_left_out():
    page = LISTS["minneapolis"][0]
    (upload,) = READERS["minneapolis"]("https://list/", lambda u: page if u == "https://list/" else "no video", set())
    assert upload.bodycam is False


def test_what_was_entered_by_hand_says_more_than_the_channel(monkeypatch):
    kept = {"x": [{"title": "Officer-involved shooting of Pat Doe", "incident": "2026-03-04", "released": "2026-05-06", "url": "https://da.example/doe", "video": YT, "bodycam": None}]}
    monkeypatch.setattr("bodycam.sites._single_releases", lambda: kept)
    channel = lambda request: httpx.Response(200, json=feed(("v" * 11, "OIS Pat Doe FINAL", NOW, "No. 12"), ("w" * 11, "Bodycam: chase", NOW, "")))
    entered, again, other = fetcher(channel).fetch(agency(source="UUx"))
    assert entered == again and (again.title, again.incident, again.url) == ("Officer-involved shooting of Pat Doe", date(2026, 3, 4), "https://da.example/doe")
    assert again.curated and not other.curated and other.title == "Bodycam: chase"


def test_channels_stop_at_a_familiar_page_but_playlists_do_not():
    asked = []

    def answer(request):
        asked.append(request.url.params["playlistId"])
        return httpx.Response(200, json={**feed(("a" * 11, "Bodycam: shooting", NOW, "")), "nextPageToken": "n"})

    known = {"yt:" + "a" * 11}
    for source in ("UUx", "PLx"):
        list(fetcher(answer).fetch(agency(source=source), known))
    assert asked.count("UUx") == 1 and asked.count("PLx") > 1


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
    assert {v["id"]: v["city"] for v in store.all()} == {"dvids:1": "Brownsville"}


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
        # "Both officers' body cameras" reads like talk about cameras.
        assert all(classify(u.title, u.description, curated=True).keep for u in uploads)


@pytest.mark.parametrize("title", ["APD Body-Worn Cameras", "How TPD's Body Worn Cameras Work", "Body Worn Cameras Community Meeting", "How to Use the Officer Involved Shooting Dashboard", "Body Worn and In Car Cameras",
                                   "Body Worn Cameras Can Now Auto-Translate 57 Languages", "BWC Introduction",
                                   "Body Camera and Dash Cameras for Deputies", "Body Worn Camera Informational Meeting", "Chief's 2022 Annual Report: body camera use",
                                   "Weekly Wrap up: Toy Drives, Body Camera Audit", "National Law Enforcement Day 2025 #bodycam", "Public Safety Committee Hearing: Body Worn Cameras",
                                   "Inside Look: body camera unit", "Chief Speaks to Reporters About an Officer-Involved Shooting", "Sheriff addresses the media after a deputy-involved shooting",
                                   "$10,000 Body Camera Donation!", "Deployment of Body Cams and Dash Cam Video Systems"])
def test_talk_about_cameras_is_not_footage(title):
    assert not classify(title).keep


@pytest.mark.parametrize("title,said,proof", [
    ("City Press Conference", "Today the mayor will release body-worn camera footage.", "description"),
    ("Press Conference", "Body-camera footage is also being released as part of this press conference.", "description"),
    ("Press Conference", "The chief held a press conference today to review body worn camera video footage.", "description"),
    ("Media Briefing", "The sheriff provides details, body worn camera footage and air unit video from the incident.", "description"),
    ("Press Conference", "Update and body worn camera footage from officer involved shooting", "description"),
    ("Press Conference - Reston OIS BWC Release 10.14.24", "", "title"),
    ("Chief Discusses Death in Custody Case (BWC Video Provided)", "", "title"),
    ("Press Conference: Chief Pazen Discusses Release of Body Cam Footage", "", None),
    ("Sheriff's Remarks on Release of Body Camera Videos", "", None),
    ("Press Conference", "The chief answers questions related to released body cam footage from the shooting.", None),
    ("Press Conference", "The body-worn camera video will be released within 10 business days.", None),
    ("Press Conference Update on Loud Party Complaint Body Camera Footage", "", None),
    ("Body Camera Policy Update Press Conference", "", None),
])
def test_a_talk_held_to_release_footage_has_it(title, said, proof):
    assert evidence.in_words(title, said) == proof


@pytest.mark.parametrize("title,said,keep,unsure", [
    ("City Press Conference", "The mayor speaks about the shooting.", False, True),  # the picture decides
    ("City Press Conference", "Today the mayor will release body-worn camera footage.", True, False),
    ("Press Conference - Shooting 2/15/2024", "This press conference contains body-worn camera footage.", True, False),
    ("OIS Press Conference for October 9", "Body-worn camera video from the incident will be shown.", True, False),
    ("News Briefing - Release of Video in Officer-Involved Shooting", "", True, False),
    ("Chief Cox Statement and Video Regarding Officer Involved Shooting", "", True, False),
    ("Surveillance Video Released in Fatal Shooting", "", False, False),
    ("Body Camera Program Press Conference", "", False, False),
    ("Mayor Lily Wu's Media Briefing December 17, 2026", "", False, False),
    ("LMPD BI WEEKLY PRESSER", "", False, False),
    ("Mayor Ginther's media briefing on the April 8, 2017 police-involved incident", "", False, True),
])
def test_footage_can_be_played_in_a_talk(title, said, keep, unsure):
    for curated in (False, True):
        verdict = classify(title, said, curated=curated)
        assert (verdict.keep, verdict.unsure) == (keep, unsure)


def test_detail_pages_give_the_video_and_say_what_it_is():
    def read(name, detail):
        page = LISTS[name][0]
        (upload,) = READERS[name]("https://list/", lambda u: page if u == "https://list/" else detail, set())
        return upload.bodycam, upload.youtube_id

    video = '<iframe src="https://www.youtube.com/embed/eeeeeeeeeee"></iframe>'
    assert read("minneapolis", "<p>Body-worn camera video - Officer A</p>" + video) == (True, None)  # one of several
    assert read("tempe", video) == (None, "e" * 11)
    assert read("sacramento", "<p>In-car camera</p>") == (None, None)
    assert read("sacramento", "<p>Radio traffic</p>") == (False, None)


@pytest.mark.parametrize("text,yes", [
    ("Body-worn camera footage of the arrest", True),
    ("BWC Footage - P.O. Smith", True),
    ("Farmington Police Department lapel camera footage 3/5/2020", True),
    ("He wore a pin on his lapel.", False),
    ("No body camera footage exists. The report is attached.", False),
    ("Officer-involved shooting briefing", False),
    ("Dash camera video", False),
    ("BWC Release Letter.pdf", False),
    ("Links to the body worn footage can be found here", False),
    ("All body worn camera video will be released after the investigation.", False),
    ("Detectives have reviewed body camera footage.", False),
    ("This is an ongoing investigation as detectives will review body worn video and interview witnesses.", False),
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
    assert evidence.in_words("City Press Conference", "The mayor speaks about the body-worn camera footage.") is None
    assert evidence.in_words("Press Conference: Shooting", "The video includes body-worn camera footage.") == "description"
    assert evidence.in_words("PRESS CONFERENCE: 35th and Elm", "Links to the body-worn footage can be found here. BWC 1 - OIS 35th and Elm BWC 1") is None


def test_a_911_call_is_not_footage():
    said = "Today the department is releasing body-worn camera footage of the incident."
    assert evidence.in_words("9-1-1Call From August 14, 2022 Officer Involved Critical Incident", said) is None
    assert evidence.in_words("Officer Involved Critical Incident", said) == "description"
    assert evidence.in_words("Body Worn Camera and 911 Call", "") == "title"


def test_a_hashtag_is_not_proof():
    assert evidence.in_words("Traffic Tuesday Ep. 14 - Grandma Can Wait #trafficstop #bodycam", "#bwc") is None
    assert evidence.in_words("Bodycam: Grandma Can Wait #trafficstop", "") == "title"


@pytest.mark.parametrize("lines,proof", [
    (["2023-05-07 02:12:54 -0400", "AXON BODY 3 X6B33581N"], "overlay"),
    (["2822-12-1882:12:55-0680", "AXONB0DY3X68A8B38V"], "overlay"),  # as the reader sees it
    (["AXON FLEET 3 X81234567"], None),  # in-car
    (["AXON BODY 3 X6B33581N", "AXON FLEET 3 X81234567"], "overlay"),
    (["2025-07-30 19:58:28 -0800", "AXON.FLE3FX68605D9X"], None),  # a car's serial number, its name cut short
    (["Body-Worn Camera: Officer Jones"], "caption"),
    (["MOTOROLA SOLUTIONS", "12/04/202509:01:34BWC2-062521"], "overlay"),
    (["MOTOROLA SOLUTIONS", "06/09/202508:55:24M500-028376"], None),  # in-car
    (["2020/06/27 18:04:53 GMT-6", "LE5-010018"], "overlay"),
    (["04-04-2025 22:37:05", "O.UTILITY"], "overlay"),
    (["PUBLIC UTILITY COMMISSION", "04-04-2025"], None),
    (["Metro Police Department's", "Body Worn Cameras Part 2"], None),  # a talk about them
    (["Body Worn Cameras: footage of two officers"], "caption"),
    (["the officers who responded were equipped with body worn"], None),  # subtitles
    (["The police use body-worn cameras that are designed to self-activate"], None),
    (["State law prohibits the release of body-worn camera video taken inside a home"], None),
    (["Press conference", "Chief of Police"], None),
    ([], None),
])
def test_proof_in_a_still(lines, proof):
    assert evidence.in_picture([lines]) == proof


def video_row(upload_id, title, youtube=None, published=NOW):
    return dict(id=upload_id, agency_id="x", title=title, description="", url="https://e.com", youtube_id=youtube,
                published=published.strftime("%Y-%m-%dT%H:%M:%SZ"), dated=1, incident_date=None, place=None, city="Austin",
                lat=30.0, lon=-97.0, located=0, first_seen=NOW.strftime("%Y-%m-%dT%H:%M:%SZ"))


HERE = [agency()]


def test_new_videos_are_looked_into_and_looked_at_again_later(store):
    store.add(video_row("yt:" + "p" * 11, "Traffic stop", "p" * 11))
    store.add(video_row("yt:" + "q" * 11, "Foot chase", "q" * 11))
    store.add(video_row("link:z", "Shooting, Main St"))
    asked = []

    def read(ids):
        asked.append(set(ids))
        return {"p" * 11: ("overlay", [], ["CRITICALINCIDENT", "In-CustodyDeath"]), "q" * 11: (None, [], [])}
    assert check_new(HERE, store, read) == 1
    assert asked == [{"p" * 11, "q" * 11}]
    assert [(v["proof"], v["card"]) for v in listed(store)] == [("overlay", "CRITICALINCIDENT\nIn-CustodyDeath")]
    assert check_new(HERE, store, read) == 0 and len(asked) == 1  # nothing left to do today
    assert [r["youtube_id"] for r in store.unchecked(NOW + timedelta(days=2))] == ["q" * 11]
    assert store.unchecked(NOW + timedelta(days=9)) == []


def test_an_old_video_is_looked_into_once(store):
    store.add(video_row("yt:" + "p" * 11, "Traffic stop", "p" * 11, published=NOW - timedelta(days=30)))
    assert store.unchecked(NOW)
    check_new(HERE, store, lambda ids: dict.fromkeys(ids, (None, [], [])))
    assert store.unchecked(NOW + timedelta(days=2)) == []


def test_two_releases_of_one_video_are_both_proven(store):
    store.add(video_row("yt:" + "p" * 11, "Traffic stop", "p" * 11))
    store.add(video_row("link:p", "Critical incident", "p" * 11))
    clock = [[f"{NOW - timedelta(days=3):%Y-%m-%d} T18:23:00Z", "AXON BODY 3 X60A0524C"]] * 2
    check_new(HERE, store, lambda ids: dict.fromkeys(ids, ("overlay", clock, [])))
    assert [v["proof"] for v in listed(store)] == ["overlay", "overlay"]
    # Austin's own time, not the universal time that this camera keeps.
    assert {v["recorded"][11:] for v in store.all()} <= {"12:23:00", "13:23:00"}


def test_a_proven_video_is_still_read_for_its_clock(store):
    store.add(video_row("yt:" + "p" * 11, "Bodycam: traffic stop", "p" * 11))
    store.record_checks({"yt:" + "p" * 11: "title"}, NOW)
    assert check_new(HERE, store, lambda ids: {"p" * 11: (None, [], [])}) == 0
    assert [v["proof"] for v in store.all()] == ["title"] and store.unchecked(NOW) == []


def test_what_does_not_fit_in_the_time_waits_for_the_next_poll(store):
    ids = [f"{n:011}" for n in range(30)]
    for n, i in enumerate(ids):
        store.add(video_row(f"yt:{i}", f"Traffic stop {n}", i, published=NOW - timedelta(days=30 + n)))
    asked = []

    def read(some):
        asked.append(some)
        return dict.fromkeys(some, ("overlay", [], []))
    assert check_new(HERE, store, read, seconds=0) == 25 and asked == [ids[:25]]
    assert check_new(HERE, store, read, seconds=0) == 5 and asked[1:] == [ids[25:]]


def test_a_failed_reader_is_tried_again(store):
    store.add(video_row("yt:" + "p" * 11, "Traffic stop", "p" * 11))
    assert check_new(HERE, store, lambda ids: {}) == 0
    assert store.unchecked(NOW)


def quiet_channel():
    page = playlist_page(("a" * 11, "Suspect hides in a dumpster", "2d ago"), ("b" * 11, "Toy drive", "3d ago"), ("c" * 11, "We are now hiring", "3d ago"))
    return fetcher(lambda r: httpx.Response(200, text=page), youtube_key=None)


def test_an_upload_that_says_nothing_is_listed_once_its_picture_proves_it(store):
    asked = []

    def read(ids):
        asked.append(set(ids))
        return {i: ("overlay" if i[0] == "a" else None, [["some text"]] * 3, []) for i in ids}
    assert poll_agency(agency(), quiet_channel(), store) == 0
    assert listed(store) == [] and Catalog(HERE, store).incidents == []
    assert check_new(HERE, store, read) == 1 and asked == [{"a" * 11, "b" * 11}]
    assert [i.headline for i in Catalog(HERE, store).incidents] == ["Suspect hides in a dumpster"]
    # Each was looked into for good.
    poll_agency(agency(), quiet_channel(), store)
    assert check_new(HERE, store, read) == 0 and len(asked) == 1
    assert [v["title"] for v in store.all()] == ["Suspect hides in a dumpster"]


def test_an_upload_that_says_nothing_waits_for_its_stills(store):
    poll_agency(agency(), quiet_channel(), store)
    old = "yt:" + "d" * 11
    store.add({**video_row(old, "Bike patrol", "d" * 11, published=NOW - timedelta(days=9)), "unsure": 1})
    check_new(HERE, store, lambda ids: dict.fromkeys(ids, (None, [], [])))
    assert {r["youtube_id"][0] for r in store.unchecked(NOW + timedelta(days=2))} == {"a", "b"}
    assert old in store.known("x") and Catalog(HERE, store).incidents == []
    # YouTube is not asked how it plays before it is known to be footage.
    assert store.least_asked(9) == []


def test_a_press_conference_is_listed_only_when_the_footage_is_seen_in_it(store):
    page = playlist_page(("a" * 11, "Press Conference on Tuesday's Officer-Involved Shooting", "9d ago"), ("b" * 11, "Press Conference", "9d ago"))
    poll_agency(agency(), fetcher(lambda r: httpx.Response(200, text=page), youtube_key=None), store)
    assert listed(store) == [] and len(store.unchecked(NOW)) == 2
    check_new(HERE, store, lambda ids: {i: ("overlay" if i[0] == "a" else None, [["some text"]] * 3, []) for i in ids})
    check_stored(HERE, store)  # as at the next start
    assert [v["youtube_id"][0] for v in listed(store)] == [v["youtube_id"][0] for v in store.all()] == ["a"]


def test_only_so_many_are_looked_into_at_once(store):
    poll_agency(agency(), quiet_channel(), store)
    asked = []
    check_new(HERE, store, lambda ids: asked.extend(ids) or dict.fromkeys(ids, (None, [[]] * 3, [])), limit=1)
    assert asked == ["a" * 11] and len(store.unchecked(NOW)) == 1


def test_an_exact_release_date_found_later_replaces_the_guess(store, tmp_path, monkeypatch):
    found, facts = tmp_path / "found.json", {"title": "Body camera video", "published": "2026-07-01T00:00:00Z", "proof": "overlay"}
    monkeypatch.setattr("bodycam.poller.FOUND", found)

    def start(**more):
        found.write_text(json.dumps({"when": "2026-12-30T00:00:00Z", "nothing": {}, "not_footage": {}, "videos": {"x": {"a" * 11: facts | more}}}))
        take_in(HERE, store)
        [v] = listed(store)
        return v["published"][:10], v["dated"], v["by_month"]

    assert start(by_month=1) == ("2026-07-01", 0, 1)
    assert start(published="2026-06-01T00:00:00Z") == ("2026-07-01", 0, 1)  # one guess does not replace another
    assert start(published="2026-02-17T12:00:00Z", dated=1) == ("2026-02-17", 1, 0)
    assert start(published="2026-02-20T12:00:00Z", dated=1) == ("2026-02-17", 1, 0)


def test_what_was_found_before_is_listed_but_is_not_news(store, tmp_path, monkeypatch):
    found, video = tmp_path / "found.json", "yt:" + "a" * 11
    found.write_text(json.dumps({"when": "2026-12-30T00:00:00Z", "nothing": {"x": f"{'b' * 11} {'c' * 11}"}, "not_footage": {}, "videos": {"x": {"a" * 11: {
        "title": "Suspect hides in a dumpster", "said": "On March 3, 2019, officers in the 1200 block of Main Street\u2026",
        "published": "2019-07-01T00:00:00+00:00", "length": 61, "proof": "overlay", "plays": "age",
    }}}}))
    monkeypatch.setattr("bodycam.poller.FOUND", found)
    store.skip("x", video)  # An earlier version went by its title.
    take_in(HERE, store)
    [v] = listed(store)
    assert (v["incident_date"], v["place"], v["length"], v["plays"], v["proof"]) == ("2019-03-03", "1200 block of Main Street", 61, "age", "overlay")
    assert store.unannounced([video]) == set() and video not in {r["id"] for r in store.unchecked(NOW)}
    # Nothing else on the channel is looked into again, and what the server learns later stays.
    poll_agency(agency(), quiet_channel(), store)
    assert store.unchecked(NOW) == []
    store.learn(video, plays="yes")
    take_in(HERE, store)
    assert [v["plays"] for v in store.all()] == ["yes"]

    class Page:
        def post(self, video):
            return "On March 3, 2019, officers in the 1200 block of Main Street found him.", None
    read_posts(HERE, Page(), store)
    assert store.description(video).endswith("found him.")


def search_page(*videos, tab=True):
    """A channel's own search page. It gives the beginning of what stands under a video."""
    items = [{"videoRenderer": {"videoId": vid, **({key: {"runs": [{"text": part} for part in text]}} if text else {})}} for vid, key, text in videos]
    renderer = {"expandableTabRenderer": {"selected": True, "content": {"deep": items}}} if tab else {"tabRenderer": {"selected": True}}
    return "<script>var ytInitialData = " + json.dumps({"contents": {"tabs": [renderer]}}) + ";</script>"


def test_the_beginning_of_a_text_comes_from_the_channels_search(store):
    a, b, c, d = (letter * 11 for letter in "abcd")
    for n, (video, title) in enumerate([(a, "OIS: 1200 Main St. (Officer's view)"), (b, "Traffic stop"), (c, "Foot chase"), (d, "House fire")]):
        store.add(video_row(f"yt:{video}", title, video, NOW - timedelta(days=2 + 10 * n)))
    store.record_checks({f"yt:{b}": "overlay"}, NOW)
    asked = []

    def youtube(request):
        asked.append((request.url.path, request.url.params["query"]))
        return httpx.Response(200, text=search_page(
            (a, "descriptionSnippet", ("On March 3, 2026, officers in the ", "1200 block of Main Street used body-worn cameras ...")), (c, "", ()), ("z" * 11, "descriptionSnippet", ("Not ours",))))

    tube = fetcher(youtube)
    assert find_texts([agency(source="UUx PLmine")], tube, store) == 1
    # The one it did not list is looked for by its own title, and nothing twice.
    assert asked == [("/channel/UCx/search", "OIS 1200 Main St Officer's view"), ("/channel/UCx/search", "Traffic stop"), ("/channel/UCx/search", "House fire")]
    now = {v["youtube_id"]: v for v in store.all()}
    assert now[a]["description"] == "On March 3, 2026, officers in the 1200 block of Main Street used body-worn cameras\u2026"
    assert (now[a]["place"], now[a]["incident_date"], now[a]["proof"]) == ("1200 block of Main Street", "2026-03-03", "description")
    assert all(v["sought_at"] for v in now.values()) and find_texts([agency(source="UUx")], tube, store) == 0 and len(asked) == 3
    # It can take days until a new video can be found, and its own page has the whole text.
    store.learn(f"yt:{a}", sought_at="2020-01-01T00:00:00Z")
    assert store.silent(NOW) == []
    store.add(video_row("yt:" + "n" * 11, "Crash", "n" * 11))
    store.learn("yt:" + "n" * 11, sought_at=(NOW - timedelta(days=2)).isoformat())
    assert [v["youtube_id"] for v in store.silent(NOW)] == ["n" * 11]


def test_what_stands_under_every_video_is_not_kept(store):
    about, told = "This channel contains audio and video of critical incidents involving the department ...", "On March 3, 2026, officers responded to a fire on Elm Street."
    videos = [letter * 11 for letter in "abcdefgh"]
    for video in videos:
        store.add(video_row(f"yt:{video}", f"Crash {video[0]}", video))
    page = search_page(*((v, "descriptionSnippet", (about,)) for v in videos[:6]), (videos[6], "descriptionSnippet", (told,)), (videos[7], "descriptionSnippet", ("Crash h",)))
    assert find_texts(HERE, fetcher(lambda r: httpx.Response(200, text=page)), store) == 1
    assert {v["description"] for v in store.all()} == {"", told} and all(v["sought_at"] for v in store.all())


def test_a_channel_without_a_search_is_asked_once(store):
    for letter in "ab":
        store.add(video_row("yt:" + letter * 11, f"Crash {letter}", letter * 11))
    asked = []
    tube = fetcher(lambda r: asked.append(r.url.path) or httpx.Response(200, text=search_page(tab=False)))
    assert find_texts(HERE, tube, store) == 0 and len(asked) == 1 and all(v["sought_at"] for v in store.all())


def test_a_search_that_youtube_turns_down_is_not_repeated(store):
    store.add(video_row("yt:" + "a" * 11, "Crash", "a" * 11))
    asked = []
    tube = fetcher(lambda r: asked.append(r.url.path) or httpx.Response(429))
    for _ in range(2):
        with pytest.raises(FeedError, match="turned down"):
            find_texts(HERE, tube, store)
    assert len(asked) == 1 and len(store.silent(NOW)) == 1


def test_what_somebody_saw_is_no_footage_is_taken_out_for_good(store, tmp_path, monkeypatch):
    found, video = tmp_path / "found.json", "yt:" + "a" * 11
    store.add(video_row(video, "Bodycam: Halloween at the jail", "a" * 11))
    store.record_checks({video: "title"}, NOW)
    found.write_text(json.dumps({"when": "2026-12-30T00:00:00Z", "nothing": {}, "not_footage": {"x": "a" * 11}, "videos": {}}))
    monkeypatch.setattr("bodycam.poller.FOUND", found)
    take_in(HERE, store)
    # The channel still lists it, under a title that says it is footage.
    page = playlist_page(("a" * 11, "Bodycam: Halloween at the jail", "2d ago"), ("b" * 11, "Bodycam: suspect hides in a dumpster", "3d ago"))
    poll_agency(agency(), fetcher(lambda r: httpx.Response(200, text=page), youtube_key=None), store)
    assert [v["youtube_id"] for v in store.all()] == ["b" * 11] and video in store.known("x")


def test_what_was_found_says_how_well_it_is_known(store, tmp_path, monkeypatch):
    found, facts = tmp_path / "found.json", {"title": "Critical Incident Video", "length": 61}
    found.write_text(json.dumps({"when": "2026-12-30T00:00:00Z", "nothing": {}, "not_footage": {}, "videos": {"x": {
        "a" * 11: facts | {"published": "2019-07-01T00:00:00Z"},  # Only the year is known.
        "b" * 11: facts | {"published": "2019-03-20T10:00:00Z", "by_month": 1, "proof": "overlay"},
        "c" * 11: facts | {"published": "2026-11-20T10:00:00Z", "dated": 1, "proof": "caption", "recorded": "2026-11-02T03:04:05"},
        # Beyond the first hundred of a playlist of released footage, and without a stamp.
        "d" * 11: {"title": "Barricaded Subject \u2013 March 2023 \u2013 150", "published": "2024-01-15T17:00:00Z", "curated": 1},
        "e" * 11: {"title": "Barricaded Subject \u2013 March 2023 \u2013 151", "published": "2024-01-15T17:00:00Z"},
    }}}))
    monkeypatch.setattr("bodycam.poller.FOUND", found)
    take_in(HERE, store)
    now = {v["youtube_id"][0]: v for v in store.all()}
    assert [(k, v["proof"], v["dated"], v["by_month"], v["unsure"]) for k, v in sorted(now.items())] == [
        ("a", "", 0, 0, 0), ("b", "overlay", 0, 1, 0), ("c", "caption", 1, 0, 0), ("d", "", 0, 0, 0), ("e", "", 0, 0, 1),
    ]
    # An official release without proof is kept, but it is not shown as body camera footage.
    assert {v["youtube_id"][0] for v in listed(store)} == {"b", "c"}
    assert [v["youtube_id"][0] for v in store.unchecked(NOW)] == ["e"]


def test_when_to_look_into_a_file():
    assert list(stills.moments(0)) == [] and list(stills.moments(9)) == [2, 6]
    long = list(stills.moments(1500))
    assert long[:3] == [2, 6, 10] and {b - a for a, b in zip(long[20:], long[21:])} == {10} and long[-1] > 1480


@pytest.mark.parametrize("stamped,proof,stamps", [(True, "overlay", 3), (False, None, 0)])
def test_a_video_file_is_looked_into(tmp_path, stamped, proof, stamps):
    """A title card, then what the camera saw."""
    import cv2
    import numpy as np

    file, noise = tmp_path / "critical incident.mp4", np.random.default_rng(1)
    video = cv2.VideoWriter(str(file), cv2.VideoWriter_fourcc(*"mp4v"), 5, (640, 360))
    for n in range(5 * 90):
        video.write(np.zeros((360, 640, 3), np.uint8) if n < 25 else cv2.resize(noise.integers(0, 255, (18, 32, 3), np.uint8), (640, 360)))
    video.release()
    read = []

    def reader(size, picture):
        read.append((size, picture.shape[:2]))
        if picture.std() < 1:
            return ["Officer Involved Shooting", "Main Street"]
        return ["2026-08-29 19:44:11 -0500", "AXON BODY 4 D01A"] if stamped and size == "maxres" else ["EXIT"]
    found, corners, card, front = stills._in_file(str(file), reader)
    assert (found, card, front) == (proof, ["Officer Involved Shooting", "Main Street"], None) and len(corners) >= stamps
    assert read[0] == ("whole", (360, 640)) and ("maxres", (120, 320)) in read  # only the corner, once the card is over
    assert stills._in_file(str(tmp_path / "gone.mp4"), reader) is None


def test_a_file_waits_to_be_looked_into(store):
    address = "https://police.example/media/shooting.mp4"
    store.add(video_row("file:shooting", "Body camera", None, published=NOW - timedelta(days=90)) | {"url": address})
    store.add(video_row("link:page", "Shooting, Main St"))
    asked = []

    def read(videos):
        asked.extend(videos)
        return {address: ("overlay", [["2026-08-29 19:44:11 -0500"]] * 3, ["OFFICER INVOLVED SHOOTING"], None)}
    assert check_new(HERE, store, read) == 1 and asked == [address]
    assert [(v["id"], v["proof"], v["card"]) for v in listed(store)] == [("file:shooting", "overlay", "OFFICER INVOLVED SHOOTING")]
    assert check_new(HERE, store, read) == 0 and len(asked) == 1


def test_a_broken_reader_process_harms_nothing(monkeypatch):
    monkeypatch.setattr(stills.sys, "executable", "/bin/false")
    assert stills.read(["p" * 11]) == {}
    assert not stills.works()


def test_a_still_stands_in_for_a_logo():
    np = pytest.importorskip("numpy")
    noise = np.random.default_rng(1)
    logo, view = np.full((180, 320), 20, np.uint8), noise.integers(20, 220, (180, 320), np.uint8)
    logo[60:120, 120:200] = 230
    dark, blocks = view // 8, np.kron(noise.integers(0, 255, (9, 16), np.uint8), np.ones((20, 20), np.uint8))
    assert stills.in_front(logo, {1: dark, 3: view, 2: blocks}) == 3
    assert stills.in_front(logo, {1: dark, 2: blocks}) is None and stills.in_front(logo, {}) is None
    assert stills.in_front(view, {3: 255 - view}) is None  # the agency's picture shows something
    assert stills.in_front(logo, {2: logo + 1, 3: view}) is None  # its picture is from the camera as well


def test_the_still_to_show_is_kept(store):
    store.add(video_row("yt:" + "s" * 11, "Bodycam: foot chase", "s" * 11))
    check_new(HERE, store, lambda ids: dict.fromkeys(ids, ("overlay", [], ["POLICE"], 3)))
    assert store.all()[0]["front"] == 3


def test_what_somebody_found_out_counts_for_a_release_that_comes_later(store, tmp_path, monkeypatch):
    checked, report = tmp_path / "checked.json", "https://news.example/police-release-body-camera-footage"
    checked.write_text(json.dumps({"proofs": {"link:a": report}}))
    monkeypatch.setattr("bodycam.poller.CHECKED", checked)
    store.add(video_row("link:a", "Officer-involved shooting"))
    store.add(video_row("link:b", "Officer-involved shooting"))
    check_new(HERE, store, lambda ids: {})
    assert {v["id"]: v["proof"] for v in store.all()} == {"link:a": report, "link:b": ""}


def test_stored_releases_are_judged_again(store, tmp_path, monkeypatch):
    checked, read = tmp_path / "checked.json", tmp_path / "read.json"
    p, q, r = ("yt:" + letter * 11 for letter in "pqr")
    checked.write_text(json.dumps({"proofs": {p: "viewed", "link:z": ""}, "videos": {"link:z": "z" * 11}, "clocks": {r: "2026-11-12T00:44:24"}}))
    read.write_text(json.dumps({"when": "2026-12-30T00:00:00Z", "videos": {
        p: {"length": 61, "plays": "age", "recorded": "2026-11-28T23:55:00", "description": "In the 1200 block of Main Street."},
        r: {"length": 5, "recorded": "2026-11-12T08:44:24"},  # universal time, taken for local time
    }, "fronts": {"1": "", "2": "r" * 11, "3": ""}, "said": {"r" * 11: "On November 12, 2026, officers ran after a man in the 900 block of Oak Street\u2026"}, "silent": "p" * 11}))
    monkeypatch.setattr("bodycam.poller.CHECKED", checked)
    monkeypatch.setattr("bodycam.poller.READ", read)
    store.add(video_row(p, "Traffic stop", "p" * 11))
    store.add(video_row(q, "Deputies Now Equipped with Body Worn Cameras", "q" * 11))
    store.add(video_row(r, "Body camera: foot chase", "r" * 11))
    store.add(video_row("link:z", "Critical incident"))
    check_stored(HERE, store)
    now = {v["id"]: v for v in store.all()}
    assert {i: v["proof"] for i, v in now.items()} == {p: "viewed", r: "title", "link:z": ""}
    assert now["link:z"]["youtube_id"] == "z" * 11
    assert (now[p]["length"], now[p]["plays"], now[p]["recorded"], now[p]["place"]) == (61, "age", "2026-11-28T23:55:00", "1200 block of Main Street")
    assert now[r]["recorded"] == "2026-11-12T00:44:24"
    assert (now[r]["place"], now[r]["incident_date"]) == ("900 block of Oak Street", "2026-11-12")
    assert [v["sought_at"] for v in (now[p], now[r])] == ["2026-12-30T00:00:00Z"] * 2 and [v["id"] for v in store.silent(NOW)] == ["link:z"]
    assert (now[p]["front"], now[r]["front"]) == (None, 2)
    assert q in store.known("x")
    # What was read then is not read again, and does not undo what the server finds out itself.
    store.learn(p, plays="yes", length=62)
    check_stored(HERE, store)
    assert [(v["plays"], v["length"]) for v in store.all() if v["id"] == p] == [("yes", 62)]


def test_what_earlier_versions_took_for_proof_or_for_a_video_is_taken_back(store):
    p, q = "yt:" + "p" * 11, "yt:" + "q" * 11
    store.add(video_row(p, "Traffic Tuesday #trafficstop #bodycam", "p" * 11))
    store.add(video_row(q, "Traffic stop", "q" * 11))
    store.add(video_row("yt:videoseries", "Redacted BWC Video, 5000 block of Connecticut Avenue, NW", "videoseries"))
    store.record_checks({p: "title", q: "overlay", "yt:videoseries": "title"}, NOW)
    check_stored(HERE, store)
    assert {v["id"]: v["proof"] for v in store.all()} == {p: "", q: "overlay"}
    assert p in {r["id"] for r in store.unchecked(NOW)}  # Its stills may still prove it.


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


def test_a_city_can_only_hire_police_that_are_a_source(tmp_path):
    row = {"id": "x", "name": "City of X", "city": "Austin", "state": "TX", "lat": 30, "lon": -97, "kind": "rss", "source": "https://x.example", "home": "https://x.example"}
    (tmp_path / "a.json").write_text(json.dumps([{**row, "police": "y"}]))
    with pytest.raises(ValueError):
        load(tmp_path / "a.json")
    (tmp_path / "a.json").write_text(json.dumps([{**row, "police": "y"}, {**row, "id": "y"}]))
    assert load(tmp_path / "a.json")[0].police == "y"


@pytest.mark.parametrize("title", ["OIS 2025-12-01 at Greens Rd", "OIS 12.01.25", "OIS 12-1-2025", "OIS December 1, 2025"])
def test_incident_date_shapes(title):
    assert incident_date(title, "", datetime(2026, 12, 1, tzinfo=timezone.utc)) == date(2025, 12, 1)


RELEASED = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("title,text,day", [
    # A title often has the day of the release. What is shown came first.
    ("12/1/26 release of the shooting from 11/22/26", "", "2026-11-22"),
    ("Red Deer Circle shooting, 11/30/26", "On Tuesday, September 8, 2026, at approximately 9 a.m., officers", "2026-09-08"),
    ("Burglary, 11/3/26", "The first of them was on March 1, 2012.", "2026-11-03"),  # too long before
    ("Burglary, 11/3/26", "He has been wanted since November 20, 2026.", "2026-11-03"),
    # When the agency wrote it, or a court allowed it, is not when it happened.
    ("Shooting on Elm", "SAN ANTONIO (November 30, 2026) \u2013 Officers shot a man.", None),
    ("Shooting on Elm", "Media release: Monday, November 30, 2026. Officers shot a man on November 12.", "2026-11-12"),
    ("Randleman Road Video #5", "Pursuant to a court order filed on May 6, 2026, the department releases this.", None),
    ("Remains found", "Puyallup, WA \u2014 September 24, 2026 \u2014 On September 23, 2026, deputies went to a wooded area.", "2026-09-23"),
    ("Shooting", "MIDDLETOWN, CT (November 6, 2026): On Monday, November 2, 2026, detectives were asked to help.", "2026-11-02"),
    ("Shooting", "Clayton, MO (November 16, 2026): At 1:36 a.m., an officer heard gunshots.", "2026-11-16"),  # the day it was written
    ("Shooting", "Henderson, Nev. \u2013 (November 23, 2026) On November 22, 2026, at approximately 4:30 P.M., the police", "2026-11-22"),
    # A press release begins with its own day.
    ("News conference", "September 26, 2026 - The chief speaks about a shooting that occurred on Thursday, September 17, 2026.", "2026-09-17"),
    ("Officer hospitalized", "UPDATE November 20, 2026: Video Released\nBelow is the video of a sergeant who was attacked on November 16, 2026.", "2026-11-16"),
    ("Press Conference March 23rd 2026", "This is a recording of the press conference from 3/23/26 about the shooting which occurred on March 12, 2026.", "2026-03-12"),
    ("Shooting", "August 20, 2026\nUpdate\nOn Tuesday, August 18, 2026, the Chief of Police authorized the release of the names.\nOn August 15, 2026, officers", "2026-08-15"),
    ("Burglary", "November 20, 2026\nOfficers caught two men. They are to appear in court on December 11, 2026.", "2026-11-20"),
    ("Shooting--November 19, 2026", "November 19, 2026\n\nFOR IMMEDIATE RELEASE\n\nOfficers late Wednesday night shot a gunman.", "2026-11-18"),
    ("Shooting--November 19, 2026", "November 19, 2026\n\nFOR IMMEDIATE RELEASE\n\nAround 10 p.m. Thursday, a deputy was shot at.", "2026-11-19"),
    ("Shooting", "November 19, 2026\n\nA man who fired on an officer early this morning is in hospital. He had fled on Saturday night.", "2026-11-19"),
    ("Burglary", "November 19, 2026\nOn Friday he will appear in court.", "2026-11-19"),
    # In January and February people still write the old year.
    ("Critical Incident Video 1-09-2026", "Deputy Involved Shooting 1-09-2025, Hemet, California", "2026-01-09"),
    # Without a year, it is the one that fits.
    ("Sept. 5 pursuit", "", "2026-09-05"), ("Pursuit, December 24", "", None),
    ("Pursuit", "On Friday, September 4, deputies chased a car.", "2026-09-04"),
    ("Pursuit", "On Friday, September 5, deputies chased a car.", None),  # no Friday
    ("Pursuit", "Stop by the 1200 block of March 5 Avenue on December 24.", None),
    ("Pursuit", "Join us on November 5. There will be food.", None),
    # Names of files.
    ("BodyCam CarWashShooting 10 09 21", "", "2021-10-09"), ("BWC 393 03112026 2", "", "2026-03-11"), ("OIS 011926 FINAL", "", "2026-01-19"),
    ("Fatal Crash Investigation 20220103 - 13", "", "2022-01-03"), ("B88 Allen at Mariner 06 17 24 1528 hours", "", "2024-06-17"),
    ("20180503 Media Release Body Camera Video", "", None), ("02152023 CIB Gray", "", None),
    ("Extraction 1 1 10 18 to metro", "", None), ("1200 S 10 20 block", "", None), ("Case 20-123456", "", None),
    ("Dash Camera 2 01 14 2020", "", "2020-01-14"), ("State of the City Part 2 4 10 2024", "", None),
])
def test_which_date_is_the_incidents(title, text, day):
    found = incident_date(title, text, RELEASED)
    assert (found and found.isoformat()) == day


def test_a_date_without_a_year_needs_to_know_the_release():
    # Out some time in 2026, so that a September can be of two years.
    summer = datetime(2026, 7, 1, tzinfo=timezone.utc)
    assert incident_date("Pursuit, April 5", "", RELEASED) == date(2026, 4, 5)
    assert incident_date("Pursuit, December 5", "", summer, off=183) is None
    assert incident_date("Pursuit 9/5/26", "", summer, off=183) == date(2026, 9, 5)
    assert incident_date("Pursuit 9/5/26", "", summer) is None


def test_the_agencys_day_puts_a_misread_clock_right(store):
    store.add({**video_row("yt:" + "p" * 11, "Traffic stop", "p" * 11), "incident_date": "2026-06-20", "published": "2026-12-01T00:00:00Z"})
    check_new(HERE, store, lambda ids: dict.fromkeys(ids, ("overlay", [["2026-08-20 10:00:00"], ["no clock"]], ["SEPTEMBER 5, 2026"])))
    assert [v["recorded"] for v in store.all()] == ["2026-06-20T10:00:00"]


def test_the_picture_of_a_video_is_one_more_still(store):
    store.add(video_row("yt:" + "p" * 11, "Traffic stop", "p" * 11))
    shot = [f"{NOW - timedelta(days=3):%Y-%m-%d} 10:00:00 -0600", "AXON BODY 3 X60A0524C"]
    check_new(HERE, store, lambda ids: dict.fromkeys(ids, ("overlay", [[], [], []], shot)))
    assert [v["recorded"][11:] for v in store.all()] == ["10:00:00"]


def test_half_an_address_is_read_again(store):
    was = {  # as an earlier version stored it, in which text, and as it is now
        "a": ("2500 block of North", "in the 2500 block of North 37th Street", "2500 block of North 37th Street"),
        "b": ("700 block of West", "in the 700 block of West\u2026", None),
        "c": ("1700 block of Arlington. The", "in the 1700 block of Arlington. The caller", "1700 block of Arlington"),
        "d": ("2400 S. Rockwell", "in the 2600 block of West Elm Street", "2400 S. Rockwell"),  # the source's own
        "e": (None, "in the 900 block of Oak Street", "900 block of Oak Street"),
    }
    for letter, (place, text, _) in was.items():
        store.add({**video_row("yt:" + letter * 11, f"Shooting {letter}", letter * 11), "place": place, "description": f"Officers were {text}"})
    check_stored(HERE, store)
    assert {v["youtube_id"][0]: v["place"] for v in store.all()} == {letter: place for letter, (_, _, place) in was.items()}


def test_stored_days_are_read_again(store):
    late = "2026-12-01T00:00:00Z"
    store.add({**video_row("yt:" + "p" * 11, "Shooting on Elm, 11/30/26", "p" * 11), "description": "On September 8, 2026, officers", "incident_date": "2026-11-30", "published": late})
    store.add({**video_row("yt:" + "q" * 11, "Pursuit", "q" * 11), "incident_date": "2026-06-20", "published": late})
    store.learn("yt:" + "q" * 11, recorded="2026-08-20T10:00:00")
    check_stored(HERE, store)
    now = {v["id"][3]: (v["incident_date"], v["recorded"]) for v in store.all()}
    # A day that is not in the words any more was given by hand, and stays.
    assert now == {"p": ("2026-09-08", None), "q": ("2026-06-20", "2026-06-20T10:00:00")}
    page = replace(agency(), kind="html")
    store.add({**video_row("link:z", "Shooting on Elm, 11/30/26"), "description": "On September 8, 2026, officers", "incident_date": "2026-11-30", "published": late})
    check_stored([page], store)
    assert {v["id"]: v["incident_date"] for v in store.all()}["link:z"] == "2026-11-30"  # the page has its own line for it


def test_a_clock_beats_the_day_of_a_release_but_not_a_pages_own(store):
    row = {**video_row("yt:" + "p" * 11, "Red Deer Circle shooting, 11/30/26", "p" * 11), "incident_date": "2026-11-30", "published": "2026-12-01T00:00:00Z"}
    store.add(row)
    store.learn(row["id"], recorded="2026-11-04T10:00:00")
    store.record_checks({row["id"]: "overlay"}, NOW)
    assert [i.happened for i in Catalog(HERE, store).incidents] == ["2026-11-04"]
    assert [i.happened for i in Catalog([replace(agency(), kind="html")], store).incidents] == ["2026-11-30"]


def test_a_title_card_gives_the_day_if_the_words_do_not(store):
    video = "yt:" + "p" * 11
    store.add({**video_row(video, "Bodycam: shooting on Elm", "p" * 11), "published": "2026-12-01T00:00:00Z"})
    store.learn(video, card="CRITICALINCIDENT\nSEPT5,2026")
    store.record_checks({video: "title"}, NOW)
    assert [i.happened for i in Catalog(HERE, store).incidents] == ["2026-09-05"]


# Reports on every case in a state

CT_INDEX = """<p><a href="/dcj/-/media/dcj/other.pdf">Before the list</a></p><div id="mainContent">
<p><a href="/dcj/-/media/dcj/inspector-general/reports/09022026-doe.pdf?rev=1">Report concerning the death of Pat Doe in Bristol on October 12, 2025, by the Bristol Police Department</a></p>
<p><a href="/dcj/whats-news/2019---january">An older report on a page</a></p></div>"""
CT_REPORT = """<time datetime="2026-09-03"></time>TABLE OF CONTENTS INTRODUCTION ..... 1\fINTRODUCTION On October 12, 2025, at approximately 10:30 p.m., Officer Alec Iurato of
the Bristol Police Department shot Pat Doe on Redstone Hill Road. To view Officer Iurato's BWC, click <a href="https://youtu.be/iiiiiiiiiii">here</a>. Mr. Doe died the same night. """ + "The officers had been called to the house. " * 8


def test_connecticut_reader():
    base = "https://portal.ct.gov/dcj/reports"
    link = "https://portal.ct.gov/dcj/-/media/dcj/inspector-general/reports/09022026-doe.pdf"
    pages = {base: CT_INDEX, link: CT_REPORT}
    (case,) = READERS["connecticut"](base, pages.__getitem__, set())
    assert (case.id, case.title, case.place) == (f"link:{link}", "Officer-involved shooting, Bristol police", "Bristol")
    assert case.incident == date(2025, 10, 12) and case.published.date() == date(2026, 9, 2) and case.bodycam
    assert case.description.startswith("On October 12, 2025, at approximately 10:30 p.m., Officer Alec Iurato") and "click" not in case.description
    del pages[link]  # a report that is known is not opened again
    assert list(READERS["connecticut"](base, pages.__getitem__, {case.id})) == []
    with pytest.raises(FeedError):
        list(READERS["connecticut"](base, lambda url: "<p>A new layout</p>", set()))


DE_INDEX = """<tr><td>{}</td><td>Cpl. Smith</td><td>Pat Doe</td><td>January 13, 2024</td><td><a href="/use-of-force/report-of-the-department-{}/">View</a></td></tr>"""
DE_REPORT = """<script>{"datePublished":"2024-11-20T10:00:00"}</script><h2>Facts</h2><p>Cpl. Dana Smith fired her weapon<sup>1</sup> on 11<sup>th</sup> Street.</p><h2>Conclusion</h2>
<p>The force was justified.</p><a href="https://youtu.be/ddddddddddd">Video: Body-worn camera footage from Cpl. Smith</a>"""


def test_delaware_reader():
    base = "https://attorneygeneral.delaware.gov/use-of-force/"
    pages = {base: DE_INDEX.format("Wilmington Police Department", 1) + DE_INDEX.format("Delaware State Police", 2)}
    pages |= {f"{base}report-of-the-department-1/": DE_REPORT, f"{base}report-of-the-department-2/": DE_REPORT.replace("Video: Body-worn camera footage from Cpl. Smith", "Tesla camera")}
    one, two = READERS["delaware"](base, pages.__getitem__, set())
    assert (one.id, one.title, one.place) == ("dedoj:report-of-the-department-1", "Officer-involved shooting, Wilmington police", "Wilmington")
    assert one.incident == date(2024, 1, 13) and one.published.date() == date(2024, 11, 20) and one.dated and one.bodycam
    assert one.description == "Cpl. Dana Smith fired her weapon on 11th Street."
    assert two.title.endswith(", State Police") and two.place is None and two.bodycam is False  # nobody's body camera
    assert list(READERS["delaware"](base, pages.__getitem__, {one.id, two.id})) == []


ISP = "https://ispvideos.illinois.gov/officer-involved-critical-incidents.html"
ISP_PAGE = '<div data-api-url="/content/forces.model.json"></div><div data-api-url="/content/state&#x20;police.model.json"></div>'
ISP_VIDEO = "https://ispvideos.illinois.gov/media/videos/"


def isp_list(*items):
    return json.dumps({"listItems": [
        {"title": title, "url": f"/content/soi/ispvideos/en/media/videos/{page}.html", "pageDate": day, "date": "Wednesday, October 28, 2026"} for title, page, day in items]})


def test_a_car_is_not_found_where_it_was_stolen():
    sheriff = agency(name="Ventura County Sheriff's Office", city="Ventura County", state="CA", lat=34.36, lon=-119.13)
    where = lambda text: locate(sheriff, "Stolen vehicle recovered", text).city
    assert where("Two teens fled from deputies in a vehicle stolen from the City of Oxnard.") == "Ventura County"
    assert where("Deputies saw a car that was stolen out of Oxnard, California, in Moorpark.") == "Moorpark"
    assert where("Deputies saw a stolen vehicle in the city of Fillmore.") == "Fillmore"


def test_a_city_outside_the_county_of_its_name():
    county = agency(city="St. Louis County", state="MO", lat=38.653, lon=-90.242)
    told = "Officers of the St. Louis Metropolitan Police followed a car that stopped in the City of St. Louis. It crashed at Main Street in the city of Jennings."
    assert locate(county, "Critical incident briefing", told).city == "Jennings"
    assert locate(county, "Officer-involved shooting", "It occurred at St. Louis Lambert International Airport.").city == "St. Louis County"
    assert locate(agency(city="Pinellas County", state="FL", lat=27.893, lon=-82.725), "Deputy involved shooting in St. Petersburg", "").city == "St. Petersburg"
    assert [find_city("IL", f"Shooting in {name}") for name in ("St Charles", "Saint Charles", "East St. Louis")] == ["St. Charles", "St. Charles", "East Saint Louis"]  # as the map spells them


def test_illinois_reader(store):
    pages = {ISP: ISP_PAGE, "https://ispvideos.illinois.gov/content/state police.model.json": isp_list(), "https://ispvideos.illinois.gov/content/forces.model.json": isp_list(
        ("St. Charles, IL 12-01-24", "stcharles_12-01-2024-mp4", "Sunday, December 01, 2024"),
        ("La Salle , IL 07-04-2026", "lasalle_county_07-04-2026-mp4", "Saturday, July 04, 2026"),
        ("How to ask for a record", "records", "Saturday, July 04, 2026"))}
    one, two = READERS["illinois"](ISP, pages.__getitem__, set())
    assert (one.id, one.title, one.place, one.incident) == (f"link:{ISP_VIDEO}stcharles_12-01-2024-mp4.html", "St. Charles critical incident", "St. Charles", date(2024, 12, 1))
    assert one.published.date() == date(2026, 10, 28) and one.dated and one.bodycam is None  # the video shows whether it is one
    assert (two.title, two.place) == ("La Salle County critical incident", "La Salle County")
    # Videos that carry one day all together came out before the site existed.
    pages["https://ispvideos.illinois.gov/content/state police.model.json"] = isp_list(*((f"Pekin, IL 0{n}-01-2025", f"pekin-{n}", f"{n}/1/2025") for n in range(1, 4)))
    old = list(READERS["illinois"](ISP, pages.__getitem__, set()))
    assert [(u.published.date(), u.dated) for u in old] == [(u.incident, False) for u in old] and len(old) == 5
    with pytest.raises(FeedError):
        list(READERS["illinois"](ISP, lambda url: "<p>A new layout</p>", set()))
    # Towns are found however "Saint" is written, and the county as the map spells it.
    state = agency(id="isp", city="Springfield", state="IL", lat=39.8, lon=-89.64, kind="illinois", source=ISP, curated=True, statewide=True)
    for u in (one, two):
        _keep(state, u, store, NOW)
    assert sorted((v["city"], round(v["lat"])) for v in store.all()) == [("LaSalle County", 41), ("St. Charles", 42)]


LETTERS = "https://www.da17colorado.gov/Officer-Involved-Shooting-Letters"
LETTER = """<time datetime="2022-09-05"></time>COLORADO'S 17TH JUDICIAL DISTRICT
For Immediate Release:
{released}
Decision Letter:
Attached is the decision letter issued by District Attorney Brian Mason related to the shooting death of Pat Doe
on {day}. The incident involved {force} Police Officers Lee Smith and Dana Jones.
{video}
# # #
District Attorney Mason assumed the oath of office on January 12, 2021.September 5, 2022
Chief Lee Brown
Re: The officer-involved shooting of Pat Doe, occurring on {day}
Dear Chief Brown,
{facts}"""
FACTS = """FACTUAL SUMMARY
On the evening of the shooting, Officer Smith was sent to an apartment because of a man with a knife who
had threatened his neighbors.1 She knocked on the door and waited, and nobody answered it for a while.
Aerial view of the apartment building, taken from Exhibit 7
2
The door opened and the man ran at the officers. Officer Jones yelled "drop it!"2 and fired twice.
Officers began to help him at once. He died in the hospital.
LEGAL ANALYSIS
The prosecutor must show that the force was not justified."""


def letter(**more):
    return LETTER.format(**dict(released="September 5, 2022", day="June 1, 2022", force="Thornton", facts=FACTS, video='The body-worn camera video is <a href="https://share.example/1">linked here</a>.') | more)


def test_colorado_17th_reader():
    site = "https://www.da17colorado.gov/userfiles/"
    links = [("a/Letter1.pdf", "Decision Letter September 5, 2022"), ("a/Letter1(1).pdf", "Decision Letter"), ("b/Letter2.pdf", "Letter"), ("c/Letter3.pdf", "Letter"),
             ("d/Letter4.pdf", "Letter"), ("e/Letter5.pdf", "Letter, July 1, 2019"), ("f/Budget.pdf", "Budget")]
    pages = {LETTERS: "".join(f'<a href="/userfiles/{href}">{label}</a>' for href, label in links)}
    pages |= {f"{site}a/Letter1.pdf": letter(), f"{site}a/Letter1(1).pdf": letter(), f"{site}b/Letter2.pdf": letter(video="No camera recorded it.", day="May 2, 2022"),
              # A scan: only the first page tells anything, and its year is wrong.
              f"{site}c/Letter3.pdf": letter(day="May 10, 2022", released="September 5, 2021", force="Northglenn", facts="", video='The body-worn camera video: <a href="https://youtu.be/vvvvvvvvvvv">video</a>')}
    read = lambda known=(): list(READERS["colorado_17th"](LETTERS, lambda url: pages[url] if url in pages else no_answer(url), set(known)))
    with pytest.raises(FeedError):  # one letter does not open, and the next check tries again
        read()
    pages[f"{site}d/Letter4.pdf"] = letter(day="April 3, 2022")
    one, again, without, scan, last = read()
    assert (one.id, one.title, one.place, one.incident) == (f"link:{site}a/Letter1.pdf", "Officer-involved shooting", "Thornton", date(2022, 6, 1))
    assert one.published.date() == date(2022, 9, 5) and one.dated and one.bodycam and one.youtube_id is None
    assert one.description == (
        "On the evening of the shooting, Officer Smith was sent to an apartment because of a man with a knife who had threatened his neighbors."
        " She knocked on the door and waited, and nobody answered it for a while.\n\n"
        'The door opened and the man ran at the officers. Officer Jones yelled "drop it!" and fired twice. Officers began to help him at once. He died in the hospital.')
    assert again.bodycam is False and without.bodycam is False  # linked twice, and nobody's body camera
    assert scan.youtube_id == "v" * 11 and scan.place == "Northglenn" and scan.published.date() == date(2022, 9, 5)
    assert scan.description.startswith("Attached is the decision letter") and "Pat Doe on May 10, 2022." in scan.description
    assert read({u.id for u in (one, again, without, scan, last)}) == []
    with pytest.raises(FeedError):
        list(READERS["colorado_17th"](LETTERS, lambda url: "<p>A new layout</p>", set()))


def no_answer(url):
    raise FeedError(f"{url}: 503")


def test_a_long_account_is_kept_whole(store, tmp_path, monkeypatch):
    told = "On June 1, 2026, officers responded to a call in the 100 block of Elm Street. " * 110
    _keep(agency(), Upload("link:long", "Officer-involved shooting", told, "https://e.com/long", NOW), store, NOW)
    assert len(store.description("link:long")) > 8000
    # Earlier versions kept 4,000 characters.
    store.add(video_row("link:cut", "Officer-involved shooting") | {"description": told[:4000]})
    store.learn("link:cut", told="https://e.com/cut", told_at="2026-12-01T00:00:00Z")
    (tmp_path / "accounts.json").write_text(json.dumps({"when": "2027-01-01T00:00:00Z", "texts": {"link:cut": ["https://e.com/cut", told]}}))
    monkeypatch.setattr(poller, "ACCOUNTS", tmp_path / "accounts.json")
    check_stored(HERE, store)
    assert store.description("link:cut") == told


def test_a_page_without_a_video_stays_away(store, tmp_path, monkeypatch):
    page = "https://police.example/only-on-request"
    store.add(video_row(f"link:{page}", "Shooting of October 1"))
    (tmp_path / "found.json").write_text(json.dumps({"when": "2026-12-30T00:00:00Z", "nothing": {}, "not_footage": {"x": f"link:{page}"}, "videos": {}}))
    monkeypatch.setattr(poller, "FOUND", tmp_path / "found.json")
    take_in(HERE, store)
    assert store.all() == [] and not _keep(agency(), Upload(f"link:{page}", "Shooting of October 1", "", page, NOW), store, NOW)
