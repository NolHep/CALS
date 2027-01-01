"""The site: what is listed, found, followed and reported."""

import json
import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as ET

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from bodycam import indexnow, pages, push
from bodycam.app import create_app
from bodycam.catalog import Catalog, Place, key_of, locate_zip, miles
from bodycam.poller import ask_player, check_stored, poll_all, read_posts
from bodycam.models import FeedError
from bodycam.registry import Agency, load
from bodycam.store import Store, stamp

NOW = datetime.now(timezone.utc)
SITE = "https://map.example"
SHOT, CHASE, CRASH, BRIEF = (letter * 11 for letter in "acdp")


def agency(**kw):
    base = dict(id="apd", name="Austin Police Department", city="Austin", state="TX", lat=30.27, lon=-97.74, kind="youtube",
                source="UUapd", home="https://www.youtube.com/@AustinPolice", group="official youtube")
    return Agency(**{**base, **kw})


AGENCIES = [
    agency(),
    agency(id="apd-archive", name="City of Austin, Internet Archive copy", kind="internet_archive", source="aus", home="https://archive.org/details/aus"),
    agency(id="hpd", name="Houston Police Department", city="Houston", lat=29.76, lon=-95.37, home="https://www.youtube.com/@houstonpolice"),
    agency(id="nyag", name="New York Attorney General, Special Investigation", city="Albany", state="NY", lat=42.65, lon=-73.75,
           kind="rss", source="https://ag.example/feed", home="https://ag.example", group="oversight", statewide=True),
]


def row(video_id, title, agency_id="apd", days=1, **more):
    place = {"hpd": ("Houston", 29.76, -95.37), "nyag": ("Rochester", 43.16, -77.61)}.get(agency_id, ("Austin", 30.27, -97.74))
    youtube = more.pop("youtube", video_id)
    base = dict(id=f"yt:{youtube}" if youtube else video_id, agency_id=agency_id, title=title, description="", url="https://www.youtube.com/watch?v=" + video_id if youtube else "https://ag.example/r",
                youtube_id=youtube, published=stamp(NOW - timedelta(days=days)), dated=1, incident_date=None, place=None, city=place[0], lat=place[1], lon=place[2],
                located=1, first_seen=stamp(NOW - timedelta(days=days)))
    return base | more


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "b.sqlite3"))
    for r in (
        row(SHOT, "Bodycam: 100% real shooting on Main Street", incident_date="2026-10-04", length=61, watched=2800),
        row(CHASE, "Bodycam: Pursuit ends at a donut shop", days=200, length=600, watched=5),
        row(CRASH, "Bodycam: Rollover crash", "hpd", days=40),
        row("ny:1", "Death of Pat Doe", "nyag", days=3, youtube=None, description="Released body-worn camera footage of the death of Pat Doe, who died on October 4, 2026 following an encounter with police in Rochester."),
        row(BRIEF, "Officer-involved shooting briefing", "hpd", days=2),
    ):
        s.add(r)
    s.record_checks({f"yt:{SHOT}": "title", f"yt:{CHASE}": "overlay", f"yt:{CRASH}": "title", "ny:1": "description", f"yt:{BRIEF}": ""}, NOW)
    yield s
    s.close()


@pytest.fixture
def client(store):
    return TestClient(create_app(AGENCIES, store, poll_minutes=0, site=SITE), follow_redirects=False)


def found(client, **asked):
    answer = client.get("/api/incidents", params=asked)
    assert answer.status_code == 200, answer.text
    return [i["videos"][0]["key"] for i in answer.json()["incidents"]]


def listed(page):
    return re.findall(r'<li data-key="([\w-]+)"', page.text)


def test_a_still_from_the_camera_stands_in_for_a_logo(store):
    def picture(video):
        home = TestClient(create_app(AGENCIES, store, poll_minutes=0, site=SITE)).get("/").text
        return re.search(rf"i\.ytimg\.com/vi/{video}/mq(\w+)\.jpg", home)[1]

    assert picture(CRASH) == "default"
    store.learn(f"yt:{CRASH}", front=2)
    assert picture(CRASH) == "2"
    store.learn(f"yt:{CRASH}", plays="age")  # YouTube shows it to adults only
    assert picture(CRASH) == "default"
    store.learn(f"yt:{SHOT}", front=3)
    assert picture(SHOT) == "default"  # a still of a shooting may show anything
    store.learn(f"yt:{CHASE}", front=1)
    assert picture(CHASE) == "1"
    store.add(row(CHASE, "Bodycam: Pursuit ends at a donut shop", days=200, description="The driver was pronounced dead at the scene."))
    assert picture(CHASE) == "default"


NY = key_of("ny:1")


@pytest.mark.parametrize("asked,keys", [
    ({}, [SHOT, NY, CRASH, CHASE]),
    ({"unproven": 1}, [SHOT, BRIEF, NY, CRASH, CHASE]),
    ({"days": 90}, [SHOT, NY, CRASH]),
    ({"topic": "shooting"}, [SHOT]),
    ({"q": "100%"}, [SHOT]),
    ({"q": "bodycam of a police chase"}, [CHASE]),  # another word for a pursuit
    ({"q": "austin shootings"}, [SHOT]),
    ({"q": "APD"}, [SHOT, CHASE]),
    ({"q": "man"}, []),  # not Main Street
    ({"location": "Austin, TX"}, [SHOT, CHASE]),
    ({"location": "texas"}, [SHOT, CRASH, CHASE]),
    ({"location": "rochester, new york"}, [NY]),
    ({"location": "Buffalo, NY"}, []),
    ({"location": "77002"}, [CRASH, SHOT, CHASE, NY]),  # closest first
    ({"near": "43,-77"}, [NY, CRASH, SHOT, CHASE]),
    ({"agency": "austin-police-department-tx"}, [SHOT, CHASE]),
    ({"here": 1}, [SHOT, CRASH, CHASE]),
    ({"sort": "watched"}, [SHOT, CHASE, NY, CRASH]),
    ({"sort": "long"}, [CHASE, SHOT, NY, CRASH]),
])
def test_what_is_found(client, asked, keys):
    assert found(client, **asked) == keys


@pytest.mark.parametrize("wrong", [{"location": "Nowhereville"}, {"topic": "nope"}, {"sort": "nope"}, {"agency": "nope"}, {"near": "x"}, {"days": "x"}])
def test_a_wrong_filter_is_refused_not_ignored(client, wrong):
    assert client.get("/api/incidents", params=wrong).status_code == 400
    if "location" not in wrong:
        page = client.get("/" if "agency" not in wrong else "/agency/nope", params=wrong)
        assert page.status_code in (400, 404) and not listed(page)


