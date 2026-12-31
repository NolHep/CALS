"""Read an agency's title: what it is about, once the filing is taken out.

Agencies name videos for themselves: "HPD Critical Incident - 2026-11-28 at 8417
Eastover Street - Smith" is one of five cameras at one address. A headline only
drops what the page shows elsewhere (the date, the agency, the camera, the case
number) and spells out abbreviations. It never adds what the agency did not say.
"""

from __future__ import annotations

import re
from functools import lru_cache

_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
DATE = re.compile(
    r"(?:\b(?:that occurred on|incident occurrence|occurred(?: on)?|dated|on|from|for|in|the)\s+)*"
    r"(?:\b(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s*)?(?:"
    rf"\b{_MONTH},?\s*\d{{1,2}}(?:st|nd|rd|th)?(?:\s*,?\s*20\d\d\b|\b(?!\s*(?:block|blk|hundred|precinct)))"
    r"|(?<![\d./#-])\d{1,2}\s?([/.-])\s?\d{1,2}\s?\1\s?(?:20)?\d\d(?![\d/]|-\S)"
    r"|(?<!\d)(?<!\d )[01]?\d [0-3]?\d (?:20)?[12]\d(?![\d/-])(?! ?(?:block|hours|st\b|nd\b|rd\b|th\b))"
    r"|(?<![\d-])20\d\d[-_ ][01]\d[-_ ][0-3]\d(?:T\d\d[: ]\d\d[: ][\d.]+Z?)?(?!\d)|(?<!\d)20[12]\d[01]\d[0-3]\d(?:\d{6})?(?!\d)"
    r"|(?<![0-9A-Za-z])[01]\d[0-3]\d(?:20)?[12]\d(?!\d)"
    rf"|\b{_MONTH},?\s*20\d\d\b|\b\d{{1,2}} {_MONTH} 20\d\d\b"
    r")",
    re.I,
)
CASE = re.compile(
    r"(?<![\d-])(?:\d{4}|\d{2}) ?-\d{4,8}\b|\b\d\d-\d{3}-\d{3,4}\b|\b\d\d[A-Z]{2}\d{6}\b|\bNRF[\s-]?\d+-\d+\b|#\s?\d{6,}\b|\b\d{8,10}\b"
    r"|(?<=\bUOF )\d{4}-\d+\b|(?<=\bOIS )\d{4}-\d+\b|\b20\d\d-\d{1,2}(?= OIS\b)|(?<=\bOIS )#?\d{1,2}(?: 20\d\d)?(?=\s*(?:$|[-|]|DR\b))"
)
_CAMERA = (
    r"(?:body[\s-]*(?:and dash|(?:worn[\s-]*)?)[\s-]*cam(?:era)?s?|body[\s-]*worn|bodycams?|BWCs?|BCam|VMC"
    r"|dash(?:board)?[\s-]*cam(?:era)?s?|in[\s-]*(?:car|squad)[\s-]*cam(?:era)?s?|squad (?:car )?(?:dash )?camera)"
)
_RANK = r"(?:officers?|ofcr?s?|deput(?:y|ies)|sergeants?|sgt|detectives?|det|lieutenants?|lt|captain|corporal|cpl|troopers?|tpr|agents?|p\.?o|sro)\.?"
_NAME = r"[A-Z][\w'\u2019-]*\.?"

_FILED = re.compile(r"[(\[]*\b(?:(?:incident|report|case|event|log|ref|DR|IA|SFSO)\s*)?(?:no\.?|numbers?)?\s*#?\s*(?:" + CASE.pattern + r")[)\]]*", re.I)

