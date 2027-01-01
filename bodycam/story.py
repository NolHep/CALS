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
_SHORTENED = "St Ste Apt Ave Blvd Rd Dr Mr Ms Mrs Sgt Lt Cpl Capt Ofc Det Dep Dept Jr Sr No Jan Feb Aug Sept Oct Nov Dec approx vs a.m p.m".split()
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
    r"^(?:materials include|video clips?:|video from|the video (?:includes|shows?)|this is a post about)\b|\bdiscretion\b|\bgraphic\b|\bdisturbing\b|(?<!based on )(?<!based on the )\bpreliminary\b(?! (?:information|investigation|reports?) (?:has )?(?:indicat|reveal|suggest))|\bintended to\b|\bpolicy\b|\bprocedure\b|\btranspar\w+|\breleas(?:es?|ed|ing)\b|\bsubscribe\b|\bfollow us\b"
    r"|\bconclusions?\b|\bunderstanding of\b|\bmay (?:change|evolve)\b|\bcommunity briefing\b|\bviewers?\b|\bthis video\b|\bbody[\s-]*(?:worn )?camera (?:footage|video)\b"
    r"|\binvestigators? (?:immediately )?responded\b|\bplease\b|\b(?:began|commenced|opened|continues?) (?:the|an|its|their) investigation\b"
    r"|\badministrative\b|\breview(?:ed)? by\b|\bdistrict attorney\b|\bunder investigation\b|\bis investigating\b|\bwill (?:be|conduct)\b|\bpresumed innocent\b|\bcontact\b.*\btips?\b"
    r"|\bauthorized the\b|\bpress\b|\bnews release\b|\bin compliance\b|\bcopyright\b|\bcrime stoppers\b|\bmonitored\b|\bnot intended\b|\bpublic records\b"
    r"|\buse[\s-]of[\s-]force investigations?\b|\bcan be found\b|\binformation regarding\b|\bindependent investigation\b|\bfuller picture\b|\bwould have been arrested\b|\bpresents itself as\b|\bwithheld\b|\bhas recommended\b|\bwhen you\b|\bmedia availability\b|\breview board\b|\buses force\b|\bthank you\b|\bthankful\b|\bthe following (?:officers|deputies|is)\b|\bprovid(?:es|ed) (?:\w+ ){0,2}details\b|\bbrief(?:s|ed) the\b|\bdiscuss(?:es|ed) the\b",
    re.I,
)
# "TAMPA, FL. (October 10, 2024) -- During the storm, ...", "Puyallup, WA \u2014 September 24, 2026 \u2014 On ..."
_WRITTEN = rf"\(?(?:[A-Z][a-z]+day, )?(?i:{MONTH})\.? \d{{1,2}},? \d{{4}}\)?\s*[-\u2013\u2014:]*\s*"
_OPENING = re.compile(
    rf"^\W*(?:[A-Z][\w.' -]{{2,30}}, ?(?:[A-Z]{{2}}|(?:[A-Z]\.){{2}}|[A-Z][a-z]{{1,5}}\.)\s*(?:[-\u2013\u2014]+\s*(?:{_WRITTEN})?|{_WRITTEN}))?"
    r"(?:[A-Z][A-Z ,.'-]{2,40}(?:, ?[A-Z][a-z]{1,5}\.)?(?::|\s-|\s?[\u2013\u2014]|\([\w ,]{4,25}\)\s*[-\u2013\u2014]{1,2})\s*)?"
    r"(?:(?:Los Angeles|Synopsis|Summary|Background|Details|Description|Incident|Preliminary report)\s*:\s*)?"
    r"(?:Based on our investigation, the following facts have been preliminarily determined:\s*)?"
    r"(?i:(?:as previously released, )?(?:the |an? )?(?:preliminary|initial) (?:investigation|information|review)(?: of [\w -]+?)? (?:has )?(?:reveal(?:s|ed)|indicat(?:es?|ed)|show(?:s|ed)|suggest(?:s|ed))(?: that)?,?\s*|preliminarily,\s*)?"
)
# "Undersheriff Kevin McMahill provides details of the 8-1-17 incident in which an officer was hurt."
_PRESENTS = re.compile(
    r"^(?:.{0,80}?\b(?:provid(?:es|ed)|discuss(?:es|ed)|gives|shares|briefs|briefed|briefing)|the following is an? [\w ]{0,20}(?:account|summary|overview))\b(?:"
    r"[^.]{0,200}?\b(?:incident|shooting|event|encounter|arrest|pursuit)\b.{0,90}?\b(?:(?:in|during|from|at) which|where|when)\s+(?=\w.{25})"
    r"|(?:[^.]{0,60}?\bdetails)? (?:on|of|about|from|regarding) (?:the scene of )?(?:(?:the|an?) (?:(?:[\d/-]+|[A-Z][a-z]+\.? \d+) )?(?=[^.]{0,60}\b(?:incident|shooting)\b[^.]{0,60}\binvolv(?:ing|ed)\b)|(?=an? (?!officer[ -]involved|(?:an )?(?:\w+ )?incident\b|shooting that))))", re.I | re.S,
)
_NO_ANTECEDENT = re.compile(r"(?:he|she|they|his|her|their|but|those|both|this (?!incident|case|shooting|(?-i:[A-Z]))|it (?!began|started|happened))\b", re.I)
# Such a sentence needs the one before it.
_MIDWAY = re.compile(r"(?:shortly |soon |sometime )?(?:thereafter|afterwards?|after that|then)\b|(?:the|an?|both|he|she|they)(?: [\w'\u2019-]+){0,3} then\b|this (?:page|post|incident involves)\b", re.I)

