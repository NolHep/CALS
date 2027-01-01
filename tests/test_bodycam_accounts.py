"""What an agency says happened, read from the announcements its list links to."""

import json
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from bodycam.accounts import account, has_account
from bodycam.app import create_app
from bodycam.feeds import Fetcher, FeedError
from bodycam.models import Upload
from bodycam.poller import check_stored, poll_agency, read_accounts
from bodycam.registry import Agency
from bodycam.sites import READERS
from bodycam.store import Store
from bodycam.story import summary

NOW = datetime.now(timezone.utc).replace(microsecond=0)
STATE = Agency("md", "Maryland Attorney General", "Baltimore", "MD", 39.29, -76.61, "maryland_ag", "https://oag.maryland.gov/list", "https://oag.maryland.gov/list", curated=True, statewide=True)
NEWS = "https://oag.maryland.gov/News/Pages/Shooting-in-Springfield.aspx"
TOLD = (
    "The preliminary investigation revealed that on Friday, October 23, 2026, at approximately 4:50 p.m., officers responded to the 100 block of Elm Street for a fire."
    " They encountered an armed man. An officer fired, striking him."
)
PRESS = f"""<nav>Report a crime | Call 410-555-0100</nav><p>FOR IMMEDIATE RELEASE</p><p>Media Contacts</p>
<p>BALTIMORE, MD \u2013 The Independent Investigations Division (IID) is investigating a shooting that occurred on Friday, October 23, 2026, in Springfield.</p>
<p>\u200b{TOLD}</p><p>No officers were injured.</p>
<p>The officer on scene was equipped with body-worn cameras that were activated.</p><p>Anyone with information is asked to call 410-555-0100.</p>"""


def test_the_account_is_found_between_what_every_announcement_says():
    assert account(NEWS, PRESS) == f"{TOLD}\n\nNo officers were injured."


def test_a_pdf_is_read_by_the_sentence():
    pdf = """www.marylandattorneygeneral.gov
FOR IMMEDIATE RELEASE
410-555-0100
BALTIMORE, MD (June 5, 2022) - The Independent Investigations Division is investigating a shooting that
occurred in Springfield.
Shortly before noon, deputies responded to a report of a man with a gun in the 300 block of N.
Summit Avenue. They found him there and shots were fired by both of them in the course of it.
He was pronounced dead.
Nobody else was hurt.
The Independent Investigations Division will generally release the name of the decedent within 48 hours.
"""
    assert account("https://oag.maryland.gov/x.pdf", pdf) == (
        "Shortly before noon, deputies responded to a report of a man with a gun in the 300 block of N. Summit Avenue."
        " They found him there and shots were fired by both of them in the course of it. He was pronounced dead.\n\nNobody else was hurt."
    )


@pytest.mark.parametrize("address,page,told", [
    ("https://www.lapdonline.org/newsroom/nrf001/",
     "<p>**The following information is preliminary.</p><p>Los Angeles: LAPD\u2019s Force Investigation Division is investigating a shooting in Olympic Division.</p>"
     "<p>On November 5, 2026, at around 8:57 p.m., officers stopped a car. The driver, Pat Doe, DOB 02-19-2001, fled on foot.</p><p>No officers were injured.</p><p>View Newsroom Articles by Year</p><p>2026</p>",
     "On November 5, 2026, at around 8:57 p.m., officers stopped a car. The driver, Pat Doe, fled on foot.\n\nNo officers were injured."),
    ("https://www.lapdonline.org/newsroom/nrm002/",
     "<p>Los Angeles; On May 2, 2024, at 3:50 p.m., a patrol car was hit by a truck on Gower Street.</p><p>Anyone with information is asked to call.</p>",
     "On May 2, 2024, at 3:50 p.m., a patrol car was hit by a truck on Gower Street."),
    ("https://www.cityofsacramento.gov/police/officer-involved-shootings/1",
     "<h1>2026-03-10: Elm Street</h1><p>Open 9 a.m. to 5 p.m.</p><h2>Summary</h2><p>Below is a summary of events known to us at this time:</p><p>On March 10, 2026, officers met a man on Elm\u00a0Street.</p><h2>Press Releases</h2><p>More</p>",
     "On March 10, 2026, officers met a man on Elm Street."),
    ("https://www.lapdonline.org/newsroom/nrf003/", "<p>This page has moved.</p>", ""),
    # The number in the title is no time of day, and a caption without its photograph says nothing.
    ("https://www.lapdonline.org/newsroom/nrf063/",
     "<title>K9 Contact in Olympic Division - NRF063-23am</title><nav>Newsroom (required): Search</nav>"
     "<p>On November 5, 2026, around 8:00 a.m., a dog found the man.</p><p>Suspect\u2019s knife at scene</p><p>Photograph of the knife recovered</p><p>He put the knife down at the scene.</p>",
     "On November 5, 2026, around 8:00 a.m., a dog found the man.\n\nHe put the knife down at the scene."),
])
def test_each_agency_writes_in_its_own_way(address, page, told):
    assert account(address, page) == told


