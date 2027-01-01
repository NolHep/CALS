"""The recordings on an agency's own release page.

Oversight offices and some police publish an incident as one page with a player
for every camera. This finds the players, and says in plain words whose camera
each one was: "BWC 1 | Shooting officer 1", "Log #2020-3664 POD 2" and
"26-61120 OIS 3100 Block of Northstead Dr, 3/10/26 - ICC Officer Panen".
"""

from __future__ import annotations

import html
import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from functools import lru_cache
from urllib.parse import quote, unquote, urlparse

from .classify import MONTH
from .evidence import BODY
from .models import watch_url, youtube_id


@dataclass(frozen=True)
class Recording:
    id: str
    url: str                      # where the recording itself opens
    label: str = ""               # what the page calls it
    youtube_id: str | None = None
    length: int | None = None     # seconds
    watched: int | None = None    # views on YouTube
    published: datetime | None = None  # when it was posted, as far as its host says
    dated: bool = False           # whether that is the day, not a guess
    worn: bool | None = None      # True when the whole page is body camera footage


# The kinds of camera, in the order to list them.
KINDS = {
    "": "Briefing",
    "body": "Body cameras",
    "car": "Car cameras",
    "air": "From the air",
    "fixed": "Street and security cameras",
    "phone": "Phones",
    "other": "Other recordings",
    "audio": "Calls and radio",
}

_RANK = (
    r"(?:(?:Correction(?:al)?|Police|S\.?W\.?A\.?T\.?)\s+)?"
    r"(?:Officers?|Ofcs?|Offcrs?|Off(?=\. [A-Z])|Sergeants?|Sgts?|Detectives?|Dets?|Lieutenants?|Lts?|Corporals?|Cpls?|Deput(?:y|ies)|Deps?"
    r"|Troopers?|Tprs?|Constables?|Patrol(?:wo)?m[ae]n|Ptlm|Captains?|Capts?|Investigators?|Agents?|CSO|P\.?O|Recruits?|Supervisors?)\b\.?"
)
_PERSON = re.compile(rf"\b{_RANK}\s*(?:#?\d+\b|(?!Involved\b)[A-Z])")
# Sacramento begins every title with the case, the place and most with the day.
_CASE = re.compile(r"(?:\bSPD\s+)?#?(?<![\d-])(?:(?:20)?\d\d(?: ?- ?| )\d{5,6}|\d{6,7}(?=:))\b\s*:?")
_AGAIN = re.compile(r"^\W*(?:secondary|second|2nd|initial)(?: release)?\b[\s:/]*", re.I)
_AFTER = re.compile(r"(?<=\w)\s*-\s*Officer[- ]Involved Shooting\b.*$", re.I)
_HEAD = re.compile(r"^.*?\b(?:OIS|Officer[- ]Involved Shooting)\b.*?\b\d{1,2}/\d{1,2}/\d{2,4}\b[\W_]*", re.I)
_DAY = re.compile(r"[A-Z][a-z]+ \d{1,2}, 20\d\d")
# Where in a title the camera is named, with the kind of camera it means.
_CAMERAS: tuple[tuple[str, str, str], ...] = (
    ("audio", "", r"\b(?:911|9-1-1)\b|\baudio\b(?! described)|\bradio ?\d*\b|\bdispatch(?:audio)?\b|\bvoice ?mail\b|\b(?:CNT|crisis negotiation team)\b|\b(?:phone|radio) calls?\b|\bOEMC\b"),
    ("body", "Body camera", BODY.pattern + r"|\bBWC(?=\d)|\bWC(?= Officer\b)|\bbody[\s-]*worn\b"),
    ("car", "Car camera", r"\bICC\d*\b|\bMVRs?\b|\bmotor vehicle (?:recorder|recording|camera)s?\b|\bin[\s-]?car\b(?:[\s-]*(?:cameras?|videos?))?|\bdash(?:board)?[\s-]*cam(?:era)?s?\b|\bVMC\b|\bsquad (?:car )?(?:camera|video)\b|\bfleet\b"),
    ("air", "Drone", r"\bUAS\b|\bdrones?\b|\bun(?:crewed|manned) aerial (?:system|vehicle)s?\b"),
    ("air", "Helicopter", r"\bhelicopter\b|\bair ?(?:one|support|\d)\b"),
    ("phone", "Phone", r"\bbystander(?:['\u2019]s)?(?: (?:cell ?)?phone)?\b|\bcell ?phones?\b"),
    ("fixed", "Street camera", r"\bPOD\b(?: video)?|\bcity cameras?\b|\bHALO\b"),
    ("fixed", "Transit camera", r"\bCTA\b(?: video)?"),
    ("fixed", "Housing authority camera", r"\bCHA\b(?: video)?"),
    ("fixed", "Security camera", r"\b(?:surveill?i?ance|survei\w*|surviel\w*|surv)\b|\bsecurity (?:cameras?|videos?)\b|\bCCTV\b|\bPTZ ?\d*\b"),
    ("", "Briefing", r"\bnarrated\b|\b(?:incident|media|community) briefing\b|\bbriefing\b"),
    ("", "Town hall", r"\btown hall\b"),
    ("", "Raw video", r"\braw video\b"),
    ("other", "Witness video", r"\bwitness video\b"),
    ("other", "Interview", r"\b(?:homicide )?interview\b(?: round count)?"),
)
_FOUND = [(kind, name, re.compile(pattern, re.I)) for kind, name, pattern in _CAMERAS]
# Where Chicago's third-party cameras hung.
_THIRD = re.compile(r"\b3rd[\s-]*party\b(?:\s+(?:residential|video))*", re.I)
_PLACES = {
    "residence": "Home camera", "residential": "Home camera", "business": "Business camera", "school": "School camera", "transit": "Transit camera",
    "cha": "Housing authority camera", "vehicle": "Another car's camera", "isp": "State police camera",
}
# Words that go in front of the camera they describe: "School surveillance".
_WHOSE = re.compile(r"\b((?:home|bank|school|residential|business|store|hotel|private|witness|neighbor|jail|station)(?:'s?)?)\s+$", re.I)
_LOG = re.compile(r"^\W*Log\s*#?\s*\d[\d-]*(?:\s+\d(?=\s+(?:body|3rd|in|pod|helicopter)\b))?\s*(?:-\s+)?(?:Log\s+)?(?:#\d\s+)?", re.I)
_NOISE = re.compile(r"\b(?:cameras?|footage|videos?|clips?|recordings?)\b", re.I)
_ENDS = re.compile(r"(?<=\w)\s+(?:footage|videos?|recordings?)\s*$", re.I)
_SPELLED = (
    (re.compile(r"\bOIS\b"), "the shooting"),
    (re.compile(r"\b(?:video )?prior to\b", re.I), "before"),
    (re.compile(r"\bvideo (?=shows|before|after|during)", re.I), ""),
    (re.compile(r"\bapprox\.(?= )", re.I), "approximately"),
    (re.compile(r"^captures (?=before|after|during)", re.I), ""),
    (re.compile(r"^warning:\s*", re.I), ""),
    (re.compile(r"\b(before|after|during|shows|captures) (?=(?:crash|incident|use of force|arrest|discharge)\b)", re.I), r"\1 the "),
)