# Without a word of the police doing something, a sentence that starts with a day or a time mostly is the story.
_DAY = rf"(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|(?:{MONTH})\.? \d|\d{{1,2}}/\d{{1,2}})"
_WHEN = re.compile(
    rf"On (?:the (?:morning|afternoon|evening|night) of )?{_DAY}|(?:Early |Late )(?:on )?{_DAY}"
    r"|(?:At|Around|About|Shortly|Just) (?:(?:after|before|approximately|around|about|past|prior to) )*(?:\d{1,2}:\d\d|\d{1,4} ?(?:hours|[ap]\.?m)|noon\b|midnight\b)"
    r"|(?:Last|Yesterday|This) (?:night|week|weekend|morning|afternoon|evening)\b|Yesterday\b", re.I,
)
# So is the first sentence when it says what happened to somebody. Further down the same words are details.
_WHOM = _WHO[:-1] + (
    r"|firefighters?|paramedics?|sheriff|boys?|girls?|child(?:ren)?|baby|toddlers?|teen\w*|juveniles?|inmate|passengers?|residents?|dogs?|K-?9|suspects|men|women|people|couple|family|thie(?:f|ves)"
    r"|burglars?|robbers?|drivers|car|truck|boat(?:ers?)?|motorcyclist|employees?|clerk|neighbou?rs?|students?|\d+-year-old)"
)
_BEFELL = _DID[:-1] + (
    r"|follow\w*|told|escap\w*|kick\w*|help(?:ed|s)|carr(?:y|ied|ying)|grabb?\w*|punch\w*|dr(?:ove|ives|iving)|jump\w*|climb\w*|hit|injur\w*|robb\w*|steal(?:s|ing)|broke|order\w*|search\w*|freed|sav(?:ed|es|ing)"
    r"|threw|hid(?:ing)?|pinned|trapped|stuck|choking|tackl\w*|detain\w*|track\w*|halted|nab\w*|caught|catch\w*|apprehend\w*|pushed|pull\w*)"
)
_HAPPENED = re.compile(rf"\b{_WHOM}\b.*\b{_BEFELL}\b|\b{_BEFELL}\b.*\b{_WHOM}\b", re.I | re.S)
_BESIDES = re.compile(
    r"\bthis time\b|\byou(?:r|'ll|\u2019ll)?\b|\bour (?:team|department|agency|officers|community)\b|\bepisode\b|\bcommitt\w+|\bshould\b|\btraining\b|\bhired\b|\bceremony\b|\bsworn\b"
    r"|\bsponsor\w*|\bhappy\b|\bcongrat\w*|\bthank\w*|\bsubscribe\b|\bmedia\b|\bfootage\b|\bvideos?\b|\bBWC\b|\bbriefing\b|\bclick\b|\bvisit\b|\bdetails\b|\bstatement\b|\bfor more\b|\bupdates?\b|\bannounc\w*|\bprovides?\b"
    r"|\bshares?\b|\bidentif(?:y|ied|ying)\b|\bactivated\b|\bcommended\b|\bcontinuing\b|\bguilty\b|\bsentenced\b|\bevery\b|\bsome\b"
    r"|\bwill\b|\bhono(?:u?r|rs|red|ring)\b|\bawards?\b|\bhosted\b|\bconferences?\b|\boverview\b|\bthe following\b|\bis one of\b|\bare investigating\b|\bwere requested\b|\barrested and transported\b|\?$|\|", re.I,
)
_LEADS_ON = re.compile(r"(?:watch|take a|check|see|look|join|it|we|this|these|that|those|plus|as part|in the past|here|our|she|he|they|if|how|what|who|why|did|can|do|one of|more|welcome|there|always|never|part \d)\b", re.I)

