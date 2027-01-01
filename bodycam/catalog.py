"""Everything the site shows, as incidents instead of single videos.

Built from the store after every poll and kept in memory: a few thousand
incidents are searched faster than a query can be written for them.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from cals.courts import STATE_NAMES

from .card import day as written_day, kind, told, town
from .classify import TOPICS, topics
from .incidents import day, group, labels, name, with_name
from .models import is_file
from .places import _places, miles
from .recordings import KINDS, camera
from .registry import Agency
from .store import Store, off
from .story import says_when, summary, tidy

SORTS = {"": "Newest", "watched": "Most watched", "long": "Longest"}
# Older footage turns up when a source is added. Only what just came out is news.
RECENT = timedelta(days=21)


# People look a well-known case up by a name that the agency left out of its video.
# An official document gives each of these: who says so, and where.
NAMES = Path(__file__).with_name("names.json")


def slug(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain.replace("'", "")).strip("-")


def place_path(state: str, city: str = "") -> str:
    return f"/{state.lower()}/{slug(city)}" if city else f"/{state.lower()}"


def key_of(video_id: str) -> str:
    """The short name of a video in this site's addresses."""
    if m := re.fullmatch(r"yt:([\w-]{11})", video_id):
        return m[1]
    return hashlib.sha256(video_id.encode()).hexdigest()[:10]


def player(v: dict) -> str | None:
    """The address of a player that works on this site, or None."""
    if v["youtube_id"] and v["plays"] in (None, "yes"):
        return f"https://www.youtube-nocookie.com/embed/{v['youtube_id']}?rel=0"
    if m := re.match(r"https://vimeo\.com/(\d+)(?:/([0-9a-f]+))?$", v["url"]):
        return f"https://player.vimeo.com/video/{m[1]}?{f'h={m[2]}&' if m[2] else ''}dnt=1"
    if m := re.match(r"https://www\.dvidshub\.net/video/(\d+)$", v["url"]):
        return f"https://www.dvidshub.net/video/embed/{m[1]}"
    # The Internet Archive plays its copy whatever became of the original.
    if m := re.match(r"https://archive\.org/details/([\w.-]+)$", v["url"]):
        return f"https://archive.org/embed/{m[1]}"
    return v["url"] if is_file(v["url"]) else None


@dataclass
class Publisher:
    """One agency, however many sources it has."""

    slug: str
    name: str
    state: str
    agencies: list[Agency]

    @property
    def path(self) -> str:
        return f"/agency/{self.slug}"


@dataclass
class Incident:
    lead: dict            # the video to open first
    videos: list[dict]    # all of them, in the order to list them
    papers: list[dict]    # the agency's pages that some of them play on
    headline: str
    agency: Agency
    publisher: Publisher
    city: str
    located: bool
    lat: float
    lon: float
    place: str | None
    happened: str | None  # the day, as the agency gave it or as the camera's clock shows it
    published: str        # when its newest video came out
    release: dict         # that video, which knows how exact the date is
    topics: tuple[str, ...]
    confirmed: bool
    story: str
    length: int
    watched: int
    places: frozenset[str]  # the pages of the places it is listed under
    publishers: frozenset[str]  # everybody who published some of it
    named: dict | None = None  # the official document that has the name in the headline
    report: dict | None = None  # where the headline is from, if the agency's titles say nothing
    words: str = field(repr=False, default="")

    @property
    def key(self) -> str:
        return self.lead["key"]

    @property
    def known_as(self) -> str:
        """What the whole country knows it by: a name, or else what happened."""
        return self.named["name"] if self.named else self.headline if "known" in self.topics else ""

    @property
    def state(self) -> str:
        return self.agency.state

    @property
    def where(self) -> str:
        return f"{self.city}, {self.state}" if self.located else STATE_NAMES.get(self.state, self.state)

    @property
    def place_path(self) -> str:
        return place_path(self.state, self.city if self.located else "")

    @property
    def path(self) -> str:
        return self.path_to(self.lead)

    def path_to(self, video: dict) -> str:
        return f"/v/{video['key']}/{slug(f'{self.headline} {self.city}')[:80].strip('-')}"

    @property
    def first_seen(self) -> str:
        return max(v["first_seen"] for v in self.videos)

    @property
    def fresh(self) -> bool:
        """It was found here just after it came out."""
        return datetime.fromisoformat(self.first_seen) - datetime.fromisoformat(self.published) < RECENT

    @property
    def views(self) -> int:
        return sum(v["views"] for v in (*self.videos, *self.papers))

    @property
    def plays(self) -> bool:
        return any(player(v) for v in self.videos)


