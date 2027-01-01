"""Put a release on the map.

A city agency's footage goes at the city. A county's or a state's agency covers
many towns, so the town is read from the release. Without one, the footage goes
at the county.
Town positions come from GeoNames (CC BY 4.0) and counties from the US Census,
both in places.json.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from cals.courts import STATE_NAMES

from .registry import Agency


@dataclass(frozen=True)
class Spot:
    city: str
    lat: float
    lon: float
    exact: bool  # False when no town was recognised and the source's own pin is used


@lru_cache(maxsize=1)
def _places() -> dict[str, dict[str, list[float]]]:
    return json.loads(Path(__file__).with_name("places.json").read_text())


def _key(name: str) -> str:
    """"St. Charles", "St Charles" and "Saint Charles" are one town."""
    return re.sub(r"\bst\.? ", "saint ", name.lower())


def one_place(a: str, b: str) -> bool:
    """"La Salle County" and "LaSalle County" are one place too."""
    return _key(a).replace(" ", "") == _key(b).replace(" ", "")


@lru_cache(maxsize=None)
def _by_key(state: str) -> dict[str, str]:
    return {_key(name): name for name in _places().get(state, {})}


def has_city(state: str, city: str) -> bool:
    return _key(city) in _by_key(state)


def states_with(city: str) -> set[str]:
    return {state for state in _places() if has_city(state, city)}


_NAME = r"[A-Z][\w.'-]*(?:\s+[A-Z][\w.'-]*)"
# A capitalised name after a word that introduces a place. "of" is left out on
# its own because "the death of Hilton Smith" is not in Hilton.
_AFTER = re.compile(
    r"\b(?:(?:in|near|at)\s+(?:the\s+)?(?:(?:(?:north|south)?(?:east|west)?(?:ern)?|downtown|central|unincorporated|rural)\s+)?|(?=(?:City|Town|Township|Village|Borough)\s+of\s))"  # "City" as it is written in names
    r"(?:(?:[Cc]ity|[Tt]own|[Tt]ownship|[Vv]illage|[Bb]orough|(?:unincorporated )?community)\s+of\s+)?(" + _NAME + "{0,3})"
)
# "at Elkhorn Boulevard" is not in Elkhorn.
_ROAD = re.compile(
    r"(?:st|street|ave|avenue|blvd|boulevard|rd|road|dr|drive|ln|lane|way|hwy|highway|pkwy|parkway|ct|court|pl|place|ter|terrace|cir|circle"
    r"|creek|river|lake|bridge|school|hospital|mall|apartments|plaza)\b",
    re.I,
)
_FORCE = re.compile(r"\b(" + _NAME + r"{0,2})\s+(?:Police\b|PD\b|police(?=\n|$))")
_COUNTY = re.compile(r"\b(" + _NAME + r"{0,2}\s+(?:County|Parish))\b")


@lru_cache(maxsize=None)
def _before_state(state: str) -> re.Pattern:
    """"Crystal Lake, IL"."""
    return re.compile(r"\b(" + _NAME + r"{0,2}),?\s+(?:" + state + "|" + re.escape(STATE_NAMES.get(state, state)) + r")\b")


def _cuts(words: list[str], pattern: re.Pattern) -> list[list[str]]:
    # After "in", the place comes first; before "Police", "County" or the state, it comes last.
    if pattern is _AFTER:
        return [words[:n] for n in range(len(words), 0, -1)]
    return [words[n:] for n in range(len(words))]


# How people write a place that GeoNames lists under another name.
_ALIASES = {("NY", "bronx"): "The Bronx", ("NY", "new york city"): "New York City", ("IL", "la salle county"): "LaSalle County"}


def miles(a: tuple[float, float], b: tuple[float, float]) -> float:
    (lat1, lon1), (lat2, lon2) = ((math.radians(x), math.radians(y)) for x, y in (a, b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 7918 * math.asin(math.sqrt(h))


# Cities that are no part of the county with their name.
_INDEPENDENT = {"saint louis", "baltimore"}
# From the middle of the largest counties to their farthest towns.
_COUNTY_WIDE = 110


def towns_near(state: str, spot: tuple[float, float]) -> set[str]:
    return {_key(name) for name, at in _places().get(state, {}).items() if miles(spot, tuple(at)) <= _COUNTY_WIDE}


def _named(state: str, text: str, patterns: tuple[re.Pattern, ...], among: set[str] | None = None) -> str | None:
    """The first of the state's places that one of the patterns finds."""
    known = _by_key(state)
    # "New York State Police" is not New York City.
    text = re.sub(re.escape(STATE_NAMES.get(state, "?")) + r"\s+State\b", "the state", text)
    for pattern in patterns:
        for match in pattern.finditer(text):
            words = [w.strip(".,") for w in match.group(1).split()]
            for candidate in _cuts(words, pattern):
                if pattern is _AFTER and _ROAD.match(" ".join(words[len(candidate):])):
                    continue
                name = " ".join(candidate).lower()
                name = _key(_ALIASES.get((state, name), name))
                if name in known and (among is None or name in among):
                    return known[name]
    return None


def find_city(state: str, text: str) -> str | None:
    """The first town named in the text, or failing that the first county."""
    return _named(state, text, (_AFTER, _before_state(state), _FORCE, _COUNTY))


# A car that was stolen from a town turns up in another one.
_TAKEN = re.compile(r"\bstolen\b[^.\n]{0,25}?\b(?:from|out of)\s+(?:the\s+)?(?:[Cc]ity\s+of\s+)?" + _NAME + r"{0,2}(?:,\s*[A-Z][A-Za-z]+)?")


def _town_in_county(agency: Agency, title: str, description: str) -> str | None:
    """The first town named that this county's agency can have been in."""
    description = _TAKEN.sub("stolen", description)
    near = towns_near(agency.state, (agency.lat, agency.lon)) - (_INDEPENDENT & {_key(agency.city).removesuffix(" county")})
    before = _before_state(agency.state)
    # Further down, "Ballwin, Missouri" is where somebody lives.
    return (
        _named(agency.state, title, (_AFTER, before, _FORCE), near)
        or _named(agency.state, description, (_AFTER,), near)
        or _named(agency.state, description[:200], (before,), near)
    )


def locate(agency: Agency, title: str, description: str) -> Spot:
    city = None
    if agency.statewide:
        city = find_city(agency.state, f"{title}\n{description}")
    elif agency.countywide:
        city = _town_in_county(agency, title, description)
    if city:
        lat, lon = _places()[agency.state][city]
        return Spot(city, lat, lon, True)
    return Spot(agency.city, agency.lat, agency.lon, not agency.statewide)
