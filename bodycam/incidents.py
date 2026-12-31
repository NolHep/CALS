"""Put every video of one incident together.

An agency may post one incident as a briefing plus a file per officer, sometimes
a hundred of them. Videos are put together only on something the agency said:
its playlist for the incident, a case number, or the same date with nothing in
the titles that tells the two apart.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, timedelta

from .classify import incident_date
from .titles import CASE, DATE, _KIND, _OFFICER, headline, parts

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
    which = DATE.search(playlist) or CASE.search(playlist) or re.search(r"\b(?:in|at)\s+[A-Z][a-z]|\b[Pp]rotest\b|^\w+ BWC Release$", playlist)
    return bool(_ONE.search(playlist) and which)


def _words(text: str) -> set[str]:
    words = (_SHORT.get(w, w) for w in re.findall(r"[a-z0-9]+", text.lower()))
    return {re.sub(r"^(\d+)(?:st|nd|rd|th)$", r"\1", w) for w in words} - _NOISE


def _said(v: dict) -> set[str]:
    """What sets this title apart from others on the same day."""
    text = " ".join(p for _, p in parts(v["title"], v.get("agency", ""), v["city"]) if not _OFFICER.match(p))
    return _words(_KIND.sub(" ", text))


def _agree(a: set[str], b: set[str]) -> bool:
    shared = a & b
    if a <= b or b <= a or any(len(re.sub(r"\D", "", w)) >= 3 for w in shared):
        return True
    return len(shared) >= 2 and len(shared) * 2 >= min(len(a), len(b))


def _cases(v: dict) -> set[str]:
    found = {re.sub(r"\W", "", m.group()) for m in CASE.finditer(DATE.sub(" ", v["title"]))}
    return {c for c in found if len(c) > 4}  # "OIS #2" is the second of some year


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


def _day(v: dict) -> str | None:
    if v["incident_date"]:
        return v["incident_date"]
    if v.get("playlist") and names_one(v["playlist"]):
        found = incident_date(v["playlist"], "", datetime.fromisoformat(v["published"]))
        if found:
            return found.isoformat()
    return v["recorded"][:10] if v.get("recorded") else None


def group(videos: list[dict], house: dict[str, str] | None = None) -> list[list[dict]]:
    """``house`` names the agency behind a source: a city's website, its channel
    and the archive's copy of it all speak for the same police."""
    house, sets, facts = house or {}, _Sets(), {}
    named, filed, dated, posted = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    here = {v["id"] for v in videos}
    for v in videos:
        i, agency = v["id"], house.get(v["agency_id"], v["agency_id"])
        if v.get("part_of") in here:
            sets.join(v["part_of"], i)
        if v.get("recording"):
            continue  # its title names a camera, not an incident
        # One video may name the town where another only stands for the county.
        town = v["city"] if v.get("located") and not v["city"].endswith((" County", " Parish")) else ""
        facts[i] = f = {"said": _said(v), "cases": _cases(v), "kinds": _kinds(v), "city": town, "recorded": v.get("recorded")}
        if names_one(v.get("playlist")):
            named[agency, v["playlist"]].append(i)
        for case in f["cases"]:
            filed[agency, case].append(i)
        if day := _day(v):
            dated[agency, day].append(i)
        elif not _EPISODE.search(v["title"]):
            posted[agency].append((v["published"], i, " ".join(sorted(f["said"])) or v["title"].lower()))

    for ids in (*named.values(), *filed.values()):
        for i in ids[1:]:
            sets.join(ids[0], i)

    def differ(a: str, b: str) -> bool:
        x, y = facts[a], facts[b]
        if any(x[k] and y[k] and not x[k] & y[k] for k in ("cases", "kinds")) or (x["city"] and y["city"] and x["city"] != y["city"]):
            return True
        # Two cameras cannot have filmed one incident days apart.
        return bool(x["recorded"] and y["recorded"] and abs(datetime.fromisoformat(x["recorded"]) - datetime.fromisoformat(y["recorded"])) > timedelta(hours=18))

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

    # Cameras of one agency running at the same moment filmed the same thing.
    running = defaultdict(list)
    for v in videos:
        if v.get("recorded") and not v.get("recording"):
            running[house.get(v["agency_id"], v["agency_id"])].append((datetime.fromisoformat(v["recorded"]), v["id"]))
    for ids in running.values():
        ids.sort()
        for (then, a), (now, b) in zip(ids, ids[1:]):
            if now - then <= timedelta(minutes=30) and not differ(a, b):
                sets.join(a, b)

    # Without a date: the same words, posted within days of each other.
    for found in posted.values():
        alike = defaultdict(list)
        for when, i, words in found:
            alike[words].append((when, i))
        for ids in alike.values():
            ids.sort()
            for (then, a), (now, b) in zip(ids, ids[1:]):
                close = datetime.fromisoformat(now) - datetime.fromisoformat(then) <= timedelta(days=45 if facts[a]["said"] else 2)
                if close and not differ(a, b):
                    sets.join(a, b)

    together: dict[str, list[dict]] = defaultdict(list)
    for v in videos:
        together[sets.of(v["id"])].append(v)
    return list(together.values())


