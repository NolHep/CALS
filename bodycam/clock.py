"""Read the date and time a camera prints on its own picture.

Every still from a video may show the camera's clock: "AXON BODY 3 X60A0524C
2022-09-15 T17:23:00Z", "08/14/2026 11:07:02". Text read from a picture has
mistakes, so a digit that cannot stand where it does is put right and a date
that makes no sense for the video is dropped.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

_GAP = r"[-.: ]{0,3}"
_ISO = re.compile(
    rf"(\d{{4}})[-/.: ]{{0,3}}(\d\d)[-/.: ]{{0,3}}(\d\d){_GAP}T?{_GAP}(\d\d)[:.; ]{{1,3}}(\d\d)[:.; ]{{0,3}}(\d\d){_GAP}(?:([-+]) ?(\d{{3,4}})|([Z2]))?(?!\d)"
)
_US = re.compile(r"(\d\d)([-/])(\d\d)\2(\d{4})[A-Za-z:\- ]{0,6}(\d\d)[:.; ]{1,3}(\d\d)[:.; ]{1,3}(\d\d)\s?([AaPp][Mm])?")

# Where a state keeps two times, the one most of its people keep.
_ZONES = {
    "America/New_York": "CT DC DE FL GA IN KY MA MD ME MI NC NH NJ NY OH PA RI SC VA VT WV",
    "America/Chicago": "AL AR IA IL KS LA MN MO MS ND NE OK SD TN TX WI",
    "America/Denver": "CO ID MT NM UT WY",
    "America/Phoenix": "AZ",
    "America/Los_Angeles": "CA NV OR WA",
    "America/Anchorage": "AK",
    "Pacific/Honolulu": "HI",
}
_ZONE = {state: ZoneInfo(zone) for zone, states in _ZONES.items() for state in states.split()}


def _fix(two: str, first: str) -> str:
    """"80" cannot be a month: an 0 was read as an 8."""
    return "0" + two[1] if two[0] not in first and two[0] in "68" else two


def _time(year: str, month: str, day: str, hour: str, minute: str, second: str) -> datetime | None:
    if year[2] in "89":  # 2084 is 2024 misread, or close enough to be thrown out later.
        year = f"20{'0' if year[2] == '8' else '1'}{year[3]}"
    try:
        return datetime(
            int("20" + year[2:]), int(_fix(month, "01")), int(_fix(day, "0123")),
            int(_fix(hour, "012")), int(_fix(minute, "012345")), int(_fix(second, "012345")),
        )
    except ValueError:
        return None


def read(lines: list[str], state: str) -> datetime | None:
    """The local time printed on one still, or None."""
    text = " ".join(lines)
    for m in _US.finditer(text):
        month, _, day, year, hour, minute, second, half = m.groups()
        when = _time(year, month, day, hour, minute, second)
        if when:
            return when + timedelta(hours=12) if (half or "").lower() == "pm" and when.hour < 12 else when
    for m in _ISO.finditer(text):
        when = _time(*m.groups()[:6])
        if when is None:
            continue
        if m[9] and not m[8] and state in _ZONE:  # Z: the clock keeps universal time.
            return when.replace(tzinfo=timezone.utc).astimezone(_ZONE[state]).replace(tzinfo=None)
        return when
    return None


def recorded(stills: list[list[str]], state: str, posted: datetime, slack: int = 1) -> datetime | None:
    """When the video was recorded, going by the stills that agree on the day.

    ``slack`` is how many days ``posted`` may be off.
    """
    times = [t for t in (read(lines, state) for lines in stills) if t]
    latest = posted.replace(tzinfo=None) + timedelta(days=slack)
    times = sorted(t for t in times if datetime(2009, 1, 1) <= t <= latest)
    if not times:
        return None
    day, votes = Counter(t.date() for t in times).most_common(1)[0]
    if votes == 1 and len(times) > 1 and times[-1] - times[0] > timedelta(days=1):
        return None
    return next(t for t in times if t.date() == day) if votes > 1 else times[0]