def _tidy(text: str) -> str:
    text = re.sub(r"(?<=[A-Za-z])-(?=\d{1,2}\b)", " ", text)  # "Gordon-1"
    text = re.sub(r"\s*\(\s*", " (", text)
    text = re.sub(r"\(([^()]*)\)", r", \1", text) if text.count("(") == text.count(")") else text.replace("(", " ").replace(")", " ")
    return re.sub(r"\s*,\s*(?:,\s*)*", ", ", " ".join(text.replace("#", "").split())).strip(" ,.;:|-\u2013\u2014")


def _aside(text: str) -> str:
    """What Chicago says about a camera: "Arrives after OIS"."""
    text = _tidy(text)
    for pattern, words in _SPELLED:
        text = pattern.sub(words, text)
    return _small(" ".join(text.split()))


def _small(text: str) -> str:
    """Without the capitals of a heading: "Shooting Officer 1" is a role, not
    somebody's name. "McIlvain" and "PVM" keep theirs, and "MELLOCH" one."""
    if re.search(r"\b(?:Street|St|Avenue|Ave|Boulevard|Blvd|Road|Rd|Drive|Way|Lane|Place|Hills|Center)\b", text):
        return text
    text = re.sub(rf"\b(?!(?i:{MONTH}) \d)[A-Z][a-z']*(?![A-Za-z])", lambda m: m[0] if m[0].isupper() else m[0].lower(), text)
    return re.sub(r"\b[A-Z]{5,}\b", lambda m: m[0].capitalize(), text)


def _number(text: str) -> tuple[str, str]:
    """A leading number of a camera, and the rest: "2 | After OIS"."""
    m = re.match(r"\s*(?:-(?=\d))?(?:video\s*)?#?\s*(\d{1,3})\b(?![:.]\d)(?: #(\d{1,3})\b)?", text, re.I)
    if not m:
        return "", text
    return m[1] + (f" ({m[2]})" if m[2] else ""), text[m.end():]


