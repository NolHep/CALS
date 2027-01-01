"""Put every video of one incident together.

An agency may post one incident as a briefing plus a file per officer, sometimes
a hundred of them. Videos are put together only on something the agency said:
its playlist for the incident, a case number, or the same date with nothing in
the titles that tells the two apart.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from .classify import WEEKDAYS, incident_date, topics
from .clock import NEAR
from .evidence import is_talk, says_so
from .titles import CASE, DATE, OFCR, POSTED, _ADDRESS, _KIND, _OFFICER, _RECORDING, headline, parts, spaced

# A playlist that names one incident, not a collection of them.
_MANY = re.compile(r"\b(?:incidents|shootings|briefings|videos release|video releases?|pursuits|debriefs|highlights|series|archives|files|stories|uploads|dashboard)\b", re.I)
_ONE = re.compile(r"\b(?:incident|shooting|OIS|crash|protest|investigation|release|footage|death)\b", re.I)

_SHORT = {
    "street": "st", "avenue": "ave", "av": "ave", "road": "rd", "boulevard": "blvd", "drive": "dr", "highway": "hwy", "lane": "ln",
    "court": "ct", "place": "pl", "parkway": "pkwy", "freeway": "fwy", "circle": "cir", "terrace": "ter",
    "north": "n", "south": "s", "east": "e", "west": "w", "northwest": "nw", "northeast": "ne", "southwest": "sw", "southeast": "se",
}
# Words that say what kind of thing happened or who posted it, not which one it was.
_NOISE = set(
    "block blocks of the at on in near and a an st ave rd blvd dr hwy ln ct pl pkwy fwy cir ter n s e w nw ne sw se area station precinct"
    " officer officers deputy deputies trooper troopers police department office sheriff sheriffs state county city regarding event media raw final copy"
    " traffic collision crash injury arrest during shooting shot fatal vehicle pursuit incident critical significant force use death custody investigation"
    " footage video videos release releases released releasing invokes protocol briefs briefing summary overview protocol community dash cam camera".split()
)
_KINDS = {
    "shooting": re.compile(r"shoot|\bOIS\b|\bshots?\b", re.I),
    "crash": re.compile(r"crash|collision|wreck|\bhit[\s-]and[\s-]run", re.I),
    "custody": re.compile(r"in[\s-]custody[\s-]death|jail death", re.I),
    "force": re.compile(r"use[\s-]of[\s-]force|\bUOF\b|injury during an arrest", re.I),
}
_EPISODE = re.compile(r"\bep(?:isode)?\b\.?\s*#?\d+|\bof the (?:week|month)\b", re.I)


def names_one(playlist: str | None) -> bool:
    """Whether a playlist's name stands for a single incident."""
    if not playlist or playlist.startswith("Uploads from") or _MANY.search(playlist):
        return False
    if re.search(r"\bLLV\d{9,}\b", playlist):  # a number that the police give to one event
        return True
    which = DATE.search(playlist) or CASE.search(playlist) or re.search(r"\b(?:in|at)\s+[A-Z][a-z]|\b[Pp]rotest\b|^\w+ BWC Release$", playlist)
    return bool(_ONE.search(playlist) and which)


def _words(text: str) -> set[str]:
    words = (_SHORT.get(w, w) for w in re.findall(r"[a-z0-9]+", text.lower()))
    return {re.sub(r"^(\d+)(?:st|nd|rd|th)$", r"\1", w) for w in words} - _NOISE


def _said(v: dict) -> set[str]:
    """What sets this title apart from others on the same day."""
    text = " ".join(p for _, p in parts(v["title"], v.get("agency", ""), v["city"]) if not _OFFICER.match(p) and not _RECORDING.fullmatch(p))
    who = rf"{re.escape(v['city'])} (?:police|sheriff(?:['\u2019]?s)?)"
    text = re.sub(rf"^{who} (?:department|office)\b|\b{who}(?: department| office)?$", "", text, flags=re.I)
    return _words(re.sub(r"\b(?:of|in|for) 20\d\d\b", " ", _KIND.sub(" ", text)))


