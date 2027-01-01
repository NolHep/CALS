"""What is read out of titles, descriptions, clocks and YouTube's pages."""

import json
from dataclasses import replace
from datetime import date, datetime, timezone

import pytest

from bodycam import card, clock, details
from bodycam.classify import TOPICS, topics
from bodycam.incidents import day, group, labels, name, names_one, with_name
from bodycam.registry import Agency
from bodycam.story import summary, tidy
from bodycam.titles import _calm, headline


@pytest.mark.parametrize("title,agency,city,says", [
    ("HPD Critical Incident - 2026-11-28 at 8417 Eastover Street - Smith", "Houston Police Department", "Houston", "Critical incident at 8417 Eastover Street"),
    ("Critical Incident Briefing - April 24, 2020", "Mesa Police Department", "Mesa", "Critical incident"),
    ("Version 2  - OIS Shooting BWC Narration Captain Smith 8.5.21", "Atlanta Police Department", "Atlanta", "Officer-involved shooting"),
    ("Harbor Area OIS 11/23/25 (NRF052-25)", "Los Angeles Police Department", "Los Angeles", "Harbor Area officer-involved shooting"),
    ("Información de la Comunidad de Incidentes Críticos (OIS 2024-03)", "Pomona Police Department", "Pomona", "Officer-involved shooting"),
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
    # Who speaks, which officer it was and which recording it is are filing.
    ("Deputy Chief Chris Jones Discusses In-Custody Death", "Las Vegas Metropolitan Police Department", "Las Vegas", "In-custody death"),
    ("7.14.23 OIS on Pioneers Way Officer 2 Video", "Orlando Police Department", "Orlando", "Officer-involved shooting on Pioneers Way"),
    ("USPP Ofcr-Involved Shooting_031823: MPD Ofcr1 Initial Arrival BWC Video Redacted (08:58:25-09:00:40)", "Metropolitan Police Department", "Washington", "USPP officer-involved shooting"),
    ("Officer Involved Shooting 01.08.22 - Area Video Footage", "Jacksonville Sheriff's Office", "Jacksonville", "Officer-involved shooting"),
    ("Canine Incident 20-36249", "Salt Lake City Police Department", "Salt Lake City", "Canine incident"),
    ("LMPD WALMART OIS", "Louisville Metro Police Department", "Louisville", "Walmart officer-involved shooting"),
    ("RPD BWC FOIL 2023-4201 - 1", "Rochester Police Department", "Rochester", ""),
    ("SPD/SFD - Fire fighting clip", "Seattle Police Department", "Seattle", "SPD/SFD \u2013 Fire fighting clip"),
    ("Bellingham Police Department Officers involved shooting-Arroyo Park-12-23-2018", "Bellingham Police Department", "Bellingham", "Officer-involved shooting, Arroyo Park"),
    ("Dallas PD | Death in Custody | July 13, 2025", "Dallas Police Department", "Dallas", "In-custody death"),
    ("Rammed I Wrapped I Arrested I Well Done Wednesday I Vol: 122 I", "Wichita Police Department", "Wichita", "Rammed \u2013 Wrapped \u2013 Arrested \u2013 Well Done Wednesday, volume 122"),
    ("5. Senior Police Officer Doug Williams", "City of Asheville", "Asheville", ""),
    ("Riverside Police Department Ohio, Pursuit/Officer Involved Shooting", "Riverside Police Department", "Riverside", "Pursuit/officer-involved shooting"),
    ("Body Worn Camera Video 3 From 7.3.23 OIS", "Orlando Police Department", "Orlando", "Officer-involved shooting"),
    ("Foot chase 02 15 2011 (2).mp4", "Orlando Police Department", "Orlando", "Foot chase"),
    ("FPD lapel camera 8-27-19", "Farmington Police Department", "Farmington", ""),
    ("Injury during an arrest, N/A", "Los Angeles Police Department", "Los Angeles", "Injury during an arrest"),
    ("Media on Officer-Involved Shooting, 7500 block of 29th Street", "Sacramento Police Department", "Sacramento", "Officer-involved shooting, 7500 block of 29th Street"),
    # How much of the recording it is, who put it out, and what was left in a title by mistake.
    ("9.24.19 Body Cam 1 (FULL)", "Raleigh Police Department", "Raleigh", ""),
    ("Raleigh Police Officer-Involved Shooting | 3.10.20 | (SUMMARY)", "Raleigh Police Department", "Raleigh", "Officer-involved shooting"),
    ("Body Cam 1 | After-the-Fact Recording (No Audio) | Raleigh Police | 6.18.20 |", "Raleigh Police Department", "Raleigh", ""),
    ("Official Release by Modesto Police Department:  May 25, 2020 Officer Involved Shooting", "Modesto Police Department", "Modesto", "Officer-involved shooting"),
    ("MPD Official Press Release:  Update to December 29, 2020 Officer Involved Shooting Investigation", "Modesto Police Department", "Modesto", "Officer-involved shooting"),
    ("Video Press Release by Modesto Police Department", "Modesto Police Department", "Modesto", ""),
    ("Hoof Pursuits Draft", "Modesto Police Department", "Modesto", "Hoof Pursuits"),
    ("July 24, 2026 Officer Involved Shooting (OIS) Incident Video", "Fremont Police Department", "Fremont", "Officer-involved shooting"),
    ("Loveland Police Chief, Tim Doran community message regarding May 20, 2023 incident", "City of Loveland, Colorado", "Loveland", ""),
    ("A Message from Chief Metz Regarding Officer-Involved Shooting,10609 E. Montview Blvd.", "Aurora Police Department", "Aurora", "Officer-involved shooting, 10609 E. Montview Blvd"),
    ("OIS   I 55 Milepost 177  02 24 2024 1 1", "Illinois State Police", "Springfield", "Officer-involved shooting, I 55 Milepost 177"),
    # The digits after the dash are no date.
    ("Anaheim PD Critical Incident Community Briefing - Incident #25-173216", "Anaheim Police Department", "Anaheim", "Critical incident"),
])
def test_headline(title, agency, city, says):
    assert headline(title, agency, city) == says