@pytest.mark.parametrize("reader,source,row,told", [
    ("maryland_ag", "https://oag.maryland.gov/list",
     '<tr><td>10/23/2026</td><td>Washington County</td><td>Springfield Police</td><td><a href="/News/Pages/Shooting.aspx">Fatal Shooting</a></td><td><a href="/News/Pages/Named.aspx">Pat Doe</a></td><td><a href="{}">Footage</a></td></tr>',
     "https://oag.maryland.gov/News/Pages/Shooting.aspx"),
    ("los_angeles", "https://www.lapdonline.org/list",
     '<tr><td>44</td><td>11/5/26</td><td>O.I.S./H</td><td>Olympic</td><td>Elm St.</td><td>N/A</td><td><a href="https://www.lapdonline.org/newsroom/nrf044/">NRF</a></td><td><a href="{}">VID</a></td></tr>',
     "https://www.lapdonline.org/newsroom/nrf044/"),
    ("los_angeles", "https://www.lapdonline.org/list",
     '<tr><td>44</td><td>11/5/26</td><td>O.I.S./H</td><td>Olympic</td><td>Elm St.</td><td>N/A</td><td>NRF</td><td><a href="{}">VID</a></td></tr>', None),
])
def test_a_list_says_where_the_account_is(reader, source, row, told):
    page = "<table>" + row.format("https://youtu.be/" + "v" * 11) + "</table>"
    assert [u.told for u in READERS[reader](source, lambda url: page, set())] == [told]
    assert told is None or has_account(told)


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "b.sqlite3"))
    yield s
    s.close()


def release(store, video="a", text="", told=NEWS):
    upload = Upload(f"yt:{video * 11}", "Fatal shooting: Springfield Police", text, "https://youtu.be/x", NOW, video * 11, incident=date(2026, 10, 23), bodycam=True, curated=True, told=told)

    class Site:
        def fetch(self, agency, known):
            return [upload]
    poll_agency(STATE, Site(), store)
    return upload.id


class Site:
    def __init__(self, page=PRESS):
        self.page, self.asked = page, []

    def account(self, url):
        self.asked.append(url)
        if not self.page:
            raise FeedError("no answer")
        return account(url, self.page)


def test_the_account_is_read_once_and_only_where_nothing_was_written(store):
    first, second = release(store), release(store, "b", "On October 23, officers responded to a fire in the 100 block of Elm Street.")
    warned = release(store, "c", "Warning: This video contains graphic material and is not suitable for all viewers.")
    site = Site()
    assert read_accounts([STATE], site, store) == 2 and read_accounts([STATE], site, store) == 0
    assert site.asked == [NEWS, NEWS] and store.description(first).startswith("The preliminary investigation")
    assert store.description(second).startswith("On October 23, officers responded to a fire")
    assert store.description(warned) == f"{store.description(first)}\n\nWarning: This video contains graphic material and is not suitable for all viewers."
    release(store)  # The list still has no text. What was read stays.
    assert store.description(first).endswith("No officers were injured.")
    assert [v["place"] for v in store.all() if v["id"] == first] == ["100 block of Elm Street"]