def _agree(a: set[str], b: set[str]) -> bool:
    shared = a & b
    if a <= b or b <= a or any(len(re.sub(r"\D", "", w)) >= 3 for w in shared):
        return True
    return len(shared) >= 2 and len(shared) * 2 >= min(len(a), len(b))


# "LVMPD Investigates 11th OIS for 2018" and "OIS #2 2025" count the shootings of a year.
_NTH = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th) (?:OIS|officer[\s-]involved shooting)\b\D{0,12}\b(20\d\d)\b|\bOIS ?# ?(\d{1,2}) (?:(?:of|for|in) )?(20\d\d)\b", re.I)


def _cases(v: dict) -> dict[str, str]:
    """The case numbers in a title: each in the one form that all its spellings
    share ("P18 01854" is "P18-1854"), and as the agency wrote it."""
    found = {}
    for m in CASE.finditer(DATE.sub(" ", v["title"])):
        same = re.sub(r"\W", "", re.sub(r"(?<=\d\d)[ -]0+(?=\d{3})", "", m.group())).replace("NRFO", "NRF0")
        if len(same) > 4:  # "OIS #2" is the second of some year
            found[same] = m.group().strip(" #")
    for m in _NTH.finditer(v["title"]):
        found[f"{m[2] or m[4]} #{m[1] or m[3]}"] = m.group()
    return found


# One of "Video 101 of 104". No agency has two releases of so many videos each.
_OF_MANY = re.compile(r"\bvideo \d+ of ([2-9]\d|\d{3})\b", re.I)


def _kinds(v: dict) -> set[str]:
    return {k for k, pattern in _KINDS.items() if pattern.search(v["title"])}


class _Sets:
    """Which videos have been put together so far."""

    def __init__(self) -> None:
        self._up: dict[str, str] = {}

    def of(self, x: str) -> str:
        while (up := self._up.get(x, x)) != x:
            x = up
        return x

    def join(self, a: str, b: str) -> None:
        a, b = self.of(a), self.of(b)
        if a != b:
            self._up[max(a, b)] = min(a, b)


# Who looks into what other agencies' officers did.
_INQUIRY = re.compile(r"\b(?:Attorney|Inspector General|Prosecutor|Department of Justice|Bureau of Investigation|Accountability)\b")
_GRAVE = re.compile(r"shoot|\bshots?\b|\b[OP]IS\b|critical incident|custody|\bdeath\b|\bdied\b|\bforce\b|fatal", re.I)


def _force(agency: str) -> re.Pattern | None:
    """How a prosecutor names this police force: "Death of Pat Doe: Baltimore City Police"."""
    name = agency.split(",")[0].replace("\u2019", "'")
    if name.endswith(" State Police"):
        said = rf"(?:{re.escape(name.removesuffix(' State Police'))} )?State Police"
    elif m := re.fullmatch(r"(.+?)(?: City)? (?:(?:Department|Division|Bureau) of Police|Police(?: Department| Bureau| Division)?)", name) or re.fullmatch("City of (.+)", name):
        said = rf"{re.escape(m[1])}(?: City)? (?:(?:Department|Division|Bureau) of )?Police"
    elif m := re.fullmatch(r"(.+?) Sheriff(?:'s (?:Office|Department))?", name):
        said = rf"{re.escape(m[1])} Sheriff"
    else:
        return None
    return re.compile(rf"(?:^|[,:;(]|\b(?:an?|and|by|the|two|when|with))\s*{said}s?\b", re.I)


def _far(a: str, b: str) -> bool:
    return abs(date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])) > NEAR


def _days(v: dict) -> set[str]:
    """The day the agency gives, and the camera's if that is another one."""
    said, seen = v["incident_date"], v.get("recorded") or ""
    if not said and names_one(v.get("playlist")):
        found = incident_date(v["playlist"], "", datetime.fromisoformat(v["published"]))
        said = found and found.isoformat()
    if not said:
        return {seen[:10]} - {""}
    return {said, seen[:10]} if len(seen) > 10 and _far(said, seen) else {said}


def _names(day: str) -> tuple[str, str]:
    """What a text calls this day: "wednesday" and "december 30, 2026"."""
    on = date.fromisoformat(day)
    return WEEKDAYS[on.weekday()], f"{on:%B} {on.day}, {on.year}".lower()