def video(n, title, day=None, recorded=None, posted="2026-12-01T00:00:00Z", city="Houston", agency="hpd", **more):
    return {
        "id": f"yt:{n}", "agency_id": agency, "agency": "Houston Police Department", "title": title, "city": city, "located": 1,
        "incident_date": day, "recorded": recorded, "published": posted, "dated": 1, "playlist": None, **more,
    }


def together(*videos, house=None, known=None, joins=None):
    return sorted(sorted(v["id"][3:] for v in some) for some in group(list(videos), house, known, joins))


def test_one_address_on_one_day_is_one_incident():
    title = "HPD Critical Incident - 2026-11-28 at 8417 Eastover Street - {}"
    assert together(
        video("a", title.format("Smith"), "2026-11-28"), video("b", title.format("Michael"), "2026-11-28"),
        video("c", "HPD Critical Incident - 2026-11-28 at 100 Main Street", "2026-11-28"),
        video("d", title.format("Smith").replace("28", "29"), "2026-11-29"),
    ) == [["a", "b"], ["c"], ["d"]]


def test_a_vertical_copy_belongs_to_its_video():
    same = {"description": "Deputies rescue a man from a burning car.", "length": 98}
    first, copy = video("a", "On Patrol", recorded="2026-12-01T10:00:00", **same), video("b", "On Patrol #shorts", **same | {"length": 99})
    assert together(first, copy) == [["a", "b"]] and labels([first, copy], "On Patrol") == ["Main video", "Vertical version"]
    assert together(first, video("b", "Night shift", **same | {"length": 150})) == [["a"], ["b"]]
    # What a department writes under every video tells nothing apart.
    assert len(together(*(video(n, f"{word} on patrol", **same) for n, word in zip("abcde", ("Smith", "Jones", "Brown", "Clark", "Davis"))))) == 5


def test_the_same_words_within_weeks_are_one_incident_if_the_dates_are_known():
    late = {"posted": "2026-12-20T00:00:00Z"}
    assert together(video("a", "K-9 Rocky finds a burglar"), video("b", "K-9 Rocky finds a burglar", **late)) == [["a", "b"]]
    assert together(video("a", "Bodycam video"), video("b", "Bodycam video", **late)) == [["a"], ["b"]]
    # "3 years ago" is not a date.
    assert together(video("a", "K-9 track", dated=0), video("b", "K-9 track", dated=0)) == [["a"], ["b"]]
    assert together(video("a", "K-9 track", dated=0, by_month=1), video("b", "K-9 track", dated=0, by_month=1)) == [["a", "b"]]
    same = "Officers rescue woman, dog from burning house on Elm"
    assert together(video("a", same, dated=0), video("b", same, dated=0, **late)) == [["a", "b"]]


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