def test_a_site_that_does_not_answer_is_asked_again_later(store):
    video = release(store)
    release(store, "b")
    silent = Site(page="")
    assert read_accounts([STATE], silent, store) == 0 and len(silent.asked) == 1  # one refusal is enough for now
    store.learn("yt:" + "b" * 11, told_at="2026-01-01T00:00:00Z")
    store.learn(video, refused_at=(NOW - timedelta(hours=7)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert read_accounts([STATE], Site(), store) == 1


def test_what_was_read_before_is_there_from_the_start(store, tmp_path, monkeypatch):
    video = release(store, told=None)
    shipped = tmp_path / "accounts.json"
    shipped.write_text(json.dumps({"when": "2027-01-01T00:00:00Z", "texts": {video: [NEWS, TOLD]}}))
    monkeypatch.setattr("bodycam.poller.ACCOUNTS", shipped)
    check_stored([STATE], store)
    site = Site()
    assert store.description(video) == TOLD and read_accounts([STATE], site, store) == 0 and site.asked == []
    page = TestClient(create_app([STATE], store, poll_minutes=0)).get("/v/" + "a" * 11).text
    assert f'<dt>Announcement</dt><dd><a href="{NEWS}"' in page and "officers responded to the 100 block of Elm Street" in page


def test_what_was_read_before_is_there_for_a_video_that_is_new(store, tmp_path, monkeypatch):
    shipped = tmp_path / "accounts.json"
    shipped.write_text(json.dumps({"when": "2027-01-01T00:00:00Z", "texts": {"yt:" + n * 11: [NEWS, TOLD] for n in "ab"}}))
    monkeypatch.setattr("bodycam.poller.ACCOUNTS", shipped)
    new = release(store, told=None)
    (row,) = store.all()
    assert (row["description"], row["told"], row["place"]) == (TOLD, NEWS, "100 block of Elm Street")
    site = Site()
    assert read_accounts([STATE], site, store) == 0 and site.asked == []  # nor is it read again
    release(store, told=None)
    assert store.description(new) == TOLD
    warned = release(store, "b", "Warning: This video contains graphic material and is not suitable for all viewers.")
    assert store.description(warned).startswith(TOLD) and store.description(warned).endswith("for all viewers.")


def test_the_fetcher_reads_pages():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=PRESS)))
    assert Fetcher(client, pause=0).account(NEWS).startswith("The preliminary")


@pytest.mark.parametrize("text,story", [
    (TOLD, "On Friday, October 23, 2026, at approximately 4:50 p.m., officers responded to the 100 block of Elm Street for a fire."),
    ("Preliminarily, on Saturday, officers from Springfield were executing a search warrant.", "On Saturday, officers from Springfield were executing a search warrant."),
    ("An initial review of body-worn camera footage shows that on Wednesday an officer encountered a sedan.", "On Wednesday an officer encountered a sedan."),
])
def test_the_story_starts_with_what_happened(text, story):
    assert summary(text) == story


@pytest.mark.parametrize("text,story", [
    # The day or the time begins it, although the police do nothing in it.
    ("Help us congratulate them! Last week, two suspects tried to break into an occupied residence.", "Last week, two suspects tried to break into an occupied residence."),
    ("A great day at the office. On March 3, 2026, a powerful storm pushed through the whole city.", "On March 3, 2026, a powerful storm pushed through the whole city."),
    ("Three teenagers were pulled from the water after their boat capsized.\nVisit our website.", "Three teenagers were pulled from the water after their boat capsized."),
    # Headings, lead-ins and datelines.
    ("ARMED SUSPECT CAUGHT ESCAPING VICTIM'S HOME\nA drone flying overhead helped deputies quickly catch an armed man.", "A drone flying overhead helped deputies quickly catch an armed man."),
    ("Undersheriff Pat Doe provides details of the 8-1-17 incident in which an officer was seriously injured by gunfire.", "An officer was seriously injured by gunfire."),
    ("LVMPD Capt. Pat Doe provides details on an attempted escape by an inmate who stole a vehicle.", "An attempted escape by an inmate who stole a vehicle."),
    ("Sheriff Pat Doe provides details of the officer involved shooting that took place on 7/10/15.", ""),
    ("MILWAUKEE, WI\u2014 At approximately 9:07 p.m., officers conducted a traffic stop on Elm Street.", "At approximately 9:07 p.m., officers conducted a traffic stop on Elm Street."),
    ("Charlotte, N.C. \u2013 (Friday, February 4, 2022) \u2013 Detectives arrested a man for a crash on Elm Street.", "Detectives arrested a man for a crash on Elm Street."),
    ("AURORA, Colo. (Sept. 18, 2025) \u2013 The police department was involved in a shooting on Thursday.", "The police department was involved in a shooting on Thursday."),
    ("(Douglas County, CO) While on his way into work, a deputy spotted a tornado touching down.", "While on his way into work, a deputy spotted a tornado touching down."),
    ("ATLANTIC CITY- On the evening of June 22, 2018, police officers responded to a fire.", "On the evening of June 22, 2018, police officers responded to a fire."),
    ("#PHXPD800Patrol officers observed a car run a red light and drive off.", "Patrol officers observed a car run a red light and drive off."),
    ("DescriptionOn 3/25/19, officers responded to a 911 call from a man.", "On 3/25/19, officers responded to a 911 call from a man."),
    ("Materials include numerous body-worn footage and 911 calls. Officers shot a man who fired at them on Elm Street.", "Officers shot a man who fired at them on Elm Street."),
    ("Officers (two of them) rescued a man from a burning house on Elm Street.", "Officers (two of them) rescued a man from a burning house on Elm Street."),
    # Who "they" are stands in the sentence before.
    ("Deputies were waved down for a robbery that occurred at a store in Everett. They were able to quickly locate the suspect nearby.", "Deputies were waved down for a robbery that occurred at a store in Everett."),
    # The same under every video of a department, or nothing about an incident.
    ("When the Burlington Police Department uses force that includes serious bodily injury, officers report it.", ""),
    ("On March 3, 2026, the review board convened to consider the use of force in an older case.", ""),
    ("Ever wondered what it's like to be a K9 handler during a live track of a suspect?", ""),
])
def test_sentences_that_say_what_happened_and_those_that_do_not(text, story):
    assert summary(text) == story


