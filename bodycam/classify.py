"""Decide whether an upload is incident footage, and pull out what it says.

Agencies post recruiting ads, press conferences and holiday messages to the
same channels as incident footage, so every upload is filtered on its title
first and its description second. Many videos of arrests and rescues say in
neither that a body camera filmed them. Those are left for the picture to decide.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .evidence import about_cameras, is_talk, says_so

_FOOTAGE = re.compile(
    r"\bbody[\s-]*(?:worn)?[\s-]*cam(?:era)?s?\b|\bbodycams?\b|\bBWC\b"
    r"|\blapel (?:cam(?:era)?s?|footage|video)\b|\bdash[\s-]*cam(?:era)?s?\b|\bin[\s-]car (?:camera|video)\b",
    re.I,
)
_INCIDENT = re.compile(
    r"\bcritical incident\b|\bofficers?[\s-]*involved\b|\bdeputy[\s-]*involved\b"
    r"|\bin[\s-]custody death\b|\buse[\s-]of[\s-]force\b|\bNRF[\s-]?\d+|(?-i:\bCICB\b)",  # "critical incident community briefing"
    re.I,
)
# Upper case only: "ois" is a fragment of ordinary words in other languages.
_OIS = re.compile(r"\bOIS\b")

# About cameras or the agency rather than an incident.
_NOT_INCIDENT = re.compile(
    r"\brecruit|\bnow hiring\b|\bjoin (?:our|the) team\b|\bpodcast\b"
    r"|\b(?:commission|community|council|committee) meeting\b|\bforums?\b|\btown hall\b|\btraining\b|\bacademy\b"
    r"|\bshooting dashboard\b|\b(?:committee|public|council|budget) hearing\b|\bawards ceremony\b|\baward video\b|\b(?:year|20\d\d) highlights\b"
    r"|\bnational (?:law enforcement|police) (?:day|week)\b|\bweekly wrap|\bannounc(?:es?|ing) the (?:deployment|launch|rollout) of\b|\binside look\b|\bmake a difference\b|\blearn CPR\b|\bwhat it['\u2019]?s like to be\b",
    re.I,
)

# Released alongside footage, but not footage.
_NOT_VIDEO = re.compile(r"\b911 (?:call|audio)|\bradio (?:traffic|audio)\b|\bdispatch audio\b|\bsurveillance\b|\bstill photo", re.I)
_INCIDENT_VIDEO = re.compile(r"\bincident (?:video|briefing)|\bcommunity briefing", re.I)
# "RTR17-00014", "MRNZ0197", "2024-3316": the text says what it is.
_NUMBER = re.compile(r"(?:[A-Z]{2,6}[\s-]{0,3})?\d[\d\s./#-]*")
# A mayor's or a weekly briefing may show a clip, but is not about an incident.
_ROUTINE = re.compile(
    r"\b(?:(?:bi-?)?weekly|daily|monthly) (?:(?:press|news|media) (?:briefing|conference)|presser)\b"
    r"|\bmayor\b[\w .'\u2019-]*['\u2019]s (?:press|news|media) (?:briefing|conference)\W*"
    r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w* \d|\d|$)",
    re.I,
)
# "News Briefing - Release of Video in Officer-Involved Shooting"
_SHOWS_VIDEO = re.compile(
    r"\bvideos? (?:release[ds]?|shown|used)\b|\breleas(?:e|es|ed|ing) (?:of )?(?:the )?videos?\b|\b(?:and|with|&) videos? (?:of|on|from|regarding)\b", re.I
)

_TOPICS: tuple[tuple[str, str, re.Pattern], ...] = tuple(
    (key, label, re.compile(pattern, re.I))
    for key, label, pattern in (
        ("shooting", "Shootings", r"\bshooting|(?<!mentioned a )(?<!threatened a )\bshoot-?outs?\b|\b(?:gun)?shots? fired|(?-i:(?<![A-Za-z])OIS(?![A-Za-z]))|\bgunfire|\bfirearm discharge|\bdischarg\w+ (?:of )?(?:a |their |his |her )?(?:fire|w)?(?:arm|eapon)|\buse of deadly force"),
        ("pursuit", "Chases", r"\bpursuit|\bchas(?:e[sd]?|ing)\b|\bflee(?:s|ing)?\b|\bfled\b"),
        ("crash", "Crashes", r"\bcrash|\bcollision|\bcollid|\bhit[\s-]and[\s-]run"),
        ("force", "Use of force", r"\buse[\s-]of[\s-](?:deadly )?force|(?-i:\bUOF\b)|\btasers?\b|\btased\b|\bneck restraint|\binjury during an arrest|\bexcessive force"),
        ("dui", "DUI", r"\bD[UW]I+\b|(?-i:\bO[WV]I\b)|\b(?:drunk|impaired|intoxicated) driv|\bdriving under the influence"),
        ("stop", "Traffic stops", r"\btraffic stop|\bpull(?:s|ed|ing)? over|\bvehicle stop"),
        ("theft", "Theft and robbery", r"\btheft|\bthie(?:f|ves)\b|\bsteal|\bstol(?:e|en)\b|\bburglar|\brobb(?:er|ed|ing)|\bshoplift|\bcarjack"),
        ("drugs", "Drugs", r"\bdrugs?\b|\bnarcotic|\bfentanyl|\bcocaine|\bmeth(?:amphetamine)?\b|\bmarijuana|\btraffickin|\bpounds of\b"),
        ("k9", "Police dogs", r"\bK-?9s?\b|\bcanines?\b|\bpolice dog"),
        ("rescue", "Rescues", r"\brescu|\bsaved?\b|\blife[\s-]?saving|\bmissing (?:child|boy|girl|man|woman|person)|\bCPR\b"),
        ("custody", "Deaths in custody", r"\bin[\s-]custody (?:death|incident)|\bcustody death|\bdeath in custody|\bjail death"),
        ("protest", "Protests", r"\bprotest|\bdemonstrations?\b|\briot|\bcivil unrest"),
    )
)
# What agencies call a shooting, a death or a serious injury without saying which.
_CRITICAL = re.compile(r"\bcritical incident|(?-i:\bCICB\b)|\b(?:officer|deputy|trooper|agent|police)s?[\s-]*involved (?:critical )?incident", re.I)
# "known" is not read out of the words: the names file says which cases those are.
TOPICS = {key: label for key, label, _ in _TOPICS} | {"critical": "Critical incidents", "known": "Well-known cases"}


def topics(title: str, description: str = "") -> tuple[str, ...]:
    """What kind of incident it was. A title that says so outranks the description."""
    found = tuple(key for key, _, pattern in _TOPICS if pattern.search(title))
    found = found or tuple(key for key, _, pattern in _TOPICS if pattern.search(description[:600]))
    return found or (("critical",) if _CRITICAL.search(f"{title}\n{description[:600]}") else ())


_MONTHS = (
    "january february march april may june july august "
    "september october november december"
).split()
MONTH = "|".join("sept?(?:ember)?" if m == "september" else f"{m[:3]}(?:{m[3:]})?" for m in _MONTHS)
_LONG_DATE = re.compile(rf"\b({MONTH})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I)
_SHORT_DATE = re.compile(r"\b(\d{1,2})([/.-])(\d{1,2})\2(\d{4}|\d{2})\b")
_ISO_DATE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
WEEKDAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
# "SAN ANTONIO (October 12, 2022) \u2013" is when the agency wrote this, not when it happened.
# So is the day that a court let it release the video.
_DATELINE = re.compile(
    rf"(?:\b(?:[A-Z][\w.'\u2019-]*,?\s+){{1,4}}\((?i:{MONTH})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}\)\s*[-\u2013\u2014:]"
    # "Puyallup, WA \u2014 September 24, 2026 \u2014 On September 23, 2026, ..."
    rf"|\b[A-Z][\w.'\u2019-]*(?: [A-Z][\w.'\u2019-]*){{0,2}},\s+[A-Z][A-Za-z]{{1,4}}\.?\s*[-\u2013\u2014]+\s*(?i:{MONTH})\.?\s+\d{{1,2}},?\s+\d{{4}}\s*[-\u2013\u2014:]"
    # "Henderson, Nev. \u2013 (September 23, 2023) On September 22, 2023, ..."
    rf"|\b[A-Z][\w.'\u2019-]*(?: [A-Z][\w.'\u2019-]*){{0,2}},\s+[A-Z][A-Za-z]{{1,4}}\.?\s*[-\u2013\u2014]+\s*\((?i:{MONTH})\.?\s+\d{{1,2}},?\s+\d{{4}}\)"
    rf"|\b(?i:(?:news|press|media) release|release update|date|order filed on):?\s+(?:(?i:{'|'.join(WEEKDAYS)}),?\s+)?(?i:{MONTH})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}})"
)
# "September 26, 2025 - The chief speaks about a shooting that occurred on September 18, 2025."
_ONE_DAY = rf"(?:(?:{'|'.join(WEEKDAYS)}),?\s+)?(?:(?:{MONTH})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}|\d{{1,2}}/\d{{1,2}}/\d{{2,4}})"
_WRITTEN_ON = re.compile(rf"(?:(?:^|\n)\W*(?:update[d:]*\s+)?|\b(?:press|news) (?:conference|briefing)s? (?:(?:from|on|of|held)\s+)*){_ONE_DAY}", re.I)
_ON_A_DAY = re.compile(rf"\bon {_ONE_DAY}(?!,? the (?:\w+ )?chief of police authorized)", re.I)
# "December 31, 2026 / FOR IMMEDIATE RELEASE / Officers late Wednesday night shot ..."
_ON_A_WEEKDAY = re.compile(
    rf"\b(?:(?:on|late|early|last|[ap]\.?m\.?) ({'|'.join(WEEKDAYS)})|({'|'.join(WEEKDAYS)}) (?:morning|afternoon|evening|night))\b"
    rf"(?!,? (?:{MONTH}|\d))(?!.{{0,90}}\bwill\b)", re.I
)
_TODAY = re.compile(r"\b(?:today|tonight|this (?:morning|afternoon|evening))\b", re.I)
# "At 1:36 a.m., an officer ..." without a day was on the day it was written.
_SAME_DAY = re.compile(r"(?<!yesterday )(?<!last night )\bat (?:approximately |around |about |just (?:before|after) )?\d{1,2}(?::\d\d)? ?[ap]\.?m\b", re.I)
# "Friday, September 2" leaves the year to the reader.
_NO_YEAR = (
    rf"(?:\b(?P<weekday>{'|'.join(WEEKDAYS)})(?: (?:morning|afternoon|evening|night))?,?\s+)?\b(?P<month>(?-i:(?=[A-Z]))(?:{MONTH}))\.?"
    r"\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?\b(?!\s*(?:,?\s*\d{4}|[-/:]\s?\d|blo?c?k\b|hundred|precinct|percent|people|years?|days?))"
)
_NO_YEAR_TITLE = re.compile(_NO_YEAR, re.I)
_NO_YEAR_SAID = re.compile(rf"\b(?:on|of|from|regarding|occurred|happened|today|tonight|yesterday|(?:this )?(?:morning|afternoon|evening|night)),?\s+(?:the )?{_NO_YEAR}(?!.{{0,90}}\bwill\b)", re.I)

_SIDE = r"(?:[NS]\.?[EW]|[NSEW]|(?:North|South)(?:east|west)?|East|West)(?![\w'-])"
_WHERE = re.compile(
    rf"\b(\d{{1,6}}(?:-|\s)block (?:of )?(?:{_SIDE}\.? {{1,2}}|(?!{_SIDE}))[A-Z0-9][\w.'-]*(?: [A-Z][\w.'-]*){{0,4}})"
)
_HALF = re.compile(rf"\d+[- ]block (?:of )?{_SIDE}\.?")
# "Oak Street. Officers saw" goes on with the next sentence.
_STREET = re.compile(
    r".*? block (?:of )?\S+(?: \S+)*? (?:street|st|avenue|ave|road|rd|boulevard|blvd|drive|dr|lane|ln|court|ct|place|pl|way|circle|cir|parkway|pkwy|highway|hwy|terrace|trail)\b"
    r"(?:[.,]{0,2} (?:[NS]?[EW]|[NS]|(?:north|south)?(?:east|west)|north|south)\b| [B-HJ-Z]\b)?",
    re.I,
)


@dataclass(frozen=True)
class Verdict:
    keep: bool
    reason: str
    unsure: bool = False  # nothing in writing says what it is


def classify(title: str, description: str = "", *, curated: bool = False) -> Verdict:
    """Judge one upload. ``curated`` sources only ever publish incidents."""
    text = f"{title}\n{description}"

    names_footage = _FOOTAGE.search(title) or _INCIDENT_VIDEO.search(title)
    if _NOT_VIDEO.search(title) and not names_footage:
        return Verdict(False, "title names a recording other than camera footage")
    if about_cameras(title):
        return Verdict(False, "title is about cameras, not from one")
    # Agencies also play footage at a press conference. The text names it, or the picture shows it.
    if is_talk(title) and not (names_footage or _SHOWS_VIDEO.search(title)):
        if _ROUTINE.search(title):
            return Verdict(False, "title names a routine briefing")
        told = says_so(description)
        return Verdict(told, "text of a talk names camera footage" if told else "title names a talk", unsure=not told)
    if curated:
        return Verdict(True, "published on an incident release page")
    if _NOT_INCIDENT.search(title):
        return Verdict(False, "title is about the agency, not an incident")
    if _FOOTAGE.search(title):
        return Verdict(True, "title mentions camera footage")
    if _INCIDENT.search(title) or _OIS.search(title):
        return Verdict(True, "title names a critical incident")
    # A description often carries boilerplate, so it needs both signals.
    if _FOOTAGE.search(description) and _INCIDENT.search(text):
        return Verdict(True, "description mentions footage of an incident")
    if _NUMBER.fullmatch(title.strip()) and (_INCIDENT.search(description[:300]) or _OIS.search(description[:300])):
        return Verdict(True, "title is a number, description names a critical incident")
    return Verdict(False, "no sign of incident footage", unsure=True)


# File names have dates without marks: "CarWashShooting 10 09 21", "20220103 - 13", "OIS 011926".
_NOT_OF_A_BRIEFING = r"(?! (?i:(?:media|press|news) release|cib|briefing)\b)"
_BARE_DATES = (
    (re.compile(rf"(?<![\w-])(20[12]\d)([ -]?)([01]\d)\2([0-3]\d)(?![\w/]){_NOT_OF_A_BRIEFING}"), (1, 3, 4)),
    (re.compile(rf"(?<![\w/-])(?<!\d )([01]?\d) ([0-3]?\d) (20[12]\d|[12]\d(?! (?:20)?\d\d?\b))(?![\w/-])(?! ?(?:block|blk|hours|st|nd|rd|th)\b){_NOT_OF_A_BRIEFING}"), (3, 1, 2)),
    # "Dash Camera 2 01 14 2020"
    (re.compile(rf"(?<=\d )([01]\d) ([0-3]\d) (20[12]\d)(?![\w/-]){_NOT_OF_A_BRIEFING}"), (3, 1, 2)),
    (re.compile(rf"(?<![\w/-])([01]\d)([0-3]\d)((?:20)?[12]\d)(?![\w/-]){_NOT_OF_A_BRIEFING}"), (3, 1, 2)),
)


def _dates(text: str, latest: date, bare: bool = False) -> list[date]:
    """Every full date in a text up to a day, in the order they stand there."""
    found = [(m.start(), int(m[3]), month_number(m[1]), int(m[2])) for m in _LONG_DATE.finditer(text)]
    found += [(m.start(), int(m[4]) + 2000 if len(m[4]) == 2 else int(m[4]), int(m[1]), int(m[3])) for m in _SHORT_DATE.finditer(text)]
    found += [(m.start(), *map(int, m.groups())) for m in _ISO_DATE.finditer(text)]
    if bare and not found:
        text = text.replace("_", " ")
        found = [(m.start(), int(m[y]) % 100 + 2000, int(m[mo]), int(m[d])) for pattern, (y, mo, d) in _BARE_DATES for m in pattern.finditer(text)]
    days = [day for _, *ymd in sorted(found) if (day := valid_day(*ymd))]
    return [day for day in days if day.year >= 2005 and day <= latest]


def month_number(name: str) -> int:
    return next(n for n, month in enumerate(_MONTHS, 1) if month.startswith(name.lower()[:3]))


def valid_day(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _in_which_year(match: re.Match | None, released: date, off: int) -> date | None:
    """The year of "Friday, September 2", if only one fits what came out ``off`` days
    from ``released`` at most. An agency's release seldom takes longer than some months."""
    if match is None:
        return None
    earliest = released - timedelta(days=off + (90 if off > 40 else 270))
    days = [valid_day(year, month_number(match["month"]), int(match["day"])) for year in range(earliest.year, released.year + 2)]
    weekday = (match["weekday"] or "").lower()
    fit = [d for d in days if d and earliest <= d <= released + timedelta(days=off) and weekday in ("", WEEKDAYS[d.weekday()])]
    return fit[0] if len(fit) == 1 else None


