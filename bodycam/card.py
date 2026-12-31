"""What the picture that stands for a video says.

Some agencies call every release a "Critical Incident Briefing" and name the kind
and the town on its title card only. Text read from a picture loses its spaces
and has mistakes, so nothing counts but a few set phrases and the exact names of
towns that the agency works in.
"""

from __future__ import annotations

import re
from functools import lru_cache

from cals.courts import STATE_NAMES

from .places import _by_lower, towns_near
from .registry import Agency

_PHRASES = tuple((re.compile(pattern), words) for pattern, words in (
    (r"officers?.{0,10}inv[o0]i?ved.{0,10}shooting", "Officer-involved shooting"),
    (r"deputy.{0,3}inv[o0]i?ved.{0,3}shooting", "Deputy-involved shooting"),
    (r"trooper.{0,3}inv[o0]i?ved.{0,3}shooting", "Trooper-involved shooting"),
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


def _letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", re.sub(r"(?<=[a-z])0|0(?=[a-z])", "o", text.lower()))


@lru_cache(maxsize=None)
def _towns(agency: Agency) -> dict[str, str]:
    known = _by_lower(agency.state)
    near = known.keys() if agency.statewide else towns_near(agency.state, (agency.lat, agency.lon))
    own = _letters(agency.name)
    return {short: known[name] for name in near if len(short := _letters(name)) > 3 and not own.startswith(short) and not name.endswith((" county", " parish"))}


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