def test_home(client):
    page = client.get("/")
    assert listed(page) == [SHOT, NY, CRASH, CHASE]
    assert "4 videos of 4 incidents, published by 3 US agencies" in page.text
    assert "Show 1 unconfirmed" in page.text and "Not confirmed" not in page.text
    assert "Officer-involved" not in page.text
    everything = client.get("/", params={"unproven": 1}).text
    assert everything.count("Not confirmed") == 1 and "Hide unconfirmed" in everything and 'type="hidden" name="unproven"' in everything
    assert f'<a href="/v/{SHOT}/100-real-shooting-on-main-street-austin">100% real shooting on Main Street</a>' in page.text
    assert "Happened Oct 4, 2026, released" in page.text and "1:01 \u00b7 2.8K views" in page.text
    assert "Pat Doe died on October 4, 2026" in page.text and "On the agency&#x27;s site" in page.text


def test_only_what_just_came_out_can_be_new_to_a_visitor(client, store):
    store.add(row("e" * 11, "Bodycam: Burglary on Elm Street", days=300, first_seen=stamp(NOW)))
    store.record_checks({"yt:" + "e" * 11: "overlay"}, NOW)
    page = TestClient(create_app(AGENCIES, store, poll_minutes=0)).get("/tx/austin").text
    assert re.search(f'<li data-key="{SHOT}" data-seen="[^"]+">', page) and f'<li data-key="{"e" * 11}">' in page


def test_what_people_type_is_never_markup(client):
    for path in ("/", "/tx", "/agency/austin-police-department-tx"):
        page = client.get(path, params={"q": '"><script>alert(1)</script>'})
        assert page.status_code == 200 and "<script>alert" not in page.text


def test_a_search_for_a_place_goes_to_its_page(client):
    to = lambda **asked: client.get("/", params=asked).headers.get("location")
    assert to(q="Houston") == to(location="houston tx") == "/tx/houston"
    assert to(q="texas", topic="crash") == "/tx?topic=crash"
    assert to(location="Austin", q="chase") == "/tx/austin?q=chase"
    assert to(agency="austin-police-department-tx", days="30") == "/agency/austin-police-department-tx?days=30"
    # Several towns have this name, and none of them has footage.
    which = client.get("/", params={"q": "Springfield"}).text
    assert "Which one?" in which and 'href="/il/springfield"' in which and 'href="/mo/springfield"' in which


def test_a_word_that_is_also_a_town_without_footage_finds_the_incidents(client, store):
    store.add(row("w" * 11, "Bodycam: shooting of Pat Woodworth", "hpd"))
    store.record_checks({"yt:" + "w" * 11: "title"}, NOW)
    site = TestClient(create_app(AGENCIES, store, poll_minutes=0, site=SITE), follow_redirects=False)
    page = site.get("/", params={"q": "woodworth"})
    assert listed(page) == ["w" * 11] and '<p>Looking for the town? <a href="/la/woodworth">Woodworth, LA</a></p>' in page.text
    assert site.get("/", params={"q": "woodworth la"}).headers["location"] == "/la/woodworth"
    assert client.get("/", params={"q": "woodworth"}).headers["location"] == "/la/woodworth"  # nothing has the word


def test_a_search_without_an_exact_answer_shows_the_closest(client):
    page = client.get("/", params={"q": "chase near a bakery"})
    assert listed(page) == [CHASE] and "These have \u201cchase\u201d" in page.text
    assert "/api/places?q=chase\"" in page.text  # the map shows the same
    nothing = client.get("/", params={"q": "zebra"})
    assert nothing.status_code == 200 and not listed(nothing) and "Nothing found" in nothing.text or "Try a city" in nothing.text
    near = client.get("/", params={"q": "77002"})
    assert listed(near)[0] == CRASH and "Closest to 77002" in near.text and "162 miles" not in listed(near)
    assert 'data-places="/api/places?"' in near.text and "miles away" in near.text


def test_place_pages(client):
    page = client.get("/tx/austin")
    assert listed(page) == [SHOT, CHASE] and "<h1>Austin, TX</h1>" in page.text
    assert 'href="/agency/austin-police-department-tx"' in page.text and 'data-follow="tx/austin"' in page.text
    assert client.get("/TX/austin").headers["location"] == "/tx/austin"
    state = client.get("/tx")
    assert "<h1>Texas</h1>" in state.text and '<a href="/tx/austin">Austin</a> 2' in state.text
    # A town with nothing of its own shows what is closest and says so.
    empty = client.get("/tx/waco")
    assert empty.status_code == 200 and "No footage from Waco, TX yet" in empty.text and listed(empty)[0] == SHOT
    for path in ("/zz", "/tx/nowhere", "/v/nope", "/agency/nope", "/report?id=nope", "/release?id=nope", "/channel?id=nope"):
        assert client.get(path).status_code == 404, path


@pytest.fixture
def county(store):
    """A sheriff whose title cards name the town, or do not."""
    sheriff = agency(id="hcso", name="Harris County Sheriff's Office", city="Harris County", lat=29.83, lon=-95.44, home="https://www.youtube.com/@HCSOTexas")
    at = dict(city="Harris County", lat=29.83, lon=-95.44)
    for video, day, card in (("s" * 11, "2026-10-01", "Critical Incident\nDeputy-InvolvedShooting\nPASADENA,TX"), ("t" * 11, "2026-10-09", "HARRIS\nCOUNTY\nIn-CustodyDeath")):
        store.add(row(video, f"Critical Incident Video, {day}", "hcso", days=9, incident_date=day) | at)
        store.learn(f"yt:{video}", card=card)
        store.record_checks({f"yt:{video}": "overlay"}, NOW)
    return [*AGENCIES, sheriff]


def test_a_county_has_what_happened_in_its_towns(county, store):
    client = TestClient(create_app(county, store, poll_minutes=0))
    page = client.get("/tx/harris-county").text
    assert re.findall(r"<h3><a [^>]+>(.*?)</a></h3>\s*<p>(.*?) \u00b7", page.replace("Happened", "\u00b7")) == [("Deputy-involved shooting", "Pasadena, TX")]
    assert "In-custody death" in page and "Harris County, TX \u00b7" not in page  # which goes without saying there
    town = client.get("/tx/pasadena").text
    assert "Deputy-involved shooting" in town and "In-custody death" not in town
    assert '<a href="/agency/harris-county-sheriffs-office-tx">' in town  # who published it
    # Each place says how many incidents its own page has.
    assert '<a href="/tx/harris-county">Harris County, TX</a> 2' in town and '<a href="/tx/houston">Houston, TX</a> 1' in town
    assert '<a href="/tx/harris-county">Harris County</a> 2' in client.get("/tx").text
    assert {p["name"]: p["incidents"] for p in client.get("/api/places?location=tx").json()["places"]} == {"Austin, TX": 2, "Houston, TX": 1, "Pasadena, TX": 1, "Harris County, TX": 1}
    assert found(client, topic="shooting", location="harris county tx") == ["s" * 11] and found(client, q="pasadena shooting") == ["s" * 11]


