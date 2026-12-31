"""What is read out of titles, descriptions, clocks and YouTube's pages."""

import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from bodycam import card, clock, details
from bodycam.classify import TOPICS, topics
from bodycam.incidents import group, labels, name, names_one
from bodycam.registry import Agency
from bodycam.story import summary, tidy
from bodycam.titles import headline


@pytest.mark.parametrize("title,agency,city,says", [
    ("HPD Critical Incident - 2026-11-28 at 8417 Eastover Street - Smith", "Houston Police Department", "Houston", "Critical incident at 8417 Eastover Street"),
    ("Critical Incident Briefing - April 24, 2020", "Mesa Police Department", "Mesa", "Critical incident"),
    ("Harbor Area OIS 11/23/25 (NRF052-25)", "Los Angeles Police Department", "Los Angeles", "Harbor Area officer-involved shooting"),
    ("OIS 4000 Keystone Ave", "Los Angeles Police Department", "Los Angeles", "Officer-involved shooting, 4000 Keystone Ave"),
    ("Officer Involved Shooting Near 6500 S. Harvard", "COPA", "Chicago", "Officer-involved shooting near 6500 S. Harvard"),
    ("*GRAPHIC CONTENT WARNING* Officers-Involved Shooting on 7/4/2025", "Austin Police Department", "Austin", "Officer-involved shooting"),
    ("Bodycam: deputies pull driver from burning car", "Volusia Sheriff's Office", "Deltona", "Deputies pull driver from burning car"),
    ("WANTED MAN FLEES FROM MCSO DEPUTIES, ALSO DRUNK", "Marion County Sheriff's Office", "Marion County", "Wanted Man Flees From MCSO Deputies, Also Drunk"),
    ("DEPUTY SAVES CHOKING BABY", "Lake County Sheriff's Office", "Tavares", "Deputy Saves Choking Baby"),
    # What an agency did is news. Its name alone is not.
    ("FCSO Busts Shoplifting Ring", "Flagler County Sheriff's Office", "Bunnell", "FCSO Busts Shoplifting Ring"),
    ("Houston Police Department", "Houston Police Department", "Houston", ""),
    # A person's name alone says whose camera it was. "Survives Shooting" is news.
    ("Officer Brandon Huddleston", "Little Rock Police Department", "Little Rock", ""),
    ("Deputy Survives Shooting", "Volusia Sheriff's Office", "Deltona", "Deputy Survives Shooting"),
    ("Axon Body 3 Video 2022 09 15 1723 X60A0524C", "Greensboro Police Department", "Greensboro", ""),
])
def test_headline(title, agency, city, says):
    assert headline(title, agency, city) == says


def video(n, title, day=None, recorded=None, posted="2026-12-01T00:00:00Z", city="Houston", agency="hpd", **more):
    return {
        "id": f"yt:{n}", "agency_id": agency, "agency": "Houston Police Department", "title": title, "city": city, "located": 1,
        "incident_date": day, "recorded": recorded, "published": posted, "playlist": None, **more,
    }


def together(*videos, house=None):
    return sorted(sorted(v["id"][3:] for v in some) for some in group(list(videos), house))


def test_one_address_on_one_day_is_one_incident():
    title = "HPD Critical Incident - 2026-11-28 at 8417 Eastover Street - {}"
    assert together(
        video("a", title.format("Smith"), "2026-11-28"), video("b", title.format("Michael"), "2026-11-28"),
        video("c", "HPD Critical Incident - 2026-11-28 at 100 Main Street", "2026-11-28"),
        video("d", title.format("Smith").replace("28", "29"), "2026-11-29"),
    ) == [["a", "b"], ["c"], ["d"]]


def test_a_case_number_or_a_playlist_puts_videos_together():
    one = "Officer Involved Shooting on Main Street June 4, 2026"
    assert names_one(one) and not names_one("Critical Incident Briefings") and not names_one("Uploads from Houston Police")
    assert together(
        video("a", "Case 26-123456 body camera"), video("b", "26-123456 briefing", "2026-05-01"),
        video("c", "Officer Smith", playlist=one), video("d", "Officer Jones", playlist=one), video("e", "Officer Brown", playlist="Critical Incident Briefings"),
    ) == [["a", "b"], ["c", "d"], ["e"]]


def test_a_shooting_and_a_crash_on_one_day_stay_apart():
    assert together(video("a", "Officer-involved shooting", "2026-05-01"), video("b", "Fatal crash", "2026-05-01")) == [["a"], ["b"]]


def test_cameras_that_ran_at_the_same_moment_filmed_the_same_thing():
    cameras = [video(n, f"Body-Worn Camera Footage: {who}", recorded=f"2025-05-08T{at}:00", posted=f"2025-0{month}-01T00:00:00Z")
               for n, who, at, month in (("a", "J. Riley", "11:18", 6), ("b", "A. Vega", "11:40", 8), ("c", "S. Rozier", "15:00", 8))]
    assert together(*cameras[:2]) == [["a", "b"]]
    elsewhere = video("d", "Body-Worn Camera Footage: T. Watts", recorded="2025-05-08T11:20:00", posted="2025-01-01T00:00:00Z", agency="other")
    assert ["d"] in together(*cameras, elsewhere)
    assert together(cameras[0], elsewhere, house={"hpd": "one", "other": "one"}) == [["a", "d"]]