# The words of a police file name that are not anybody's or any place's name.
_UPPER = {"us", "u.s", "u.s.", "dc", "nw", "ne", "sw", "se", "cdu", "mpd", "pa", "uscp", "ecd", "apo"}
_LOWER = set(
    "a act activity acts affray and arrest assault assembly assist at bldg building complex demonstration deployment disorderly felony grounds"
    " in injury of officer on platoon police protest rapid response riot rioting riotous riots scene seen the threats to unit video with".split()
)


def _oclock(m: re.Match) -> str:
    hour = int(m[1])
    return f", {hour % 12 or 12}:{m[2]} {'p.m.' if hour > 11 else 'a.m.'}"


def _filed(title: str) -> str:
    """A file name in words: "20210106-RIOTOUS_ACTS-US_CAPITOL_COMPLEX-2 (10)",
    or "Axon_Body_3_Video_2021-01-06_1745" from the camera itself."""
    text = re.sub(r"^Axon Body \d Video\b", "Body camera", title.replace("_", " ").strip())
    text = re.sub(r"\s*-?\s*\b20\d\d-\d\d-\d\d (\d\d)(\d\d)\b", _oclock, text)
    text = re.sub(r"^\W*(?:\d{5,10}|20\d\d[-.]\d\d[-.]?\d\d|\d\d \d\d 20\d\d|20\d\d(?=-\D))(?!\d)\W*", "", text)
    text = re.sub(r"\s*-*\s*\b20\d\d-\d\d-\d\d\b", ",", text)
    text = re.sub(r"\s*-+\s*(?=\d+\b(?! \w))", " ", text)  # "COMPLEX-2" is the second of them
    text = re.sub(r"(?<!\d)\s*(?:-+\s*)+|\s*(?:-+\s*)+(?!\d)", ", ", text)
    words = [w if re.fullmatch(r"[ap]\.m\.|camera", w) else w.upper() if w.lower() in _UPPER else w.lower() if w.lower() in _LOWER else w.capitalize() for w in re.findall(r"[\w.']+|[^\w.']+", text)]
    text = " ".join("".join(words).split()).strip(" ,")
    return text[:1].upper() + text[1:]


