"""The recordings on agencies' own release pages: found, named, listed and played."""

import json
import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from bodycam import pages, poller, push
from bodycam.app import create_app
from bodycam.catalog import Catalog, key_of
from bodycam.feeds import Fetcher, videos_in
from bodycam.models import FeedError
from bodycam.pdf import as_html
from bodycam.poller import attach, check_stored, read_pages, take_in
from bodycam.recordings import at, behind, called, camera, on_page, readable
from bodycam.registry import Agency, load
from bodycam.store import Store, stamp

NOW = datetime.now(timezone.utc)
SITE = "https://map.example"
COPA, SAC = "https://www.chicagocopa.org/case/2026-1/", "https://www.cityofsacramento.gov/police/march-18--2018"


# What the pages look like

CHICAGO = """
<h4 class="modal-title" id="label465082977">
    BWC 1 | Shooting officer 1 | Captures OIS </h4><iframe src=""></iframe>
<h4 class="modal-title" id="label465083616"> 3rd Party 2 &#124; Bystander video </h4><iframe src=""></iframe>
<h4 class="modal-title" id="label9001"> OEMC Transmission 1 </h4>
<script>go("#label465082977", "https://player.vimeo.com/video/465082977"); go("#label465083616", "https://player.vimeo.com/video/465083616");</script>
"""
NEW_YORK = """
<iframe src="https://www.googletagmanager.com/ns.html"></iframe><h2>Before the page itself</h2>
<main><h1>Body-worn camera footage</h1>
<h3>Officer Cianfrocco</h3><iframe src="https://ag.ny.gov/media/oembed?url=https%3A//vimeo.com/938791835/6c6327a91a%3Fshare%3Dcopy&amp;max_width=0" title="Win Rozario: Officer Cianfrocco"></iframe>
<h3>Win Rozario</h3><iframe src="https://ag.ny.gov/media/oembed?url=https%3A//vimeo.com/938791999/aaaaaaaaaa" title="Win Rozario: Officer Alongi"></iframe></main>
"""
JUDICIAL_WATCH = """<script>window.JWVimeoVideos = [{"title":"20210106-RIOTOUS_ACTS-US_CAPITOL_COMPLEX-2 (10)","embed":"https:\\/\\/player.vimeo.com\\/video\\/1206539980?h=0dcf444b6f","duration":7529},
{"title":"Elsewhere","embed":"https:\\/\\/example.com\\/1","duration":3}];</script>"""
SACRAMENTO = """
<iframe src="https://www.youtube.com/embed/https://www.youtube.com/playlist?list=PLcase" allowfullscreen></iframe>
<iframe src="https://www.youtube.com/embed/https://www.youtube.com/playlist?list=PLcase"></iframe>
<iframe src="https://www.youtube.com/embed/aaaaaaaaaaa"></iframe>
<iframe src="https://www.youtube.com/embed/https://www.youtube.com/playlist?list=PLwrong"></iframe>
"""
SF = "https://www.sanfranciscopolice.org/news/sfpd-concludes-virtual-town-hall-may-19-officer-involved"
TOWN_HALL = """<a href="https://vimeo.com/1">Before the page itself</a><main><p>To view the raw video, click <a href="https://vimeo.com/714373070 ">here</a>.</p>
<p><a href="https://www.youtube.com/watch?v=qR3Pezr1gyc">Watch the town hall</a>, <a href="https://vimeo.com/714373070">again</a></p><iframe src="https://player.vimeo.com/video/714373071"></iframe></main>"""
OLD_TOWN_HALL = """<main><p><a href="https://vimeo.com/246339603">Surveillance Video</a> <a href="https://vimeo.com/246324533">Body Worn Camera Video</a>
<a href="https://vimeo.com/483297036">Town Hall Meeting</a> <a href="https://vimeo.com/413384920/5bdffd2228">Video presentation</a></p></main>"""

MINNEAPOLIS = """<h2>Before the page itself</h2><main><h2>Body-worn camera video - Officer Michnowski</h2><a href="https://youtu.be/mmmmmmmmmmm">View the footage</a>
<iframe title="player" src="https://www.youtube.com/embed/mmmmmmmmmmm?si=1"></iframe><h2>Body-worn cameras - MPD incident 26-253580</h2><p>This video has been edited to provide background.</p>
<iframe src="https://www.youtube.com/embed/eeeeeeeeeee"></iframe><h2>Camera footage</h2><a href="https://youtu.be/wwwwwwwwwww">Officer Walsh body-camera video</a>
<a href="https://youtu.be/aaaaaaaaaaa">Officer Walsh body-camera video analyzed</a><a href="/report.pdf">Officer Walsh</a></main>"""
CONNECTICUT = """Officer Ann Hebert and Sergeant Lee Prignano came first. To view Officer Hebert\u2019s BWC, click <a href="https://vimeo.com/382612749">here</a>.
To view the dash cam of Sgt. Prignano\u2019s car, click <a href="https://vimeo.com/382612731">here</a>. The policy is at <a href="https://youtu.be/ppppppppppp">https://youtu.be/ppppppppppp</a>."""
DELAWARE = """<p>Ptlm. Dana Cannon and Cpl. Lee Franck fired.</p><a href="https://youtu.be/ccccccccccc">Video: Body-worn camera footage from Ptlm. Cannon</a>
<iframe src="https://www.youtube.com/embed/fffffffffff"></iframe><p>Franck MVR Footage</p><a href="https://youtu.be/sssssssssss">Surveillance video from 100 East Market Street</a>"""


