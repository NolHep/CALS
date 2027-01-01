"""What an agency says happened, for lists that give only a day, a place and a video.

Such a list links each case to an announcement, or to a page of its own. The
rules here find the account in it and leave out what stands in every
announcement: whom to call, when names will be given out, who investigates.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from urllib.parse import urlparse

from .story import sentences, without_birth_dates

# An account opens with the time of day. What goes before only announces an investigation.
# The "23am" in a number such as NRF063-23am is no time.
_TIMED = r"^(?!.*\b(?:is|are) investigating\b).*\b(?:(?:1[0-2]|0?[1-9])(?::\d\d)? ?[ap]\.? ?m|noon|midnight)\b"
# The sentence that begins the account, and the first one after it that is no longer part of it.
_MARYLAND = (
    re.compile(rf"{_TIMED}|^(?!.*\bis investigating\b).*\bpreliminar", re.I),
    re.compile(
        r"Anyone |If you |(?:\w )?(?:The )?IID\b|The Independent |Pursuant |Under (?:Maryland|state) |There may be |The Attorney General|The office |Media |Investigators? |#"
        r"|(?:\w+ ){1,8}(?:was|were|is|are) (?:all |also )?(?:equipped with|wearing) (?:\w+ )?body"
        r"|The (?:\w+ ){0,3}(?:officers?|deput(?:y|ies)|troopers?|decedent)(?: involved)? (?:was|were|has|have|is|are) (?:been )?(?:placed|identified|assigned)",
        re.I,
    ),
)
_RULES = {
    "oag.maryland.gov": _MARYLAND,
    "www.marylandattorneygeneral.gov": _MARYLAND,
    "www.lapdonline.org": (
        re.compile(rf"^Los Angeles\s*[:;]|{_TIMED}", re.I),
        re.compile(
            r"View Newsroom|Anyone |For (?:further|more) |NOTE\b|\*|(?:The )?(?:LAPD.s |Los Angeles Police Department.s )?(?:specialized )?(?:Force Investigation Division|FID|MCIT|Multi-Disciplinary)\b"
            r"|The (?:(?:complete |entire )?investigation|Department)\b|This (?:incident|investigation|case|is an? (?:ongoing|active))\b|All categorical |If you |During non|Pursuant |Media |#",
            re.I,
        ),
    ),
    "www.sanfranciscopolice.org": (
        re.compile(r"^On (?:\w+day, )?[A-Z]\w+ \d"),
        re.compile(r"(?:This|The) (?:incident|investigation|case) (?:is|remains) |This remains |All information |Anyone |As part of |The (?:San Francisco Police Department|SFPD) (?:will|has|is)\b|Additional Information\b|Links? to |Click on |View |Transparency:|Contact |Tags |Town Hall Meeting |This news content ", re.I),
    ),
    "www.cityofsacramento.gov": (re.compile(r"^Summary$"), re.compile(r"Press Releases?$|This is an? (?:ongoing|active) ", re.I)),
}
# Headings, captions of photographs, and the sentence that every announcement has.
_NOT_TOLD = re.compile(
    r"^Summary$|^Below is a summary of|^The investigation into this incident is\b|^Los Angeles\s*[:;].*\b(?:is|are) investigating\b"
    r"|^Photo(?:graph)?s? of\b|^[^.]*\bat (?:the )?scene$", re.I,
)


# "BALTIMORE, MD (June 5, 2022) - "
_DATELINE = re.compile(r"^.*?\b[A-Z]{4,}, [A-Z][A-Za-z.]+ ?\([A-Z][a-z]+ \d{1,2}, \d{4}\)\s*[-\u2013\u2014]+\s*", re.S)


def _paragraphs(page: str) -> Iterator[str]:
    """A PDF comes as lines. One that stops early at the end of a sentence ends its paragraph."""
    if re.search(r"<p\b", page):
        parts = re.split(r"(?=<p\b)|</(?:p|div|h\d|li|nav|title)>|<br\s*/?>", page)
    else:
        lines = [" ".join(line.split()) for line in _DATELINE.sub("", page).splitlines()]
        early = 0.8 * max(map(len, lines), default=0)
        parts = "\n".join(line + "\n" * (len(line) < early and sentences(f"{line} Next")[-1] == "Next") for line in lines).split("\n\n")
    for part in parts:
        if text := " ".join(html.unescape(re.sub(r"<[^>]+>", "", part)).replace("\u200b", "").split()):
            yield text


def has_account(url: str) -> bool:
    return urlparse(url).hostname in _RULES


def account(url: str, page: str) -> str:
    """The sentences that say what happened, or "" when the page has none."""
    begins, ends = _RULES[urlparse(url).hostname]
    started, told = False, []
    for paragraph in _paragraphs(re.sub(r"<(script|style)\b.*?</\1>", "", page, flags=re.S)):
        kept = []
        for sentence in sentences(paragraph):
            if not started:
                started = bool(begins.search(sentence))
            elif ends.match(sentence):
                return _written([*told, kept])
            if started and not _NOT_TOLD.search(sentence):
                kept.append(sentence)
        if kept and told and told[-1][-1][-1] not in ".:!?\"\u201d":  # a line break in the middle of a sentence
            told[-1] = [*told[-1], *kept]
        elif kept:
            told.append(kept)
    return _written(told)


def _written(told: list[list[str]]) -> str:
    text = "\n\n".join(" ".join(sentences) for sentences in told if sentences)
    return without_birth_dates(re.sub(r"^Los Angeles\s*[:;]\s*", "", text))
