"""What the picture that stands for a video says.

Some agencies call every release a "Critical Incident Briefing" and name the kind,
the town and the day on its title card only. Text read from a picture loses its spaces
and has mistakes, so nothing counts but a few set phrases and the exact names of
towns that the agency works in.
"""

from __future__ import annotations

import re
from datetime import date
from functools import lru_cache

from cals.courts import STATE_NAMES

from .classify import MONTH, month_number, valid_day
from .places import _by_key, towns_near
from .registry import Agency

_PHRASES = tuple((re.compile(pattern), words) for pattern, words in (
    (r"officers?.{0,10}inv[o0]i?ved.{0,10}shooting", "Officer-involved shooting"),
    (r"deputy.{0,3}inv[o0]i?ved.{0,3}shooting", "Deputy-involved shooting"),
    (r"trooper.{0,3}inv[o0]i?ved.{0,3}shooting", "Trooper-involved shooting"),
    (r"poiiceinvoivedshooting", "Police-involved shooting"),
    (r"agentinvoivedshooting", "Agent-involved shooting"),
    (r"incustodydeath|deathincustody", "In-custody death"),
    (r"useofdeadiyforce", "Use of deadly force"),
    (r"useofforce", "Use of force"),
    (r"k9contact", "K-9 contact"),
))
# A frame from inside the video can hold anything that somebody says.
_TITLE = re.compile(r"incident|briefing|invoived|shooting|footage|case")


def _joined(text: str) -> str:
    """"Officer-lnvolved Sh00ting" and "OFFICERINVOLVEDSHOOTING" become the same."""
    return re.sub(r"[^a-z0-9]", "", text.lower().replace("0", "o").replace("1", "i").replace("|", "i").replace("l", "i"))


def kind(card: str | None) -> str:
    """The kind of incident, in the words that agencies use for it."""
    said = _joined(card or "")
    return next((words for pattern, words in _PHRASES if pattern.search(said)), "")


# One incident, and not what the force does whenever there is one.
_TOLD = re.compile(
    r"(?<!\bwhen )(?<!\bwhen an )(?<!\bevent of )(?<!\bevent of an )(?<!\bsuch as )(?<!\bsuch as an )(?<!\bany )(?<!\beach )(?<!\bevery )(?<!\bnot an )(?<!\bif an )"
    r"\b(?:(?:officer|deputy|trooper|police|agent)[\s-]+involved[\s-]+shooting|in[\s-]custody[\s-]+death|use[\s-]of[\s-]force (?=incident|on [A-Z][a-z]+ \d))\b",
    re.I,
)


def told(description: str | None) -> str:
    """The kind of incident, where the title says "critical incident" and the text below it says which."""
    return kind(m.group()) if (m := _TOLD.search((description or "")[:900])) else ""


# With a time beside it, it is some camera's clock and not the agency's word.
_DAY = re.compile(rf"(?<![A-Za-z])({MONTH})[.,]?\s?(\d{{1,2}})(?:st|nd|rd|th)?[.,\s]{{0,3}}(20[0-3]\d)(?!\d|\s*\d{{1,2}}:\d\d)", re.I)


def day(card: str | None, latest: date) -> date | None:
    """The day of the incident, written out on the title card."""
    days = (valid_day(int(m[3]), month_number(m[1]), int(m[2])) for m in _DAY.finditer(card or ""))
    return next((d for d in days if d and d.year >= 2005 and d <= latest), None)


def _letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", re.sub(r"(?<=[a-z])0|0(?=[a-z])", "o", text.lower()))


@lru_cache(maxsize=None)
def _towns(agency: Agency) -> dict[str, str]:
    known = _by_key(agency.state)
    near = known.keys() if agency.statewide else towns_near(agency.state, (agency.lat, agency.lon))
    own = _letters(agency.name)
    return {short: known[name] for name in near if len(short := _letters(known[name])) > 3 and not own.startswith(short) and not name.endswith((" county", " parish"))}


def town(card: str | None, agency: Agency) -> str | None:
    """The town on the title card of an agency that covers many."""
    if not card or not (agency.statewide or agency.countywide) or not _TITLE.search(_joined(card)):
        return None
    towns, state = _towns(agency), rf"(?:{agency.state.lower()}|{_letters(STATE_NAMES.get(agency.state, '-'))})$"
    for part in re.split(r"[\n,.()&]", card):
        name = re.sub(r"^(?:cityof|un\w{5,9}rated)", "", _letters(part))
        for name in (name, re.sub(state, "", name)):
            if name in towns:
                return towns[name]
    return None