def test_two_spellings_of_a_case_number_are_one_case():
    assert together(video("a", "Harbor Area OIS (NRFO38-18)"), video("b", "Update NRF038-18")) == [["a", "b"]]
    assert together(video("a", "P18-1854 Beckwith OIS"), video("b", "P18 01854 Rowden OIS"), video("c", "P18 1855 Sherf OIS")) == [["a", "b"], ["c"]]
    # Las Vegas counts its shootings. The day of two of them can be the same, or misread.
    nth = "LVMPD Investigates {} OIS for 2018"
    assert together(video("a", nth.format("11th"), "2018-07-04"), video("b", nth.format("12th"), "2018-07-04")) == [["a"], ["b"]]


def test_numbered_cameras_of_one_day_are_one_incident():
    day = {"day": "2019-09-24", "agency": "raleigh", "city": "Raleigh"}
    cameras = [video(n, f"9.24.19 {which} (FULL)", **day) for n, which in (("a", "Body Cam 1"), ("b", "Body Cam 2"), ("c", "Dash Cam 3"))]
    assert together(*cameras) == [["a", "b", "c"]] and name(cameras) == "Body camera video"
    # English and Spanish, filed under one number.
    briefing = "Anaheim PD Critical Incident Community Briefing - Incident #25-173216"
    assert together(video("a", briefing), video("b", f"(ESPA\u00d1OL) {briefing}", posted="2026-12-20T00:00:00Z")) == [["a", "b"]]


def test_a_911_call_joins_the_days_only_incident():
    chase = "Body-Worn Camera Video from August 14, 2022 Officer Involved Critical Incident Houston Police"
    call = video("b", "9-1-1Call From August 14, 2022 Officer Involved Critical Incident", "2022-08-14")
    assert together(video("a", chase, "2022-08-14"), call) == [["a", "b"]]
    # With two incidents on that day nothing says which one it was about.
    assert ["b"] in together(video("a", "OIS on Main Street", "2022-08-14"), video("c", "OIS on Elm Avenue", "2022-08-14"), call)
    # What officers did is not the agency's name.
    assert together(video("a", "Houston Police Officers rescue a dog", "2022-08-14"), video("b", "OIS on Main Street", "2022-08-14")) == [["a"], ["b"]]


def test_a_release_of_very_many_videos_is_one_incident():
    assert together(video("a", "Officer Smith BWC Video 7 of 104", "2022-08-21"), video("b", "Dispatch, Video 101 of 104")) == [["a", "b"]]
    assert together(video("a", "Officer Smith BWC Video 1 of 2"), video("b", "Dispatch, Video 2 of 2")) == [["a"], ["b"]]


def test_a_date_that_is_the_releases_does_not_keep_cameras_apart():
    late = video("a", "Officer-involved shooting, Red Deer Circle, 12/17/25", "2025-12-17", recorded="2025-12-04T10:00:00")
    assert together(late, video("b", "Officer-involved shooting, Red Deer Circle", "2025-12-04")) == [["a", "b"]]
    assert day([late]) == "2025-12-04"
    assert day([{**late, "firm": True}]) == "2025-12-17"  # an agency's page has a line for the date
    assert day([{**late, "recorded": "2025-12-04"}]) == "2025-12-17"  # a clock without a time can be a shop's
    assert day([{**late, "recorded": "2025-12-16T23:00:00"}]) == "2025-12-17"  # a night across midnight
    assert day([{**late, "recorded": "2025-12-15T23:00:00"}]) == "2025-12-15"  # "Bodycam 12.17.2025" is the day it was posted
    assert day([{**late, "recorded": "2025-12-19T01:00:00"}]) == "2025-12-17"
    assert day([video("a", "Traffic stop", recorded="2025-12-04")]) == "2025-12-04"
    # December 17 is a Wednesday. The text says which of two days next to each other is meant.
    eve = {**late, "recorded": "2025-12-16T22:53:00"}
    assert day([{**eve, "description": "Officers were called late Tuesday night."}]) == "2025-12-16"
    assert day([{**eve, "description": "From Tuesday night to Wednesday, officers searched."}]) == "2025-12-17"
    assert day([{**eve, "description": "Officers were called at night."}]) == "2025-12-17"
    assert day([{**eve, "description": "Officers were called late Tuesday night.", "firm": True}]) == "2025-12-17"
    # The title is mistyped: text and camera agree.
    said = "On December 18, 2025, at approximately 4:44 p.m., officers were dispatched to a house."
    assert day([{**late, "recorded": "2025-12-18T17:12:00", "description": said}]) == "2025-12-18"
    assert day([{**late, "recorded": "2025-12-18T17:12:00", "description": f"{said} This was on December 17, 2025."}]) == "2025-12-17"
    # Every camera has to disagree.
    assert day([late, video("b", "Red Deer Circle", recorded="2025-12-17T01:00:00")]) == "2025-12-17"