@pytest.mark.parametrize("url,page,ids,labels", [
    ("https://www.minneapolismn.gov/critical-incidents/1/", MINNEAPOLIS, ["yt:mmmmmmmmmmm", "yt:eeeeeeeeeee", "yt:wwwwwwwwwww", "yt:aaaaaaaaaaa"],
     ["Body-worn camera video - Officer Michnowski", "Body-worn cameras, edited", "Officer Walsh body-camera video", "Officer Walsh, analyzed"]),
    ("https://attorneygeneral.delaware.gov/report-1/", DELAWARE, ["yt:ccccccccccc", "yt:fffffffffff", "yt:sssssssssss"], ["BWC Ptlm. Cannon", "MVR Corporal Franck", "100 East Market Street camera"]),
    (SF, TOWN_HALL, ["vimeo:714373070", "yt:qR3Pezr1gyc", "vimeo:714373071"], ["Raw video", "Town hall", "Raw video"]),
    (SF, OLD_TOWN_HALL, ["vimeo:246339603", "vimeo:246324533", "vimeo:483297036", "vimeo:413384920"], ["Surveillance Video", "Body Worn Camera Video", "Town hall", "Briefing"]),
    (COPA, CHICAGO, ["vimeo:465082977", "vimeo:465083616"], ["BWC 1 | Shooting officer 1 | Captures OIS", "3rd Party 2 | Bystander video"]),
    ("https://ag.ny.gov/osi/footage/win-rozario", NEW_YORK, ["vimeo:938791835", "vimeo:938791999"], ["Officer Cianfrocco", "Officer Alongi"]),
    ("https://www.judicialwatch.org/january6bodycam/", JUDICIAL_WATCH, ["vimeo:1206539980"], ["20210106-RIOTOUS_ACTS-US_CAPITOL_COMPLEX-2 (10)"]),
    ("https://southportland.gov/m/newsflash/home/detail/366", '<a href="https://player.vimeo.com/video/1107873007" target="_blank">Dash Cam</a><a href="/x">Other</a>', ["vimeo:1107873007"], ["Dash Cam"]),
    (SAC, SACRAMENTO, ["yt:aaaaaaaaaaa"], [""]),
])
def test_recordings_on_a_page(url, page, ids, labels):
    found, lists = on_page(url, page)
    assert ([r.id for r in found], [r.label for r in found]) == (ids, labels)
    assert lists == (["PLcase", "PLwrong"] if url == SAC else [])
    assert readable(url) and on_page(url, "<html>A new layout</html>") == ([], [])


def test_a_page_plays_its_own_file():
    page = '<video controls><source src="/system/files/2024-01/briefing_12.16.2023.mp4" type="video/mp4"></video>'
    (found,), _ = on_page("https://coloradosprings.gov/significant-event-briefing-1", page)
    assert (found.id, found.url) == ("file:briefing_12.16.2023", "https://coloradosprings.gov/system/files/2024-01/briefing_12.16.2023.mp4")


ISP = "https://ispvideos.illinois.gov/media/videos/ottawa_07-04-2026-mp4.html"
ADOBE = "https://s7d1.scene7.com/is"
ISP_PLAYER = '<h1>Ottawa, IL</h1><div data-asset-path="isp/Ottawa 07-04-2026-AVS" data-viewer="video"></div>'
ISP_FILES = """/*jsonp*/s7jsonResponse({"set":{"item":[""" + ",".join(
    f'{{"dy":"{h}","bitrate":"{r}","id":"isp/Ottawa 07-04-2026-0x{h}-{r}k"}}' for h, r in ((360, 730), (720, 3000), (540, 2000))) + """]},"Video_Length":"377.8"},"");"""


def test_illinois_keeps_its_files_on_another_server():
    files = f"{ADOBE}/image/isp/Ottawa%2007-04-2026-AVS?req=set,json,UTF-8"
    assert behind(ISP, ISP_PLAYER) == files and behind(ISP, "<h1>Ottawa, IL</h1>") is None and behind(COPA, ISP_PLAYER) is None
    (video,), _ = on_page(ISP, ISP_FILES)
    assert (video.id, video.url, video.length) == ("file:isp/Ottawa 07-04-2026", f"{ADOBE}/content/isp/Ottawa%2007-04-2026-0x720-3000k", 378)
    assert at(f"{ADOBE}/content/isp/Ottawa 07-04-2026-0x720-3000k", length=378) == replace(video, label="")
    assert on_page(ISP, "")[0] == [] and at(f"{ADOBE}/image/isp/Ottawa") is None
    asked = []

    def answer(request):
        asked.append(str(request.url))
        return httpx.Response(200, text=ISP_FILES if "scene7" in str(request.url) else ISP_PLAYER)
    found, _ = fetcher(answer).recordings(ISP, "Ottawa critical incident")
    assert [r.id for r in found] == [video.id] and asked == [ISP, files]


def test_a_report_names_its_recordings():
    url = "https://portal.ct.gov/dcj/-/media/report.pdf"
    found, _ = on_page(url, CONNECTICUT)
    assert [(r.id, called(url, CONNECTICUT, r)) for r in found] == [("vimeo:382612749", "BWC Officer Hebert"), ("vimeo:382612731", "MVR Sergeant Prignano")]
    # What a video is called on YouTube says it best.
    named = lambda title: called(url, CONNECTICUT, at("https://youtu.be/" + "q" * 11, title))
    assert named("Prignano_BWC2") == "BWC Sergeant Prignano" and named("WolcottStreet Cam_Red") == "Wolcott Street camera"