@lru_cache(maxsize=20000)
def camera(label: str) -> tuple[str, str]:
    """(kind of camera, its name in plain words) from what an agency calls a recording.

    Somebody's rank and name without a camera gives the kind "person": whether
    that is a body camera depends on what the page says.
    """
    if "_" in label and not re.search(r"\w \w", label) or re.match(r"\W*\d{6,10}(?:-\w|$)", label):
        name = _filed(label)
        return "body" if name.startswith("Body camera") else "other", name or "Video"
    text = _LOG.sub("", " ".join(html.unescape(label).replace("_", " ").split()))
    if not text:
        return "other", "Video"
    text = _AFTER.sub("", " ".join(_CASE.sub(" ", _HEAD.sub("", _AGAIN.sub("", text))).split())).replace("OFFICER", "Officer")
    if not re.search(r"\w", text) or _DAY.fullmatch(re.split(r"\s[-\u2013\u2014]\s", text)[-1]):
        return "", "Briefing"  # titled with nothing but what happened, where and when
    text, *asides = [part.strip() for part in text.split("|")]
    asides = [a for a in asides if a]
    if third := _THIRD.search(text):
        number, rest = _number(text[third.end():])
        name, kind = "Other camera", "fixed"
        said = [rest.strip(), *asides] if rest.strip() else asides
        if said and re.search(r"\bBWC\b|\bbody worn\b", said[0], re.I):
            name, kind = ("Sheriff's body camera" if "sheriff" in said[0].lower() else "Another agency's body camera"), "body"
        elif said and re.match(r"(?:cell ?phone|bystander)", said[0], re.I):
            name, kind = "Phone", "phone"
        elif said and said[0].lower() in _PLACES:
            name = _PLACES[said[0].lower()]
        elif residential := re.search(r"residential", third[0], re.I):
            name, said = _PLACES[residential[0].lower()], ["", *said]
        else:
            said = ["", *said]
        if kind == "body" and not re.search(r"\bBWC\b", said[0], re.I):  # "3rd party Body Worn Camera 2"
            number, _ = _number(BODY.sub("", said[0], count=1))
        if n := re.fullmatch(r"\W*(\d{1,3})", said[0]):  # "3rd Party Video #1 2"
            number, said = f"{number} ({n[1]})" if number else n[1], ["", *said[1:]]
        return kind, _name(name, number, said[1:])
    hits = [(m.start(), n, kind, name, m) for n, (kind, name, pattern) in enumerate(_FOUND) if (m := pattern.search(text))]
    if not hits:
        if m := _PERSON.search(text):
            return "person", _name("", "", [_people(text[m.start():]), *map(_aside, asides)], raw=True)
        if re.fullmatch(r"Officer[- ]Involved Shooting\b[^-\u2013]*", text):
            return "", "Briefing"
        tail = re.split(r"\s[-\u2013\u2014]+\s*|\s*[-\u2013\u2014]+\s", text)[-1]
        number, rest = _number(tail)
        if number and not rest.strip():
            return "other", f"Video {number}"
        plain = "" if re.fullmatch(r"\W*(?:video|clip)s?\b(?:\s*(?:video|clip)s?)?\W*", tail, re.I) else _tidy(tail)
        if re.match(r"(?:the )?incident (?:occurs|begins|starts)\b", plain, re.I):
            return "other", f"Video, {plain[:1].lower()}{plain[1:]}"
        return "fixed" if re.search(r"\bcam(?:era)?\b", plain, re.I) else "other", plain[:1].upper() + plain[1:] if plain else "Video"
    # "Dispatch Audio" is audio and "ICC Officer 2, audio" a car. The first word
    # decides, and of two that start together the one listed first.
    start, _, kind, name, m = min(hits, key=lambda h: h[:2])
    before, after = text[:start], text[m.end():]
    if kind == "audio":
        said = re.sub(r"(?<=[a-z])(?=\d|(?-i:A)udio)", " ", _tidy(text[start:]))
        said = re.sub(r"\b(?:CNT|crisis negotiation team)\b", "Negotiators'", re.sub(r"\s+-\s*", ", ", said), flags=re.I)
        if person := _PERSON.search(said):
            said = _small(said[: person.start()]) + _people(said[person.start():])
        else:
            said = _small(said)
        return kind, said[:1].upper() + said[1:]
    after, whose = _ENDS.sub("", after), _WHOSE.search(before)
    if kind == "" and not re.search(r"\w", _NOISE.sub("", after)):
        return kind, name
    # The camera can be named before or after the person: "Sgt Liadka BWC".
    rest = _NOISE.sub(" ", after, count=1) if re.match(r"\W*(?:cameras?|footage|videos?|clips?|recordings?)\b", after, re.I) else after
    if (name == "Interview" or not re.search(r"\w", rest)) and not _PERSON.search(rest) and (person := _PERSON.search(before)):
        rest = f" {before[person.start():]}{rest}"
    number, rest = _number(re.sub(r"^\W*of (?=[A-Z])", " ", rest))
    if whose:
        owner = whose[1].lower().removesuffix("s'").removesuffix("'s") + ("s" if whose[1].lower().endswith("ss'") else "")
        name = f"{owner.capitalize()} {name[:1].lower()}{name[1:]}"
    if name == "Phone" and m[0].lower().startswith("bystander"):
        name = "Bystander's phone"
    person = _PERSON.search(rest)
    # "BWC1 Mercadal" names somebody too.
    said = [_people(rest) if person else _tidy(rest) if kind == "body" and re.fullmatch(r"\W*[A-Z][a-z]+\W*", rest) else _aside(rest)]
    if kind == "body" and person and not number:
        return kind, _name("", "", [*said, *map(_aside, asides)], raw=True)
    return kind, _name(name, number, [*said, *map(_aside, asides)], raw=True)


def _people(text: str) -> str:
    """"Ofc Sargent" as "Officer Sargent", and "Officer1" as "Officer 1"."""
    text = re.sub(r"(?<=\w)\s+[-\u2013\u2014]\s*(?=\w)|(?<=\w)[-\u2013\u2014]\s+(?=\w)", ", ", text)
    text = re.sub(r"\b(?:NYPD|S\.?W\.?A\.?T\.?)\s+", "", _tidy(re.sub(rf"\b({_RANK})\s*#?(\d)", r"\1 \2", text)))
    for short, full in (("Ofc", "Officer"), ("Offcr", "Officer"), ("Off", "Officer"), (r"P\.?O", "Officer"), ("Sgt", "Sergeant"), ("Det", "Detective"), ("Lt", "Lieutenant"),
                        ("Cpl", "Corporal"), ("Dep", "Deputy"), ("Capt", "Captain"), ("Tpr", "Trooper"), ("Ptlm", "Patrolman")):
        text = re.sub(rf"\b{short}(s?)\b\.?", rf"{full}\1", text)
    return text


def _name(camera: str, number: str, said: list[str], raw: bool = False) -> str:
    parts = [f"{camera} {number}".strip(), *(said if raw else map(_aside, said))]
    text = ", ".join(p for p in parts if p)
    return text[:1].upper() + text[1:]


# What each site's pages look like

def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).replace("\u200b", "").split())


