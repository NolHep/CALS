"""The sources being watched. Edit agencies.json to add one.

YouTube channels must be run by the agency itself. Channels that re-cut,
compile or narrate other people's footage are not sources. A channel is given
as the playlist of all its uploads: its ID with the leading UC changed to UU.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .sites import READERS

REGISTRY_PATH = Path(__file__).with_name("agencies.json")
KINDS = {"youtube", "rss", "page", *READERS}
GROUPS = {"oversight", "release page", "records request", "court record", "official youtube"}


@dataclass(frozen=True)
class Agency:
    id: str
    name: str
    city: str
    state: str
    lat: float
    lon: float
    kind: str      # "youtube", "rss", "page", or a reader in sites.py
    source: str    # playlist IDs for youtube, URL or collection for the others
    home: str      # where a person would go to look by hand
    group: str = "release page"  # shown to the reader; see GROUPS
    curated: bool = False    # source publishes incident releases and nothing else
    statewide: bool = False  # covers many cities, so each release is placed itself
    police: str = ""         # for a city without a force of its own: the source of the one it hires

    @property
    def countywide(self) -> bool:
        return not self.statewide and self.city.endswith((" County", " Parish"))


def load(path: Path = REGISTRY_PATH) -> list[Agency]:
    agencies = [Agency(**row) for row in json.loads(path.read_text())]
    seen: set[str] = set()
    for a in agencies:
        if a.id in seen:
            raise ValueError(f"duplicate agency id {a.id!r}")
        if a.kind not in KINDS:
            raise ValueError(f"{a.id}: unknown kind {a.kind!r}")
        if a.group not in GROUPS:
            raise ValueError(f"{a.id}: unknown group {a.group!r}")
        seen.add(a.id)
    if strange := {a.police for a in agencies} - seen - {""}:
        raise ValueError(f"no such police: {strange}")
    return agencies