def a_pdf(address: str) -> bytes:
    text = b"BT /F1 12 Tf 72 700 Td (To view Officer Hebert's BWC, click) Tj ET BT /F1 12 Tf 300 700 Td (here) Tj ET BT /F1 12 Tf 330 700 Td (now.) Tj ET"
    parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
             b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>/Annots[6 0 R]>>",
             b"<</Length %d>>stream\n%s\nendstream" % (len(text), text), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
             b"<</Type/Annot/Subtype/Link/Rect[298 696 326 712]/A<</S/URI/URI(%s)>>>>" % address.encode(), b"<</ModDate(D:20260902101010-04'00')>>"]
    return b"%PDF-1.4\n" + b"\n".join(b"%d 0 obj%s endobj" % (n, part) for n, part in enumerate(parts, 1)) + b"\ntrailer<</Root 1 0 R/Info 7 0 R/Size 8>>\n%%EOF"


def test_a_report_can_be_a_pdf():
    url, report = "https://portal.ct.gov/dcj/-/media/report.pdf", a_pdf("https://vimeo.com/382612749")
    page = as_html(report)
    assert page.startswith('<time datetime="2026-09-02"></time>') and '<a href="https://vimeo.com/382612749">here</a>' in page
    (recording,), _ = Fetcher(httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=report)))).recordings(url)
    assert (recording.id, camera(recording.label)) == ("vimeo:382612749", ("body", "Officer Hebert"))
    with pytest.raises(FeedError):
        as_html(b"%PDF-1.4 and nothing else")


def test_the_address_of_a_recording_has_its_key():
    assert at("https://player.vimeo.com/video/1206539980?dnt=1&amp;h=0dcf444b6f").url == "https://vimeo.com/1206539980/0dcf444b6f"
    assert at("https://vimeo.com/465082977").url == "https://vimeo.com/465082977"
    assert at("https://youtu.be/aaaaaaaaaaa", "Officer 2").youtube_id == "aaaaaaaaaaa"
    assert at("https://example.com/video/1234567") is None and not readable("https://example.com/")


@pytest.mark.parametrize("label,kind,name", [
    # Chicago
    ("BWC 1 | Shooting officer 1 | Captures OIS", "body", "Body camera 1, shooting officer 1, captures the shooting"),
    ("Log #2020-3664 POD 2", "fixed", "Street camera 2"),
    ("3rd Party 2 | Bystander video | Video shows OIS", "phone", "Phone 2, shows the shooting"),
    ("Bystander's phone, from a rooftop", "phone", "Bystander's phone, from a rooftop"),
    ("Bystander cell phone 2", "phone", "Bystander's phone 2"),
    ("3rd Party Residential Video 3 | Prior to OIS", "fixed", "Home camera 3, before the shooting"),
    ("ICC 2 | Arrives after OIS", "car", "Car camera 2, arrives after the shooting"),
    ("Video Clip", "other", "Video"),
    # Sacramento
    ("26-61120 OIS 3100 Block of Northstead Dr, 3/10/26 - ICC Officer Panen", "car", "Car camera, Officer Panen"),
    ("20-109783 OIS 7400 Block W Stockton Blvd - BWC Ofc. Gordon-1", "body", "Officer Gordon 1"),
    ("20-109783 OIS 7400 Block W Stockton Blvd \u2013 Air Support-1", "air", "Helicopter 1"),
    ("18-82449:Officer Involved Shooting 7500 Block of 29th St-Body Worn Camera 1 (Mercadal)", "body", "Body camera 1, Mercadal"),
    ("18- 82449:Officer Involved Shooting 7500 Block of 29th St-911 Call", "audio", "911 call"),
    ("18-82449: Officer Mercadal Interview - sub", "other", "Interview, Officer Mercadal, sub"),
    ("SPD 17-213375: Home Surveillance 1-Officer Involved Shooting 38th St/20th Av", "fixed", "Home security camera 1"),
    ("2nd Release:SPD 17-213375: Video 9-Officer Involved Shooting 38th St/20th Av", "other", "Video 9"),
    ("23-258736: OIS - 300 Block of L Street 9/12/23 - 12th St and J St DOT Camera", "fixed", "12th St and J St DOT Camera"),
    ("#22-105434: Officer Involved Shooting at 44th Street & 23rd Ave BWC Officer Bruce", "body", "Officer Bruce"),
    ("#20-218432: Officer Involved Shooting in the 2900 Block of Ramona Ave.", "", "Briefing"),
    ("2025-178880 Officer-Involved Shooting: 3100 Block of Occidental Dr - July 14, 2025", "", "Briefing"),
    ("21-78997 Officer-Involved Shooting 5900 block of Tangerine Ave - Narrated Video", "", "Briefing"),
    # New York
    ("Officer Cianfrocco", "person", "Officer Cianfrocco"),
    ("PO Josiah Harris", "person", "Officer Josiah Harris"),
    ("Sgt. Liadka BWC", "body", "Sergeant Liadka"),
    ("Security Camera - 4 Bedford Street North", "fixed", "Security camera, 4 Bedford Street North"),
    # The District of Columbia
    ("20210106-RIOTOUS_ACTS-US_CAPITOL_COMPLEX-2 (10)", "other", "Riotous acts, US Capitol complex 2 (10)"),
    ("Axon_Body_3_Video_2021-01-06_1745 (2)", "body", "Body camera, 5:45 p.m. (2)"),
    ("", "other", "Video"),
    # Entered by hand
    ("Body camera, June 2, 2015, 9:27, no. 6355", "body", "Body camera, June 2, 2015, 9:27, no. 6355"),
    ("In-car camera, panoramic 3, part 2, Pointer Place", "car", "Car camera, panoramic 3, part 2, Pointer Place"),
])
def test_whose_camera_it_was(label, kind, name):
    assert camera(label) == (kind, name)