def at(address: str, label: str = "", **more) -> Recording | None:
    """The recording behind the address of a player or a link."""
    address = unquote(html.unescape(address))
    if m := re.search(r"\bvimeo\.com/(?:video/)?(\d{6,})(?:(?:/|\?(?:[^\s\"']*&)?h=)([0-9a-f]{8,}))?", address):
        return Recording(f"vimeo:{m[1]}", f"https://vimeo.com/{m[1]}" + (f"/{m[2]}" if m[2] else ""), label, **more)
    if video := youtube_id(address):
        return Recording(f"yt:{video}", watch_url(video), label, video, **more)
    if m := re.fullmatch(r"https://[^\s\"']+/([\w.-]+)\.mp4", address):  # a file on the agency's own site
        return Recording(f"file:{m[1]}", address, label, **more)
    if m := re.fullmatch(r"(https://s7d1\.scene7\.com/is/content/)([^\"'?]+?)(-\d+x\d+-\d+k)", address):
        return Recording(f"file:{m[2]}", m[1] + quote(m[2] + m[3]), label, **more)
    return None


def _chicago(page: str) -> list[Recording]:
    """One hidden box for each recording. Those without a Vimeo player are audio."""
    shown = set(re.findall(r"player\.vimeo\.com/video/(\d+)", page))
    boxes = re.findall(r'<h4 class="modal-title" id="label(\d+)">(.*?)</h4>', page, re.S)
    return [Recording(f"vimeo:{i}", f"https://vimeo.com/{i}", _text(label)) for i, label in boxes if i in shown]


_SAYS_WHO = re.compile(rf"{_PERSON.pattern}|{'|'.join(pattern.pattern for _, _, pattern in _FOUND)}", re.I)


def _new_york(page: str) -> list[Recording]:
    """A heading over each player, and a title in it: "Win Rozario: Officer Alongi"."""
    found, heading = [], ""
    for m in re.finditer(r"<h([1-6])\b[^>]*>(.*?)</h\1>|<iframe\b([^>]*)>", page[max(0, page.find("<main")):], re.S):
        if m[2] is not None:
            heading = _text(m[2]) or heading
            continue
        source, title = re.search(r'\bsrc="([^"]*)"', m[3]), re.search(r'\btitle="([^"]*)"', m[3])
        name = html.unescape(title[1]).rpartition(": ")[2] if title else ""
        # A few headings only repeat whose death it was, or count: "Video 4".
        best = next((x for x in (heading, name) if _SAYS_WHO.search(x)), heading or name)
        if source and (recording := at(source[1], best)):
            found.append(recording)
    return found


def _judicial_watch(page: str) -> list[Recording]:
    """Everything the page plays is in one list in its script."""
    start = page.find("window.JWVimeoVideos = ")
    if start < 0:
        return []
    videos, _ = json.JSONDecoder().raw_decode(page, start + len("window.JWVimeoVideos = "))
    return [r for v in videos if (r := at(v["embed"], v["title"], length=v.get("duration") or None, worn=True))]


def _players(page: str) -> list[Recording]:
    """Players anywhere on the page, files it plays itself, and links that open a player."""
    found = []
    for m in re.finditer(
        r'<iframe\b([^>]*)>|<source\b[^>]*?\bsrc="([^"]+\.mp4)"|<a\b[^>]*?\bhref="([^"]*player\.vimeo\.com[^"]*)"[^>]*>(.*?)</a>', page, re.S
    ):
        source = re.search(r'\bsrc="([^"]*)"', m[1])[1] if m[1] and 'src="' in m[1] else m[2] or m[3] or ""
        if recording := at(source, _text(m[4] or "")):
            found.append(recording)
    return found


_NUMBERED = re.compile(r"\s+-\s+(?:MPD\s+)?incident\s+[\d-]+$", re.I)


def _minneapolis(page: str) -> list[Recording]:
    """A player is named by the heading above it, a link by its own text."""
    found, heading, below = [], "", 0
    main = page[max(0, page.find("<main")):]
    for m in re.finditer(r'<h2\b[^>]*>(.*?)</h2>|<iframe\b[^>]*?\bsrc="([^"]+)"|<a\b[^>]*?\bhref="([^"]+)"[^>]*>(.*?)</a>', main, re.S):
        if m[1] is not None:
            heading, below = _NUMBERED.sub("", _text(m[1])), m.end()
        elif r := at(html.unescape(m[2] or m[3]).strip()):
            # "Officer Walsh body-camera video analyzed" is the same video with remarks in it.
            label = re.sub(r"\s+body-camera video analyzed$", ", analyzed", _text(m[4] or ""))
            if camera(label)[0] == "other":  # "View the footage"
                label = heading + ", edited" * ("has been edited" in _text(main[below : m.start()]))
            found.append(replace(r, label=label))
    return found