def test_followers_of_a_county_hear_of_its_towns(county, store):
    i = next(i for i in Catalog(county, store).incidents if i.city == "Pasadena")
    assert push._about(i) == {"tx", "tx/pasadena", "tx/harris-county", "agency/harris-county-sheriffs-office-tx"}


def test_an_agency_and_the_archives_copy_of_it_are_one(client):
    page = client.get("/agency/austin-police-department-tx").text
    assert "Internet Archive copy" in page and ">YouTube channel<" in page and "Follow Austin Police Department" in page
    assert "https://www.youtube-nocookie.com/embed/videoseries?list=UUapd" in page
    assert client.get("/channel?id=apd-archive").headers["location"] == "/agency/austin-police-department-tx#channel"
    assert "videoseries" not in client.get("/agency/new-york-attorney-general-ny").text
    assert "list=PLx" in pages.channel(Catalog([agency(source="UUx PLx")], _empty()).by_source["apd"])
    assert "list=UUx" in pages.channel(Catalog([agency(source="UUx PLx PLy")], _empty()).by_source["apd"])


def test_a_federal_police_force_is_not_the_citys_own():
    by_source = Catalog(load(), _empty()).by_source
    assert by_source["us-park-police"].name == "US Park Police"
    assert by_source["dc-mpd"] is by_source["yt-officialdcpolice"]


def test_a_report_that_describes_the_footage_is_linked(store):
    store.record_checks({f"yt:{BRIEF}": "https://news.example/a?b&c"}, NOW)
    client = TestClient(create_app(AGENCIES, store, poll_minutes=0, site=SITE))
    assert BRIEF in found(client)
    assert '<dt>Body camera</dt><dd><a href="https://news.example/a?b&amp;c">Described in a news report</a></dd>' in client.get(f"/v/{BRIEF}").text


def test_titles_in_mathematical_letters_are_made_plain(tmp_path):
    path, bold = str(tmp_path / "b.sqlite3"), "".join(chr(ord(c) - 65 + 0x1D400) if c.isupper() else chr(ord(c) - 97 + 0x1D41A) if c.isalpha() else c for c in "Felon Arrested \u2013 1/2")
    store = Store(path)
    store.add(row(CHASE, bold))
    assert store.all()[0]["title"] == "Felon Arrested \u2013 1/2"
    store._conn.execute("UPDATE videos SET title = ?", (bold,))
    store._conn.commit()
    assert Store(path).all()[0]["title"] == "Felon Arrested \u2013 1/2"


def test_a_video_is_said_to_be_from_the_channel_it_is_on(store):
    """A city can post what its police filmed."""
    store.add(row("ia:7", "Bodycam: Traffic stop on Lamar", "apd-archive", days=300, youtube=None, page_url="https://archive.org/details/7"))
    store.record_checks({"ia:7": "title"}, NOW)
    client = TestClient(create_app(AGENCIES, store, poll_minutes=0, site=SITE), follow_redirects=False)
    where = '<dt>Published by</dt><dd><a href="/agency/austin-police-department-tx">%s</a></dd>'
    key = found(client, q="lamar")[0]
    assert where % "City of Austin" in client.get(client.get(f"/v/{key}").headers.get("location", f"/v/{key}")).text
    assert where % "Austin Police Department" in client.get(client.get(f"/v/{SHOT}").headers.get("location", f"/v/{SHOT}")).text


def _empty():
    return Store(":memory:")


def test_a_known_case_is_found_by_its_name(store, tmp_path, monkeypatch):
    names = tmp_path / "names.json"
    names.write_text(json.dumps({f"yt:{CRASH}": {"name": "Jane O'Roe", "by": "Harris County District Attorney", "source": "https://da.example/roe.pdf", "happened": "2026-03-04"}}))
    monkeypatch.setattr("bodycam.catalog.NAMES", names)
    client = TestClient(create_app(AGENCIES, store, poll_minutes=0, site=SITE), follow_redirects=False)
    assert found(client, q="jane o'roe") == found(client, q="JANE OROE") == [CRASH]
    page = client.get(f"/v/{CRASH}/jane-oroe-rollover-crash-houston").text
    assert "<h1>Jane O&#x27;Roe: Rollover crash</h1>" in page and "Mar 4, 2026" in page
    assert '<dt>Name from</dt><dd><a href="https://da.example/roe.pdf">Harris County District Attorney</a></dd>' in page
    assert "Name from" not in client.get(f"/v/{SHOT}", follow_redirects=True).text
    # Two copies of one video tell themselves apart by a word kept with the name.
    store.add(row("z" * 11, "Crash on the freeway", "hpd"))
    names.write_text(json.dumps({f"yt:{CRASH}": {"name": "Jane O'Roe", "label": "YouTube copy"}, "yt:" + "z" * 11: {"joins": f"yt:{CRASH}"}}))
    (one,) = [i for i in Catalog(AGENCIES, store).incidents if "Roe" in i.headline]
    assert "YouTube copy" in [v["label"] for v in one.videos]


def test_a_town_told_elsewhere_puts_a_statewide_video_on_the_map(store, tmp_path, monkeypatch):
    isp = agency(id="isp", name="State Police", city="Springfield", state="IL", lat=39.8, lon=-89.6, statewide=True)
    store.add(row("I" * 11, "Bodycam: Shooting at milepost 177", "isp", city="Springfield", lat=39.8, lon=-89.6, located=0))
    store.record_checks({"yt:" + "I" * 11: "overlay"}, NOW)
    names = tmp_path / "names.json"
    monkeypatch.setattr("bodycam.catalog.NAMES", names)
    names.write_text("{}")
    assert not next(i for i in Catalog([*AGENCIES, isp], store).incidents if i.agency.id == "isp").located
    names.write_text(json.dumps({"yt:" + "I" * 11: {"town": "Lexington", "by": "State Police", "source": "https://isp.example/177"}}))
    client = TestClient(create_app([*AGENCIES, isp], store, poll_minutes=0, site=SITE), follow_redirects=True)
    page = client.get("/v/" + "I" * 11).text
    assert "Lexington, IL" in page and '<dt>Town from</dt><dd><a href="https://isp.example/177">State Police</a></dd>' in page
    assert found(client, q="Lexington") == ["I" * 11]