# Reading them

def playlist(name, *videos, total=None):
    """A playlist as YouTube shows it, with its own count of its videos."""
    items = [{"lockupViewModel": {"contentId": i, "contentType": "LOCKUP_CONTENT_TYPE_VIDEO", "metadata": {"lockupMetadataViewModel": {
        "title": {"content": title}, "metadata": {"metadataRows": [{"metadataParts": [{"text": {"content": "8y ago"}}]}]}}}}} for i, title in videos]
    header = {"parts": [{"text": {"content": name}}, {"text": {"content": f"{total or len(videos):,} videos"}}]}
    return "<script>var ytInitialData = " + json.dumps({"header": header, "contents": items}) + ";</script>"


def fetcher(handler):
    return Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), pause=0)


def test_a_page_with_playlists():
    lists = {
        "PLcase": playlist("29th Street", ("bbbbbbbbbbb", "18-82449: 7500 Block of 29th Street - BWC 1"), ("aaaaaaaaaaa", "18-82449: 7500 Block of 29th Street - 911 Call"), total=1361),
        "PLwrong": playlist("Gilgunn", ("ccccccccccc", "22-183665 OIS at the 5600 Block of Gilgunn Way - BWC Officer Vang")),
    }

    def answer(request):
        if request.url.path == "/playlist":
            return httpx.Response(200, text=lists[request.url.params["list"]])
        return httpx.Response(200, text=SACRAMENTO)

    found, more_on = fetcher(answer).recordings(SAC, "Officer-involved shooting, 7500 block of 29th Street")
    # The video on the page is in the list too, where it has a name. Another incident's list was put there by mistake.
    assert [(r.id, camera(r.label)[1]) for r in found] == [("yt:aaaaaaaaaaa", "911 call"), ("yt:bbbbbbbbbbb", "Body camera 1")]
    assert more_on == "PLcase:1361" and videos_in(lists["PLwrong"]) == 1


@pytest.mark.parametrize("status,label", [(200, "Officer 3 BWC"), (401, "")])
def test_youtube_is_asked_what_an_unnamed_video_is_called(status, label):
    def answer(request):
        if request.url.path == "/oembed":
            return httpx.Response(status, json={"title": "Officer 3 BWC"})
        return httpx.Response(200, text='<iframe src="https://www.youtube.com/embed/aaaaaaaaaaa"></iframe>')

    (r,), more_on = fetcher(answer).recordings(SAC)
    assert (r.label, more_on) == (label, "")


# Keeping them

AGENCIES = [
    Agency(id="copa", name="Chicago Civilian Office of Police Accountability", city="Chicago", state="IL", lat=41.88, lon=-87.63, kind="chicago_copa", source="copa", home="https://www.chicagocopa.org"),
    Agency(id="spd", name="Sacramento Police Department", city="Sacramento", state="CA", lat=38.58, lon=-121.49, kind="single", source="spd", home="https://www.cityofsacramento.gov"),
]


def page_row(page_id, url, title, agency_id="copa", days=2, **more):
    city, lat, lon = ("Chicago", 41.88, -87.63) if agency_id == "copa" else ("Sacramento", 38.58, -121.49)
    day = stamp(NOW - timedelta(days=days))
    return dict(id=page_id, agency_id=agency_id, title=title, description="", url=url, youtube_id=None, published=day, dated=1, incident_date=None,
                place="400 W. Blackhawk", city=city, lat=lat, lon=lon, located=1, first_seen=day) | more


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "b.sqlite3"))
    s.add(page_row("copa:1", COPA, "Officer Involved Shooting Near 400 W. Blackhawk", incident_date="2026-10-02",
                   description="Preliminary information indicates this incident began when officers saw a man with a gun."))
    s.add(page_row("spd:1", SAC, "Officer-involved shooting, 7500 block of 29th Street", "spd", published="2018-03-18T00:00:00Z", dated=0, incident_date="2018-03-18"))
    s.record_checks({"copa:1": "page", "spd:1": "page"}, NOW)
    yield s
    s.close()


def paper(store, page_id="copa:1"):
    return next(r for r in store.all() if r["id"] == page_id)


def recording(n, label, **more):
    return at(f"https://player.vimeo.com/video/{1000000 + n}", label, **more)


THREE = [recording(1, "BWC 1 | Shooting officer"), recording(2, "ICC 1 | After OIS"), recording(3, "911 Call 1")]


def proofs(store):
    return {r["title"]: r["proof"] for r in store.all() if r["part_of"]}


def test_a_recording_has_the_place_and_day_of_its_page(store):
    page = paper(store)
    assert attach(store, page, THREE, NOW) == 3 and attach(store, page, THREE, NOW) == 0
    rows = [r for r in store.all() if r["part_of"] == "copa:1"]
    assert {(r["city"], r["place"], r["incident_date"], r["published"], r["first_seen"]) for r in rows} == {
        ("Chicago", "400 W. Blackhawk", "2026-10-02", page["published"], page["first_seen"])}
    assert proofs(store) == {"BWC 1 | Shooting officer": "title", "ICC 1 | After OIS": "", "911 Call 1": ""}