def day(videos: list[dict]) -> str | None:
    """When an incident happened: on the day its agency gives, unless every
    camera's clock shows another. Many a title has the day of the release in it."""
    first = next((v for v in videos if v["incident_date"]), None)
    said = first and first["incident_date"]
    # Without a time it can be some other clock, such as a shop camera's.
    clocks = Counter(v["recorded"][:10] for v in videos if v.get("recorded") and (len(v["recorded"]) > 10 or not said))
    seen = sorted(clocks, key=lambda day: (-clocks[day], day))
    if said and first.get("firm"):
        return said
    late = {day: date.fromisoformat(said) - date.fromisoformat(day) for day in seen} if said else {}
    # A release comes after the event, so a day in a title can be too late but hardly too early.
    if said and not all(by >= NEAR or by < -NEAR for by in late.values()):
        # "Officers late Wednesday night shot ...", under a title with Thursday's date.
        told = " ".join(v.get("description") or "" for v in videos).lower()
        return next((day for day in seen if any(ours in told and others not in told for ours, others in zip(_names(day), _names(said)))), said)
    return next(iter(seen), said)


def _apart(a: str, b: str) -> bool:
    """Whether two cameras' clocks are too far apart for one incident. Of some, only the day is known."""
    if 10 in (len(a), len(b)):
        return abs(date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])) > timedelta(days=1)
    return abs(datetime.fromisoformat(a) - datetime.fromisoformat(b)) > timedelta(hours=18)