def test_a_place_is_not_said_twice(store):
    isp = agency(id="isp", name="State Police", city="Springfield", state="IL", lat=39.8, lon=-89.6)
    for n, title, city, place in (("L", "Driver flees a stop", "LaSalle County", "La Salle County"), ("E", "House fire", "East Saint Louis", "East St. Louis"), ("P", "Lost dog", "Peoria", "Main Street")):
        store.add(row(n * 11, title, "isp", city=city, place=place))
        store.record_checks({f"yt:{n * 11}": "overlay"}, NOW)
    client = TestClient(create_app([*AGENCIES, isp], store, poll_minutes=0, site=SITE), follow_redirects=True)
    assert ["<dt>Place</dt>" in client.get(f"/v/{n * 11}").text for n in "LEP"] == [False, False, True]


def test_the_rest_of_a_cut_text_is_one_link_away(store):
    store.add(row(CRASH, "Bodycam: Rollover crash", "hpd", days=40, description="On March 3, a driver lost control on the\u2026"))
    store.add(row(CHASE, "Bodycam: Pursuit ends at a donut shop", days=200, description="And then he stopped for donuts..."))
    client = TestClient(create_app(AGENCIES, store, poll_minutes=0, site=SITE), follow_redirects=True)
    more = f'... <a href="https://www.youtube.com/watch?v={CRASH}">Continue on YouTube</a></p>'
    assert more in client.get(f"/v/{CRASH}").text and "Continue on YouTube" not in client.get(f"/v/{CHASE}").text


def test_a_day_that_the_agency_told_elsewhere(store, tmp_path, monkeypatch):
    names = tmp_path / "names.json"
    names.write_text(json.dumps({f"yt:{CRASH}": {"by": "Houston Police Department", "source": "https://hpd.example/1", "happened": "2026-02-27"}}))
    monkeypatch.setattr("bodycam.catalog.NAMES", names)
    client = TestClient(create_app(AGENCIES, store, poll_minutes=0, site=SITE), follow_redirects=True)
    page = client.get(f"/v/{CRASH}").text
    assert "<h1>Rollover crash" in page and "Feb 27, 2026" in page and "Name from" not in page
    assert '<dt>Day from</dt><dd><a href="https://hpd.example/1">Houston Police Department</a></dd>' in page
    assert "Well-known" not in client.get("/").text


def test_a_report_says_what_the_titles_do_not(store, tmp_path, monkeypatch):
    names = tmp_path / "names.json"
    told = {"headline": "Driver takes a wasp for a shot", "by": "Houston Public Media", "source": "https://hpm.example/1"}
    names.write_text(json.dumps({f"yt:{CRASH}": told, f"yt:{SHOT}": {"headline": "Officer-involved shooting at the port", "known": True}}))
    monkeypatch.setattr("bodycam.catalog.NAMES", names)
    client = TestClient(create_app(AGENCIES, store, poll_minutes=0, site=SITE), follow_redirects=True)
    page = client.get(f"/v/{CRASH}").text
    assert "<h1>Driver takes a wasp for a shot</h1>" in page and '<dt>Headline from</dt><dd><a href="https://hpm.example/1">Houston Public Media</a></dd>' in page
    assert found(client, q="wasp") == [CRASH]
    # The agency's own text needs no link, and a well-known event needs no name.
    page = client.get(f"/v/{SHOT}").text
    assert "<h1>Officer-involved shooting at the port</h1>" in page and "Headline from" not in page
    assert found(client, topic="known") == [SHOT] and "All names, by year" in client.get("/?topic=known").text


def test_another_agencys_video_of_the_same_incident(store, tmp_path, monkeypatch):
    names = tmp_path / "names.json"
    names.write_text(json.dumps({f"yt:{CRASH}": {"joins": f"yt:{SHOT}"}, "yt:" + "z" * 11: {"joins": f"yt:{CHASE}"}}))
    monkeypatch.setattr("bodycam.catalog.NAMES", names)
    now = Catalog(AGENCIES, store)
    (one,) = [i for i in now.incidents if any(v["key"] == CRASH for v in i.videos)]
    assert {v["key"] for v in one.videos} >= {CRASH, SHOT}
    # It is listed with both, and both have followers who hear of it.
    assert len(one.publishers) == 2 and all(one in now.find(agency=p) for p in one.publishers)
    assert push._about(one) >= {f"agency/{p}" for p in one.publishers}


def test_a_shared_incident_has_the_name_and_the_town_of_the_inquiry(store):
    nypd = agency(id="nypd", name="New York City Police Department", city="New York City", state="NY", lat=40.71, lon=-74.01)
    store.add(row("ny:2", "Death of Lee Roe: New York City Police Department", "nyag", days=3, youtube=None, incident_date="2026-09-01", city="Queens", lat=40.7, lon=-73.8))
    store.add(row("n" * 11, "101st Precinct Officer-Involved Shooting September 1, 2026", "nypd", incident_date="2026-09-01", city="New York City", lat=40.71, lon=-74.01))
    store.record_checks({"yt:" + "n" * 11: "overlay"}, NOW)
    now = Catalog([*AGENCIES, nypd], store)
    (one,) = [i for i in now.incidents if "Roe" in i.headline]
    assert (one.headline, one.city, len(one.videos), one.confirmed) == ("Death of Lee Roe: New York City Police Department", "Queens", 2, True)
    assert one.places == {"/ny", "/ny/queens", "/ny/new-york-city"}


def test_a_city_that_hires_the_sheriff(store):
    sheriff = agency(id="so", name="Volusia Sheriff's Office", city="Volusia County", state="FL", lat=29.02, lon=-81.21)
    city = agency(id="deltona", name="City of Deltona", city="Deltona", state="FL", lat=28.90, lon=-81.26)
    for n, source, title in (("S" * 11, "so", "Bodycam: Gas thieves"), ("D" * 11, "deltona", "Gas thieves caught")):
        store.add(row(n, title, source, incident_date="2026-11-09", city={"so": "Volusia County"}.get(source, "Deltona")))
        store.record_checks({f"yt:{n}": "overlay"}, NOW)
    incidents = lambda city: [i for i in Catalog([*AGENCIES, sheriff, city], store).incidents if "thieves" in i.headline.lower()]
    assert len(incidents(city)) == 2
    (one,) = incidents(replace(city, police="so"))
    assert one.city == "Deltona" and len(one.publishers) == 2
    # Nothing says that these are two cameras. They can be two copies of one video.
    assert [v["label"] for v in one.videos] == ["City of Deltona", "Volusia Sheriff's Office"]
    store.add(row("E" * 11, "Gas thieves caught", "deltona", incident_date="2026-11-09", city="Deltona"))
    (one,) = incidents(replace(city, police="so"))
    assert [v["label"] for v in one.videos] == ["City of Deltona 1", "City of Deltona 2", "Volusia Sheriff's Office"]