@pytest.mark.parametrize("labels,said,found", [
    (["Officer Alongi", "Security camera"], "page", ["page", ""]),  # a name says whose camera, the page of what sort
    (["Officer Alongi", "Security camera"], "", ["", ""]),
    ([""], "page", ["page"]),  # nothing but one video without a name
    ([""], "", [""]),
    (["", "Interview"], "page", ["", ""]),
    (["Raw video", "Town hall", "911 Call 1"], "page", ["page", "page", ""]),  # what the page says of its briefing
    (["Raw video", "BWC 1"], "https://news.example/a", ["https://news.example/a", "title"]),  # and a report that describes it
])
def test_what_proves_a_recording(tmp_path, labels, said, found):
    s = Store(str(tmp_path / "p.sqlite3"))
    s.add(page_row("copa:1", COPA, "Release"))
    s.record_checks({"copa:1": said}, NOW)
    attach(s, paper(s), [recording(n, label) for n, label in enumerate(labels)], NOW)
    assert [r["proof"] for r in s.all() if r["part_of"]] == found
    s.close()


def test_recordings_can_be_added_and_taken_down(store):
    attach(store, paper(store), THREE, NOW)
    later = NOW + timedelta(days=9)
    assert attach(store, paper(store), [THREE[0], recording(4, "BWC 2")], later) == 1
    assert {r["title"]: r["first_seen"] for r in store.all() if r["part_of"]} == {"BWC 1 | Shooting officer": paper(store)["first_seen"], "BWC 2": stamp(later)}
    # A page without any has a new layout. A playlist does not always show all of its videos.
    attach(store, paper(store), [], later)
    tube = [at(f"https://youtu.be/{x * 11}", f"BWC {x}") for x in "ab"]
    attach(store, paper(store, "spd:1"), tube, NOW)
    attach(store, paper(store, "spd:1"), tube[:1], later)
    assert len(store.parts("copa:1")) == 2 and len(store.parts("spd:1")) == 2


@pytest.mark.parametrize("posted,kept", [("2018-07-01", "2018-07-01"), ("2017-12-31", "2018-05-10"), ("2016-01-01", "2018-03-18")])
def test_nothing_is_posted_before_it_happened(store, posted, kept):
    video = at("https://youtu.be/aaaaaaaaaaa", "BWC 1", published=datetime.fromisoformat(posted + "T00:00:00+00:00"))
    attach(store, paper(store, "spd:1"), [video], NOW)
    assert [r["published"][:10] for r in store.all() if r["part_of"]] == [kept]


def test_reading_a_page_again_keeps_the_dates_that_are_known(store):
    page, guess = paper(store, "spd:1"), datetime(2018, 7, 1, tzinfo=timezone.utc)
    video, later = (at(f"https://youtu.be/{x * 11}", "BWC 1", published=guess) for x in "ab")
    attach(store, page, [video], NOW, {video.id: {"published": "2019-03-01T00:00:00Z", "by_month": 1}})
    attach(store, page, [video, later], NOW)
    assert {r["id"]: (r["published"][:10], r["by_month"]) for r in store.all() if r["part_of"]} == {video.id: ("2019-03-01", 1), later.id: ("2018-07-01", 0)}


class Reader:
    """Stands in for the agencies' sites."""

    def __init__(self, *refuse):
        self.refuse, self.asked = refuse, []

    def recordings(self, url, title):
        self.asked.append(url)
        if url in self.refuse:
            raise FeedError("403")
        return THREE, "PLx:300"


def test_pages_are_read_once_and_again_after_a_while(store, monkeypatch):
    reader = Reader()
    assert read_pages(reader, store) == 3 and reader.asked == [COPA, SAC]  # the same three stay with the first page
    assert paper(store)["more_on"] == "PLx:300" and read_pages(reader, store) == 0 and len(reader.asked) == 2
    store.learn("copa:1", opened_at=stamp(NOW - timedelta(days=8)))
    store.learn("spd:1", opened_at=stamp(NOW - timedelta(days=8)))
    read_pages(reader, store)
    assert reader.asked[2:] == [COPA]  # the other came out years ago


def test_what_is_known_goes_to_recordings_that_are_new(store, tmp_path, monkeypatch):
    known = {"vimeo:1000001": {"recorded": "2026-10-02T10:00:00"}, "vimeo:1000002": {"recorded": "2026-10-02T11:00:00"}}
    (tmp_path / "r.json").write_text(json.dumps({"when": "2026-12-01T00:00:00Z", "pages": {"copa:1": {"more_on": "", "recordings": [], "known": known}}}))
    monkeypatch.setattr(poller, "RECORDED", tmp_path / "r.json")
    attach(store, paper(store), THREE[:1], NOW)
    store.learn("vimeo:1000001", recorded="2026-10-02T10:30:00")  # read by the server since
    read_pages(Reader(SAC), store)
    assert {r["id"]: r["recorded"] for r in store.all() if r["part_of"]} == {
        "vimeo:1000001": "2026-10-02T10:30:00", "vimeo:1000002": "2026-10-02T11:00:00", "vimeo:1000003": None}