def _publishers(agencies: list[Agency]) -> dict[str, Publisher]:
    """Each source's agency. The Internet Archive's copy of a city's channel is the city's."""
    municipal: dict[tuple, str] = {}
    found: dict[tuple, Publisher] = {}
    by_source: dict[str, Publisher] = {}
    for a in sorted(agencies, key=lambda a: a.kind == "internet_archive"):
        plain = a.name.removesuffix(", Internet Archive copy")
        own = re.search(r"^City of |\bPolice\b", plain) and not re.search(r"^US |\b(?:State|Regional|University|Airport|Transit|Civilian|County)\b", plain)
        house = municipal.setdefault((a.city, a.state), plain) if own else plain.split(",")[0]
        publisher = found.setdefault((house, a.state), Publisher(slug(f"{house.removesuffix(f', {a.state}')} {a.state}"), house, a.state, []))
        publisher.agencies.append(a)
        by_source[a.id] = publisher
    return by_source


def _with_card(row: dict, agency: Agency, told_town: str | None = None) -> dict:
    """What the video's title card, or our own file, adds to what its title and text say."""
    # A release page has a line for the date. In a title it can be any date.
    more = {"agency": agency.name, "state": agency.state, "kind": kind(row["card"]) or told(row["description"]), "firm": agency.kind not in ("youtube", "internet_archive")}
    if not row["incident_date"] and (shown := written_day(row["card"], date.fromisoformat(row["published"][:10]) + timedelta(days=off(row)))):
        more["incident_date"] = shown.isoformat()
    if (not row["located"] or row["city"] == agency.city) and (name := told_town or town(row["card"], agency)):
        lat, lon = _places()[agency.state][name]
        more |= {"city": name, "lat": lat, "lon": lon, "located": 1}
    if row["plays"] == "age":  # YouTube shows these to adults only. No still from inside.
        more["front"] = None
    return row | more


def _natural(text: str) -> tuple:
    return tuple((0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"(\d+)", text) if x)


def _with_page(rows: list[dict]) -> list[dict]:
    """Give every recording of a release page what the page says: when, where and
    whether it is still listed. A video that a channel has as well speaks for itself."""
    pages, out = {r["id"]: r for r in rows}, []
    for r in rows:
        page = pages.get(r["part_of"])
        if r["part_of"] and (page is None or page["agency_id"] == r["agency_id"]):
            if page is None:
                continue
            said = ("incident_date", "place", "city", "lat", "lon", "located", *(("published", "dated", "by_month") if page["dated"] else ()))
            r = {**r, **{k: page[k] for k in said}, "recording": True}
        out.append(r)
    return out