@pytest.mark.parametrize("title,said", [
    ("Chief Garcia Press Conference - OIS Bahama Dr", "Officer-involved shooting, Bahama Dr"),
    ("Media Briefing: OIS #13 for 2018 -- Man with Knife Attacks Officers", "Officer-involved shooting, Man with Knife Attacks Officers"),
    ("Harbor Unit Rescues Boaters (No Music)", "Harbor Unit Rescues Boaters"),
    ("21 140686 Subject Ceballos Final", "Subject Ceballos"),
    ("IMPD   OIS Suarez FINAL 1 0", "Officer-involved shooting, Suarez"),
    ("2024 CPD Critical Incident  2200 block S  Dobson Rd v4", "2024 CPD critical incident, 2200 block S Dobson Rd"),
    ("CONFIDENTIAL BRIEFING VERSION: Officer-Involved Shooting: 100 N. Milton Avenue", "Officer-involved shooting, 100 N. Milton Avenue"),
    ("P19-01594 FPDT website video", "Incident P19-01594"),
    ("K9 Eddie's Final Call", "K9 Eddie's Final Call"),
    ("8-5-2026 OIS / BIWEEKLY", "Officer-involved shooting"),
    ("Press Conference 4.6.23 Sheriff Gualtieri releases BWC from deputy-involved shooting.", "Deputy-involved shooting"),
    ("Statement From The Dallas Police Department Concerning Diamond S. Ross - Part 1 Body Cam", "Diamond S. Ross"),
    ("PRESS CONFERENCE: Update Regarding May 3, 2025 Officer-Involved Shooting Investigation", "Officer-involved shooting"),
    ("News Briefing - Release of Video in Officer-Involved Shooting at 5350 Aeropark", "Officer-involved shooting at 5350 Aeropark"),
    ("BPD Press Conference - 04/07/2020", "Press conference"),
    ("Statement on Officer's Body Worn Camera Video 7/16/18", "Body camera video"),
])
def test_a_press_conference_is_headed_by_what_it_is_about(title, said):
    assert name([video("a", title)]) == said


def test_two_cameras_of_an_officer_without_a_name():
    assert together(video("a", "Bodycam of Second Responding Officer"), video("b", "Dashcam of Second Responding Officer")) == [["a", "b"]]


def test_episodes_with_one_name_stay_apart():
    assert together(video("a", "Bodycam of the week"), video("b", "Bodycam of the week")) == [["a"], ["b"]]


def test_each_camera_gets_a_name():
    title = "HPD Critical Incident - 2026-11-28 at 8417 Eastover Street"
    some = [video("a", title), video("b", f"{title} - Smith"), video("c", f"{title} - Involved Ofc 2"), video("d", f"{title} - Dash Camera"),
            video("e", f"{title} (in Spanish)"), video("f", f"{title} - Video 2 of 4"), video("g", f"{title}, injured officer's body camera")]
    assert name(some) == "Critical incident at 8417 Eastover Street"
    assert labels(some, name(some)) == ["Main video", "Smith", "Involved officer 2", "Car camera", "Video, in Spanish", "Video 2 of 4", "Injured officer"]


def test_cameras_keep_the_agencys_numbers():
    raleigh = [video(n, f"{which} 01 14 2020") for n, which in (("a", "body camera 1"), ("b", "Dash Camera 2"), ("c", "Dash camera 1"))]
    assert labels(raleigh, "Body camera video") == ["Video 1", "Car camera, part 2", "Car camera, part 1"]
    some = [video("a", "Jovontay Williams Incident BWC Release (2)"), video("b", "Jovontay Williams Incident BWC Release (14)"), video("c", "Jovontay Williams Critical Incident Briefing")]
    assert labels(some, name(some)) == ["Video 2", "Video 14", "Briefing"]
    some = [video("a", "Critical Incident Briefing: Short Court OIS"), video("b", "Press Conference: Short Court OIS")]
    assert labels(some, name(some)) == ["Briefing", "Press conference"]
    some = [video("a", "Critical Incident - Sunday, February 22, 2026"), video("b", "SheriffMinaNewsConference 16x9")]
    assert labels(some, name(some)) == ["Main video", "Press conference"]
    some = [video("a", f"OIS at 4100 Westheimer - Sauceda {n}") for n in (1, 2)]
    assert labels(some, name(some)) == ["Sauceda 1", "Sauceda 2"]
    some = [video("a", "BWC 393 03112026 1"), video("b", "BWC 393 03112026 2"), video("c", "BWC 347 03112026")]
    assert labels(some, name(some)) == ["Body camera 393 (1)", "Body camera 393 (2)", "Body camera 347"]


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