def _san_francisco(page: str) -> list[Recording]:
    """The police put the raw video on Vimeo. The city's channel has the town
    hall, where shortened versions of it are shown. Older pages name each camera."""
    main = page[max(0, page.find("<main")):]
    whole = "Raw video" if re.search(r"\braw video\b", _text(main), re.I) else "Briefing"
    found: dict[str, Recording] = {}
    links = re.findall(r'<a\b[^>]*?\bhref="([^"]+)"[^>]*>(.*?)</a>', main, re.S)
    for address, label in links + [(src, "") for src in re.findall(r'<iframe\b[^>]*?\bsrc="([^"]+)"', main)]:
        r, label = at(html.unescape(address).strip()), _text(label)
        if r and camera(label)[0] in ("body", "fixed"):
            found[r.id] = replace(r, label=label)
        elif r:
            meeting = r.youtube_id or re.search(r"\btown hall meeting$", label, re.I)
            found.setdefault(r.id, replace(r, label="Town hall" if meeting else whole))
    return list(found.values())


_LINK = re.compile(r'<a\b[^>]*?\bhref="([^"]+)"[^>]*>(.*?)</a>', re.S)
# What a report says about a recording ends at a bracket, a semicolon or the end
# of the sentence, but not after "Lt." or an initial.
_REMARK = re.compile(
    r"[\[\];]|(?<!\b[A-Z]\.)(?<!\b(?:Dr|Jr|Sr|Mr|Ms|Lt)\.)(?<!\b(?:Sgt|Det|Mrs)\.)(?<!\b[ap]\.m\.)(?<=[.!?])[\"\u201d]?\s+(?=[\"\u201c(]?[A-Z\x02])"
)
_TO_SEE = re.compile(r"^.*?\bto (?:view|review|see|watch|hear|listen to|play)\s+", re.I | re.S)
_DEVICES = [(name, re.compile(pattern, re.I)) for name, pattern in (
    ("BWC", BODY.pattern + r"|\bbody[\s-]*worn\b"),
    ("MVR", r"\bMVR|\bmotor vehicle (?:recorder|recording|camera)|\bdash[\s-]*(?:board[\s-]*)?cam|\bcruiser\b"),
    ("drone", r"\bdrone\b"),
    ("interview", r"\binterview\b|\brecorded (?:statement|comments)\b"),
    ("phone call with negotiators", r"\bHNT\b"),
    ("911 call", r"\b911\b"),
    ("dispatch call", r"\bdispatch\b"),
    ("police radio", r"\bradio\b|\btransmission\b"),
    ("Instagram video", r"\bInstagram\b"),
    ("video from an iPad", r"\biPad\b"),
    ("bystander", r"\b(?:bystander|citizen|civilian|witness)\b"),
    ("cell phone", r"\bcell ?phone\b"),
)]
_SHOWN = [(name, re.compile(pattern, re.I)) for name, pattern in (
    ("frame by frame", r"\bframe[\s-]?by[\s-]?frame\b"), ("slow motion", r"\bslow[\s-]?motion\b"), ("wide angle", r"\bwide[\s-]angle\b"),
)]
_NO_NAME = rf"(?:{_RANK}|BWCs?|MVRs?|USSS|OIT|OIG|Body|Motor|Car|Cruiser|Dash|Vehicle|Camera|Video|On|In|At|The|And|As|He|She|When|After)\b"
_RANKED = re.compile(
    rf"\b({_RANK})\s+(?:First Class\s+)?((?:(?!{_NO_NAME})(?:[A-Z]\.\s?|[A-Z][\w-]+\s+)){{0,2}})(?!{_NO_NAME})((?:[A-Z]['\u2019])?[A-Z][\w-]+)"
)


@lru_cache(maxsize=2)
def _report(page: str) -> tuple[dict[str, str], dict[str, str], list[Recording]]:
    """What a report says where it links each recording, whom it names with a
    rank, and the recordings."""
    found: list[Recording] = []

    def mark(m: re.Match) -> str:
        r, words = at(m[1]), _text(m[2])
        # An address that is written out is often only a source in a footnote.
        if not r or r.youtube_id and words.startswith("http"):
            return m[2]
        words = "" if re.fullmatch(r"(?:click )?here\W*|http\S+", words, re.I) else words
        found.append(r if r.youtube_id else replace(r, label=words))
        return words + f"\x02{len(found) - 1}\x03"

    text = _text(_LINK.sub(mark, page))
    said: dict[str, str] = {}
    cuts = [0, *(m.end() for m in _REMARK.finditer(text)), len(text)]
    for start, end in zip(cuts, cuts[1:]):
        for m in re.finditer(r"\x02(\d+)\x03", text[start:end]):
            # "To view his BWC, click here" or "Click here to view his BWC".
            before, after = (re.sub(r"\x02\d+\x03", "", part) for part in (text[start : start + m.start()][-300:], text[start + m.end() : end][:300]))
            said.setdefault(found[int(m[1])].id, _TO_SEE.sub("", before if re.sub(r"(?i)\bclick\b|\band\b|\W", "", before) else after))
    return said, _ranked(text), found