_NOTHING_SAID = ("Body camera video", "Press conference", "On Patrol")
# Where somebody was hurt, is a child, or nothing says otherwise, a list shows the
# picture the agency chose and no still from inside the video.
_SPARE = re.compile(
    r"\b(?:fatal\w*|deaths?|dead|died|dying|deceased|kill\w*|homicid\w*|murder\w*|suicid\w*|succumb\w*|coroner|medical examiner|shot|shoot\w*|gunshot|gunfire|open(?:s|ed)? fire"
    r"|stab\w*|slash\w*|wound\w*|injur\w*|bleed\w*|blood\w*|tourniquet|bit|bites?|bitten|cpr|unconscious|unresponsive|overdos\w*|naloxone|narcan|cardiac|hospital\w*|medical (?:emergency|episode)"
    r"|assault\w*|batter(?:y|ed)|beat(?:en|ing)|rape\w*|sexual\w*|tasers?|tased|(?:use|uses|used) of (?:\w+ )?force|excessive force|critical incident|in-custody|(?:k-?9|canine) (?:incident|contact)"
    r"|kids?|child(?:ren)?|teen\w*|juveniles?|minors?|students?|schools?|boys?|girls?|bab(?:y|ies)|toddlers?|infants?|(?:\d|1[0-7])[- ]years?[- ]old)\b",
    re.I,
)

# What an agency says a camera saw, the best to open with first.
_SAW = [re.compile(words, re.I) for words in (
    r"\b(?:shooting|involved|taser) officer\b(?!.*\bnot capture)",
    r"\b(?:shows|captures|during)\b",
    r"\b(?:witness|partner|injured) officer\b|\bgunfire audible\b",
    r"^(?!.*\b(?:before|after|arriv(?:es|ed|ing))\b)",
)]


def _best(v: dict) -> tuple:
    """Open with proven body camera video that plays here, then with the camera
    that was closest, then with what most people watched. A press conference
    or a town hall is mostly talk, so it comes last."""
    saw = next((n for n, words in enumerate(_SAW) if words.search(v["label"])), len(_SAW)) if v.get("recording") else 0
    return (not v["proof"], player(v) is None, "in Spanish" in v["label"], v["label"].startswith(("Press conference", "Town hall")), saw, -(v["watched"] or 0), v["order"])


def _told_apart(names: list[str]) -> list[str]:
    """Number the names that several recordings share: "Officer Perez 2"."""
    times, seen, out = Counter(names), Counter(), []
    for name in names:
        seen[name] += 1
        numbered = f"{name} {seen[name]}"
        if name[-1].isdigit() or numbered in times:
            numbered = f"{name} ({seen[name]})"
        out.append(numbered if times[name] > 1 else name)
    return out


_WHOSE = re.compile(r"\b(?:[Dd]eath|[Ss]hooting|[Cc]ustody|[Cc]ollision|[Cc]rash) of (?!An?\b|The\b)[A-Z]")


def _named(papers: list[dict], videos: list[dict], parts: list[dict]) -> str:
    """Give every video its label, and say what to call the incident."""
    told = [*papers, *videos]
    # The title card of a recording says what kind of incident its page is about.
    if papers and not any(v["kind"] for v in told) and (shown := next((v["kind"] for v in parts if v["kind"]), "")):
        told[0] = {**told[0], "kind": shown}
    # Police have a number for what a prosecutor calls by the name of who died.
    whose = [v for v in told if _WHOSE.search(v["title"])] if len({v["agency_id"] for v in told}) > 1 else []
    headline = name(whose or told)
    for v, label in zip(videos, labels(videos, headline) if len(videos) + len(parts) > 1 else [""]):
        v["label"], v["camera"] = label, camera(v["title"])[0]
        if v.get("called"):
            v["camera"], v["label"] = camera(v["called"])
    untitled = {p["title"] for p in papers}
    said = [("other", "Video") if v["title"] in untitled else camera(v["title"]) for v in parts]
    for v, (sort, label) in zip(parts, said):
        v["label"], v["camera"] = label, sort
    first = {v["id"] for v in [*videos, *parts] if v["label"].startswith(("Main", "Briefing"))}
    # What two agencies released can be one and the same video, so say whose it is.
    if len({v["by"] for v in [*videos, *parts]}) > 1:
        bland = [v for v in [*videos, *parts] if re.fullmatch(r"Main video|Video|Camera \d+", v["label"])]
        for v, label in zip(bland, _told_apart([v["by"][0].split(",")[0] for v in bland])):
            v["label"] = label
    for v, label in zip(parts, _told_apart([v["label"] for v in parts])):
        v["label"] = label
    for n, v in enumerate([*videos, *parts]):
        # A title may name an officer and no camera. The proof says which it was.
        v["camera"] = "body" if v["proof"] and v["camera"] in ("person", "other") else v["camera"].replace("person", "other")
        v["key"], v["order"], v["first"] = key_of(v["id"]), n, v["id"] in first
    return headline