def test_a_title_that_says_nothing_gives_way_to_the_text(store):
    store.add(row("e" * 11, "On Patrol #police", "hpd", description="K-9 Milo captures an armed suspect behind a store."))
    store.add(row("f" * 11, "On Patrol: Burglary", "hpd", days=9, description="K-9 Milo captures a burglar behind a store."))
    store.record_checks({"yt:" + "e" * 11: "overlay", "yt:" + "f" * 11: "overlay"}, NOW)
    shown = {i.key: (i.headline, i.story) for i in Catalog(AGENCIES, store).incidents}
    assert shown["e" * 11] == ("K-9 Milo captures an armed suspect behind a store", "")
    assert shown["f" * 11] == ("On Patrol: Burglary", "K-9 Milo captures a burglar behind a store.")


def test_whose_camera_it_was_can_be_told_by_hand(store, tmp_path, monkeypatch):
    names = tmp_path / "names.json"
    names.write_text(json.dumps({
        f"yt:{CRASH}": {"headline": "Two cameras of a crash", "happened": "2026-03-04", "label": "Officer"},
        f"yt:{CHASE}": {"joins": f"yt:{CRASH}", "label": "Detective"},
    }))
    monkeypatch.setattr("bodycam.catalog.NAMES", names)
    (one,) = [i for i in Catalog(AGENCIES, store).incidents if i.headline == "Two cameras of a crash"]
    assert {v["youtube_id"]: v["label"] for v in one.videos} == {CRASH: "Officer", CHASE: "Detective"}


def test_well_known_cases_have_a_list(store, tmp_path, monkeypatch):
    names = tmp_path / "names.json"
    names.write_text(json.dumps({f"yt:{CRASH}": {"name": "Jane O'Roe"}, f"yt:{CHASE}": {"name": "Interstate chase", "happened": "2025-05-06"}}))
    monkeypatch.setattr("bodycam.catalog.NAMES", names)
    client = TestClient(create_app(AGENCIES, store, poll_minutes=0, site=SITE), follow_redirects=False)
    assert sorted(found(client, topic="known")) == sorted([CRASH, CHASE])
    page = client.get("/?topic=known").text
    assert "<h1>Well-known cases</h1>" in page and "<b>Well-known cases 2</b>" in page and "noindex" not in page
    assert f'<link rel="canonical" href="{SITE}/?topic=known">' in page and f"<loc>{SITE}/?topic=known</loc>" in client.get("/sitemap.xml").text
    assert re.search(rf'<dt>2025</dt><dd><a href="/v/{CHASE}/[^"]*">Interstate chase</a></dd>\n<dt>Undated</dt><dd><a href="/v/{CRASH}/[^"]*">Jane O&#x27;Roe</a></dd>', page)
    assert "noindex" in client.get("/?topic=known&sort=long").text and "noindex" in client.get("/?topic=chase").text
    assert re.search(r'<b>All</b> <a href="[^"]*topic=known">Well-known cases 2</a>', client.get("/").text)
    # A page of one leads to the others. The agency's own word needs no document.
    crash = client.get(f"/v/{CRASH}", follow_redirects=True).text
    assert '<h2><a href="/?topic=known">More well-known cases</a></h2>' in crash and "Interstate chase" in crash and "Name from" not in crash
    assert "Well-known" not in client.get(f"/v/{SHOT}", follow_redirects=True).text


def test_without_well_known_cases_there_is_no_list(client):
    assert "Well-known" not in client.get("/").text and "/?topic=known" not in client.get("/sitemap.xml").text
    empty = client.get("/?topic=known").text
    assert "<h1>Well-known cases</h1>" in empty and "All names" not in empty and "noindex" in empty


def test_watch_pages(client):
    path = f"/v/{SHOT}/100-real-shooting-on-main-street-austin"
    assert client.get(f"/v/{SHOT}").headers["location"] == client.get(f"/release?id=yt:{SHOT}").headers["location"] == path
    page = client.get(path).text
    assert f"https://www.youtube-nocookie.com/embed/{SHOT}" in page and "Named in the title" in page
    assert f'<link rel="canonical" href="{SITE}{path}">' in page
    data = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', page)[1])
    assert (data["@type"], data["duration"], data["embedUrl"][:42]) == ("VideoObject", "PT61S", "https://www.youtube-nocookie.com/embed/aaaa"[:42])
    assert f'<a href="/v/{CHASE}/' in page  # more from Austin
    away = client.get(f"/v/{NY}/death-of-pat-doe-rochester").text
    assert "Watch on ag.example" in away and "<iframe" not in away and "ld+json" not in away


def test_an_estimated_release_does_not_come_before_the_day_it_shows(store):
    day = (NOW - timedelta(days=60)).date()
    store.add(row("y" * 11, "Bodycam: Arrest on Elm Street", days=100, dated=0, first_seen=stamp(NOW), incident_date=day.isoformat()))
    store.record_checks({"yt:" + "y" * 11: "title"}, NOW)
    page = TestClient(create_app(AGENCIES, store, poll_minutes=0, site=SITE)).get("/v/" + "y" * 11).text
    assert f'"uploadDate": "{day}T00:00:00Z"' in page and f"{day.year}, released {day:%b} {day.year}<" in page


@pytest.mark.parametrize("plays,says", [("age", "to adults who are signed in"), ("no", "play only on YouTube"), ("gone", "taken this video off YouTube")])
def test_what_does_not_play_here_says_why(store, plays, says):
    store.learn(f"yt:{SHOT}", plays=plays)
    client = TestClient(create_app(AGENCIES, store, poll_minutes=0))
    page = client.get(f"/v/{SHOT}").text
    assert says in page and "<iframe" not in page and ("Watch on YouTube" in page) == (plays != "gone")
    assert "nly on YouTube" in client.get("/tx/austin").text or plays == "gone"
    assert found(client, here=1) == [CRASH, CHASE]