def test_a_file_that_says_nothing_is_looked_into(tmp_path):
    """Nothing on the page says whose camera it was. The file itself can."""
    state = Agency("isp", "Illinois State Police", "Springfield", "IL", 39.8, -89.64, "illinois", "https://i/", "https://i/", curated=True, statewide=True)
    s, file = Store(str(tmp_path / "i.sqlite3")), at(f"{ADOBE}/content/isp/ottawa-0x720-3000k", length=378)
    s.add(page_row("link:ottawa", ISP, "Ottawa critical incident", "isp", city="Ottawa", lat=41.35, lon=-88.84, place=None, incident_date="2026-07-04"))

    class Player(Reader):
        def recordings(self, url, title):
            return [file], ""
    assert read_pages(Player(), s) == 1
    assert {r["id"] for r in s.unchecked(NOW)} == {"link:ottawa", file.id} and not any(i.confirmed for i in Catalog([state], s).incidents)
    card = ["La Salle County Sheriff's Office", "Officer Involved Shooting", "July 4, 2026"]
    assert poller.check_new([state], s, lambda videos: dict.fromkeys(videos, ("overlay", [["2026-07-04 12:51:12 -0500"]] * 3, card, None))) == 1
    (i,) = Catalog([state], s).incidents
    assert i.confirmed and i.headline == "Officer-involved shooting" and [v["recorded"] for v in i.videos] == ["2026-07-04T12:51:12"]
    client = TestClient(create_app([state], s, poll_minutes=0, site=SITE))
    picture = f"{ADOBE}/image/isp/ottawa-0x720-3000k"
    assert f'src="{picture}?wid=320"' in client.get("/").text
    page = client.get(f"/v/{i.key}").text
    assert f'<video class="player" src="{file.url}" poster="{picture}?wid=1280"' in page and f'<meta property="og:image" content="{picture}?wid=640">' in page
    assert f'"contentUrl": "{file.url}"' in page and '"embedUrl"' not in page
    s.close()


def test_recordings_from_two_agencies_say_whose_they_are(store, tmp_path, monkeypatch):
    (tmp_path / "n.json").write_text(json.dumps({"spd:1": {"joins": "copa:1"}}))
    monkeypatch.setattr("bodycam.catalog.NAMES", tmp_path / "n.json")
    attach(store, paper(store), [recording(1, ""), recording(2, "BWC Officer Lee")], NOW)
    attach(store, paper(store, "spd:1"), [recording(3, "")], NOW)
    (i,) = Catalog(AGENCIES, store).incidents
    assert sorted(v["label"] for v in i.videos) == ["Chicago Civilian Office of Police Accountability", "Officer Lee", "Sacramento Police Department"]


def test_a_page_that_fails_does_not_hold_up_the_others_of_its_site(store):
    second = COPA.replace("2026-1", "2026-2")
    store.add(page_row("copa:2", second, "Another", days=3))
    store.add(page_row("copa:3", "https://elsewhere.example/", "Not a page that can be read", days=1))
    reader = Reader(COPA)
    read_pages(reader, store)
    assert reader.asked == [COPA, SAC] and paper(store)["opened_at"] is None  # the site is left alone for this round
    read_pages(reader, store)
    assert reader.asked[2:] == [second]
    store.add(page_row("copa:4", COPA.replace("2026-1", "2026-4"), "One more", days=9))
    store.learn("copa:1", refused_at=stamp(NOW - timedelta(hours=7)))
    read_pages(reader, store)
    assert reader.asked[3:] == [COPA.replace("2026-1", "2026-4"), COPA]  # what failed comes last
    store.learn("copa:1", refused_at=stamp(NOW - timedelta(hours=7)))
    reader.refuse = ()
    read_pages(reader, store)
    assert reader.asked[5:] == [COPA] and paper(store)["opened_at"]


def test_an_old_report_is_read_once(store):
    for name, days in (("new.pdf", 30), ("old.pdf", 90), ("old", 90)):
        store.add(page_row(f"link:{name}", f"https://portal.ct.gov/{name}", "Report", days=days))
    waiting = lambda: {r["id"] for r in store.to_open(NOW) if r["id"].startswith("link:")}
    assert waiting() == {"link:new.pdf", "link:old.pdf", "link:old"}
    for r in store.all():
        store.learn(r["id"], opened_at=stamp(NOW - timedelta(days=70)))
    assert waiting() == {"link:new.pdf", "link:old"}  # a large file that does not change


def test_a_page_once_taken_for_its_first_video(store, tmp_path, monkeypatch):
    store.add({**page_row("link:mpls", "https://www.minneapolismn.gov/1/", "Critical incident", days=9), "youtube_id": "m" * 11})
    store.learn("link:mpls", length=61, recorded="2026-09-02T10:00:00")
    recordings = [{"address": f"https://youtu.be/{x * 11}", "label": f"Body-worn camera video - Officer {x.upper()}"} for x in "mw"]
    (tmp_path / "r.json").write_text(json.dumps({"when": stamp(NOW), "pages": {"link:mpls": {"more_on": "", "recordings": recordings, "known": {}}}}))
    monkeypatch.setattr(poller, "RECORDED", tmp_path / "r.json")
    for _ in range(2):
        check_stored(AGENCIES, store)
        rows = {r["id"]: r for r in store.all()}
        assert (rows["link:mpls"]["youtube_id"], rows["link:mpls"]["length"], rows["link:mpls"]["recorded"]) == (None, None, None)
        assert [rows["yt:" + x * 11]["part_of"] for x in "mw"] == ["link:mpls"] * 2