_BOROUGHS = {"The Bronx", "Brooklyn", "Manhattan", "Queens", "Staten Island"}


def _incident(rows: list[dict], agencies: dict[str, Agency], publishers: dict[str, Publisher], known: dict[str, dict], reports: dict[str, dict]) -> Incident:
    # A release page that plays recordings is what the agency says about them.
    pages = {v["part_of"] for v in rows if v["part_of"]}
    papers = [v for v in rows if v["id"] in pages]
    parts = sorted((v for v in rows if v.get("recording")), key=lambda v: v["row"])
    others = sorted((v for v in rows if v["id"] not in pages and not v.get("recording")), key=lambda v: (v["recorded"] or "9", v["published"], v["id"]))
    for v in rows:
        v["by"] = _posted_by(agencies[v["agency_id"]], publishers[v["agency_id"]])
    headline = _named(papers, others, parts)
    if report := next((reports[v["id"]] for v in rows if v["id"] in reports), None):
        headline = report["headline"]
    if named := next((known[v["id"]] for v in rows if v["id"] in known), None):
        headline = with_name(named["name"], headline)
    kinds = list(KINDS)
    videos = sorted([*others, *parts], key=lambda v: (kinds.index(v["camera"]) if parts else 0, not v["first"], v["first"] and player(v) is None, _natural(v["label"])))
    lead = min(videos, key=_best)
    # A town that is named says more than where the agency has its office.
    located = [v for v in [*papers, *videos] if v["located"]]
    placed = next((v for v in located if v["city"] != agencies[v["agency_id"]].city), located[0] if located else lead)
    newest = max(videos, key=lambda v: v["published"])
    title = " \n".join([*(f"{v['title']} \n{v['kind']}" for v in [*papers, *others]), report["headline"] if report else ""])
    told = [*papers, *sorted(videos, key=lambda v: v is not lead)]
    written = [tidy(v["description"]) for v in told if v["description"]]
    happened = (named or {}).get("happened") or day(told)
    text, story = next(((text, s) for text in written if (s := summary(text, title=headline))), ("", ""))
    begins, story = text.startswith(story), summary(text, happened, title=headline) if happened and says_when(story) else story
    if named or headline in _NOTHING_SAID or _SPARE.search(" ".join([title, headline, *written])):
        for v in videos:
            v["front"] = None
    if headline in _NOTHING_SAID and 0 < len(story) <= 120 and begins:
        headline, story = story.rstrip("."), ""  # the title says nothing, the text begins with what happened
    agency = agencies[lead["agency_id"]]
    publisher = publishers[agency.id]
    kinds = topics(f"{title} \n{headline}", "\n".join(written)[:600]) + (("known",) if named or report and report.get("known") else ())
    # Police and a prosecutor can both have published it.
    sources = {v["agency_id"]: agencies[v["agency_id"]] for v in rows}.values()
    posted = {p.slug: p for p in (publishers[a.id] for a in sources)}
    cities = {v["city"] for v in located} | {a.city for a in sources if a.countywide}
    if cities & _BOROUGHS and agency.state == "NY":
        cities.add("New York City")
    places = {place_path(agency.state), *(place_path(agency.state, city) for city in cities)}
    names = {STATE_NAMES.get(agency.state, ""), agency.state, placed["city"], *cities, *(a.name for a in sources), *(n for p in posted.values() for n in (p.name, *_short(p.name))), *(TOPICS[k] for k in kinds)}
    return Incident(
        lead=lead, videos=videos, papers=papers, headline=headline, agency=agency, publisher=publisher,
        city=placed["city"], located=bool(placed["located"]), lat=placed["lat"], lon=placed["lon"],
        place=next((v["place"] for v in told if v["place"]), None), happened=happened,
        published=newest["published"], release=newest, topics=kinds, confirmed=any(v["proof"] for v in videos),
        story=story, length=sum(v["length"] or 0 for v in videos), watched=sum(v["watched"] or 0 for v in videos), places=frozenset(places), publishers=frozenset(posted), named=named, report=report,
        words=_plain(" ".join([title, headline, *written, *names, *kinds, *{v["label"] for v in parts}])),
    )