def _on_a_weekday(text: str, written: date) -> date | None:
    """The day of "late Wednesday night" at the start of a text, seen from the day it was written."""
    said = _ON_A_WEEKDAY.search(text[:300])
    if not said or _TODAY.search(text[:said.start()]):
        return None
    return written - timedelta(days=(written.weekday() - WEEKDAYS.index((said[1] or said[2]).lower())) % 7)


def incident_date(title: str, description: str, published: datetime, off: int = 0) -> date | None:
    """Best guess at when the incident happened, never later than its release.

    ``off`` is how many days ``published`` may be wrong by.
    """
    released, latest = published.date(), published.date() + timedelta(days=off)
    # "12/5/25 release of the shooting from 11/22/25": what is shown came first.
    in_title = min(_dates(title, latest, bare=True), default=None) or _in_which_year(_NO_YEAR_TITLE.search(title), released, off)
    told = _DATELINE.sub(" ", description)
    in_text, back = next(iter(_dates(told, latest)), None), timedelta(days=730)  # A year off by ten is a typo.
    if in_text and (heading := _WRITTEN_ON.search(told[:400])) and in_text in _dates(heading[0], latest):
        rest = told[heading.end():][:900]
        later = [*_dates(" ".join(_ON_A_DAY.findall(rest)), latest), _on_a_weekday(rest, in_text)]
        in_text = next((day for day in later if day and timedelta(0) < in_text - day <= timedelta(days=400)), in_text)
    if not in_text:
        written = [day for m in _DATELINE.finditer(description) for day in _dates(m[0], latest)]
        in_text = _in_which_year(_NO_YEAR_SAID.search(told[:600]), written[0] if written else released, 0 if written else off)
        back = timedelta(days=45)  # "Back on Aug. 10" is where the story began.
        if not in_text and written and _SAME_DAY.search(told):
            in_text = written[0]
    # A title often has the day of the release. The text goes on with the incident's:
    # "On Tuesday, September 8, 2026, at approximately".
    if in_title and in_text and timedelta(0) < in_title - in_text <= back:
        # Early in a year people write the old one.
        return in_title if (in_title.month, in_title.day) == (in_text.month, in_text.day) else in_text
    return in_title or in_text


def incident_place(title: str, description: str) -> str | None:
    """The block the agency named, verbatim. Agencies round these themselves."""
    match = _WHERE.search(f"{title}\n{description}")
    return up_to_street(match[1]) if match else None


def read_again(place: str, title: str, description: str) -> str | None:
    """A stored place. Earlier versions could stop after the "North" of "North 7th
    Street", or read on into the next sentence."""
    now = incident_place(title, description)
    if now and now.startswith(place) or _HALF.fullmatch(place):
        return now
    return up_to_street(place) if ". " in place else place


def up_to_street(place: str) -> str:
    street = _STREET.match(place)
    return (street[0] if street else re.split(r"(?<=[a-z]{4})\. ", place)[0]).replace("  ", " ").rstrip(" .")