_NUMBERED = re.compile(r"\b(?:video|clip|part|pt|camera|cam|recording|fleet|OIS)\b\.?\s*#?\s*(\d{1,3})(?:\s*(?:of|/)\s*(\d+))?\b(?! ?-)|\(?\b(\d{1,3})\s*(?:of|/)\s*(\d{1,3})\b\)?", re.I)
_PERSON = re.compile(
    r"\b(?:(involved|witness|second|third|first|secondary|primary|responding)\s+)?(?:responding\s+)?(officers?|ofcs?|off|deput(?:y|ies)|sergeants?|sgt|detectives?|det|lieutenants?|lt|corporal|cpl|troopers?|tpr|agents?)\b\.?"
    r"\s*(?:(#?\s?\d{1,3})\b(?! (?:block|blk))|((?-i:[A-Z](?:[a-z'\u2019-]+[A-Z]?[a-z]*|\.?)(?![A-Za-z])(?: [A-Z][\w'\u2019-]+){0,2})))?",
    re.I,
)
_RANKS = {"ofc": "officer", "ofcs": "officer", "off": "officer", "officers": "officer", "sgt": "sergeant", "det": "detective", "lt": "lieutenant", "cpl": "corporal", "tpr": "trooper"}
_NOT_NAMES = re.compile(
    r"['\u2019]s\b.*|\b(?:Involved|Body|Bodycam|BWC|Videos?|Camera|Cam|Redacted|Shooting|Critical|Response|Fleet|Dash\w*|Worn|Footage|Death|Briefs|Media|Pt|Part"
    r"|Provides|Shares|Arrests?|Rescues?|Saves?|Helps?|Finds?|Stops?|Responds?|Discusses|Speaks)\b.*", re.I
)
_SORTS = (
    (re.compile(r"\bspanish\b|\bespa[n\u00f1]ol\b|\bliberaci[o\u00f3]n\b", re.I), "in Spanish"),
    (re.compile(r"\baudio[\s-]*described\b", re.I), "audio described"),
)
_VIEWS = (
    (re.compile(r"\bhelicopter\b|\bair \d\b|\bdrone\b|\bUAS\b", re.I), "From the air"),
    (re.compile(r"\bdash|\bin[\s-](?:car|squad)\b|\bVMC\b|\bfleet cam|\bsquad\b|\bAxon Fleet\b", re.I), "Car camera"),
    (re.compile(r"\bsurveillance\b|\bcctv\b|\bring\b", re.I), "Security camera"),
    (re.compile(r"\b911\b|\b9-1-1\b", re.I), "911 call"),
    (re.compile(r"\bRAW\b", re.I), "Raw video"),
    (re.compile(r"\badditional (?:footage|videos?)\b", re.I), "More footage"),
    (re.compile(r"\bbriefings?\b|\bdebrief\w*|\boverview\b|\bsummary\b|\bpress conference\b|\bupdate\b|\bnarrated\b|\breview\b|\bbriefs\b", re.I), "Briefing"),
)


_CRITICAL = re.compile(r"^(?:(?:officer|deputy|police)[\s-]involved )?critical incident\b", re.I)