@pytest.mark.parametrize("text, kind", [
    ("SAPD is releasing video from an Officer Involved Shooting that occurred on October 25, 2026.", "Officer-involved shooting"),
    ("This is a Critical Incident Video for a Deputy-involved shooting in Geyserville on 7/29/22.", "Deputy-involved shooting"),
    ("Update and footage from the police-involved shooting on Hanover Street", "Police-involved shooting"),
    ("This is the critical incident video for the in-custody death that occurred on August 15, 2020.", "In-custody death"),
    ("Critical Incident Video Release Use of Force on August 20, 2025", "Use of force"),
    # What the force always does, and what it does not say of this video.
    ("When an officer-involved shooting occurs, the Department will release video within 45 days.", ""),
    ("The Department releases video of critical incidents such as officer-involved shootings.", ""),
    ("The Review Board will consider the use of force.", ""),
    ("", ""),
    (None, ""),
])
def test_the_text_below_says_which_critical_incident_it_was(text, kind):
    assert card.told(text) == kind


@pytest.mark.parametrize("title, shown", [
    ("Greeley Police Officers Wrangle Some Cattle", "Greeley Police Officers Wrangle Some Cattle"),
    ("Officer Cervantes Gives Back", "Officer Cervantes Gives Back"),
    ("Deputy Shook's Takedown", "Deputy Shook's Takedown"),
    ("Seattle Police Officer Charged With Assault", "Seattle Police Officer Charged With Assault"),
    ("Officer Del Dotto 2", ""),
    ("Body-worn Camera Detective Christopher Van Buren - August 6, 2023", ""),
    ("Community Incident Briefing 1125", "Critical incident"),
    ("OKCPD Community Incident Briefing: Pursuit and Less-Lethal 1-5-23", "Pursuit and Less-Lethal"),
])
def test_what_an_officer_does_is_no_name(title, shown):
    assert headline(title, "Oklahoma City Police Department" if "Community" in title else "Greeley Police Department" if "Greeley" in title else "Aurora Police Department", "Aurora") == shown


@pytest.mark.parametrize("title,shown", [
    ("SUPER SPEEDER ARRESTED \u2013 155 MPH IN A 40 MPH ZONE", "Super Speeder Arrested \u2013 155 MPH In A 40 MPH Zone"),
    ("MCSO'S AIR ONE FINDS A DOC ESCAPEE", "MCSO's Air One Finds A DOC Escapee"),
    ("DRIVER FLEES FROM DEPUTIES FOR \"FUN\"", "Driver Flees From Deputies For \"Fun\""),
    ("DEPUTY'S QUICK THINKING SAVES A BABY!", "Deputy's Quick Thinking Saves A Baby!"),
])
def test_a_shouted_title_keeps_its_abbreviations(title, shown):
    assert _calm(title) == shown


def test_a_headline_never_comes_from_one_camera_or_a_translation():
    some = [video("a", "Officer-involved shooting, Main Street, Officer Jones"), video("b", "Officer-involved shooting, Main Street"),
            video("c", "Tiroteo que involucra a un oficial, Main Street, en espa\u00f1ol")]
    assert name(some) == "Officer-involved shooting, Main Street"
    assert name([video("a", "BWC Footage - P.O. Smith")]) == "Body camera video, Officer Smith"
    assert name([video("a", "26-123456")]) == "Incident 26-123456"
    assert name([video("a", "KCPD Body Cam Footage - 1st Day")]) == "Body camera video, 1st Day"
    assert name([video("a", "Critical Incident"), video("b", "OIS Briefing 5/1/2026")]) == "Officer-involved shooting"