def _posted_by(agency: Agency, publisher: Publisher) -> tuple[str, str]:
    """Whose channel a video is on, and the agency's page. A city can post what its police filmed."""
    own = agency.name.split(",")[0]
    return publisher.name if own == publisher.name.split(",")[0] else own, publisher.path


def _short(agency: str) -> set[str]:
    """LAPD, LVMPD, LASD: what people call an agency."""
    words = [w for w in re.findall(r"[A-Za-z]+", agency.split(",")[0].replace("'s", "")) if w.lower() not in {"of", "the", "and"}]
    return {"".join(w[0] for w in words if w not in left_out) for left_out in ((), ("County", "City"))}


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return f" {' '.join(re.findall(r'[a-z0-9]+', text.replace(chr(39), '')))} "


# People and agencies call the same thing by different names.
_SAME = [set(line.split()) for line in """
chase chases chased pursuit pursuits fleeing flee
dui dwi owi duii drunk intoxicated
k9 canine dog dogs
ois shooting shootings shot
crash crashes collision wreck accident
cop cops police officer officers deputy deputies
taser tased tasers
theft stolen stole steal thief thieves shoplifting shoplifter
robbery robber robbed
gun guns firearm handgun rifle armed
fight fighting assault assaulted
kid kids child children boy girl juvenile teen
car cars vehicle vehicles truck
street st
avenue ave
road rd
boulevard blvd
drive dr
highway hwy
sheriff sheriffs
rescue rescues rescued rescuing save saves saved saving
""".strip().splitlines()]
_IGNORED = set("a an and at by cam camera cams footage for from in is near of on or the to video videos with body bodycam bodycams bwc worn".split())


def _wanted(text: str) -> dict[str, tuple[str, ...]]:
    """For each word typed, the ways it may be written."""
    wanted = {}
    for word in _plain(text.replace("K-9", "K9").replace("k-9", "k9")).split():
        if word in _IGNORED:
            continue
        same = {word}.union(*(group for group in _SAME if word in group))
        # "burglaries" finds burglary, and "hostages" hostage.
        if word.endswith("ies"):
            same.add(word[:-3])
        elif word.endswith("s") and len(word) > 3:
            same.add(word[:-1])
        # A short word has to match whole: "ma" is not "man".
        wanted[word] = tuple(f" {w} " if len(w) < 4 else f" {w}" for w in same)
    return wanted


@lru_cache(maxsize=1)
def _zips() -> dict[str, tuple[float, float]]:
    rows = (line.split() for line in Path(__file__).with_name("zips.txt").read_text().splitlines())
    return {code: (float(lat), float(lon)) for code, lat, lon in rows}


def locate_zip(code: str) -> tuple[float, float] | None:
    return _zips().get(code)


_NICKNAMES = {"la": "los angeles ca", "nyc": "new york city ny", "sf": "san francisco ca", "vegas": "las vegas nv", "philly": "philadelphia pa", "indy": "indianapolis in"}
_STATES = {_plain(name).strip(): code for code, name in STATE_NAMES.items()} | {code.lower(): code for code in STATE_NAMES}


