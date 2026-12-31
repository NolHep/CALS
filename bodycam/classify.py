"""Decide whether an upload is incident footage, and pull out what it says.

Agencies post recruiting ads, press conferences and holiday messages to the
same channels as incident footage, so every upload is filtered on its title
first and its description second.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime

from .evidence import about_cameras

_FOOTAGE = re.compile(
    r"\bbody[\s-]*(?:worn)?[\s-]*cam(?:era)?s?\b|\bbodycams?\b|\bBWC\b"
    r"|\bdash[\s-]*cam(?:era)?s?\b|\bin[\s-]car (?:camera|video)\b",
    re.I,
)
_INCIDENT = re.compile(
    r"\bcritical incident\b|\bofficers?[\s-]*involved\b|\bdeputy[\s-]*involved\b"
    r"|\bin[\s-]custody death\b|\buse[\s-]of[\s-]force\b|\bNRF[\s-]?\d+",
    re.I,
)
# Upper case only: "ois" is a fragment of ordinary words in other languages.
_OIS = re.compile(r"\bOIS\b")

# About cameras or the agency rather than an incident.
_NOT_INCIDENT = re.compile(
    r"\brecruit|\bnow hiring\b|\bjoin (?:our|the) team\b|\bpodcast\b"
    r"|\b(?:commission|community|council|committee) meeting\b|\bforums?\b|\btown hall\b|\btraining\b|\bacademy\b"
    r"|\bshooting dashboard\b",
    re.I,
)

# Released alongside footage, but not footage.
_NOT_VIDEO = re.compile(
    r"\b911 (?:call|audio)|\bradio (?:traffic|audio)\b|\bdispatch audio\b|\bstatements?\b"
    r"|\b(?:press|news|media) (?:conference|briefing|availability)\b|\bpresser\b"
    r"|^update on\b|\bspeaks about\b|\bsurveillance\b|\bstill photo",
    re.I,
)
_HAS_VIDEO = re.compile(r"\bincident (?:video|briefing)|\bcommunity briefing", re.I)

_TOPICS: tuple[tuple[str, str, re.Pattern], ...] = tuple(
    (key, label, re.compile(pattern, re.I))
    for key, label, pattern in (
        ("shooting", "Shootings", r"\bshooting|\bshots? fired|(?-i:\bOIS\b)|\bgunfire|\bfirearm discharge|\bdischarg\w+ (?:of )?(?:a |their |his |her )?(?:fire|w)?(?:arm|eapon)|\buse of deadly force"),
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
_CRITICAL = re.compile(r"\bcritical incident|\b(?:officer|deputy|trooper|agent|police)s?[\s-]*involved (?:critical )?incident", re.I)
TOPICS = {key: label for key, label, _ in _TOPICS} | {"critical": "Critical incidents"}


def topics(title: str, description: str = "") -> tuple[str, ...]:
    """What kind of incident it was. A title that says so outranks the description."""
    found = tuple(key for key, _, pattern in _TOPICS if pattern.search(title))
    found = found or tuple(key for key, _, pattern in _TOPICS if pattern.search(description[:600]))
    return found or (("critical",) if _CRITICAL.search(f"{title}\n{description[:600]}") else ())


_MONTHS = (
    "january february march april may june july august "
    "september october november december"
).split()
_LONG_DATE = re.compile(
    r"\b(" + "|".join(f"{m[:3]}(?:{m[3:]})?" for m in _MONTHS) + r")\.?\s+"
    r"(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b",
    re.I,
)
_SHORT_DATE = re.compile(r"\b(\d{1,2})([/.-])(\d{1,2})\2(\d{4}|\d{2})\b")
_ISO_DATE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")

_WHERE = re.compile(
    r"\b(\d{1,6}(?:-|\s)block (?:of )?(?:[NSEW]\.? )?[A-Z0-9][\w.'-]*(?: [A-Z][\w.'-]*){0,4})"
)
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


def classify(title: str, description: str = "", *, curated: bool = False) -> Verdict:
    """Judge one upload. ``curated`` sources only ever publish incidents."""
    text = f"{title}\n{description}"

    if _NOT_VIDEO.search(title) and not (_FOOTAGE.search(title) or _HAS_VIDEO.search(title)):
        return Verdict(False, "title names a recording or statement other than camera footage")
    if about_cameras(title):
        return Verdict(False, "title is about cameras, not from one")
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
    return Verdict(False, "no sign of incident footage")


def incident_date(title: str, description: str, published: datetime) -> date | None:
    """Best guess at when the incident happened, never later than its release."""
    for text in (title, description):
        found = []
        for m in _LONG_DATE.finditer(text):
            month = [x[:3] for x in _MONTHS].index(m.group(1).lower()[:3]) + 1
            found.append((m.start(), int(m.group(3)), month, int(m.group(2))))
        for m in _SHORT_DATE.finditer(text):
            year = int(m.group(4))
            found.append(
                (m.start(), year + 2000 if year < 100 else year, int(m.group(1)), int(m.group(3)))
            )
        for m in _ISO_DATE.finditer(text):
            found.append((m.start(), *map(int, m.groups())))
        for _, year, month, day in sorted(found):
            try:
                candidate = date(year, month, day)
            except ValueError:
                continue
            if 2005 <= year and candidate <= published.date():
                return candidate
    return None


def incident_place(title: str, description: str) -> str | None:
    """The block the agency named, verbatim. Agencies round these themselves."""
    match = _WHERE.search(f"{title}\n{description}")
    return up_to_street(match[1]) if match else None


def up_to_street(place: str) -> str:
    street = _STREET.match(place)
    return (street[0] if street else place).rstrip(" .")