@pytest.mark.parametrize("text,story", [
    ("Yesterday, deputies responded to a report of a missing man.", "Deputies responded to a report of a missing man."),
    ("Yesterday (10/23/26), deputies responded to a hit-and-run crash.", "Deputies responded to a hit-and-run crash."),
    ("Last night just before midnight, two deputies were shot at during a traffic stop.", "Just before midnight, two deputies were shot at during a traffic stop."),
    ("Last night our deputies rescued a man from a burning house.", "Our deputies rescued a man from a burning house."),
    ("Early this morning October 23rd around 3:30am, deputies were dispatched to a burglary.", "Around 3:30am, deputies were dispatched to a burglary."),
    ("Last week, two suspects tried to break into an occupied residence.", "Two suspects tried to break into an occupied residence."),
    ("Today, Pat Doe fled from a stop, drove around town and hid in the woods.", "Pat Doe fled from a stop, drove around town and hid in the woods."),
    ("Today marks one year since officers rescued a man from a burning house.", "Today marks one year since officers rescued a man from a burning house."),
])
def test_yesterday_is_left_out_where_the_day_is_given(text, story):
    assert summary(text, "2026-10-23") == story and summary(text) == text


def test_the_story_does_not_repeat_the_headline():
    text = "Officers Rescue a Choking Child\nOfficers responded to a home where a child was not breathing."
    assert summary(text, title="Officers rescue a choking child") == "Officers responded to a home where a child was not breathing."
    assert summary("Officers rescue a choking child in a home.", title="Officers rescue a choking child, home video") == ""


@pytest.mark.parametrize("text,story", [
    ("On Friday, October 23, 2026, at about 5 p.m., officers responded to a fire on Elm Street.", "At about 5 p.m., officers responded to a fire on Elm Street."),
    ("On October 23rd around 5 p.m. officers responded to a fire on Elm Street.", "Around 5 p.m. officers responded to a fire on Elm Street."),
    ("On 10/23/26, officers responded to a fire on Elm Street.", "Officers responded to a fire on Elm Street."),
    ("The preliminary investigation revealed that on Oct. 23, 2026, officers responded to a fire on Elm Street.", "Officers responded to a fire on Elm Street."),
    *((text, text) for text in (  # Another day, two days, or the same day of another year.
        "On October 22, 2026, at about 11:50 p.m., officers responded to a fire on Elm Street.",
        "On October 23 and 24, 2026, officers responded to two fires on Elm Street.",
        "On October 23, 24 and 25, officers responded to fires on Elm Street.",
        "On October 23, 2025, officers responded to a fire on Elm Street.",
    )),
])
def test_the_day_is_not_said_twice(text, story):
    assert summary(text, "2026-10-23") == story and summary(text).startswith("On ")