def _ranked(text: str) -> dict[str, str]:
    """Whom a text names with a rank: {"hebert": "Officer Hebert"}."""
    ranks: dict[str, Counter] = {}
    for m in _RANKED.finditer(text):
        rank = _people(m[1].removeprefix("Police ").removesuffix("s"))
        given = [w for w in m[2].split() if not w.endswith(".")][-1:]
        for name in {m[3], " ".join([*given, m[3]])}:  # "Dos Santos" can be a first and a last name
            ranks.setdefault(_letters(name), Counter())[f"{rank} {name}"] += 1
    return {key: times.most_common(1)[0][0] for key, times in ranks.items()}


def _letters(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())


def said_of(report: str) -> dict[str, str]:
    """What a report says where it links each recording."""
    return _report(report)[0]


def _connecticut(page: str) -> list[Recording]:
    """Reports of the inspector general say "To view Officer Hebert's BWC, click here"."""
    return _report(page)[2]


def _in_connecticut(r: Recording, page: str) -> str:
    """What to call one of these recordings: "BWC Officer Hebert". The names they
    have on YouTube ("Hebert_BWC2") say it best, and the report has the ranks."""
    remarks, people, _ = _report(page)
    said, title = remarks.get(r.id, ""), re.sub(r"[_+&]+", " ", r.label)
    title = re.sub(r"(?<=BWC|MVR)(?=\d)|(?<=[a-z])(?=\d)", " ", title)

    def devices(text: str) -> list[str]:
        hits = [(m.start(), name) for name, pattern in _DEVICES if (m := pattern.search(text))]
        return [name for _, name in sorted(hits)]

    named = devices(title)
    # A picture from the car with the sound of the body camera is still from the car.
    device = "MVR" if "MVR" in named else (named or devices(said) or [""])[0]
    aside = "".join(f" | {name}" for name, pattern in _SHOWN if pattern.search(f"{title} {said}"))
    if not named and {"BWC", "MVR"} <= {*devices(said)} and re.search(r"\bside[\s-]by[\s-]side\b", said, re.I):
        return "BWC | side by side with car camera"
    if device in ("BWC", "MVR") or not named and any(_letters(w) in people for w in title.split()):
        words = [w for w in title.split() if len(w) > 2 and not re.match(_NO_NAME, w, re.I)]
        ranked, who = _RANKED.search(said), ""
        for w in words:
            initial = m[1] if (m := re.search(rf"\b([A-Z])(?: (?={re.escape(w)}\b)|(?=[A-Z][a-z]))", title)) and (w.startswith(m[1]) or m[0].endswith(" ")) else ""
            if who := people.get(_letters(w)) or initial and people.get(_letters(w[1:]), ""):
                if ranked and ranked[3].startswith(who.split()[-1] + "-"):  # "Rivera" for Officer Rivera-Colon
                    who = f"{who.rsplit(maxsplit=1)[0]} {ranked[3]}"
                elif initial:  # two officers with one surname
                    who = who.replace(" ", f" {initial}. ", 1)
                break
        if not who and ranked:
            who = _people(ranked[0])
        if not who and (m := re.search(r"\b([A-Z][\w-]+)['\u2019](?:s\b|(?=\s))", said)):
            who = people.get(_letters(m[1]), "")
        if not who and device == "BWC":
            who = next((w for w in words if re.fullmatch(r"[A-Z][\w'\u2019-]*[a-z]", w)), "")
        if not who and (m := re.search(r"\b(?:back|inside|lockup)\b", title, re.I)):
            who = m[0].lower()
        return f"{device} {who}".strip() + aside
    if device:
        return device + aside
    # What is left are cameras on buildings, named after the place.
    place = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", title.replace("Cityof", "City of "))
    place = " ".join(re.sub(r",.*|\b(?:Vid(?:eo)?|View|Trim|zoomed)\b|(?:\b|(?<=\d))Red(?:acted)?\b|(?<=\w) Cam(?:era)?\b", "", place, flags=re.I).split())
    if not place or re.search(r"\d{6}|(?:\b\d+ ){3}|\b(?:fight|incident|episode)\b|\d[a-z]{3}", place, re.I):
        return "Security camera"
    return place[:1].upper() + place[1:] if re.search(r"\bcamera\b", place, re.I) else f"{place} camera"