def test_the_las_vegas_records_unit():
    """Its titles have an event number, a radio code and a count, and little else."""
    fire = [video(n, f"LLV220600071990  Fire #{x}", playlist="LLV220600071990 -  402 - DTAC Fire") for n, x in (("a", 2), ("b", 72))]
    assert names_one(fire[0]["playlist"]) and name(fire) == "DTAC Fire" and labels(fire, "DTAC Fire") == ["Video 2", "Video 72"]
    numbers = [video("a", "LLV200500142688 PR305"), video("b", "200500142688 05-29-20")]
    for dash in "-\u2013":
        assert name([{**v, "playlist": f"LLV200500142688 {dash} 416B - Protest"} for v in numbers]) == "Protest"
    assert name(numbers) == "Incident LLV200500142688"
    assert name([video("a", "LLV230800048529 401B #10"), video("b", "LLV230800048529 401B #1")]) == "Incident LLV230800048529"
    assert name([video("a", "NPR2020 0005003 Clipped Video 2 of 4")]) == "Body camera video"
    rage = [video("a", "YOUTUBE Road Rage Shooting 1 1", recorded="2025-11-14"), video("b", "YOUTUBE Road Rage Shooting 4", recorded="2025-11-14T08:04:42")]
    assert together(*rage) == [["a", "b"]]
    smiths = [video("a", "Smith's shooting #5  YouTube"), video("b", "Smith's shooting #3"), video("c", "SMITH'S SHOOTING  #1")]
    assert name(rage) == "Road Rage Shooting" and name(smiths) == "Smith's shooting" and labels(smiths, name(smiths)) == ["Video 5", "Video 3", "Video 1"]


@pytest.mark.parametrize("known_as,headline,shown", [
    ("Tyre Nichols", "Officer-involved death", "Tyre Nichols: Officer-involved death"),
    ("Sonya Massey", "Fatal shooting of Sonya Massey", "Fatal shooting of Sonya Massey"),
    ("UNLV shooting", "UNLV", "UNLV shooting"),
    ("Henry Ruggs crash", "Incident LLV211100004646", "Henry Ruggs crash"),
    ("Stephon Clark", "Body camera video", "Stephon Clark"),
    ("Tyre Nichols", "Incident at Castlegate Lane", "Tyre Nichols: Incident at Castlegate Lane"),
    ("Diamond Ross", "Diamond S. Ross", "Diamond S. Ross"),
    ("Victor Perez", "Officer-involved shooting, Perez", "Victor Perez: Officer-involved shooting"),
])
def test_a_well_known_name_goes_with_the_headline(known_as, headline, shown):
    assert with_name(known_as, headline) == shown


def test_one_name_and_one_day_are_one_incident():
    two = [video("a", "LLV210700121769 #7", recorded="2021-07-27T12:35:12"), video("b", "LLV210700121660 #1", recorded="2021-07-27T11:23:35")]
    assert together(*two) == [["a"], ["b"]]
    assert together(*two, known={v["id"]: {"name": "Death of Douglas Claiborne", "happened": "2021-07-27"} for v in two}) == [["a", "b"]]
    # Without a day, a name can stand for several incidents.
    assert together(*two, known={v["id"]: {"name": "Shane Tamura", "happened": ""} for v in two}) == [["a"], ["b"]]


def test_two_agencies_can_show_one_incident():
    police, prosecutor = video("a", "Critical Incident 20-170112", agency="apd"), video("b", "Officer-involved shooting", "2020-11-13", agency="ocda")
    assert together(police, prosecutor) == [["a"], ["b"]]
    assert together(police, prosecutor, joins={"yt:b": "yt:a", "yt:c": "yt:a", "yt:a": "yt:gone"}) == [["a", "b"]]


def by(agency, n, title, day="2026-10-04", state="MD", **more):
    return {**video(n, title, day, agency=agency, **more), "agency": agency, "state": state}


AG, BPD = "Maryland Attorney General, Independent Investigations Division", "Baltimore Police Department"


@pytest.mark.parametrize("report,force,title,one", [
    ("Death of Pat Doe: Baltimore City Police", BPD, "1800 Chilton Full video PIS", True),
    ("Death of Pat Doe: Baltimore City Police", BPD, "BWC_1", True),  # says nothing else
    ("Death of Pat Doe: Baltimore City Police", BPD, "Bodycam: Shoplifting suspect arrested", False),
    ("Death of Pat Doe: Baltimore County Police", BPD, "Police-involved shooting", False),
    ("Death of Pat Doe", BPD, "Police-involved shooting", False),
    ("Fatal shooting of Pat Doe: Harford County Sheriffs Office", "Harford County Sheriff's Office", "Police Involved Shooting Doe Case", True),
    ("Officer-involved shooting, West Hartford police", "Hartford Police Department", "Officer Involved Shooting", False),
    ("Officer-involved shooting, State Police", "Connecticut State Police", "West Haven OIS", True),
    ("Crash that killed Pat Doe: Montgomery County Police", "Montgomery County Department of Police", "Officer-involved shooting", False),
])
def test_an_inquiry_names_the_force_it_looks_into(report, force, title, one):
    assert (together(by(AG, "a", report), by(force, "b", title)) == [["a", "b"]]) is one