def test_what_was_shipped_is_added_once(store, tmp_path, monkeypatch):
    shipped = {"when": stamp(NOW), "pages": {"copa:1": {"more_on": "", "recordings": [
        {"address": "https://vimeo.com/1000001", "label": "BWC 1"}, {"address": "https://vimeo.com/1000002/0dcf444b6f", "label": "File_2", "worn": True, "length": 61}],
        "known": {"vimeo:1000001": {"published": "2026-12-01T00:00:00Z", "by_month": 1}}}, "copa:99": {"more_on": "", "recordings": [], "known": {}}}}
    (tmp_path / "r.json").write_text(json.dumps(shipped))
    monkeypatch.setattr(poller, "RECORDED", tmp_path / "r.json")
    for _ in range(2):
        check_stored(AGENCIES, store)
        rows = {r["id"]: r for r in store.all() if r["part_of"]}
        assert {i: (r["proof"], r["length"], r["by_month"]) for i, r in rows.items()} == {"vimeo:1000001": ("title", None, 1), "vimeo:1000002": ("page", 61, 0)}
        store.add({**rows["vimeo:1000001"], "title": "BWC 1 | Shooting officer"})  # read again since


def test_a_recording_shipped_later_reaches_a_page_the_server_has_not_read(store, tmp_path, monkeypatch):
    monkeypatch.setattr(poller, "RECORDED", tmp_path / "r.json")
    parts = lambda: [r["id"] for r in store.all() if r["part_of"]]

    def ship(*numbers):
        recordings = [{"address": f"https://vimeo.com/{n}", "label": f"BWC {n}"} for n in numbers]
        poller.RECORDED.write_text(json.dumps({"when": stamp(NOW), "pages": {"copa:1": {"more_on": "", "recordings": recordings, "known": {}}}}))
        check_stored(AGENCIES, store)

    ship()
    assert parts() == []
    ship(1000001)
    assert parts() == ["vimeo:1000001"]
    store.learn("copa:1", opened_at=stamp(NOW + timedelta(hours=1)))
    ship(1000001, 1000002)
    assert parts() == ["vimeo:1000001"]


def test_the_shipped_recordings_can_be_read():
    pages_read = json.loads(poller.RECORDED.read_text())["pages"]
    found = [at(**r) for p in pages_read.values() for r in p["recordings"]]
    assert len(found) > 5000 and all(found)
    assert all(p["known"].keys() <= {at(**r).id for r in p["recordings"]} for p in pages_read.values())


# Showing them

@pytest.fixture
def client(store):
    attach(store, paper(store), THREE, NOW)
    return TestClient(create_app(AGENCIES, store, poll_minutes=0, site=SITE), follow_redirects=False)


def watch(client, key):
    page = client.get(f"/v/{key}")
    return client.get(page.headers["location"]) if page.status_code == 301 else page


def test_an_incident_lists_every_camera(client, store):
    (i,) = client.get("/api/incidents", params={"location": "Chicago, IL"}).json()["incidents"]
    assert (i["headline"], len(i["videos"])) == ("Officer-involved shooting near 400 W. Blackhawk", 3)
    assert i["pages"] == [{"key": key_of("copa:1"), "title": "Officer Involved Shooting Near 400 W. Blackhawk", "url": COPA}]
    assert [(v["label"], v["camera"]) for v in i["videos"]] == [
        ("Body camera 1, shooting officer", "Body cameras"), ("Car camera 1, after the shooting", "Car cameras"), ("911 call 1", "Calls and radio")]
    page = watch(client, i["key"]).text
    assert 'src="https://player.vimeo.com/video/1000001?dnt=1"' in page and f'<a href="{COPA}">watch it on chicagocopa.org</a>' in page
    assert re.findall(r"<summary>(.*?) <small>", page) == ["Body cameras", "Car cameras", "Calls and radio"] and page.count("<details open>") == 3
    assert "3 recordings of this incident" in page and re.search(r"1 of 3</small></span> <span>Next: <a [^>]*>Car camera 1, after the shooting</a>", page)
    assert "Preliminary information indicates this incident began" in page and 'id="among"' not in page
    # Calls are not videos, and the page that stands for the recordings is not one either.
    assert "3 videos of 2 incidents, published by 2 US agencies" in client.get("/").text


def test_the_old_address_of_a_page_opens_its_first_recording(client):
    answer = client.get(f"/v/{key_of('copa:1')}")
    assert answer.status_code == 301 and f"/v/{key_of('vimeo:1000001')}/" in answer.headers["location"]


def test_views_of_the_page_still_count(client, store):
    store.view("copa:1")
    client.post("/api/view", params={"id": key_of("vimeo:1000002")})
    assert Catalog(AGENCIES, store).incidents[0].views == 2


@pytest.mark.parametrize("withheld,left", [("copa:1", 0), ("vimeo:1000001", 2)])
def test_withholding_a_page_or_a_recording(store, monkeypatch, withheld, left):
    attach(store, paper(store), THREE, NOW)
    monkeypatch.setenv("BODYCAM_HIDE", key_of(withheld))
    client = TestClient(create_app(AGENCIES, store, poll_minutes=0, site=SITE), follow_redirects=False)
    assert client.get(f"/v/{key_of(withheld)}").status_code == 404
    assert [len(i["videos"]) for i in client.get("/api/incidents", params={"unproven": 1, "location": "Chicago, IL"}).json()["incidents"]] == ([left] if left else [])


def test_a_long_list_is_folded_and_can_be_searched(store):
    many = [at(f"https://youtu.be/{n:011}", f"18-82449: BWC Officer {name}-{n}") for n, name in enumerate(["Lee", "Diaz"] * 80)]
    attach(store, paper(store, "spd:1"), [*many, at("https://youtu.be/zzzzzzzzzzz", "18-82449: 911 Call")], NOW)
    store.learn("spd:1", more_on="PLcase:361")
    client = TestClient(create_app(AGENCIES, store, poll_minutes=0, site=SITE), follow_redirects=False)
    page = watch(client, key_of("spd:1")).text
    assert "161 recordings of this incident" in page and page.count('<li') >= 161
    assert '<input type="search" id="among"' in page and "<details open>" not in page and page.count("<details>") == 2
    assert '<a href="https://www.youtube.com/playlist?list=PLcase">playlist of 361</a>' in page


