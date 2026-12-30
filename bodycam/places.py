"""Put a release on the map.

A city agency's footage goes at the city. A statewide source, such as an
attorney general, covers many towns, so the town is read from the release.
Town positions come from GeoNames (CC BY 4.0) and counties from the US Census,
both in places.json.
"""

from __future__ import annotations

import json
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


@lru_cache(maxsize=None)
def _by_lower(state: str) -> dict[str, str]:
    return {name.lower(): name for name in _places().get(state, {})}


def has_city(state: str, city: str) -> bool:
    return city.lower() in _by_lower(state)


def states_with(city: str) -> set[str]:
    return {state for state in _places() if has_city(state, city)}


_NAME = r"[A-Z][\w.'-]*(?:\s+[A-Z][\w.'-]*)"
# A capitalised name after a word that introduces a place. "of" is left out on
# its own because "the death of Hilton Smith" is not in Hilton.
_AFTER = re.compile(
    r"\b(?:(?:in|near|at)\s+(?:the\s+)?|(?=(?:City|Town|Township|Village|Borough)\s+of\s))"
    r"(?:(?:City|Town|Township|Village|Borough)\s+of\s+)?(" + _NAME + "{0,3})"
)
_FORCE = re.compile(r"\b(" + _NAME + r"{0,2})\s+(?:Police|PD)\b")
_COUNTY = re.compile(r"\b(" + _NAME + r"{0,2}\s+(?:County|Parish))\b")


def _cuts(words: list[str], pattern: re.Pattern) -> list[list[str]]:
    # After "in", the place comes first; before "Police" or "County", it comes last.
    if pattern is _AFTER:
        return [words[:n] for n in range(len(words), 0, -1)]
    return [words[n:] for n in range(len(words))]


# How people write a place that GeoNames lists under another name.
_ALIASES = {("NY", "bronx"): "The Bronx", ("NY", "new york city"): "New York City"}


def find_city(state: str, text: str) -> str | None:
    """The first town named in the text, or failing that the first county."""
    known = _by_lower(state)
    # "New York State Police" is not New York City.
    text = re.sub(re.escape(STATE_NAMES.get(state, "?")) + r"\s+State\b", "the state", text)
    for pattern in (_AFTER, _FORCE, _COUNTY):
        for match in pattern.finditer(text):
            words = [w.strip(".,") for w in match.group(1).split()]
            for candidate in _cuts(words, pattern):
                name = " ".join(candidate).lower()
                if name in known:
                    return known[name]
                if (state, name) in _ALIASES:
                    return _ALIASES[state, name]
    return None


def locate(agency: Agency, title: str, description: str) -> Spot:
    if agency.statewide:
        city = find_city(agency.state, f"{title}\n{description}")
        if city:
            lat, lon = _places()[agency.state][city]
            return Spot(city, lat, lon, True)
        return Spot(agency.city, agency.lat, agency.lon, False)
    return Spot(agency.city, agency.lat, agency.lon, True)