def test_episodes_with_one_name_stay_apart():
    assert together(video("a", "Bodycam of the week"), video("b", "Bodycam of the week")) == [["a"], ["b"]]


def test_each_camera_gets_a_name():
    title = "HPD Critical Incident - 2026-11-28 at 8417 Eastover Street"
    some = [video("a", title), video("b", f"{title} - Smith"), video("c", f"{title} - Involved Ofc 2"), video("d", f"{title} - Dash Camera"),
            video("e", f"{title} (in Spanish)"), video("f", f"{title} - Video 2 of 4")]
    assert name(some) == "Critical incident at 8417 Eastover Street"
    assert labels(some, name(some)) == ["Main video", "Smith", "Involved officer 2", "Car camera", "Video, in Spanish", "Video 2 of 4"]


@pytest.mark.parametrize("lines,said", [
    (["CRITICALINCIDENTBRIEFING", "DEPUTY-HINVOLVEDSHOOTING", "LANCASTER,CA"], "Deputy-involved shooting"),
    (["Critical Incident", "Officer-lnvolved Sh00ting"], "Officer-involved shooting"),
    (["Officer-Involved", "POLICE", "Shooting Debrief"], "Officer-involved shooting"),
    (["Critical Incident", "Death In Custody"], "In-custody death"),
    (["CRITICALINCIDENT", "HarborAreaK-9Contact(NRF003-26)"], "K-9 contact"),
    (["Officer-lnvolvedCritical Incident"], ""),
    (["He was shooting at us"], ""),
    ([], ""),
])
def test_the_kind_on_a_title_card(lines, said):
    assert card.kind("\n".join(lines)) == said


def test_the_town_on_a_title_card():
    county = Agency("lasd", "Los Angeles County Sheriff's Department", "Los Angeles County", "CA", 34.2, -118.26, "youtube", "UUx", "https://e.com")
    town = lambda *lines, a=county: card.town("\n".join(["CRITICALINCIDENTBRIEFING", *lines]), a)
    assert town("23300BLOCKOFEASTAVENUEM", "LANCASTER.CA") == town("CITY OFLANCASTER", "LAKEWOODSTATION") == "Lancaster"
    assert town("LAPUENTE(UNINCORPORATED)") == town("UNNOORPORATED LAPUENTE") == "La Puente"
    assert town("UNINCORPORATEDLOSANGELES") is town("OUDAHY") is town("LAKEWOODSTATION") is town("EUREKA") is town() is None
    assert card.town("I was in,\nLancaster,", county) is None  # somebody speaking, not a title card
    assert town("LANCASTER", a=replace(county, name="Los Angeles Police Department", city="Los Angeles")) is None


def test_a_title_card_names_an_incident():
    def shown(title, kind):
        return name([{"id": "1", "title": title, "agency": "Houston Police Department", "city": "Houston", "published": "2026-10-28T00:00:00Z", "kind": kind}])

    assert shown("Critical Incident - 2026-10-04 at 5800 Hardway St", "Officer-involved shooting") == "Officer-involved shooting at 5800 Hardway St"
    assert shown("Officer-Involved Critical Incident", "In-custody death") == "In-custody death"
    assert shown("Community Briefing 26-1234", "Officer-involved shooting") == "Officer-involved shooting"
    assert shown("Pursuit on Main Street", "Officer-involved shooting") == "Pursuit on Main Street"


def test_a_headline_never_comes_from_one_camera_or_a_translation():
    some = [video("a", "Officer-involved shooting, Main Street, Officer Jones"), video("b", "Officer-involved shooting, Main Street"),
            video("c", "Tiroteo que involucra a un oficial, Main Street, en espa\u00f1ol")]
    assert name(some) == "Officer-involved shooting, Main Street"
    assert name([video("a", "BWC Footage - P.O. Smith")]) == "Body camera video, Officer Smith"
    assert name([video("a", "26-123456")]) == "Incident 26123456"
    assert name([video("a", "Critical Incident"), video("b", "OIS Briefing 5/1/2026")]) == "Officer-involved shooting"


@pytest.mark.parametrize("lines,state,reads", [
    (["2022-09-15 T17:23:00Z", "AXON BODY 3 X60A0524C"], "TX", "2022-09-15T12:23:00"),  # universal time
    (["2023-05-07 02:12:54 -0400", "AXON BODY 3 X6B33581N"], "NC", "2023-05-07T02:12:54"),  # local time
    (["08/14/2026 11:07:02 PM"], "CA", "2026-08-14T23:07:02"),
    (["2822-12-18 82:12:55 -0600"], "WI", "2022-12-18T02:12:55"),  # as the reader sees it
    (["2022-13-40 02:12:55"], "WI", None),
    (["Press conference"], "WI", None),
])
def test_a_camera_clock(lines, state, reads):
    found = clock.read(lines, state)
    assert (found and found.isoformat()) == reads