def test_an_incident_opens_with_a_video_that_plays_here(store):
    address = "Critical Incident - 2026-10-01 at 12 Oak Street"
    for n, (label, plays) in enumerate((("Smith", "age"), ("Jones", "yes"), ("Brown", None))):
        store.add(row(str(n) * 11, f"{address} - {label}", "hpd", days=9 - n, incident_date="2026-10-01", length=60 * (n + 1)))
        store.learn(f"yt:{str(n) * 11}", plays=plays)
        store.record_checks({f"yt:{str(n) * 11}": "overlay" if label != "Brown" else ""}, NOW)
    client = TestClient(create_app(AGENCIES, store, poll_minutes=0))
    (one,) = [i for i in client.get("/api/incidents").json()["incidents"] if len(i["videos"]) > 1]
    assert one["key"] == "1" * 11 and one["headline"] == "Critical incident at 12 Oak Street"
    assert [v["label"] for v in one["videos"]] == ["Brown", "Jones", "Smith"]
    page = client.get(one["url"]).text
    assert "3 videos of this incident" in page and "<small>1:00 \u00b7 YouTube</small>" in page
    assert client.get(f"/v/{'0' * 11}").url.path == f"/v/{'0' * 11}/critical-incident-at-12-oak-street-houston"
    assert "3 videos, 6 min" in client.get("/tx/houston").text


def test_views_are_counted(client, store):
    path = f"/v/{CRASH}/rollover-crash-houston"
    assert '<span id="views">0</span> here' in client.get(path).text
    assert client.post("/api/view", params={"id": CRASH}).json() == {"views": 1}
    assert client.post("/api/view", params={"id": f"yt:{CRASH}"}).json() == {"views": 2}  # as earlier pages asked
    assert '<span id="views">2</span> here' in client.get(path).text and "2 views" in client.get("/tx/houston").text
    store.add(row(CRASH, "Bodycam: Rollover crash", "hpd", days=40))  # the next poll does not reset it
    assert [v["views"] for v in store.all() if v["youtube_id"] == CRASH] == [2]
    assert client.post("/api/view", params={"id": "nope"}).status_code == 404
    assert client.get("/api/view", params={"id": CRASH}).status_code in (404, 405)  # a crawler following links adds nothing


def test_reports_are_kept_and_limited(client, store):
    assert "Report a problem" in client.get("/report", params={"id": CRASH}).text
    sent = client.post("/report", data={"id": CRASH, "reason": "wrong", "note": "It was <b>Monday</b>"})
    assert sent.status_code == 200 and "Your report was sent" in sent.text
    assert client.post("/report", data={"id": CRASH, "reason": "nope"}).status_code == 400
    assert client.post("/report", data={"id": "nope", "reason": "wrong"}).status_code == 404
    assert store.reports_since(NOW - timedelta(hours=1)) == 1
    assert client.post("/report", data={"id": CRASH, "reason": "other", "note": "x\r\n" * 1000}).status_code == 200  # as a browser sends lines
    for _ in range(58):
        store.report(f"yt:{CRASH}", "other", "", NOW)
    assert client.post("/report", data={"id": CRASH, "reason": "wrong"}).status_code == 429


def test_a_withheld_video_is_nowhere(store, monkeypatch):
    monkeypatch.setenv("BODYCAM_HIDE", f"{SHOT}, zzz")
    client = TestClient(create_app(AGENCIES, store, poll_minutes=0))
    assert SHOT not in found(client) and client.get(f"/v/{SHOT}").status_code == 404
    assert SHOT not in client.get("/sitemap.xml").text + client.get("/feed.xml").text + client.get("/").text


def test_saved_videos_are_in_the_address(client):
    page = client.get("/saved", params={"v": f"{CHASE},nope,{SHOT}"})
    assert listed(page) == [CHASE, SHOT] and "data-list" in page.text
    assert "Nothing saved yet" in client.get("/saved").text and "noindex" in page.text


def test_the_map_gets_every_place(client):
    body = client.get("/api/places").json()
    assert {p["name"]: p["incidents"] for p in body["places"]} == {"Austin, TX": 2, "Houston, TX": 1, "Rochester, NY": 1}
    assert body["quiet"] == [] and [p["name"] for p in client.get("/api/places?location=CA").json()["places"]] == []


def test_feed_and_sitemap(client):
    items = ET.fromstring(client.get("/feed.xml", params={"location": "tx"}).content).findall(".//item")
    assert [i.findtext("guid") for i in items] == [SHOT, CRASH, CHASE]
    assert items[0].findtext("link") == f"{SITE}/v/{SHOT}/100-real-shooting-on-main-street-austin"
    places = re.findall("<loc>(.*?)</loc>", client.get("/sitemap.xml").text)
    assert {f"{SITE}/", f"{SITE}/tx", f"{SITE}/tx/austin", f"{SITE}/agency/houston-police-department-tx", f"{SITE}/about"} <= set(places)
    assert BRIEF not in "".join(places)
    for path in places:
        assert client.get(path.removeprefix(SITE)).status_code == 200, path
    assert f"Sitemap: {SITE}/sitemap.xml" in client.get("/robots.txt").text