def group(
    videos: list[dict], house: dict[str, str] | None = None, known: dict[str, dict] | None = None, joins: dict[str, str] | None = None,
) -> list[list[dict]]:
    """``house`` names the agency behind a source: a city's website, its channel
    and the archive's copy of it all speak for the same police. ``known`` has the
    videos of well-known cases: one name and one day are one incident, even if
    the police gave it two numbers. ``joins`` says which video of one agency
    shows the same incident as another agency's."""
    house, sets, facts = house or {}, _Sets(), {}
    named, filed, dated, posted, told = (defaultdict(list) for _ in range(5))
    here = {v["id"] for v in videos}
    for v in videos:
        i, agency = v["id"], house.get(v["agency_id"], v["agency_id"])
        for other in (v.get("part_of"), (joins or {}).get(i)):
            if other in here:
                sets.join(other, i)
        if v.get("recording"):
            continue  # its title names a camera, not an incident
        # One video may name the town where another only stands for the county.
        town = v["city"] if v.get("located") and not v["city"].endswith((" County", " Parish")) else ""
        facts[i] = f = {"said": _said(v), "cases": set(_cases(v)), "kinds": _kinds(v), "city": town, "recorded": v.get("recorded")}
        if names_one(v.get("playlist")):
            named[agency, v["playlist"]].append(i)
        for case in f["cases"]:
            filed[agency, case].append(i)
        if m := _OF_MANY.search(v["title"]):
            filed[agency, m.group(1)].append(i)
        if (case := (known or {}).get(i)) and case.get("happened"):
            filed[case["name"], case["happened"]].append(i)
        for on in (days := _days(v)):
            dated[agency, on].append(i)
        if not days and not _EPISODE.search(v["title"]):
            f["known"] = bool(v["dated"] or v.get("by_month"))
            posted[agency].append((v["published"], i, " ".join(sorted(f["said"])) or re.sub(r"\b(?:body|dash|car)[\s-]*cam(?:era)?\b", "", v["title"].lower())))
        if len(text := " ".join((v.get("description") or "").split())) >= 30 and v.get("length"):
            told[agency, text].append((v["length"], i))

    for ids in (*named.values(), *filed.values()):
        for i in ids[1:]:
            sets.join(ids[0], i)

    def differ(a: str, b: str) -> bool:
        x, y = facts[a], facts[b]
        if any(x[k] and y[k] and not x[k] & y[k] for k in ("cases", "kinds")) or (x["city"] and y["city"] and x["city"] != y["city"]):
            return True
        # Two cameras cannot have filmed one incident days apart.
        return bool(x["recorded"] and y["recorded"] and _apart(x["recorded"], y["recorded"]))

    for ids in dated.values():
        speaking = [i for i in ids if facts[i]["said"]]
        for n, a in enumerate(speaking):
            for b in speaking[n + 1:]:
                if _agree(facts[a]["said"], facts[b]["said"]) and not differ(a, b):
                    sets.join(a, b)
        # A title with nothing but the date joins the day's only incident.
        silent = [i for i in ids if not facts[i]["said"]]
        first = silent[:1] if len({sets.of(i) for i in speaking}) != 1 else speaking[:1]
        for i in silent:
            if first and not differ(first[0], i):
                sets.join(first[0], i)

    # The vertical copy of a video has the same text and runs as long. A text that
    # many videos have is not about one of them.
    for same in told.values():
        for (a, x), (b, y) in zip(same := sorted(same) if len(same) <= 4 else [], same[1:]):
            if b - a <= 2 and not differ(x, y):
                sets.join(x, y)

    # Cameras of one agency running at the same moment filmed the same thing.
    running = defaultdict(list)
    for v in videos:
        if len(v.get("recorded") or "") > 10 and not v.get("recording"):
            running[house.get(v["agency_id"], v["agency_id"])].append((datetime.fromisoformat(v["recorded"]), v["id"]))
    for ids in running.values():
        ids.sort()
        for (then, a), (now, b) in zip(ids, ids[1:]):
            if now - then <= timedelta(minutes=30) and not differ(a, b):
                sets.join(a, b)

    # Without a date: the same words, posted within days of each other. An old
    # video's date can be a guess to within a year. Then the words have to do.
    for found in posted.values():
        alike = defaultdict(list)
        for when, i, words in found:
            alike[words].append((when, i))
        for ids in alike.values():
            ids.sort()
            for (then, a), (now, b) in zip(ids, ids[1:]):
                said = facts[a]["said"]
                days = (45 if len(said) > 1 else 7 if said else 2) if facts[a]["known"] and facts[b]["known"] else 400 if len(said) >= 4 else -1
                if datetime.fromisoformat(now) - datetime.fromisoformat(then) <= timedelta(days=days) and not differ(a, b):
                    sets.join(a, b)

    # An inquiry names the force whose shooting it looks into. If that force
    # published one such incident of that day, it is this one.
    days: dict[tuple, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for v in videos:
        for on in () if v.get("recording") else _days(v):
            days[v.get("state"), on][house.get(v["agency_id"], v["agency_id"])].append(v)
    for there in days.values():
        for a, reports in there.items():
            for b, own in there.items() if _INQUIRY.search(reports[0]["agency"]) else ():
                if a == b or not (forces := [f for name in {v["agency"] for v in own} if (f := _force(name))]):
                    continue
                about = [v for v in reports if any(f.search(v["title"]) or f.search((v.get("description") or "")[:600]) for f in forces)]
                grave = [v for v in own if _GRAVE.search(f"{v['title']} {(v.get('description') or '')[:600]}")]
                grave = grave or [v for v in own if not v.get("description") and not topics(v["title"])]  # "BWC_1" says nothing else
                if len({sets.of(v["id"]) for v in about}) == len({sets.of(v["id"]) for v in grave}) == 1:
                    x, y = ({k for v in some for k in _kinds(v)} for some in (about, grave))
                    if not (x and y) or x & y:
                        sets.join(about[0]["id"], grave[0]["id"])

    together: dict[str, list[dict]] = defaultdict(list)
    for v in videos:
        together[sets.of(v["id"])].append(v)
    return list(together.values())


_NUMBERED = re.compile(r"\b(?:(?:video|clip|part|pt|camera|cam|recording|fleet)\b\.?\s*#?|OIS\b(?=\s*#?\s*\d+\s*(?:$|[^\w\s]))\s*#?)\s*(\d{1,3})(?:\s*(?:of|/)\s*(\d+))?\b(?! ?-)|\(?\b(\d{1,3})\s*(?:of|/)\s*(\d{1,3})\b\)?", re.I)
_PERSON = re.compile(
    r"\b(?:(involved|subject|witness|injured|second|third|first|secondary|primary|responding)\s+)?(?:responding\s+)?(officers?|ofcs?|off|deput(?:y|ies)|sergeants?|sgt|detectives?|det|lieutenants?|lt|corporal|cpl|troopers?|tpr|agents?)\b\.?"
    r"\s*(?:(#?\s?\d{1,3})\b(?! (?:block|blk))|((?-i:[A-Z](?:[a-z'\u2019-]+[A-Z]?[a-z]*|\.?)(?![A-Za-z])(?: [A-Z][\w'\u2019-]+){0,2})))?",
    re.I,
)
_RANKS = {"ofc": "officer", "ofcs": "officer", "off": "officer", "officers": "officer", "sgt": "sergeant", "det": "detective", "lt": "lieutenant", "cpl": "corporal", "tpr": "trooper"}
_NOT_NAMES = re.compile(
    r"['\u2019]s\b.*|\b(?:Involved|Body|Bodycam|BWC|Videos?|Camera|Cam|Redacted|Shooting|Critical|Response|Fleet|Dash\w*|Worn|Footage|Death|Briefs|Media|Pt|Part"
    r"|Making|Assisting|Responding|Axon|Redaction|(?-i:[A-Z]{1,4}(?:PD|SO|PS))|Provides|Shares|Arrests?|Rescues?|Saves?|Helps?|Finds?|Stops?|Responds?|Discusses|Speaks)\b.*", re.I
)
_SORTS = (
    (re.compile(r"\bspanish\b|\bc[a\u00e1]mara corporal\b|\bespa[n\u00f1]ol\b|\bliberaci[o\u00f3]n\b", re.I), "in Spanish"),
    (re.compile(r"\baudio[\s-]*described\b", re.I), "audio described"),
)
_VIEWS = (
    (re.compile(r"#shorts?\b", re.I), "Vertical version"),
    (re.compile(r"\bresistance (?:review )?board\b", re.I), "Review board"),
    (re.compile(r"\bhelicopter\b|\bair \d\b|\bdrone\b|\bUAS\b", re.I), "From the air"),
    (re.compile(r"\bdash|\bin[\s-](?:car|squad)\b|\bVMC\b|\bfleet cam|\bsquad\b|\bAxon Fleet\b", re.I), "Car camera"),
    (re.compile(r"\bsurveillance\b|\bcctv\b|\bring\b", re.I), "Security camera"),
    (re.compile(r"\b911\b|\b9-1-1\b", re.I), "911 call"),
    (re.compile(r"\bRAW\b", re.I), "Raw video"),
    (re.compile(r"\badditional (?:footage|videos?)\b", re.I), "More footage"),
    (re.compile(r"\b(?:press|news) (?:conference|briefing)\b|\bpresser\b|\bmedia availability\b", re.I), "Press conference"),
    (re.compile(r"\bbriefings?\b|\bdebrief\w*|\boverview\b|\bsummary\b|\bupdate\b|\bnarrated\b|\breview\b|\bbriefs\b|\bmessage\b", re.I), "Briefing"),
)


_WHERE = re.compile(rf"\bblock of\b|{_ADDRESS.pattern}|\b(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Hwy|Highway|Way|Court|Ct)\b")
_CRITICAL = re.compile(r"^(?:(?:officer|deputy|police)[\s-]involved )?critical incident\b", re.I)


def _person(title: str) -> str:
    """"Involved Ofc 2" and "Officer Santos", as a person would write them."""
    for m in _PERSON.finditer(_KIND.sub(" | ", OFCR.sub("Officer ", re.sub(r"\bP\. ?O\.(?= [A-Z])", "Officer", title)))):
        role, rank, number, name = m.groups()
        # "Deputies Arrest Kidnapper" names nobody.
        name = "" if re.search(r"(?:s|ies)$", rank) and rank.lower() != "ofcs" else _NOT_NAMES.sub("", name or "").strip(" -'\u2019")
        if role or number or name:
            rank = _RANKS.get(rank.lower(), rank.lower())
            words = [role.lower() if role else "", rank, (number or "").strip("# "), name]
            text = " ".join(w for w in words if w)
            return text[:1].upper() + text[1:] if not name or role else f"{rank.capitalize()} {name}"
    return ""


_LAST_NUMBER = re.compile(r"\W*(?<!\d)(\d{1,3})\W*$")


def labels(videos: list[dict], headline: str) -> list[str]:
    """What to call each video of one incident: whose camera, or which part."""
    shared = _words(headline)
    titles = [POSTED.sub("", " ".join(DATE.sub(" ", spaced(v["title"].replace("_", " "))).split())) for v in videos]
    # "Incident BWC Release (14)" is number 14, if others differ from it by nothing else.
    stems = Counter(_LAST_NUMBER.sub("", title).lower() for title in titles if _LAST_NUMBER.search(title))
    named = []
    for v, title in zip(videos, titles):
        title = re.sub(r"\bIO ?(\d?)\b", r"Involved Officer \1", re.sub(r"\bWO ?(\d?)\b", r"Witness Officer \1", title))
        whose, view = _person(title), next((name for pattern, name in _VIEWS if pattern.search(title)), "")
        label = f"{whose}, {view.lower()}" if whose and view == "Car camera" and not re.search(r"\bbody|BWC", title, re.I) else whose or view
        if n := _NUMBERED.search(title):
            which = f"{n[1] or n[3]} of {n[2] or n[4]}" if n[2] or n[4] else n[1]
            label = f"{label}, part {which}" if label else f"Video {which}"
        if not label and (n := re.search(r"\bBWC (\d{2,4})\b", title)):  # "BWC 393 03112026 2"
            label = f"Body camera {n[1]}"
        if not label:
            # What this title says that the headline does not: "- Smith".
            tail = [p for _, p in parts(v["title"], v.get("agency", ""), v["city"]) if _words(p) and not _words(p) & shared and not _KIND.search(p)]
            label = " ".join(tail[-1].split()) if tail and len(tail[-1]) <= 40 and re.fullmatch(r"(?!CCN)(?:[A-Z]\.? )?[\w'\u2019.-]*[A-Za-z]{3}[^:\[\]()]*|[\d ]+", tail[-1]) else ""
        if not re.search("[A-Za-z]", label) and (n := _LAST_NUMBER.search(title)) and stems[title[: n.start()].lower()] > 1:
            label = f"Video {int(n[1])}"
        if not label and "/folders/" in v.get("url", ""):
            label = "Folder"
        label = re.sub(r"(?<=\w) (Long|Short)$", lambda m: f", {m[1].lower()} version", label)
        for pattern, extra in _SORTS:
            if pattern.search(v["title"]):
                label = f"{label or 'Video'}, {extra}"
        named.append(label)
    count: dict[str, int] = defaultdict(int)
    for label in named:
        count[label] += 1
    seen: dict[str, int] = defaultdict(int)
    for n, label in enumerate(named):
        if not label and count[""] == 1:
            named[n] = "Main video"
        elif count[label] > 1 or not label:
            seen[label] += 1
            named[n] = f"{label or 'Camera'} {seen[label]}" if not label or not label[-1].isdigit() else f"{label} ({seen[label]})"
    return named


def _lone(text: str) -> bool:
    """Whether a headline is only somebody's name, or "1st Day"."""
    return bool(re.fullmatch(r"(?!Arrest$)[A-Z][a-z]+(?:['\u2019-]?[A-Z]?[a-z]+)*|\d+(?:st|nd|rd|th) [A-Z][a-z]+", text)) and not topics(text)


def name(videos: list[dict]) -> str:
    """One headline for the incident, from the agency's own titles."""
    playlist = next((v["playlist"] for v in videos if names_one(v.get("playlist"))), None)
    first = videos[0]
    # The Spanish version of a briefing has a Spanish title.
    english = [v for v in videos if not _SORTS[0][0].search(v["title"])] or videos
    candidates = [headline(v["title"], v.get("agency", ""), v["city"]) for v in english]
    # "Water Rescue 1" and "Water Rescue 2" are one rescue.
    bare = [re.sub(r"\W+\d{1,2}$", "", c) for c in candidates]
    candidates = [b if len({c for c, other in zip(candidates, bare) if other.lower() == b.lower()}) > 1 else c for c, b in zip(candidates, bare)]
    if playlist:
        candidates.insert(0, headline(playlist, first.get("agency", ""), first["city"]))
    kinds = [re.sub(r"(?<=shooting|incident)s$", "", m.group()[:1].upper() + m.group()[1:]) for c in candidates if (m := _KIND.search(c))]
    # "Updates on Officer-Involved Shootings" may be about just this one.
    times = Counter(c[:-1] if c[:-1] in kinds else c for c in candidates if c)
    if len(times) > 1:
        times.update({kind: 0 for kind in kinds})
    words, town = [_words(v["title"]) for v in english], _words(first["city"])

    def worth(text: str) -> float:
        # Words most of the titles share describe the incident. The rest describe one camera.
        shares = [sum(w in title for title in words) / len(words) for w in _words(_KIND.sub(" ", text)) - town]
        kind = bool(_KIND.search(text) or topics(text))
        # "Doug Williams" on two titles of eight is whose camera it is.
        if not kind and (sum(shares) < 0.5 or max(shares) < 0.5 and re.fullmatch(r"[A-Z][a-z]+ (?:[A-Z]\. )?[A-Z][a-z]+", text)):
            return -9
        extra = kind + 0.6 * bool(_WHERE.search(text)) - 2 * bool(_person(text)) - max(0, len(text) - 90) / 20
        return min(sum(share - 0.3 for share in shares), 4) + extra

    # Of two that say the same, the one more titles have, and the longer spelling.
    best = max(times, key=lambda c: (round(worth(c) + 0.1 * times[c] / len(english) * (c not in kinds), 3), len(c) * (len(c) < 90)), default="")
    if best and worth(best) <= -9:
        best = best if len(videos) == 1 else ""  # one title that says little still says something
    if playlist and candidates[0] and not _KIND.fullmatch(candidates[0]) and worth(candidates[0]) >= 0.7:
        best = candidates[0]
    if best and not topics(best) and not re.search(rf"{_KIND.pattern}|\b(?:incident|on|at|in|near)\b", best, re.I) and _WHERE.fullmatch(re.sub(r"^(?:[\w.'\u2019]+ ){1,3}", "", best)):
        best = f"{max(kinds, key=kinds.count) if kinds else 'Body camera video'}, {best}"  # "Randleman Road" is where it happened
    if best == "Critical incident" and any(re.search(r"\bshooting\b|(?-i:\bOIS\b)", f"{v['title']} {v.get('playlist')}", re.I) for v in videos):
        return "Officer-involved shooting"
    if shown := next((v["kind"] for v in videos if v.get("kind")), ""):  # on a title card
        best = _CRITICAL.sub(lambda _: shown, best) if best else shown
    alone = best if _lone(best) else ""
    if playlist and candidates[0] and (not best or alone) and not _lone(candidates[0]):
        return candidates[0]
    if not best or alone:  # "Andrews" is all that some titles say
        case = next((c for v in videos for c in (_cases(v) or _cases({"title": v.get("playlist") or ""})).values()), None)
        who = _person(first["title"]) if len(videos) == 1 else ""
        plain = "Press conference" if all(is_talk(v["title"]) and not says_so(v["title"]) for v in videos) else "Body camera video"
        best = f"Incident {case}" if case else f"{plain}, {who or alone}" if who or alone else plain
    return best


def with_name(known_as: str, headline: str) -> str:
    """The name of a well-known case in front of a headline that adds something to it."""
    if _plain(known_as) in _plain(headline) or _plain(known_as) in _plain(re.sub(r"(?<= )[A-Z]\.? ", "", headline)):
        return headline
    if _plain(headline) in _plain(known_as) or re.fullmatch(r"Body camera video|Incident \S*\d\S*", headline):
        return known_as
    before, _, last = headline.rpartition(", ")  # "Officer-involved shooting, Perez"
    if before and _plain(known_as).endswith(_plain(last)):
        headline = before
    return f"{known_as}: {headline}"


def _plain(text: str) -> str:
    return f" {' '.join(re.findall(r'[a-z0-9]+', text.lower()))} "