def test_a_clock_that_makes_no_sense_is_not_believed():
    posted = datetime(2026, 12, 1, tzinfo=timezone.utc)
    stills = lambda *days: [[f"2026-{day} 10:00:00"] for day in days]
    assert clock.recorded(stills("11-02", "11-02", "10-01"), "TX", posted).isoformat() == "2026-11-02T10:00:00"
    assert clock.recorded(stills("12-20"), "TX", posted) is None  # after it was posted
    assert clock.recorded(stills("11-02", "10-01"), "TX", posted) is None  # two clocks that disagree
    assert clock.recorded([[], ["Chief of Police"]], "TX", posted) is None


def test_the_story_is_the_first_sentence_that_tells_one():
    text = (
        "WARNING: This video contains graphic content. Viewer discretion is advised.\n"
        "The St. Louis County Police Department conducts thorough use of force investigations.\n"
        "On July 5, 2026, at approximately 2:16 a.m., officers near E. Knapp St. and N. Water Street heard gunshots. The suspect fled.\n"
        "Follow us at https://example.com or call 555-123-4567."
    )
    assert summary(text) == "On July 5, 2026, at approximately 2:16 a.m., officers near E. Knapp St. and N. Water Street heard gunshots."
    assert summary("Welcome to our channel, and thank you for your support of the men and women in blue.") == ""
    assert "example.com" not in tidy(text) and "555" not in tidy(text)
    long = "Officers responded to " + "a very long street name and " * 20 + "stopped."
    assert len(summary(long)) <= 261 and summary(long).endswith("\u2026")


def test_a_state_investigation_says_who_died():
    text = ("NEW YORK \u2013 Attorney General James today released body-worn camera footage that her office obtained as part of its ongoing investigation "
            "into the death of Pat Doe , who died on November 14, 2026 following an encounter with members of the New York City Police Department (NYPD) in Brooklyn.")
    assert summary(text) == "Pat Doe died on November 14, 2026 following an encounter with members of the New York City Police Department (NYPD) in Brooklyn."


@pytest.mark.parametrize("text,left", [
    ("Deputies stopped Pat Doe (DOB: 07/13/90) and left.", "Deputies stopped Pat Doe and left."),
    ("Pat Doe, Hispanic male, DOB 3/10/1982, a resident", "Pat Doe, Hispanic male, a resident"),
    ("The driver, Pat Doe (B/M, DOB: 10/24/2001), fled.", "The driver, Pat Doe (B/M), fled."),
    ("The suspect, Pat Doe, 08/17/1996, was wanted", "The suspect, Pat Doe was wanted"),
    ("On 08/17/2026, deputies stopped a car.", "On 08/17/2026, deputies stopped a car."),
])
def test_birth_dates_are_not_repeated(text, left):
    assert tidy(text) == left


def test_kinds_come_from_the_title_first():
    assert topics("Foot chase ends in arrest", "A shooting was reported") == ("pursuit",)
    assert topics("Media release", "Officers responded to a burglary") == ("theft",)
    assert topics("Critical Incident Briefing") == ("critical",) and topics("Critical incident: shooting") == ("shooting",)
    assert topics("Officer hugs a goat") == () and "critical" in TOPICS


def embed(status, reason="", length="61"):
    said = json.dumps({"previewPlayabilityStatus": {"status": status, "reason": reason, "x": "y" * 1500}, "videoDurationSeconds": length}, separators=(",", ":"))
    return "<script>x=" + json.dumps(said) + "</script>"


@pytest.mark.parametrize("page,says", [
    (embed("OK"), ("yes", 61)),
    (embed("LOGIN_REQUIRED", "Sorry, this content is age-restricted"), ("age", 61)),
    (embed("UNPLAYABLE", "Video unavailable. Playback on other websites has been disabled"), ("no", 61)),
    (embed("LOGIN_REQUIRED", "This is a private video", "0"), ("gone", None)),
    (embed("ERROR", "This video has been removed", "0"), ("gone", None)),
    ("<html>Before you continue</html>", (None, None)),
])
def test_how_a_video_plays_elsewhere(page, says):
    assert details.player(page) == says


def test_a_watch_page_gives_the_text_and_the_day():
    page = '{"playabilityStatus":{"status":"OK"},"publishDate":"2026-10-29T07:00:00-07:00","shortDescription":"Officers \\"stopped\\" a car.\\nMore"}'
    text, posted = details.post(page)
    assert text == 'Officers "stopped" a car.\nMore' and posted == datetime(2026, 10, 29, 14, tzinfo=timezone.utc)
    assert details.post('{"playabilityStatus":{"reason":"Sign in to confirm you\u2019re not a bot"}}') is None
    assert details.post("<html>Sorry</html>") is None