def test_search_engines_hear_of_pages_that_are_new_changed_or_gone(client, store):
    sent, answers = [], [403]

    def engines(request):
        sent.append(json.loads(request.content))
        return httpx.Response(answers[0], text="key not\n checked")

    def tell(*hidden, site=SITE):
        sent.clear()
        done = indexnow.tell_engines(Catalog(AGENCIES, store, frozenset(hidden)), store, site, httpx.Client(transport=httpx.MockTransport(engines)))
        return done, sorted(a.removeprefix(SITE) for message in sent for a in message["urlList"])

    assert tell(site="http://localhost:8001") == (None, []) and client.get("/None.txt").status_code == 404
    everything = {a.removeprefix(SITE) for a in re.findall("<loc>(.*?)</loc>", client.get("/sitemap.xml").text)} - {"/about", "/sources"}
    with pytest.raises(FeedError, match="403: key not checked"):  # nobody has looked at the new key's file
        tell()
    (message,), key = sent, indexnow.key(store)
    assert len(message["urlList"]) == 1 and not store.indexed()
    assert (message["host"], message["key"], message["keyLocation"]) == ("map.example", key, f"{SITE}/{key}.txt")
    assert client.get(f"/{key}.txt").text == key and client.get("/other.txt").status_code == 404 and "Sitemap" in client.get("/robots.txt").text
    answers[0] = 202
    assert tell() == (len(everything), sorted(everything)) and [len(m["urlList"]) for m in sent] == [1, len(everything) - 1]

    store.view(f"yt:{SHOT}")
    store.learn(f"yt:{SHOT}", plays="no", watched=9000)
    assert tell() == (0, []) and not sent  # nothing that a search engine would show

    lists = ["/", "/agency/houston-police-department-tx", "/tx", "/tx/houston"]
    store.record_checks({f"yt:{BRIEF}": "overlay"}, NOW)
    assert tell() == (5, [*lists, f"/v/{BRIEF}/officer-involved-shooting-houston"])
    store.add(row(BRIEF, "Officer-involved shooting briefing", "hpd", days=2, description="Officers shot a man who pointed a rifle at them on Elm Street."))
    assert tell() == (1, [f"/v/{BRIEF}/officer-involved-shooting-houston"])
    assert tell(BRIEF) == (5, [*lists, f"/v/{BRIEF}/officer-involved-shooting-houston"])  # taken down

    for answer, waits, street in ((500, False, "Oak"), (403, False, "Pine"), (429, True, "Cedar")):
        video = street[0] * 11
        store.record_checks({f"yt:{video}": "overlay"}, NOW)
        store.add(row(video, f"Bodycam: Foot chase on {street} Street", days=0))
        answers[0] = answer
        with pytest.raises(FeedError):
            tell()
        answers[0] = 200
        assert (tell()[0] is None) is waits
    store.set_setting("indexnow_pause", stamp(NOW - timedelta(minutes=1)))
    assert tell()[0] == 5


def test_only_pages_worth_it_are_for_search_engines(client):
    for path, indexed in (("/", True), ("/tx/austin", True), ("/tx/austin?topic=shooting", False), ("/?q=77002", False), ("/tx/waco", False), ("/?unproven=1", False)):
        assert ("noindex" not in client.get(path).text) is indexed, path


def test_every_file_a_page_names_exists(client):
    page = client.get("/").text + client.get(f"/v/{SHOT}/100-real-shooting-on-main-street-austin").text
    files = set(re.findall(r'"(/(?:static/[^"]+|site\.webmanifest))"', page))
    assert len(files) >= 8
    for path in files:
        answer = client.get(path)
        assert answer.status_code == 200, path
        if path.startswith("/static/"):
            assert "immutable" in answer.headers["cache-control"]
    worker = client.get("/sw.js")
    assert worker.headers["content-type"].startswith("text/javascript") and worker.headers["cache-control"] == "no-cache"
    for icon in client.get("/site.webmanifest").json()["icons"]:
        assert client.get(icon["src"]).status_code == 200


def test_sources_show_what_failed(client, store):
    store.record_poll("hpd", NOW, "HTTP 503")
    page = client.get("/sources").text
    assert page.count("<tr>") == len(AGENCIES) + 1 and "HTTP 503" in page and "Failed" in page
    assert {a["id"]: a["incidents"] for a in client.get("/api/agencies").json()["agencies"]} == {"apd": 2, "apd-archive": 0, "hpd": 1, "nyag": 1}


def test_a_random_video_plays_here(client):
    assert {client.get("/random").headers["location"].split("/")[2] for _ in range(30)} <= {SHOT, CHASE, CRASH}


def test_dates_are_only_as_exact_as_they_are_known(store):
    v = {**row(SHOT, "x"), "published": "2026-05-10T00:00:00Z", "first_seen": "2026-12-30T00:00:00Z", "by_month": 0, "dated": 0}
    assert pages.released({**v, "dated": 1}) == "May 10, 2026"
    assert pages.released(v) == "May 2026" and pages.released({**v, "first_seen": "2026-05-11T00:00:00Z"}) == "May 10, 2026"
    assert pages.released({**v, "published": "2022-05-10T00:00:00Z"}) == "2022"
    assert pages.released({**v, "published": "2022-05-10T00:00:00Z", "by_month": 1}) == "May 2022"
    assert pages.released({**v, "incident_date": "2026-05-10"}) == ""  # its source gives no other day


def test_zip_codes():
    assert round(miles(locate_zip("77002"), (29.76, -95.37))) <= 2 and locate_zip("00000") is None
    # Those of the Northeast begin with a zero.
    assert round(miles(locate_zip("02139"), (42.36, -71.10))) <= 2 and round(miles(locate_zip("07102"), (40.74, -74.17))) <= 2


# What the server finds out by itself

class Tube:
    """Stands in for YouTube."""

    def __init__(self):
        self.asked = []

    def player(self, video, site):
        self.asked.append((video, site))
        return {"plays": "age" if video == SHOT else "yes", "length": 90}

    def post(self, video):
        return "Officers used body-worn cameras in the 1200 block of Oak Street. Body-worn camera footage is below.", datetime(2026, 11, 2, 15, tzinfo=timezone.utc)


def test_every_video_is_asked_about_again(store):
    tube = Tube()
    assert ask_player(tube, store, SITE, limit=3) == 3 and ask_player(tube, store, SITE, limit=3) == 3
    assert {v for v, _ in tube.asked[:4]} == {SHOT, BRIEF, CRASH, CHASE} and tube.asked[4][0] in (SHOT, BRIEF)
    assert {v["youtube_id"]: v["plays"] for v in store.all()} == {SHOT: "age", BRIEF: "yes", CRASH: "yes", CHASE: "yes", None: None}


def test_the_text_under_a_video_is_read_once(store):
    assert read_posts(AGENCIES, Tube(), store) == 4 and read_posts(AGENCIES, Tube(), store) == 0
    v = next(v for v in store.all() if v["youtube_id"] == BRIEF)
    assert (v["published"], v["dated"], v["place"], v["proof"]) == ("2026-11-02T15:00:00Z", 1, "1200 block of Oak Street", "description")


def test_what_was_shipped_fits_the_store(store):
    """The files that the first start reads, against the real rules."""
    check_stored(AGENCIES, store)
    assert len(store.all()) == 5


def test_a_store_from_an_earlier_version_is_brought_up_to_date(tmp_path):
    import sqlite3

    old = sqlite3.connect(tmp_path / "old.sqlite3")
    old.execute(
        "CREATE TABLE videos (id TEXT PRIMARY KEY, agency_id TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL, url TEXT NOT NULL, youtube_id TEXT,"
        " published TEXT NOT NULL, dated INTEGER NOT NULL, incident_date TEXT, place TEXT, topics TEXT NOT NULL, city TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL,"
        " located INTEGER NOT NULL, first_seen TEXT NOT NULL)"
    )
    old.execute("INSERT INTO videos VALUES ('yt:x', 'apd', 'Bodycam', '', 'https://e.com', 'x', '2026-01-01T00:00:00Z', 1, NULL, NULL, '|dui|', 'Austin', 30, -97, 1, '2026-01-01T00:00:00Z')")
    old.commit()
    old.close()
    for _ in range(2):
        s = Store(str(tmp_path / "old.sqlite3"))
        (v,) = s.all()
        assert v["title"] == "Bodycam" and v["plays"] is None and v["by_month"] == 0 and "topics" not in v
        s.close()


