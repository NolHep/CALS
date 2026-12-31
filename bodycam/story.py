"""Find the sentences in an agency's description that say what happened.

A description often opens with a warning, a policy and a promise to investigate.
The story comes after that, usually starting with a time and somebody responding.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

_CONTACT = re.compile(r"[\w.+-]+@[\w-]+\.\w+|\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b")
_LINK = re.compile(r"\bhttps?://\S+|\bwww\.\S+")
# Some agencies print the birth dates of the people involved. This site does not repeat them.
_BORN = re.compile(
    r"\s*\((?:D\.?O\.?B\.?|date of birth)[\s:-]*\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\)"
    r"|[\s,;]*\b(?:D\.?O\.?B\.?|date of birth)[\s:-]*\d{1,2}[/-]\d{1,2}[/-]\d{2,4}"
    r"|,\s*\d{1,2}/\d{1,2}/(?:19\d\d|200\d)\b,?",
    re.I,
)
# A full stop after one of these, or after an initial, does not end a sentence.
_SHORTENED = "St Ste Ave Blvd Rd Dr Mr Ms Mrs Sgt Lt Cpl Capt Ofc Det Dep Jr Sr No Jan Feb Aug Sept Oct Nov Dec approx vs a.m p.m".split()
_ENDS = re.compile(
    "".join(rf"(?<!\b{re.escape(word)}\.)" for word in _SHORTENED)
    + r"(?<!\b[A-Z]\.)(?<=[.!?])[\"\u201d]?\s+(?=[\"\u201c]?[A-Z0-9])|(?<=[ap]\.m\.)\s+(?=The\b|On\b|At\b)|\n+"
)
_WHO = r"(?:officers?|deput(?:y|ies)|troopers?|detectives?|police|sergeant|agents?|investigators?|dispatch\w*|communications|[A-Z]{1,5}PD|[A-Z]{1,4}SO|suspect|driver|man|woman|vehicle|individual|subject|caller|victim|motorist)"
_DID = (
    r"(?:respond\w*|dispatched|called|attempt\w*|observ\w*|stopp\w*|locat\w*|conduct\w*|arriv\w*|encounter\w*|receiv\w*|saw|heard|spotted|tried"
    r"|initiat\w*|pursu\w*|fled|chas\w*|crash\w*|collid\w*|struck|arrest\w*|shot|fir(?:ed|ing)|approach\w*|contact\w*|report\w*|notic\w*|pulled|rescu\w*|found|began|ran|refus\w*|stab\w*|barricad\w*|armed|threaten\w*)"
)
_STORY = re.compile(rf"\b{_WHO}\b.*\b{_DID}\b|\b{_DID}\b.*\b{_WHO}\b", re.I | re.S)
_NOT_STORY = re.compile(
    r"\bdiscretion\b|\bgraphic\b|\bdisturbing\b|(?<!based on )(?<!based on the )\bpreliminary\b(?! (?:information|investigation|reports?) (?:has )?(?:indicat|reveal|suggest))|\bintended to\b|\bpolicy\b|\bprocedure\b|\btranspar\w+|\breleas(?:es?|ed|ing)\b|\bsubscribe\b|\bfollow us\b"
    r"|\bconclusions?\b|\bunderstanding of\b|\bmay (?:change|evolve)\b|\bcommunity briefing\b|\bviewers?\b|\bthis video\b|\bbody[\s-]*(?:worn )?camera (?:footage|video)\b"
    r"|\binvestigators? (?:immediately )?responded\b|\bplease\b|\b(?:began|commenced|opened|continues?) (?:the|an|its|their) investigation\b"
    r"|\badministrative\b|\breview(?:ed)? by\b|\bdistrict attorney\b|\bunder investigation\b|\bis investigating\b|\bwill (?:be|conduct)\b|\bpresumed innocent\b|\bcontact\b.*\btips?\b"
    r"|\bauthorized the\b|\bpress\b|\bnews release\b|\bin compliance\b|\bcopyright\b|\bcrime stoppers\b|\bmonitored\b|\bnot intended\b|\bpublic records\b"
    r"|\buse[\s-]of[\s-]force investigations?\b|\bcan be found\b|\binformation regarding\b|\bindependent investigation\b|\bfuller picture\b|\bwould have been arrested\b",
    re.I,
)
# Such a sentence needs the one before it.
_MIDWAY = re.compile(r"(?:shortly |soon )?(?:thereafter|afterwards?|after that|then)\b|(?:the|an?|both|he|she|they)(?: [\w'\u2019-]+){0,3} then\b|this (?:page|post|incident involves)\b", re.I)


@lru_cache(maxsize=8000)
def tidy(description: str) -> str:
    """The description in plain letters, without contact lines, links and birth dates."""
    text = re.sub(r"(?<=\d) (?=(?:st|nd|rd|th)\b)", "", unicodedata.normalize("NFKC", description).replace("\u200b", ""))
    lines = (" ".join(_LINK.sub("", line).split()) for line in text.splitlines())
    # A link that was taken out can leave a space before the comma.
    kept = [re.sub(r" (?=[,;.](?:\s|$))", "", line) for line in lines if not _CONTACT.search(line) or len(line) > 300]
    return re.sub(r"\n{3,}", "\n\n", _BORN.sub("", "\n".join(kept))).strip()


def _joined(text: str) -> str:
    """Undo line breaks in the middle of a sentence."""
    return re.sub(r"(?<=[\w,;])[ \t]*\n(?=[a-z0-9(])", " ", text)


# "... investigation into the death of Bernie Russo, who died on July 1, 2025 following an encounter with ..."
_DEATH = re.compile(r"\bthe deaths? of ((?:a minor, )?[A-Z][^,;]{2,60}?)\s*,\s*who died (on .{20,}?)(?=\.\s|\.?$)", re.M)


@lru_cache(maxsize=8000)
def summary(description: str, limit: int = 260) -> str:
    """The first sentence that says what happened, or "" when none does."""
    text = _joined(tidy(description))
    if m := _DEATH.search(text):
        return f"{m[1][0].upper()}{m[1][1:]} died {m[2]}."
    for sentence in _ENDS.split(text):
        sentence = re.sub(r"^\W*(?:[A-Z][A-Z ,.'-]{2,40}(?::|\s[-\u2013\u2014])\s*)?(?:(?:Los Angeles|Synopsis|Summary|Background|Details|Description|Incident)\s*:\s*)?", "", sentence).strip()
        if len(sentence) < 45 or not _STORY.search(sentence) or _NOT_STORY.search(sentence) or _MIDWAY.match(sentence):
            continue
        if len(sentence) > limit:
            sentence = sentence[:limit].rsplit(" ", 1)[0].rstrip(" ,;") + "\u2026"
        return sentence
    return ""