_ASIDE = re.compile(
    r"[(\[]?\b(?:viewer discretion(?: is)? advised|(?:(?:content |trigger )?warning[\s:-]*)?graphic(?: content| video| footage)?(?: warning)?\b(?! (?:novel|design))|(?:content|trigger) warning|audio[\s-]*described(?: version)?"
    r"|(?:in |with )?(?:spanish|english|asl) (?:version|subtitles|captions)|(?:versi\u00f3n )?en espa[n\u00f1]ol|espa\u00f1ol"
    r"|redacted(?: for privacy)?|no redaction needed|HD ?1080p?|CICB|recap|media edit|media kit|for media|(?:without|no) narration|(?:reduced|slow) speed|SD 480p"
    r"|closed caption(?:ed|s)?|audio only)\b[)\]]?|\((?:spanish|english|asl)\)|\((?:PDF|DOCX?)\b[^)]*\)|\bRAW\b(?: video)?|[*~\u26a1\ufe0f]+|#[A-Za-z]\w*",
    re.I,
)
# Everything that is filing. Each becomes a break between two parts of the title.
_FILING = [
    # "Axon Body 3 Video 2022 09 15 1723 X60A0524C" is a file name.
    re.compile(r"\b(?:Extraction[\s\d]+)?Axon (?:Body|Fleet|Flex) ?\d?(?: Video)?(?: 20\d\d \d\d \d\d(?: \d{4})?)?(?:\s+[XD][0-9A-Z]{7,8}\b)?", re.I),
    # "[00:25:00 - 00:50:00]" says which stretch of a long recording it is.
    re.compile(r"[(\[]?\b\d{1,2}:\d\d(?::\d\d)?\s*[-\u2013]\s*\d{1,2}:\d\d(?::\d\d)?\b[)\]]?|\b\d{1,2}:\d\d ?[ap]\.?m\b\.?", re.I),
    DATE,
    _FILED,
    _ASIDE,
    re.compile(
        r"\b(?:(?:releases?|released|releasing)\s+(?:the\s+)?)?(?:(?:raw|redacted|unedited|unredacted|additional|all \d+)\s+)*"
        r"(?:(?:drone|audio|air \d|dash|surveillance|cell ?phone)\s*(?:and|&|/|,)\s*)?(?:(?:[\w-]+\s+){0,2}[\w-]+['\u2019]s\s+)?"
        rf"{_CAMERA}(?:\s*(?:,|\band\b|&|/|\+)\s*(?:{_CAMERA}|audio|vehicle|drone|UAS))*(?:['\u2019]s)?"
        r"(?:\s+(?:footage|videos?|recordings?|clips?|released|releases?|highlights?|archives?|series|in action|incident|files?|of the (?:week|month|day))\b)*"
        r"(?:\s+(?:from|of|related to|in reference to|regarding|in response to|for|during)(?=\s))?",
        re.I,
    ),
    re.compile(
        rf"\b(?:(?:[Ii]nvolved|[Ww]itness|[Ss]econd|[Tt]hird|[Ff]irst)\s+)?(?i:{_RANK})\s*#?\d+\b"
        rf"|\b(?:[Ii]nvolved|[Ww]itness)\s+(?i:{_RANK})(?![\w-])|\b[IW]O\d?\b"
        r"|\(?\b(?i:OIS\s+)?\d+\s*(?i:of|/)\s*\d+\)?|(?i:\b(?:video|clip|part|pt|camera|cam|recording|episode|ep)\b\.?\s*#?\d{1,3}(?:\s+of\s+\d+)?\b(?! (?:block|blk|[nsew]\b)))"
    ),
    re.compile(
        r"\b(?:(?:officers?[\s-]*involved )?(?:critical |community )?incident )?(?:community |media |video )?(?:briefings?|debrief(?:s|ing)?|brief|review|summary|videos?|releases?|released)\b"
        r"(?:\s+(?:videos?|releases?|released|summary|review|footage))*(?:\s+(?:of|from|for)(?=\s))?(?:\s+the\b)?|\brecording release\b"
        r"|\bfollow[\s-]*up(?: to)?\b|\bpress conference\b|\b[A-Z]{2,5} investigates\b(?:\s+the\b)?|\bupdate[ds]?\b(?:\s+(?:of|on)\b)?|,?\s*\blog\s+#?\d[\d-]+",
        re.I,
    ),
]
_KIND = re.compile(
    r"\b(?:(?:non-?)?fatal |off[\s-]*duty )?(?:officers?|police|deput(?:y|ies)|troopers?|agents?)['\u2019]?s?[\s-]*involved[\s-]*(?:critical incident|incident|shootings?|death|crash|collision)(?: incident)?\b"
    r"|\bin[\s-]*custody[\s-]*death\b|\b(?:serious )?use[\s-]*of[\s-]*(?:deadly[\s-]*)?force(?: incident)?\b|\bcritical incidents?\b",
    re.I,
)
_SPELLED = [
    (re.compile(r"\bO\.?I\.?S\b"), "officer-involved shooting"),
    (re.compile(r"\bOICI\b"), "officer-involved critical incident"),
    (re.compile(r"\bOID\b"), "officer-involved death"),
    (re.compile(r"\bUOF\b"), "use of force"),
    (re.compile(r"\bbl(?:oc)?k\b\.?", re.I), "block"),
    (re.compile(r"\bOfcr?\b\.?"), "Officer"),
]
_BREAK = re.compile(r"\s*(\s[-\u2013\u2014]+(?=\s|$)|[-\u2013\u2014]+\s|\s[-\u2013\u2014]+(?=[A-Z])|--+|/{2,}|\s/\s|\||:(?=\s|$)|;|\x00)\s*")
# Left between two breaks, these say nothing about what happened.
_EMPTY = set(
    "a an and at by for from in involving of on the to with video videos footage incident incidents case media update overview narrated"
    " new full complete critical community involves reference additional recording recordings view camera cam scene raw spanish english audio ccn &".split()
)
_KEEP_CAPS = re.compile(r"^(?:[NSEW]|[NS][EW]|I|II|US|SR|DUII?|DWI|OWI|K-?9s?|SUV|SWAT|CPR|ATV|UTV|RV|AED|IH|FM|CR|ICE|LEO|PIT|UAS|PSA|AR|CA|TX|FL|(?!ALSO)[A-Z]{1,4}(?:PD|SO))$")
# "Officer Brandon Huddleston" names a camera. "Deputy Survives Shooting" is news.
_NEWS = r"(?!.*\b(?i:surviv|shoot|shot|rescu|sav(?:e|ing)|arrest|stop|help|find|respond|injur|accident|crash|pursu|involv|attack|struck|kill|catch|chas|hit|assist|deliver|recover|locat)\w*)"
_OFFICER = re.compile(rf"^{_NEWS}(?i:{_RANK})\s+(?:{_NAME}\s*){{1,3}}\d*(?:\s*\([A-Z]\d+\))?$")


