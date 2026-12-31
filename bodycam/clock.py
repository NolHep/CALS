"""Read the date and time a camera prints on its own picture.

Every still from a video may show the camera's clock: "AXON BODY 3 X60A0524C
2022-09-15 T17:23:00Z", "08/14/2026 11:07:02". Text read from a picture has
mistakes, so a digit that cannot stand where it does is put right and a date
that makes no sense for the video is dropped. Where only the day can be read,
the day is what is kept.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

_GAP = r"[-.: ]{0,3}"
_ISO = re.compile(
    rf"(\d{{4}})[-/.: ]{{0,3}}(\d\d)[-/.: ]{{0,3}}(\d\d){_GAP}T?{_GAP}(\d\d)[:.; ]{{1,3}}(\d\d)[:.; ]{{0,3}}(\d\d){_GAP}(?:([-+]) ?(\d{{3,4}})|([Z\d]))?(?!\d)"
)
_US = re.compile(r"(\d\d)([-/])(\d\d)\2(\d{4})[A-Za-z:\- ]{0,6}(\d\d)[:.; ]{1,3}(\d\d)[:.; ]{1,3}(\d\d)\s?([AaPp][Mm])?")
# The day, where the time after it is a blur: "2019-06-17T15:92:152". Axon's older
# cameras print universal time, so the hour has to be legible to know the day.
_DAY = re.compile(r"(?<!\d)2\d([012]\d)[-/. ]{1,3}([01]\d)[-/. ]{1,3}([0-3]\d)(?=([-.: T17]{0,4}?)([01]\d|2[0-3])\D?[\d.:; -]{2})?")
_US_DAY = re.compile(r"(?<!\d)([01]\d)([-/])([0-3]\d)\2(20[12]\d)")
# So do some departments' newer ones, which say so: "18:32:25 +0000".
_PLUS = r"[:. ]\d\d\s?\+(?:\s?[0O]{2,4})?(?!\w)"
_UNIVERSAL = re.compile(rf"(?:B[O0]DY|FLEX)\W{{0,2}}2|\d\s?T\s?\d\d\s?[:.]|{_PLUS}", re.I)
_LOCAL = re.compile(r"B[O0][DOU0]Y\W{0,2}[34]|\bD01A", re.I)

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


def read(lines: list[str], state: str, universal: bool = False) -> datetime | None:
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
        # Z: the clock keeps universal time. It may come back as a 2 or a 7.
        if (m[9] == "Z" or m[7] != "-" and (universal or _UNIVERSAL.search(text))) and state in _ZONE:
            return when.replace(tzinfo=timezone.utc).astimezone(_ZONE[state]).replace(tzinfo=None)
        return when
    return None


def only_day(lines: list[str], state: str, universal: bool = False) -> date | None:
    """The day printed on a still whose time cannot be read."""
    text = " ".join(lines)
    try:
        if m := _US_DAY.search(text):
            return date(int(m[4]), int(m[1]), int(m[3]))
        if m := _DAY.search(text):
            found = date(2000 + int(m[1]), int(m[2]), int(m[3]))
            if not (universal or _UNIVERSAL.search(text)):
                return found if _LOCAL.search(text) else None
            if m[5] and state in _ZONE:
                return datetime(found.year, found.month, found.day, int(m[5]), 30, tzinfo=timezone.utc).astimezone(_ZONE[state]).date()
    except ValueError:
        pass
    return None


# A clock and an agency mean the same day if they are no further apart: an
# incident can go on past midnight, and a camera can keep universal time.
NEAR = timedelta(days=2)
# Digits that small print turns into each other.
_ALIKE = {frozenset(pair) for pair in "02 06 08 09 17 35 38 39 56 68 89".split()}


def _misread(seen: date, said: date) -> bool:
    """Whether one digit that looks like another makes the difference."""
    pairs = [frozenset(pair) for pair in zip(f"{seen:%m%d}", f"{said:%m%d}") if pair[0] != pair[1]]
    return seen.year == said.year and len(pairs) == 1 and pairs[0] in _ALIKE


def settle(when: datetime | date, said: date | None) -> datetime | date:
    """A day that only one still shows, put right if the agency gives a day that
    is a single look-alike digit away."""
    day = when.date() if isinstance(when, datetime) else when
    # A clock that keeps universal time may have printed the digits of the next day.
    if said and abs(day - said) > NEAR and any(_misread(day + shift, said + shift) for shift in (timedelta(0), timedelta(days=1))):
        return when - (day - said)
    return when


def recorded(stills: list[list[str]], state: str, posted: datetime, slack: int = 1, said: date | None = None) -> datetime | date | None:
    """When the video was recorded, going by the stills that agree on the day.
    Only the day, if the time cannot be read on any of them.

    ``slack`` is how many days ``posted`` may be off, ``said`` the day the agency gives.
    """
    latest, seen = posted.replace(tzinfo=None) + timedelta(days=slack), []
    # The end of the stamp, which says that the time is universal, can be hidden on one still and not on another.
    universal = any(re.search(_PLUS, " ".join(lines)) for lines in stills)
    for lines in stills:
        when = read(lines, state, universal)
        day = when.date() if when else only_day(lines, state, universal)
        if day and date(2009, 1, 1) <= day and (when or datetime.combine(day, time())) <= latest:
            seen.append((day, when))
    if not seen:
        return None
    day, votes = Counter(day for day, _ in seen).most_common(1)[0]
    days = {day} if votes > 1 else {day for day, _ in seen}
    if max(days) - min(days) > timedelta(days=1):
        days = {day for day in days if said and abs(day - said) <= timedelta(days=1)}
    if not days:
        return None
    found = min((when for day, when in seen if when and day in days), default=min(days))
    return found if votes > 1 else settle(found, said)
