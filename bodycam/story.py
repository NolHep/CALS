"""Find the sentences in an agency's description that say what happened.

A description often opens with a warning, a policy and a promise to investigate.
The story comes after that, usually starting with a time and somebody responding.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from .classify import MONTH, month_number

_CONTACT = re.compile(r"[\w.+-]+@[\w-]+\.\w+|\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b")
_LINK = re.compile(r"\bhttps?://\S+|\bwww\.\S+")
# Some agencies print the birth dates of the people involved. This site does not repeat them.
_BORN = re.compile(
    r"\s*\((?:D\.?O\.?B\.?|date of birth)[\s:-]*\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\)"
    r"|[\s,;]*\b(?:D\.?O\.?B\.?|date of birth)[\s:-]*\d{1,2}[/-]\d{1,2}[/-]\d{2,4}"
    rf"|[\s,;]*\b(?:D\.?O\.?B\.?|date of birth)[\s,:-]*(?:{MONTH})\.? \d{{1,2}}(?:st|nd|rd|th)?,? \d{{4}}"
    r"|,\s*\d{1,2}/\d{1,2}/(?:19\d\d|200\d)\b,?"
    r"|\s*\(\d{1,2}[/-]\d{1,2}[/-](?:19\d\d|200\d|[4-9]\d|0\d)\)",  # older than any body camera
    re.I,
)
# A full stop after one of these, or after an initial, does not end a sentence.
_SHORTENED = "St Ste Apt Ave Blvd Rd Dr Mr Ms Mrs Sgt Lt Cpl Capt Ofc Det Dep Jr Sr No Jan Feb Aug Sept Oct Nov Dec approx vs a.m p.m".split()
_ENDS = re.compile(
    "".join(rf"(?<!\b{re.escape(word)}\.)" for word in _SHORTENED)
    + r"(?<!\b[A-Z]\.)(?:(?<=[.!?])|(?<=[.!?][\"\u201d]))\s+(?=[\"\u201c]?[A-Z0-9])|(?<=[ap]\.m\.)\s+(?=The\b|On\b|At\b)|\n+"
)
_WHO = r"(?:officers?|deput(?:y|ies)|troopers?|detectives?|police|sergeant|agents?|investigators?|dispatch\w*|communications|[A-Z]{0,5}PD|[A-Z]{1,4}SO|suspect|driver|man|woman|vehicle|individual|subject|caller|victim|motorist|911)"
_DID = (
    r"(?:respond\w*|dispatched|called|attempt\w*|observ\w*|stopp\w*|locat\w*|conduct\w*|arriv\w*|encounter\w*|receiv\w*|saw|heard|spotted|tried"
    r"|initiat\w*|pursu\w*|fled|chas\w*|crash\w*|collid\w*|struck|arrest\w*|shot|fir(?:ed|ing)|approach\w*|contact\w*|report\w*|notic\w*|pulled|rescu\w*|found|began|ran|refus\w*|stab\w*|barricad\w*|armed|threaten\w*|applied|t(?:ook|aking) (?:\w+ ){1,4}into|discharged|wounded|killed|died|blocked|entered|stole)"
)
_STORY = re.compile(rf"\b{_WHO}\b.*\b{_DID}\b|\b{_DID}\b.*\b{_WHO}\b", re.I | re.S)
_NOT_STORY = re.compile(
    r"\bdiscretion\b|\bgraphic\b|\bdisturbing\b|(?<!based on )(?<!based on the )\bpreliminary\b(?! (?:information|investigation|reports?) (?:has )?(?:indicat|reveal|suggest))|\bintended to\b|\bpolicy\b|\bprocedure\b|\btranspar\w+|\breleas(?:es?|ed|ing)\b|\bsubscribe\b|\bfollow us\b"
    r"|\bconclusions?\b|\bunderstanding of\b|\bmay (?:change|evolve)\b|\bcommunity briefing\b|\bviewers?\b|\bthis video\b|\bbody[\s-]*(?:worn )?camera (?:footage|video)\b"
    r"|\binvestigators? (?:immediately )?responded\b|\bplease\b|\b(?:began|commenced|opened|continues?) (?:the|an|its|their) investigation\b"
    r"|\badministrative\b|\breview(?:ed)? by\b|\bdistrict attorney\b|\bunder investigation\b|\bis investigating\b|\bwill (?:be|conduct)\b|\bpresumed innocent\b|\bcontact\b.*\btips?\b"
    r"|\bauthorized the\b|\bpress\b|\bnews release\b|\bin compliance\b|\bcopyright\b|\bcrime stoppers\b|\bmonitored\b|\bnot intended\b|\bpublic records\b"
    r"|\buse[\s-]of[\s-]force investigations?\b|\bcan be found\b|\binformation regarding\b|\bindependent investigation\b|\bfuller picture\b|\bwould have been arrested\b|\bpresents itself as\b|\bwithheld\b|\bhas recommended\b|\bwhen you\b|\bmedia availability\b",
    re.I,
)
# "TAMPA, FL. (October 10, 2024) -- During the storm, ..."
_OPENING = re.compile(
    r"^\W*(?:[A-Z][A-Z ,.'-]{2,40}(?::|\s[-\u2013\u2014]|\([\w ,]{4,25}\)\s*[-\u2013\u2014]{1,2})\s*)?"
    r"(?:(?:Los Angeles|Synopsis|Summary|Background|Details|Description|Incident|Preliminary report)\s*:\s*)?"
    r"(?:Based on our investigation, the following facts have been preliminarily determined:\s*)?"
    r"(?i:(?:as previously released, )?(?:the |an? )?(?:preliminary|initial) (?:investigation|information|review)(?: of [\w -]+?)? (?:has )?(?:reveal(?:s|ed)|indicat(?:es?|ed)|show(?:s|ed)|suggest(?:s|ed))(?: that)?,?\s*|preliminarily,\s*)?"
)
# Such a sentence needs the one before it.
_MIDWAY = re.compile(r"(?:shortly |soon |sometime )?(?:thereafter|afterwards?|after that|then)\b|(?:the|an?|both|he|she|they)(?: [\w'\u2019-]+){0,3} then\b|this (?:page|post|incident involves)\b", re.I)

# One line that is all an agency wrote is the story, unless it is about the video.
_ABOUT_VIDEO = re.compile(
    r"\b(?:BWC|body[\s-]*cams?|body[\s-]*worn|dash[\s-]*cams?|redacted|briefing|conference|updates?|videos?|footage|episode|edition|part \d|discuss\w*|address(?:es|ed)|provides?|shares?|announces?|awarded|commend\w*"
    r"|copy of|involved (?:shooting|incident)|committed to|reminder|welcome|thank\w*|channel|learn|watch|click|here|enjoy)\b", re.I,
)


# What an upload form or a phone puts there when nobody writes anything.
_LEFT_BLANK = re.compile(r"(?:description|(?:uploaded )?via youtube capture|test|n/?a|[\W_]+)?[.:]?", re.I)


def without_birth_dates(text: str) -> str:
    return _BORN.sub("", text)


@lru_cache(maxsize=8000)
def tidy(description: str) -> str:
    """The description in plain letters, without contact lines, links and birth dates."""
    text = re.sub(r"(?<=\d) (?=(?:st|nd|rd|th)\b)", "", unicodedata.normalize("NFKC", description).replace("\u200b", ""))
    lines = (" ".join(_LINK.sub("", line).split()) for line in text.splitlines())
    # A link that was taken out can leave a space before the comma.
    kept = [re.sub(r" (?=[,;.](?:\s|$))", "", line) for line in lines if not _CONTACT.search(line) or len(line) > 300]
    text = re.sub(r"\n{3,}", "\n\n", without_birth_dates("\n".join(kept))).strip()
    return "" if _LEFT_BLANK.fullmatch(text) else text


def _joined(text: str) -> str:
    """Undo line breaks in the middle of a sentence."""
    text = re.sub(r"\b(in|at|on|of|the|to|and|for|with|from|near)[ \t]*\n(?=\w)", r"\1 ", text)
    return re.sub(r"(?<=[\w,;])[ \t]*\n(?=[a-z0-9(])", " ", text)


# "... investigation into the death of Bernie Russo, who died on July 1, 2025 following an encounter with ..."
_DEATH = re.compile(r"\bthe deaths? of ((?:a minor, )?[A-Z][^,;]{2,60}?)\s*,\s*who died (on .{20,}?)(?=\.\s|\.?$)", re.M)


def sentences(text: str) -> list[str]:
    return [sentence for sentence in _ENDS.split(text) if sentence]


def _opened(sentence: str) -> str:
    """The sentence without what only leads up to it."""
    rest = _OPENING.sub("", sentence).strip()
    return rest[:1].upper() + rest[1:] if rest != sentence else rest


# "On Friday, October 23, 2026, at about 5 p.m., officers ...", but not "On October 23 and 24, ..."
_ON = re.compile(
    rf"On (?:(?:mon|tues|wednes|thurs|fri|satur|sun)day,? )?(?:({MONTH})\.? (\d{{1,2}})(?:st|nd|rd|th)?(?:,? 20(\d\d))?|(\d{{1,2}})/(\d{{1,2}})/(?:20)?(\d\d))"
    r"(?:,\s*(?![\d\s])|\s+(?=(?:at|around|about|approximately|shortly|just|between|during|officers?|deput(?:y|ies)|police|an?|the)\b))", re.I
)


def _without_day(sentence: str, day: str | None) -> str:
    """The sentence without the day it opens with, for a list that already gives it."""
    if not day or not (m := _ON.match(sentence)):
        return sentence
    said = (m[3] or m[6], month_number(m[1]) if m[1] else int(m[4]), int(m[2] or m[5]))
    if said != (said[0] and day[2:4], int(day[5:7]), int(day[8:10])):
        return sentence
    return sentence[m.end()].upper() + sentence[m.end() + 1:]


@lru_cache(maxsize=8000)
def summary(description: str, day: str | None = None, limit: int = 260) -> str:
    """The first sentence that says what happened, or "" when none does.
    ``day`` is the day that stands beside it and need not be repeated."""
    text = _joined(tidy(description))
    if m := _DEATH.search(text):
        return f"{m[1][0].upper()}{m[1][1:]} died {m[2]}."
    told = [_without_day(_opened(sentence), day) for sentence in sentences(text)]
    for sentence in told:
        if len(sentence) < 45 or not _STORY.search(sentence) or _NOT_STORY.search(sentence) or _MIDWAY.match(sentence):
            continue
        if len(sentence) > limit:
            sentence = sentence[:limit].rsplit(" ", 1)[0].rstrip(" ,;") + "\u2026"
        return sentence
    alone = told[0] if told else ""
    said = len(told) == 1 and 30 <= len(alone) <= limit and len(re.findall(r"(?<!\S)[a-z]{2,}\b", alone)) >= 4
    return alone if said and not _ABOUT_VIDEO.search(alone) and not _NOT_STORY.search(alone) else ""