def _calm(text: str, least: int = 8) -> str:
    """A title in capitals, in ordinary letters."""
    letters = [c for c in text if c.isalpha()]
    if len(letters) < least or sum(c.isupper() for c in letters) < 0.8 * len(letters):
        return text
    return " ".join(w if _KEEP_CAPS.match(w.strip(".,()")) or any(c.isdigit() for c in w) else w.capitalize() for w in text.split())


def _kind(match: re.Match) -> str:
    """The usual phrases, always written one way."""
    words = re.sub(r"[\s-]+", " ", match.group().lower()).replace("\u2019", "'")
    words = re.sub(r"\b(officer|police|deput(?:y|ies)|trooper|agent)(?:'s|s')?s? involved\b", r"\1-involved", words).replace("deputies-", "deputy-")
    words = words.replace("off duty", "off-duty").replace("non fatal", "non-fatal").replace("nonfatal", "non-fatal").replace("in custody", "in-custody")
    return words.replace("shooting incident", "shooting")


@lru_cache(maxsize=1024)
def _own_name(agency: str, city: str) -> re.Pattern:
    """The agency's name where it stands alone, not where the agency did something."""
    town = re.escape(city)
    return re.compile(
        rf"^(?:the )?(?:{re.escape(agency)}|(?:{town}(?:,? [A-Z][A-Z])? )?(?:police|sheriff['\u2019]?s?)(?: department| dept\.?| office)?|{town} PD|{town}"
        r"|(?-i:[A-Z]{1,5}(?:PD|SO|PS)|PCSD|SAPD|LMPD|MPD))['\u2019]?s?\b[\s,]*",
        re.I,
    )


_EDGE = " ,.:;|/&()[]\x00\u2013\u2014-"
_DANGLING = re.compile(r"(?:\s+(?:of|on|at|in|from|for|to|by|with|near|and|the|an?|its|caught|recorded))+$", re.I)
_STARTS = re.compile(r"^(?:(?:of|on|from|for|to|that|and|[Rr]egarding)\s+(?:the\s+)?)+(?=\w)|^the\s+(?=in-custody|officer|deputy|fatal)")
_ENDS_IN_KIND = re.compile(r"(?:" + _KIND.pattern + r"|\b(?:OIS|OICI|OID|UOF))$", re.I)


def _cut(text: str, pattern: re.Pattern) -> str:
    """Take filing out. Inside a sentence the words stay, but a date still goes."""

    def taken(m: re.Match) -> str:
        before, after = text[: m.start()].rstrip(" "), text[m.end():].lstrip(" ")
        if (
            pattern is _ASIDE or not before or not after or before[-1] in _EDGE or after[0] in _EDGE
            or _KIND.match(after) or _ENDS_IN_KIND.search(before) or m.group().lower().startswith("releas")
        ):
            return "\x00"
        return " " if pattern in (DATE, _FILED) else m.group()

    return pattern.sub(taken, text)