def test_an_inquiry_belongs_to_the_only_incident_of_that_day():
    report, own = by(AG, "a", "Death of Pat Doe: Baltimore City Police"), by(BPD, "b", "Officer-involved shooting at 100 Main Street")
    assert together(report, own, by(BPD, "c", "Officer-involved shooting at 9 Oak Avenue")) == [["a"], ["b"], ["c"]]
    assert together(report, by(BPD, "b", "Officer-involved shooting", "2026-10-05")) == [["a"], ["b"]]
    assert together(report, by(BPD, "b", "Officer-involved shooting", state="OH")) == [["a"], ["b"]]
    # The camera's clock can stand in for a day that the title lacks. Only an inquiry is joined like this.
    seen = by(BPD, "b", "Officer-involved shooting", None, recorded="2026-10-04T15:14:47")
    assert together(report, seen) == [["a", "b"]] and together({**report, "agency": "Baltimore County Police Department"}, seen) == [["a"], ["b"]]


def test_a_headline_says_what_most_titles_share():
    assert name([video("a", "Randleman Road Video #5"), video("b", "Randleman Road Video #7"), video("c", "Officer Involved Shooting Briefing, Randleman Road")]) == "Officer-involved shooting, Randleman Road"
    assert name([video("a", "Water Rescue 1"), video("b", "Water Rescue 2")]) == "Water Rescue"
    # Each camera has its officer's name.
    assert name([video(n, f"P18 01854 {who} OIS") for n, who in (("a", "Beckwith"), ("b", "Rowden"), ("c", "Worley"), ("d", "Hineman"))]) == "Officer-involved shooting"
    # The one title that says more is worth more, and the full spelling wins.
    assert name([video("a", "Serious Use of Force, 6700 block of Piney Branch Rd - Officer 1"), video("b", "Serious Use of Force, 6700 block of Piney Branch Road")]) == "Serious use of force, 6700 block of Piney Branch Road"
    assert name([video("a", "Updates on Officer-Involved Shootings"), video("b", "Officer Involved Shooting 5/1/2026")]) == "Officer-involved shooting"
    # A playlist's name may say less than its videos do.
    row = {"playlist": "August 12, 2026 - Critical Incident"}
    assert name([video("a", "Body-worn Camera Officer Abbott - August 12, 2026", **row), video("b", "Aug 12 | Officer Involved Shooting at 824 Camino La Costa.")]) == "Officer-involved shooting at 824 Camino La Costa"
    assert name([video("a", "02-01-16 Martha St. Body Worn Camera Video #1"), video("b", "02-01-16 Martha St. Body Worn Camera Video #2")]) == "Body camera video, Martha St"
    # A single video keeps all that its title says.
    assert name([video("a", "Fatal Atlantic City Police-Involved Shooting")]) == "Fatal Atlantic City police-involved shooting"
    assert name([video("a", "Andrews")]) == "Body camera video, Andrews"
    joseph = [video(n, f"Joseph BWC Release 20260717021000 {n}", playlist="Joseph BWC Release") for n in "12"]
    assert name(joseph) == "Body camera video, Joseph"
    # It says little, but more than nothing.
    assert name([video("a", "Video footage of Jan. 1, 2023 arrest")]) == "Arrest"
    assert name([video("a", "North Houston Death Investigation")]) == "North Houston Death Investigation"
    # Two of the five cameras are one officer's.
    officers = [video(n, f"{n}. {who}") for n, who in enumerate(["Christopher Hickman", "Christopher Hickman", "Doug Williams", "Verino Ruggiero", "Lisa Taube"], 1)]
    assert name(officers) == "Body camera video"