def _person(title: str) -> str:
    """"Involved Ofc 2" and "Officer Santos", as a person would write them."""
    for m in _PERSON.finditer(_KIND.sub(" | ", re.sub(r"\bP\. ?O\.(?= [A-Z])", "Officer", title))):
        role, rank, number, name = m.groups()
        # "Deputies Arrest Kidnapper" names nobody.
        name = "" if re.search(r"(?:s|ies)$", rank) and rank.lower() != "ofcs" else _NOT_NAMES.sub("", name or "").strip()
        if role or number or name:
            rank = _RANKS.get(rank.lower(), rank.lower())
            words = [role.lower() if role else "", rank, (number or "").strip("# "), name]
            text = " ".join(w for w in words if w)
            return text[:1].upper() + text[1:] if not name or role else f"{rank.capitalize()} {name}"
    return ""


def labels(videos: list[dict], headline: str) -> list[str]:
    """What to call each video of one incident: whose camera, or which part."""
    shared = _words(headline)
    named = []
    for v in videos:
        title = DATE.sub(" ", v["title"].replace("_", " "))
        title = re.sub(r"\bIO ?(\d?)\b", r"Involved Officer \1", re.sub(r"\bWO ?(\d?)\b", r"Witness Officer \1", title))
        label = _person(title) or next((name for pattern, name in _VIEWS if pattern.search(title)), "")
        if n := _NUMBERED.search(title):
            which = f"{n[1] or n[3]} of {n[2] or n[4]}" if n[2] or n[4] else n[1]
            label = f"{label}, part {which}" if label else f"Video {which}"
        if not label:
            # What this title says that the headline does not: "- Smith".
            tail = [p for _, p in parts(v["title"], v.get("agency", ""), v["city"]) if _words(p) and not _words(p) & shared and not _KIND.search(p)]
            label = " ".join(tail[-1].split()) if tail and len(tail[-1]) <= 40 and re.fullmatch(r"(?!CCN)(?:[A-Z]\.? )?[\w'\u2019.-]*[A-Za-z]{3}[^:\[\]()]*|[\d ]+", tail[-1]) else ""
        if not label and "/folders/" in v.get("url", ""):
            label = "Folder"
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


def name(videos: list[dict]) -> str:
    """One headline for the incident, from the agency's own titles."""
    playlist = next((v["playlist"] for v in videos if names_one(v.get("playlist"))), None)
    first = videos[0]
    # The Spanish version of a briefing has a Spanish title.
    english = [v for v in videos if not _SORTS[0][0].search(v["title"])] or videos
    candidates = [headline(v["title"], v.get("agency", ""), v["city"]) for v in english]
    if playlist:
        candidates.insert(0, headline(playlist, first.get("agency", ""), first["city"]))
    words = [_words(v["title"]) for v in videos]

    def worth(text: str) -> float:
        # Words most of the titles share describe the incident. The rest describe one camera.
        said = _words(_KIND.sub(" ", text))
        shared = sum(sum(w in title for title in words) / len(words) for w in said)
        if shared < 0.5 and not _KIND.search(text):
            return -9
        return min(shared, 6) + bool(_KIND.search(text)) - 2 * bool(_person(text)) - max(0, len(text) - 90) / 20

    best = max(dict.fromkeys(c for c in candidates if c), key=worth, default="")
    if best and worth(best) <= -9:
        best = ""
    if playlist and candidates[0] and worth(candidates[0]) >= 1:
        best = candidates[0]
    if best == "Critical incident" and any(re.search(r"\bshooting\b|(?-i:\bOIS\b)", f"{v['title']} {v.get('playlist')}", re.I) for v in videos):
        return "Officer-involved shooting"
    if shown := next((v["kind"] for v in videos if v.get("kind")), ""):  # on a title card
        best = _CRITICAL.sub(lambda _: shown, best) if best else shown
    if not best:
        case = next((c for v in videos for c in _cases(v) or _cases({"title": v.get("playlist") or ""})), None)
        who = _person(first["title"]) if len(videos) == 1 else ""
        best = f"Incident {case}" if case else f"Body camera video, {who}" if who else "Body camera video"
    return best