@lru_cache(maxsize=20000)
def parts(title: str, agency: str = "", city: str = "") -> tuple[tuple[str, str], ...]:
    """What the title says beyond filing, each part with the mark before it."""
    text = " ".join(title.replace("_", " ").split())
    name, found = _own_name(agency, city), []
    # "HPD Critical Incident" loses HPD. "FCSO Busts Shoplifting Ring" does not.
    rest = name.sub("", text).lstrip(_EDGE)
    if rest != text and any(p.match(rest) for p in (_KIND, *(spelled for spelled, _ in _SPELLED), *_FILING)):
        text = rest
    for pattern in _FILING:
        text = _cut(text, pattern)
    for pattern, words in _SPELLED:
        text = pattern.sub(words, text)
    pieces = _BREAK.split(_calm(text))
    for mark, piece in zip(["", *pieces[1::2]], pieces[::2]):
        if not re.search(r"\d", piece):
            piece = _calm(piece, 5)
        piece = _KIND.sub(_kind, re.sub(r"\(\s*\)|\[\s*\]|\s+(?=[,.;:!?)])", "", piece))
        piece = _DANGLING.sub("", piece.strip(" ,.-\u2013\u2014&/#").strip()).strip(" ,")
        rest = name.sub("", piece)
        if not rest or _KIND.match(rest) or rest.lower() in _EMPTY:
            piece = rest
        if piece.count("(") != piece.count(")"):
            piece = piece.strip("()")
        said = {w.lower().strip(".,") for w in piece.split()}
        # A number on its own counts cameras.
        if piece and not said <= _EMPTY and not re.fullmatch(r"\W*\d{1,3}\W*", piece) and piece.lower() not in (p.lower() for _, p in found):
            found.append((mark, piece))
    return tuple(found)


_STREET = r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Way|Court|Ct|Highway|Hwy|Parkway|Pkwy|Trail|Circle|Place|Pl|Station|Division|County|Precinct|District)"
# What follows the kind is nearly always the place, unless it is one of these.
_PLAIN = r"(?:Bureau|Community|Data|Death|Debrief\w*|Following|Footage|In|Injury|Investigat\w+|Involving|Near|On|Perimeter|Policy|Protocol|Public|Reflection|Report\w*|Response|Ruled|Scene|Team|Update|Vehicle)"
_KIND_THEN_PLACE = re.compile(rf"({_KIND.pattern}) (?:(Near|At|On|In|Of|From|Involving) |(?=\d|[A-Z][a-z]*\.? ?[A-Z\d]|[A-Z][a-z]+$))(?!{_PLAIN}\b)")
_ADDRESS = re.compile(rf"\bat \d+ .*|\b\d{{2,5}} (?:[\w.]+ ){{1,4}}{_STREET}\b\.?$")


def headline(title: str, agency: str = "", city: str = "") -> str:
    """What the title says happened, or "" when it is filing from end to end."""
    said = [(m, p) for m, p in parts(title, agency, city) if not _OFFICER.match(p)]
    if not any(re.search(r"[A-Za-z]{3}", p) for _, p in said):
        said = []
    if said:
        said[0] = ("", _STARTS.sub("", said[0][1]))
    if re.search(r"\bcritical incident", title, re.I) and not any(_KIND.search(p) for _, p in said):
        said.insert(0, ("", "critical incident"))
    text = ""
    for mark, part in said:
        if not text:
            text = part
        elif mark.strip() == "-" and _ADDRESS.search(text) and re.fullmatch(r"[A-Z][a-z'\u2019]+(?:-[A-Z][a-z]+)?(?: \d)?", part):
            continue  # "at 8417 Eastover Street - Smith" is Smith's camera.
        elif re.match(r"(?:at|on|in|near|of|from)\b|\(", part):
            text += " " + part
        elif mark.strip() == ":" and not _KIND.fullmatch(text):
            text += ": " + part
        else:
            text += (", " if _KIND.search(text) or _KIND.match(part) else " \u2013 ") + part
    # "officer-involved shooting Near 6500 S. Harvard", "officer-involved shooting 4000 Keystone Ave"
    if text and (episode := not re.search(r"\d\s*[-:\u2013]", title) and re.search(r"\bep(?:isode)?\b\.?\s*#?0*(\d+)", title, re.I)):
        text += f", episode {episode[1]}"
    text = re.sub(rf"({_KIND.pattern}),? \1", r"\1", " ".join(text.split()), flags=re.I)
    text = _KIND_THEN_PLACE.sub(lambda m: m[1] + (f" {m[2].lower()} " if m[2] else ", "), text)
    if _own_name(agency, city).sub("", text).strip(_EDGE) in ("", "'s Office", "\u2019s Office"):
        return ""
    return text[:1].upper() + text[1:]