def _delaware(page: str) -> list[Recording]:
    """Links like "Video: Body-worn camera footage from Ptlm. Cannon", or in older
    reports a player with such a line below it."""
    found, people = [], _ranked(_text(page))
    for m in re.finditer(r'<a\b[^>]*?\bhref="([^"]+)"[^>]*>(.*?)</a>|<iframe\b[^>]*?\bsrc="([^"]+)"[^>]*>\s*</iframe>\s*<p>(.*?)</p>', page, re.S):
        if r := at(m[1] or m[3]):
            found.append(replace(r, label=_in_delaware(_text(m[2] or m[4]), people)))
    return found


def _in_delaware(label: str, people: dict[str, str]) -> str:
    text = re.sub(r"\bcameral\b", "camera", re.sub(r"^Video:\s*|\.$|(?<=\d) o[fr] \d$", "", label))
    kind = camera(text)[0]
    if kind not in ("body", "car", "fixed") or not re.search(r"\bfootage\b|\bsurveillance\b", text, re.I):
        return re.sub(r"\bfootage from V\d\b", "of a victim", re.sub(r"\bvehicle recorder footage$", "camera", re.sub(r"^Audio from ", "", text)))
    # "Franck MVR Footage", "Body Worn Camera Footage: Schuele"
    rest = re.sub(r"\(MVR\)|\b(?:body[\s-](?:worn )?cam(?:era)?|in-car camera|motor vehicle recorder|MVR|surveillance|video|footage|from)\b", " ", text, flags=re.I)
    rest = " ".join(rest.split()).strip(" :\u2013-").removesuffix("\u2019s")
    if kind == "fixed":
        named = f"{rest} camera" if rest[:1].isupper() or rest[:1].isdigit() else f"Surveillance video | {rest}"
        return named if camera(named)[0] == kind else "Security camera"
    name = re.sub(r"\W*\d*$", "", rest)
    who = "" if name.isupper() else rest.replace(name, people.get(_letters(name), name))  # "NCCPD" is nobody
    return f"{'BWC' if kind == 'body' else 'MVR'} {who}".strip()


def _illinois(files: str) -> list[Recording]:
    """One video in three sizes, in the list that the page's player asks for."""
    sizes = re.findall(r'"dy":"(\d+)","bitrate":"\d+","id":"([^"]+)"', files)
    length = re.search(r'"Video_Length":"([\d.]+)"', files)
    largest = max(sizes, key=lambda size: int(size[0]), default=None)
    found = largest and at(f"https://s7d1.scene7.com/is/content/{largest[1]}", length=round(float(length[1])) if length else None)
    return [found] if found else []


_SITES: dict[str, Callable[[str], list[Recording]]] = {
    "www.chicagocopa.org": _chicago,
    "ag.ny.gov": _new_york,
    "www.judicialwatch.org": _judicial_watch,
    "www.cityofsacramento.gov": _players,
    "coloradosprings.gov": _players,
    "southportland.gov": _players,
    "www.sanfranciscopolice.org": _san_francisco,
    "www.minneapolismn.gov": _minneapolis,
    "portal.ct.gov": _connecticut,
    "attorneygeneral.delaware.gov": _delaware,
    "ispvideos.illinois.gov": _illinois,
}
# Sites whose recordings are better named once YouTube's name for them is known.
_CALLED: dict[str, Callable[[Recording, str], str]] = {"portal.ct.gov": _in_connecticut}


def readable(url: str) -> bool:
    return urlparse(url).hostname in _SITES


def behind(url: str, page: str) -> str | None:
    """Where a page's player gets its list of files, if the page does not name them."""
    if urlparse(url).hostname == "ispvideos.illinois.gov" and (m := re.search(r'\bdata-asset-path="([^"]+)"', page)):
        return f"https://s7d1.scene7.com/is/image/{quote(html.unescape(m[1]))}?req=set,json,UTF-8"
    return None


def called(url: str, page: str, r: Recording) -> str:
    """What to call a recording of a release page."""
    name = _CALLED.get(urlparse(url).hostname or "")
    return name(r, page) if name else r.label


def on_page(url: str, page: str) -> tuple[list[Recording], list[str]]:
    """The recordings a release page plays, and the YouTube playlists that hold more."""
    page = re.sub(r'(<source\b[^>]*?\bsrc=")(?=/[^/])', rf"\1https://{urlparse(url).hostname}", page)
    found = {r.id: r for r in reversed(_SITES[urlparse(url).hostname](page))}
    lists = re.findall(r"youtube(?:-nocookie)?\.com/[^\"'<>\s]*?playlist\?(?:[^\"'<>\s]*?&)?list=(PL[\w-]+)", unquote(html.unescape(page)))
    return list(reversed(found.values())), list(dict.fromkeys(lists))