def test_names_that_repeat_are_numbered(store):
    attach(store, paper(store), [recording(n, x) for n, x in enumerate(["BWC Officer Perez", "BWC Officer Perez", "BWC 2", "BWC 2", "BWC Officer Diaz"])], NOW)
    (i,) = [i for i in Catalog(AGENCIES, store).incidents if i.papers]
    assert [v["label"] for v in i.videos] == ["Body camera 2 (1)", "Body camera 2 (2)", "Officer Diaz", "Officer Perez 1", "Officer Perez 2"]


def test_an_incident_opens_with_the_closest_camera(store):
    attach(store, paper(store), [recording(1, "POD 1 | Captures OIS"), recording(2, "BWC 1 | Arrives after OIS"), recording(3, "BWC 2 | Shooting officer | Captures OIS")], NOW)
    assert Catalog(AGENCIES, store).by_id["copa:1"] == key_of("vimeo:1000003")


def test_an_incident_does_not_open_with_talk(store):
    attach(store, paper(store), [at("https://youtu.be/aaaaaaaaaaa", "Town hall"), recording(1, "Raw video")], NOW)
    store.record_checks({"yt:aaaaaaaaaaa": "page", "vimeo:1000001": "page"}, NOW)
    assert Catalog(AGENCIES, store).by_id["copa:1"] == key_of("vimeo:1000001")


ARCHES = "https://www.nps.gov/arch/learn/news/nps-releases-2021-body-cam-footage.htm"


def test_a_release_kept_by_hand_is_complete_from_the_start(tmp_path):
    s, agencies = Store(str(tmp_path / "hand.sqlite3")), [a for a in load() if a.id in ("nps-arches", "san-francisco-pd")]
    take_in(agencies, s)
    check_stored(agencies, s)
    rows = {r["id"]: r for r in s.all()}
    videos = [r for r in rows.values() if r["part_of"] == f"link:{ARCHES}"]
    # Its title and labels are ours, so they prove nothing. Its source does.
    assert len(videos) == 6 and {r["proof"] for r in (*videos, rows[f"link:{ARCHES}"])} == {"page"}
    assert any((r["proof"] or "").startswith("https://missionlocal.org/") for r in rows.values())  # described in a report
    take_in(agencies, s)
    check_stored(agencies, s)
    assert {i: r["proof"] for i, r in rows.items()} == {r["id"]: r["proof"] for r in s.all()}

    site = TestClient(create_app(agencies, s, poll_minutes=0, site=SITE), follow_redirects=False)
    page = watch(site, key_of(f"link:{ARCHES}")).text
    assert re.search(r'<video class="player" src="https://www\.nps\.gov/[^"]+\.mp4" title="[^"]+" controls playsinline preload="metadata"></video>', page)
    assert "added by hand" in site.get("/agency/national-park-service-ut").text and "added by hand" not in site.get("/agency/san-francisco-police-department-ca").text
    assert f'<dt>Source</dt><dd><a href="{ARCHES}">nps.gov</a></dd>' in page and "Agency\u2019s title" not in page and "What the agency wrote" not in page
    s.close()


def test_a_stamp_in_the_picture_shows_what_an_unnamed_recording_is(store):
    attach(store, paper(store, "spd:1"), [at("https://youtu.be/aaaaaaaaaaa", "SPD 17-213375: Video 1"), at("https://youtu.be/bbbbbbbbbbb", "SPD 17-213375: Video 2")], NOW)
    store.record_checks({"yt:bbbbbbbbbbb": "overlay"}, NOW)
    i = next(i for i in Catalog(AGENCIES, store).incidents if i.papers)
    assert [(v["label"], v["camera"]) for v in i.videos] == [("Video 2", "body"), ("Video 1", "other")]


def test_footage_released_over_years_says_so(store):
    def video(n, day):
        return at(f"https://youtu.be/{n * 11}", f"BWC {n}", published=datetime.fromisoformat(day + "T00:00:00+00:00"))
    attach(store, paper(store, "spd:1"), [video("1", "2018-07-01"), video("2", "2022-07-01")], NOW)
    i = next(i for i in Catalog(AGENCIES, store).incidents if i.papers)
    assert pages._when(i) == "Happened Mar 18, 2018, released 2018 to 2022"


def test_followers_do_not_hear_of_every_recording(store):
    def tell():
        return push.tell_followers(Catalog(AGENCIES, store), store, SITE, httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(201))))

    assert tell() == 0  # nobody follows yet, and all of this is old news from now on
    store.follow("https://fcm.googleapis.com/fcm/send/abc", "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4", "BTBZMqHH6r4Tts7J_aSIgg", "il/chicago", NOW)
    attach(store, paper(store), THREE, NOW)
    assert tell() == 0
    # A release that was not announced yet is announced once, however many recordings it has.
    store.add(page_row("copa:2", COPA.replace("2026-1", "2026-2"), "Officer Involved Shooting Near 1 N. State", days=0))
    store.record_checks({"copa:2": "page"}, NOW)
    attach(store, paper(store, "copa:2"), [recording(n, f"BWC {n}") for n in range(20, 25)], NOW)
    assert tell() == 1 and tell() == 0