@pytest.mark.parametrize("lines,state,reads", [
    (["2022-09-15 T17:23:00Z", "AXON BODY 3 X60A0524C"], "TX", "2022-09-15T12:23:00"),  # universal time
    (["2023-05-07 02:12:54 -0400", "AXON BODY 3 X6B33581N"], "NC", "2023-05-07T02:12:54"),  # local time
    (["2024-11-12 08:44:27 +0000", "AXON BODY 4 P D01A29549"], "NV", "2024-11-12T00:44:27"),  # a new camera that keeps universal time
    (["2026-05-1218:32:22+", "AXON BODY4 PD01AC97"], "NV", "2026-05-12T11:32:22"),
    (["2021-10-03T19:08:12", "AX0N B0DY2X81173984"], "FL", "2021-10-03T15:08:12"),  # the Z is out of the picture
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
    # One still shows that the clock keeps universal time, so the others do too.
    cut, axon = [["2025-08-21 01:0"], ["2025-08-21 01:02:05 +0000"], ["2025-08-21 00:58:11"]], "AXON BODY 4 P D01A8144F"
    assert clock.recorded([[*lines, axon] for lines in cut], "NV", posted).isoformat() == "2025-08-20T17:58:11"


def test_a_clock_whose_time_is_a_blur_still_gives_the_day():
    axon = "AXON BODY 3 X60A0524C"
    assert clock.only_day(["2023-05-07 82:l2:S4 -0400", axon], "NC") == date(2023, 5, 7)
    # An older camera keeps universal time: at two in the night there it is still the day before here.
    assert clock.only_day(["2019-06-17T15:92:152", "AXON BODY 2 X81"], "MD") == date(2019, 6, 17)
    assert clock.only_day(["2019-06-17T02:92:152", "AXON BODY 2 X81"], "MD") == date(2019, 6, 16)
    assert clock.only_day(["2019-06-17"], "MD") is None  # not known to be a camera's


def test_stills_vote_on_the_day_and_one_vote_is_checked():
    posted, said = datetime(2026, 12, 1, tzinfo=timezone.utc), date(2026, 6, 20)
    stills = lambda *days: [[f"2026-{day} 10:00:00"] for day in days]
    read = lambda *days, said=said: clock.recorded(stills(*days), "TX", posted, said=said)
    assert read("08-20").date() == said  # an 8 that was a 6
    assert read("08-20", "08-20").date() == date(2026, 8, 20)  # twice the same is no mistake
    assert read("08-14").date() == date(2026, 8, 14)  # two digits off is another day
    assert read("06-22").date() == date(2026, 6, 22)  # near enough to be right
    assert read("08-20", said=None).date() == date(2026, 8, 20)
    assert read("06-20", "09-01").date() == said and read("06-20", "09-01", said=None) is None


def test_a_day_on_a_title_card():
    latest = date(2026, 12, 1)
    assert card.day("CRITICALINCIDENT\nSEPT5,2026\nHARBORAREA", latest) == card.day("September 5th, 2026", latest) == date(2026, 9, 5)
    assert card.day("SEPTEMBER 5, 2026 10:33:12", latest) is None  # a clock, not a card
    assert card.day("December 9, 2026", latest) is card.day("9/5/2026", latest) is card.day(None, latest) is None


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


@pytest.mark.parametrize("text,story", [
    ("A convicted felon faces DUI after a collision.", "A convicted felon faces DUI after a collision."),
    ("TAMPA, FL. (October 10, 2024) -- A tree crashed into a home on Wood Street.", "A tree crashed into a home on Wood Street."),
    ("Serious Use of Force, 10/24/2023, 1200 block of North Capitol Street, NW", ""),
    ("News conference about the June 6th death on Grover Avenue.", ""),
    ("The department is committed to a community where people want to live.", ""),
    ("K-9 Milo", ""),
])
def test_one_line_is_the_story_if_it_is_about_the_incident(text, story):
    assert summary(text) == story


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
    ("Pat Doe, date of birth, June 14, 1975, lived there. On June 14, 2026, he left.", "Pat Doe, lived there. On June 14, 2026, he left."),
    ("Officers arrested Pat Doe (5/15/91) on Friday (12/2/22).", "Officers arrested Pat Doe on Friday (12/2/22)."),
])
def test_birth_dates_are_not_repeated(text, left):
    assert tidy(text) == left


@pytest.mark.parametrize("text", ["Description", ".", "via YouTube Capture", "Uploaded via YouTube Capture.", " \n- ", "Test"])
def test_a_text_that_nobody_wrote_is_left_out(text):
    assert tidy(text) == "" and tidy(f"{text} shows the arrest") != ""


def test_kinds_come_from_the_title_first():
    assert topics("Foot chase ends in arrest", "A shooting was reported") == ("pursuit",)
    assert topics("Media release", "Officers responded to a burglary") == ("theft",)
    assert topics("OIS_ SYCAMORE _April 22, 2020") == topics("Gunshots Fired at Officers") == topics("Arrest after Shootout") == ("shooting",)
    assert topics("Drone assist", "He threatened to harm himself and mentioned a shootout.") == ()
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