# One line that is all an agency wrote is the story, unless it is about the video.
_ABOUT_VIDEO = re.compile(
    r"\b(?:BWC|body[\s-]*cams?|body[\s-]*worn|dash[\s-]*cams?|redacted|briefing|conference|updates?|videos?|footage|episode|edition|part \d|discuss\w*|address(?:es|ed)|provides?|shares?|announces?|awarded|commend\w*"
    r"|copy of|involved (?:shooting|incident)|committed to|reminder|welcome|thank\w*|channel|learn|watch|click|here|enjoy)\b|\?$", re.I,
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
    text = re.sub(r"^(?:Description|#?[A-Z]{3,}\d+)(?=[A-Z][a-z]+ )", "", text)  # "#PHXPD800Patrol officers saw ..."
    return "" if _LEFT_BLANK.fullmatch(text) else text


def _joined(text: str) -> str:
    """Undo line breaks in the middle of a sentence."""
    text = re.sub(r"\b(in|at|on|of|the|to|and|for|with|from|near)[ \t]*\n(?=\w)", r"\1 ", text)
    return re.sub(r"(?<=[\w,;])[ \t]*\n(?=[a-z0-9(])", " ", text)


# "... investigation into the death of Bernie Russo, who died on July 1, 2025 following an encounter with ..."
_DEATH = re.compile(r"\bthe deaths? of ((?:a minor, )?[A-Z][^,;]{2,60}?)\s*,\s*who died (on .{20,}?)(?=\.\s|\.?$)", re.M)


def sentences(text: str) -> list[str]:
    return [sentence for sentence in _ENDS.split(text) if sentence]


# "AURORA, Colo. (Sept. 18, 2025) \u2013 The ..." falls apart at the "Colo." or the "Sept."
_LEFT_OVER = re.compile(r"(?:\(?[^()]{0,45}\)\s*[-\u2013\u2014:]*|[-\u2013\u2014]+|[A-Z][A-Z .,']{2,30}[-\u2013\u2014]+(?= ))\s*(?=\S)")


def _opened(sentence: str) -> str:
    """The sentence without what only leads up to it."""
    rest = _LEFT_OVER.sub("", sentence, count=1) if _LEFT_OVER.match(sentence) else sentence
    rest = _PRESENTS.sub("", _OPENING.sub("", rest)).strip()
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


# "Last night, deputies ..." says nothing months later, when the day stands next to it.
_LATELY = re.compile(
    r"(?:(?:just|late|early|earlier) )?(?:yesterday|today|tonight|(?:over|during) the (?:past )?weekend|last (?:night|week|month|weekend|(?:mon|tues|wednes|thurs|fri|satur|sun)day)"
    r"|this (?:past )?(?:morning|afternoon|evening|week|weekend|month))(?: (?:morning|afternoon|evening|night))?"
    rf"(?:,? (?:\(?\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?\)?|(?:on )?(?:{MONTH})\.? \d{{1,2}}(?:st|nd|rd|th)?(?:,? \d{{4}})?))?"
    r"(?:, ?(?=\S)| (?=(?-i:[A-Z\d])|(?:our|the|an?|at|around|about|approximately|just|in|near|deput(?:y|ies)|officers?|police|two|three|four|five|several|members|detectives)\b))", re.I
)


def says_when(sentence: str) -> bool:
    return bool(_ON.match(sentence) or _LATELY.match(sentence))


def _without_lately(sentence: str) -> str:
    if not (m := _LATELY.match(sentence)):
        return sentence
    return sentence[m.end()].upper() + sentence[m.end() + 1:]


def _shorter(sentence: str, limit: int) -> str:
    return sentence if len(sentence) <= limit else sentence[:limit].rsplit(" ", 1)[0].rstrip(" ,;") + "\u2026"


def _small(sentence: str) -> list[str]:
    """A heading has its words in capitals, or begins most of them with one."""
    return re.findall(r"(?<!\S)[a-z]{2,}\b", sentence)


def _worded(sentence: str) -> bool:
    return len(_small(sentence)) >= 4


def _broken_off(sentence: str) -> bool:
    return len(sentence) < 90 and sentence.endswith(("\u2026", "..."))


def _usable(sentence: str) -> bool:
    return len(sentence) >= 40 and _worded(sentence) and not (
        _broken_off(sentence) or _NOT_STORY.search(sentence) or _BESIDES.search(sentence) or _MIDWAY.match(sentence) or _NO_ANTECEDENT.match(sentence))


def _perhaps(told: list[str]) -> int | None:
    """Which sentence says what happened, if none does it clearly."""
    when = [n for n, sentence in enumerate(told) if _WHEN.match(sentence) and _usable(sentence)]
    first = [0] if told and _HAPPENED.search(told[0]) and not _LEADS_ON.match(told[0]) and _usable(told[0]) else []
    return next(iter([*(n for n in when if not told[n].endswith(("\u2026", "..."))), *first, *when]), None)


def repeats(sentence: str, title: str) -> bool:
    """Whether a sentence has hardly a word that the title lacks."""
    return bool(title) and len(set(re.findall(r"\w+", sentence.lower())) - set(re.findall(r"\w+", title.lower()))) < 2


@lru_cache(maxsize=8000)
def summary(description: str, day: str | None = None, limit: int = 260, title: str = "", sure: bool = False) -> str:
    """The first sentence that says what happened, or "" when none does.
    ``day`` and ``title`` stand beside it and need not be repeated.
    ``sure`` goes only by what the police did."""
    text = _joined(tidy(description))
    if m := _DEATH.search(text):
        return f"{m[1][0].upper()}{m[1][1:]} died {m[2]}."
    opened = [_opened(sentence) for sentence in sentences(text) if not repeats(sentence, title)]
    told = [_without_day(sentence, day) for sentence in opened]
    clear = [n for n, s in enumerate(told) if len(s) >= 45 and _STORY.search(s) and not _NOT_STORY.search(s) and not _MIDWAY.match(s)]
    whole = [n for n in clear if not _broken_off(told[n]) and (_worded(told[n]) or len(small := _small(told[n])) > 1 and max(map(len, small)) > 4)]
    best = next(iter(whole), None)
    if best is not None and _NO_ANTECEDENT.match(told[best]):  # Who "they" are stands in the sentence before.
        best = best - 1 if best and _usable(opened[best - 1]) else next((n for n in whole if not _NO_ANTECEDENT.match(told[n])), None)
    if best is None and not sure:
        best = _perhaps(opened)
    if best is None:
        best = next(iter(whole or clear), None)
    if day:
        told = [_without_lately(sentence) for sentence in told]
    if best is not None:
        return _shorter(told[best], limit)
    alone = told[0] if told else ""
    said = len(told) == 1 and 30 <= len(alone) <= limit and _worded(alone)
    return alone if said and not _ABOUT_VIDEO.search(alone) and not _NOT_STORY.search(alone) else ""