@dataclass(frozen=True)
class Place:
    state: str
    city: str = ""  # empty for a whole state
    at: tuple[float, float] | None = None

    @property
    def name(self) -> str:
        return f"{self.city}, {self.state}" if self.city else STATE_NAMES[self.state]

    @property
    def path(self) -> str:
        return place_path(self.state, self.city)


class Catalog:
    """One reading of the store. A new one replaces it after every change."""

    def __init__(self, agencies: list[Agency], store: Store, withheld: frozenset[str] = frozenset()) -> None:
        by_id, by_source = {a.id: a for a in agencies}, _publishers(agencies)
        # A video that says nothing about itself is not even shown as unconfirmed.
        kept = (row for row in store.all() if row["agency_id"] in by_id and key_of(row["id"]) not in withheld and (row["proof"] or not row["unsure"]))
        known = json.loads(NAMES.read_text())
        called = {i: said["label"] for i, said in known.items() if "label" in said}
        # An entry without a name is there for the day, which the agency told
        # somewhere else, for another agency's video of the same incident, for
        # a headline where the titles are an officer's name and a date, or for
        # whose camera it was where the title is only a number. A statewide
        # agency's video can lack the town, which the agency told elsewhere.
        towns = {i: said for i, said in known.items() if "town" in said}
        more = {i: known.pop(i) for i in list(known) if "name" not in known[i]}
        days = {i: {"incident_date": said["happened"], "day": said if "source" in said and "headline" not in said else None} for i, said in more.items() if "happened" in said}
        joins = {i: said["joins"] for i, said in more.items() if "joins" in said}
        reports = {i: said for i, said in more.items() if "headline" in said}
        rows = _with_page([_with_card(row, by_id[row["agency_id"]], towns.get(row["id"], {}).get("town")) | days.get(row["id"], {}) | {"called": called.get(row["id"]), "town": towns.get(row["id"])} for row in kept])
        house = {a.id: by_source[a.police or a.id].slug for a in agencies}
        found = [_incident(videos, by_id, by_source, known, reports) for videos in group(rows, house, known, joins)]
        self.incidents = sorted(found, key=lambda i: (i.published, i.key), reverse=True)
        # A release page stands for what it plays: addresses given out before
        # its recordings were known open the first of them.
        self.by_key = {key_of(p["id"]): (i, i.lead) for i in self.incidents for p in i.papers} | {v["key"]: (i, v) for i in self.incidents for v in i.videos}
        self.by_id = {p["id"]: i.key for i in self.incidents for p in i.papers} | {v["id"]: v["key"] for i in self.incidents for v in i.videos}
        self.by_source = by_source
        self.publishers = {p.slug: p for p in by_source.values()}
        # Every place with footage or an agency of its own.
        self._places: dict[tuple[str, str], Place] = {}
        for i in self.incidents:
            if i.located:
                self._places.setdefault((i.state, slug(i.city)), Place(i.state, i.city, (i.lat, i.lon)))
        for a in agencies:
            if not a.statewide:
                self._places.setdefault((a.state, slug(a.city)), Place(a.state, a.city, (a.lat, a.lon)))

    def addresses(self) -> dict[str, list[Incident]]:
        """Every page with footage that a search engine should have, and what is on it, newest first."""
        found: dict[str, list[Incident]] = defaultdict(list)
        for i in self.incidents:
            if i.confirmed:
                lists = ("/", *(["/?topic=known"] if i.known_as else []), f"/{i.state.lower()}", i.place_path, *(f"/agency/{p}" for p in sorted(i.publishers)))
                for path in dict.fromkeys((*lists, i.path)):
                    found[path].append(i)
        return found

    def place(self, state: str, city: str = "") -> Place | None:
        """The place at an address such as /tx/houston."""
        state = state.upper()
        if state not in STATE_NAMES:
            return None
        return self._places.get((state, city)) if city else Place(state)

    def unlisted(self, state: str, city: str) -> Place | None:
        """A town there is nothing from."""
        towns = _places().get(state.upper(), {})
        return next((Place(state.upper(), name, tuple(at)) for name, at in towns.items() if slug(name) == city), None)

    def places_named(self, text: str) -> list[Place]:
        """Places meant by "Texas", "Houston", "houston tx" or "Boise, Idaho"."""
        words = _plain(text).strip()
        words = _NICKNAMES.get(words, words)
        if words in _STATES:
            return [Place(_STATES[words])]
        for size in (1, 2, 3):
            *city, = words.split()[:-size]
            state = _STATES.get(" ".join(words.split()[-size:]))
            if city and state:
                known = self._places.get((state, "-".join(city)))
                if known:
                    return [known]
                return [Place(state, name, tuple(at)) for name, at in _places().get(state, {}).items() if _plain(name).strip() == " ".join(city)][:1]
        here = [p for (_, city), p in self._places.items() if city == slug(words)]
        return here or [Place(state, name, tuple(at)) for state, towns in _places().items() for name, at in towns.items() if _plain(name).strip() == words]

    def agencies_in(self, place: Place) -> list[Publisher]:
        """Those that are at home there, and those that published footage from there."""
        found = {p.slug: p for p in self.publishers.values() if p.state == place.state and any(a.city == place.city for a in p.agencies)}
        found |= {p: self.publishers[p] for i in self.incidents if i.confirmed and place.path in i.places for p in i.publishers}
        return sorted(found.values(), key=lambda p: p.name)

    def places(self) -> list[tuple[Place, int]]:
        """Every town and county with footage, and from how many incidents. A
        county has what happened in its towns too, where its own agency was."""
        shown = Counter(path for i in self.incidents if i.confirmed for path in i.places)
        return [(p, shown[p.path]) for p in self._places.values() if shown[p.path]]

    def nearby(self, place: Place, within: int = 40) -> list[tuple[Place, int]]:
        """Other places with footage, the closest first."""
        far = [(miles(place.at, p.at), p.name, p, n) for p, n in self.places() if p.path != place.path]
        return [(p, n) for distance, _, p, n in sorted(far, key=lambda x: x[:2]) if distance <= within]

    def find(
        self, *, text: str = "", topic: str = "", state: str = "", city: str = "", agency: str = "", since: str = "",
        near: tuple[float, float] | None = None, unproven: bool = False, here: bool = False, sort: str = "",
    ) -> list[Incident]:
        wanted, where = _wanted(text).values(), place_path(state, city) if state else ""
        found = [
            i for i in self.incidents
            if (unproven or i.confirmed)
            and (not topic or topic in i.topics)
            and (not state or where in i.places)
            and (not agency or agency in i.publishers)
            and i.published >= since
            and (not here or i.plays)
            and all(any(w in i.words for w in ways) for ways in wanted)
        ]
        if near:
            return sorted((i for i in found if i.located), key=lambda i: round(miles(near, (i.lat, i.lon))))
        if sort == "watched":
            return sorted(found, key=lambda i: -(i.watched + i.views))
        if sort == "long":
            return sorted(found, key=lambda i: -i.length)
        return found

    def nearly(self, text: str, **filters) -> tuple[list[Incident], list[str]]:
        """What has some of the words when nothing has all of them, and which words those are."""
        wanted = _wanted(text)
        among = self.find(**filters)
        hits = {word: {i.key for i in among if any(w in i.words for w in ways)} for word, ways in wanted.items()}
        known = sorted((word for word in hits if hits[word]), key=lambda word: len(hits[word]))
        kept: list[str] = []
        left = {i.key for i in among}
        for word in known:  # the rarest word says most
            if left & hits[word]:
                left &= hits[word]
                kept.append(word)
        return ([i for i in among if i.key in left], [w for w in wanted if w in kept]) if kept else ([], [])