# Following

BROWSER = {
    "key": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
    "secret": "BTBZMqHH6r4Tts7J_aSIgg",
}
ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc"


def test_messages_are_encrypted_as_the_standard_says():
    """The worked example in RFC 8291, section 5."""
    own = ec.derive_private_key(int.from_bytes(push._bytes("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1())
    body = push.encrypt(b"When I grow up, I want to be a watermelon", BROWSER["key"], BROWSER["secret"], salt=push._bytes("DGv6ra1nlYgDCS1FRnbzlw"), own=own)
    assert push._b64(body) == (
        "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A"
        "_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"
    )


def follow(client, about, endpoint=ENDPOINT):
    return client.post("/api/follow", json={"endpoint": endpoint, **BROWSER, "about": about})


def test_following_and_stopping(client, store):
    assert follow(client, "tx/austin").json() == {"following": ["tx/austin"]}
    assert follow(client, "agency/houston-police-department-tx").json()["following"] == ["agency/houston-police-department-tx", "tx/austin"]
    assert follow(client, "ny").status_code == 200 and follow(client, "zz").status_code == 404 and follow(client, "agency/nope").status_code == 404
    left = client.post("/api/unfollow", json={"endpoint": ENDPOINT, "about": "ny"}).json()
    assert left == {"following": ["agency/houston-police-department-tx", "tx/austin"]}
    assert len(push._bytes(client.get("/api/push-key").json()["key"])) == 65


def test_there_is_an_end_to_following(client, monkeypatch):
    monkeypatch.setattr("bodycam.app.MOST_FOLLOWS", 1)
    assert follow(client, "tx").status_code == 200 and follow(client, "ny").status_code == 503


@pytest.mark.parametrize("endpoint", [
    "https://evil.example/x", "http://fcm.googleapis.com/x", "https://fcm.googleapis.com.evil.example/x", "https://fcm.googleapis.com@evil.example/x",
    "https://fcm.googleapis.com:8080/x", "https://127.0.0.1/x", "https://notfcm.googleapis.com.example/",
])
def test_messages_go_to_push_services_only(client, endpoint):
    assert follow(client, "tx", endpoint).status_code == 400


@pytest.mark.parametrize("endpoint", [ENDPOINT, "https://updates.push.services.mozilla.com/wpush/v2/x", "https://web.push.apple.com/x", "https://wns2-by3p.notify.windows.com/w/?token=x"])
def test_the_push_services_of_the_usual_browsers_are_known(endpoint):
    assert push.known_service(endpoint)


def test_followers_hear_of_new_footage_once(store):
    sent, answers = [], [201]

    def service(request):
        sent.append(request)
        return httpx.Response(answers[0])

    def tell():
        sent.clear()
        return push.tell_followers(Catalog(AGENCIES, store), store, SITE, httpx.Client(transport=httpx.MockTransport(service)))

    assert tell() == 0  # nobody follows yet, and all of this is old news from now on
    store.follow(ENDPOINT, BROWSER["key"], BROWSER["secret"], "tx/austin", NOW)
    store.follow(ENDPOINT + "2", BROWSER["key"], BROWSER["secret"], "ny", NOW)
    assert tell() == 0
    store.add(row("n" * 11, "Bodycam: Foot chase", days=0))
    store.add(row("o" * 11, "Bodycam: Burglary on Elm Street", days=300))  # an old video from a source that was just added
    assert tell() == 0  # not confirmed yet
    store.record_checks({"yt:" + "n" * 11: "overlay", "yt:" + "o" * 11: "overlay"}, NOW)
    assert tell() == 1 and sent[0].url == ENDPOINT and sent[0].headers["content-encoding"] == "aes128gcm"
    assert sent[0].headers["authorization"].startswith("vapid t=") and tell() == 0

    store.add(row("q" * 11, "Bodycam: Hit and run", days=0))
    store.record_checks({"yt:" + "q" * 11: "overlay"}, NOW)
    answers[0] = 410  # the browser is gone
    assert tell() == 0 and [f["about"] for f in store.followers()] == ["ny"]


def test_what_a_message_says(store):
    catalog = Catalog(AGENCIES, store)
    one = push._message(catalog, SITE, "tx/austin", catalog.find(city="Austin", state="TX")[:1])
    assert one == {"title": "Austin, TX", "body": "100% real shooting on Main Street", "url": f"{SITE}/v/{SHOT}/100-real-shooting-on-main-street-austin"}
    many = push._message(catalog, SITE, "agency/austin-police-department-tx", catalog.find(city="Austin", state="TX"))
    assert many == {"title": "Austin Police Department: 2 new incidents", "body": "100% real shooting on Main Street and 1 more", "url": f"{SITE}/agency/austin-police-department-tx"}


def test_a_state_with_many_places_folds_the_smaller_ones_away():
    many = [(Place("TX", f"Town {n:02}", None), n) for n in range(1, 15)]
    few = pages.towns(many[:12])
    assert "<details" not in few and few.index("Town 12") < few.index("Town 01")  # most footage first
    shown, _, folded = pages.towns(many).partition("<details")
    assert shown.count("<span>") == 8 and "Town 14" in shown and "<summary>6 more places</summary>" in folded
    assert folded.index("Town 01") < folded.index("Town 06") and pages.towns([]) == ""


@pytest.mark.parametrize("address,says", [
    ("https://da.example/files/Letter(1).pdf", ("The agency links this video in a document.", "Open it on da.example")),
    ("https://da.example/releases/1", ("This one is on the agency&#x27;s own page.", "Watch on da.example")),
])
def test_a_video_that_is_only_linked_says_where(store, address, says):
    store.add(row("da:1", "Officer-involved shooting of October 5", "nyag", youtube=None, url=address))
    store.record_checks({"da:1": "page"}, NOW)
    page = TestClient(create_app(AGENCIES, store, poll_minutes=0, site=SITE)).get(f"/v/{key_of('da:1')}").text.replace("agency's", "agency&#x27;s")
    assert says[0] in page and f'<a href="{address}">{says[1]}</a>' in page
