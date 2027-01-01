"""Read an agency's title: what it is about, once the filing is taken out.

Agencies name videos for themselves: "HPD Critical Incident - 2026-11-28 at 8417
Eastover Street - Smith" is one of five cameras at one address. A headline only
drops what the page shows elsewhere (the date, the agency, the camera, the case
number) and spells out abbreviations. It never adds what the agency did not say.
"""

from __future__ import annotations

import re
from functools import lru_cache

from cals.courts import STATE_NAMES

_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
DATE = re.compile(
    r"(?:\b(?:that occurred on|incident occurrence|occurred(?: on)?|dated|on|from|for|in|the)\s+)*"
    r"(?:\b(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s*)?(?:"
    rf"\b{_MONTH},?\s*\d{{1,2}}(?:st|nd|rd|th)?(?:\s*,?\s*20\d\d\b|\b(?!\s*(?:block|blk|hundred|precinct)))"
    r"|(?<![\d/#-])(?<!\d\.)\d{1,2}\s?([/.-])\s?\d{1,2}\s?\1\s?(?:20)?\d\d(?![\d/]|-\S)"
    r"|(?<!\d)(?<!\d )[01]?\d [0-3]?\d (?:20)?[12]\d(?![\d/-])(?! 20[12]\d\b)(?! ?(?:block|hours|st\b|nd\b|rd\b|th\b))"
    r"|(?<=\d )[01]\d [0-3]\d 20[12]\d(?![\d/-])"  # "Dash Camera 2 01 14 2020"
    r"|(?<![\d-])20\d\d[-_ ][01]\d[-_ ][0-3]\d(?:T\d\d[: ]\d\d[: ][\d.]+Z?)?(?!\d)|(?<!\d)20[12]\d[01]\d[0-3]\d(?:\d{6})?(?!\d)"
    r"|(?<![0-9A-Za-z])(?<!\d-)(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?:20)?[12]\d(?!\d)"
    rf"|\b{_MONTH},?\s*20\d\d\b|\b\d{{1,2}} {_MONTH} 20\d\d\b"
    r")",
    re.I,
)
_MONTH_OF = re.compile(rf"(?:\w+\s+)*{_MONTH},?\s*20\d\d", re.I)
CASE = re.compile(
    r"\bLLV\d{9,}\b|\b\d\d-[A-Z]\d{5}\b|\bA\d\d-\d{2,5}\b|\bP\d\d[ -]?\d{4,5}\b|\bCN \d\d \d{4,6}\b|(?<![\d-])(?:\d{4}|\d{2}) ?-\d{4,8}\b|\b\d\d-\d{3}-\d{3,4}\b|\b\d\d[A-Z]{2}\d{6}\b|\bNRF[\s-]?O?\d+-\d+\b|#\s?\d{6,}\b|\b\d{8,10}\b"
    r"|^\d\d \d{5,6}\b|(?<=\bUOF )\d{4}-\d+\b|(?<=\bOIS )\d{4}-\d+\b|\b20\d\d-\d{1,2}(?= OIS\b)|(?<=\bOIS )#?\d{1,2}(?: 20\d\d)?(?=\s*(?:$|[-|]|DR\b))"
)
_CAMERA = (
    r"(?:(?:axon |officer-worn )?body[\s-]*(?:and dash|(?:worn[\s-]*)?)[\s-]*cam(?:era)?s?|body[\s-]*worn|lapel(?: cam(?:era)?s?|(?= (?:video|footage)))|bodycams?|BWCs?|BCam|ICC|VMC"
    r"|dash(?:board)?[\s-]*cam(?:era)?s?|in[\s-]*(?:car|squad)(?:[\s-]*cam(?:era)?s?|(?= videos?\b))|fleet[\s-]*cam(?:era)?s?|squad (?:car )?(?:dash )?camera)"
)
_RANK = r"(?:officers?|ofcr?s?|deput(?:y|ies)|sergeants?|sgt|detectives?|det|lieutenants?|lt|captain|corporal|cpl|troopers?|tpr|agents?|p\.?o|sro)\.?"
_NAME = r"[A-Z][\w'\u2019-]*\.?"
_CHIEF = r"(?:(?:[Ii]nterim|[Dd]eputy|[Aa]ssistant|[Aa]cting|[Pp]olice) )*(?:[Cc]hief|[Ss]heriff|[Mm]ayor|[Cc]ommissioner|[Ss]uperintendent),?(?: (?!Officer|Deputy|Trooper|Police|Critical|Fatal)[A-Z][\w.'\u2019-]+){1,2}"

# In Las Vegas the radio code of the call may follow, "LLV230800048529 401B #1",
# and NPR or FOIL stands before the number of a records request.
_FILED = re.compile(r"[(\[]*\b(?:(?:(?<!involved[ -])incident|report|case|event|log|ref|CFS|DR|IA|SFSO|LCMCT)\s*)?(?:no\.?|numbers?)?\s*#?\s*(?:LLV\d{9,}[\s\u2013-]*4\d\d[A-Z]?\b|NPR\d{4}[ -]\d{7}\b|FOIL \d{4}-\d{2,5}\b|" + CASE.pattern + r")[)\]]*", re.I)
# "YOUTUBE Road Rage Shooting 2" and "Smith's shooting #5 YouTube" say where the video went.
POSTED = re.compile(r"^youtube\b\W*|(?<=\d)\s+youtube$", re.I)

_ASIDE = re.compile(
    r"[(\[]?\b(?:viewer discretion(?: is)?(?: advised)?|(?:(?:content |trigger )?warning[\s:-]*)?graphic(?: content| video| footage)?(?: warning)?\b(?! (?:novel|design))|(?:content|trigger) warning|audio[\s-]*described(?: version)?"
    r"|(?:in |with )?(?:spanish|english|asl) (?:version|subtitles|captions)|(?:versi\u00f3n )?en espa[n\u00f1]ol|espa\u00f1ol"
    r"|redact(?:ed|ion)?(?: for privacy)?|no redaction needed|HD ?1080p?|16x9|CICB|recap|media edit|media kit|for media|(?:without|no) narration|(?:reduced|slow) speed|SD 480p"
    r"|^version \d+|narration (?:by )?(?:captain|lieutenant|sergeant|chief) \w+|blurred|closed caption(?:ed|s)?|audio only|social media version|confidential briefing version|(?:FPDT )?website video|final[\s\d]*$|v\d$|for the media\b\.?|the videos? (?:is|are) being released(?: on)?|corrected (?:date|version)|this video (?:contains|may contain) [^.|]*\.?|(?:warning[\s:\u2013-]*)?(?:extremely |very )?(?:strong|explicit) language(?: in video)?)\b[)\]]?|\((?:spanish|english|asl|CIB|(?:no )?(?:sound|audio)|full(?: version)?|summary|edited)\)|\[archive\]|[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u200D\uFE0F]+|\((?:PDF|DOCX?)\b[^)]*\)|\bRAW\b(?: video)?|[*~\u26a1\ufe0f]+|#[A-Za-z]\w*",
    re.I,
)
# "Chief Garcia Press Conference - OIS Bahama Dr", "Statement From The Dallas Police Department Concerning", "Sheriff Gualtieri releases"
_TALKS = re.compile(
    rf"(?:\b{_CHIEF}\s+|(?i:\bduring (?:the )?)?\b[\w/]+['\u2019]s\s+(?=[Pp]resser))?"
    rf"(?i:\b(?:(?:press|news) (?:conferences?|briefings?)|presser|media availability)\b(?:\s+(?:update|was held|at \d{{1,2}} ?[ap]m))*)(?:\s+with (?:[A-Z]{{2,5}} )?{_CHIEF})?"
    r"(?i:(?:\s+(?:regarding|concerning|on|about|for|in reference to)(?=\s))?(?:\s+the\b)?)"
    rf"|(?:\b{_CHIEF}\s+)?(?i:\b(?:statement(?: and video)?(?: (?:from|by) the [\w ]{{3,40}}?)? (?:regarding|concerning)|(?:community |video )?message(?: from [\w ]{{3,40}}?)? (?:regarding|concerning|about|on))\b)|\b{_CHIEF} (?i:releases|speaks (?:about|on)|discus+es)(?=\s)"
    rf"|\bwith {_CHIEF}$|(?i:\bedited video used for\b|/ bi-?weekly\b|(?:\band |& )?\brelease of (?:the )?videos?\b(?: (?:in|of|from)(?=\s))?)"
)
_TOPIC = re.compile(r"\b(?:regarding|concerning|on|about|for|in reference to)(?: the)?$", re.I)
# Everything that is filing. Each becomes a break between two parts of the title.
_FILING = [
    re.compile(
        r"^(?:(?:[A-Z]{2,5}|(?:[A-Z][a-z]+ )?(?:Police )?(?:Chief|Sheriff)(?: [A-Z][\w.'\u2019-]+){0,2}) (?=[a-z]|[DGPSRIT]))?(?:"
        r"(?i:gives|provides|shares|releases|issues) (?i:an? |the |new |more |additional )?(?i:updates?|information|details|statement) (?i:on|about|concerning|regarding|of)"
        r"|(?i:releases) (?i:video|audio|footage)(?i:(?: and| &|,) [\w-]+(?: (?:audio|video|tapes?|calls?|recordings?))+)? (?i:of|from)"
        r"|(?i:speaks|talks) (?i:on|about)|(?i:discusses)|(?<=\w )on(?= (?:the |an? )?(?:[Oo]fficer|[Dd]eputy|[Pp]olice)))(?i: the| an?)?(?!\w)"
    ),
    re.compile(r"^LCMCT(?: / SWIIRT)?\b|(?:\bInv\. by )?\bISP D[CI]I(?: Z\d)?\b|\bRev\. (?:by )?[\w ]+? S\.?A\b\.?|(?<=, )PI(?=,)|\bby (?:Chief|Sheriff) [A-Z]\w+$|\s(?:&|and) [Rr]ecommends\b.*"),
    # "Axon Body 3 Video 2022 09 15 1723 X60A0524C" is a file name, and " 1 1" the end of one.
    re.compile(r"(?:(?<=[a-z])|(?<= 20[12]\d)) 1 1$|\b(?:Extraction[\s\d]+)?Axon (?:Body|Fleet|Flex) ?\d?(?: Video)?(?: 20\d\d[ -]\d\d[ -]\d\d(?: \d{4})?(?: UTC)?)?(?:\s+[XD][0-9A-Z]{7,8}\b)?", re.I),
    # "[00:25:00 - 00:50:00]" says which stretch of a long recording it is.
    re.compile(r"[(\[]?\b\d{1,2}:\d\d(?::\d\d)?\s*[-\u2013]\s*\d{1,2}:\d\d(?::\d\d)?\b[)\]]?|\b\d{1,2}:\d\d ?[ap]\.?m\b\.?", re.I),
    DATE,
    # "OIS #13 for 2018" is a count.
    re.compile(r"\s?# ?\d{1,3} (?:for|of|in) 20\d\d\b|\(no music\)|\.(?:mp4|m4v|mov|wmv|avi)\b", re.I),
    # "Official Release by Modesto Police Department:", "MPD Official Press Release:", and what was not meant to stay in a title.
    re.compile(
        r"(?:\bofficial )?(?:\b(?:video|press|news|media) )*\brelease by (?:the )?(?:[\w.'\u2019]+ ){1,4}?(?:department|office|PD)\b"
        r"|(?:\b(?-i:[A-Z]{2,5}) )?\bofficial (?:(?:video|press|news|media) )+(?:release|statement|update)\b|\bafter[\s-]the[\s-]fact recording\b|\bdraft$", re.I
    ),
    _TALKS,
    _FILED,
    _ASIDE,
    re.compile(rf"\bcaught on (?:[\w'\u2019-]+ ){{0,3}}?{_CAMERA}", re.I),
    re.compile(
        r"\b(?:(?:releases?(?: of)?|released|releasing)\s+(?:the\s+)?)?(?:(?:raw|redacted|unedited|unredacted|additional|entire|all \d+)\s+)*"
        r"(?:(?:drone|audio|air \d|dash|surveillance|cell ?phone|9-?1-?1(?: (?:audio|calls?))?)\s*(?:and|&|/|,)\s*)?(?:(?:[\w-]+\s+){0,2}[\w-]+['\u2019]s\s+)?"
        rf"{_CAMERA}(?:\s*(?:,|\band\b|&|/|\+)\s*(?:{_CAMERA}|audio|vehicle|drone|UAS))*(?:['\u2019]s)?"
        r"(?:\s+(?:footage\d?|videos?|recordings?|clips?|compilation|released|releases?|provided|highlights?|archives?|series|in action|incident|files?|only|\(only\)|(?:full|complete|entire)(?= video)|of the (?:week|month|day))(?!\w))*(?:\s+#?\d{1,2}(?=\s+(?:from|of)\b|\s{2,}\S|\s*\x00))?"
        r"(?:\s+(?:from|of|related to|in reference to|regarding|in response to|for|during)(?=\s))?",
        re.I,
    ),
    re.compile(
        rf"\b(?:(?:[Ii]nvolved|[Ww]itness|[Ss]econd|[Tt]hird|[Ff]irst)\s+)?(?i:{_RANK})\s*#?\d+\b(?!/\d)"
        rf"|\b(?:[Ii]nvolved|[Ww]itness|[Ss]ubject)\s+(?i:{_RANK})(?![\w'\u2019-])|\b[IW]O\d?\b"
        # "Third Officer Responding", "Secondary Officer Response to"
        r"|(?i:\b(?:second(?:ary)?|third|fourth|first|additional|back-?up|assisting|responding) (?:responding )?(?:officer|deputy|unit)(?: (?:response|responding|arriv\w+))?(?: to(?! \d))?\b)"
        r"|\(?\b(?i:OIS\s+)?\d+\s*(?i:of|/)\s*\d+\)?|(?i:\b(?:video|clip|part|pt|camera|cam|recording|episode|ep|vol)\b[.:]?\s*#?\d{1,3}(?:\s+of\s+\d+)?\b(?! (?:block|blk|[nsew]\b)))"
    ),
    re.compile(
        r"\b(?:(?:officers?[\s-]*involved )?(?:critical |community |major )?incident |significant event(?=:| briefing) ?)?(?:community |media |video |public |news |press |scene |chief['\u2019]s |sheriff['\u2019]s )*(?:briefings?|debrief(?:s|ing)?|brief|review(?! (?:and|board|committee))|summary|overview|videos?|releases?|released(?: by (?:the )?(?:sheriff|police|chief)\b)?)\b"
        r"(?:\s+(?:videos?|releases?|released|summary|review|footage))*(?:\s+(?:of|from|for|about)(?=\s))?(?:\s+the\b)?|\brecording release\b|(?-i:\bCIV\b)"
        r"|\b(?:restaurant|store|security|surveillance) camera(?: \w+)? view\b|\barea video(?: footage)?\b|\binitial arrival\b|(?-i:^SOCIAL MEDIA\b|\bFINAL(?= OIS\b| \x00))|\bfollow[\s-]*up(?: to)?\b|\b(?:press|news) conf(?:erence)?\b|\bresponse to resistance (?:review )?board\b|\bon[\s-]scene interviews?\b(?:\s*(?:&|and)\s*b-?roll\b)?|\bsocial(?: media)? (?:release|video)\b|(?:\b[A-Z]{2,5} |^)[il]nvestigates(?=\d|\b)(?:\s+the\b)?|(?<!provides )(?<!gives )(?<!shares )(?<!an )\b(?:community )?update[ds]?\b(?:\s+(?:of|on|regarding)\b)?|,?\s*\blog\s+#?\d[\d-]+",
        re.I,
    ),
]
_KIND = re.compile(
    r"\b(?:(?:non-?)?fatal |off[\s-]*duty )?(?:office(?:rs?)?|police|deput(?:y|ies)|troopers?|agents?)['\u2019]?s?[\s-]*involved[\s-]*(?:critical[\s-]*incident|incident|shootings?|death|crash|collision)(?: incident)?\b"
    r"|\bin[\s-]*custody[\s-]*death\b|\bpolice shooting\b|\b(?:serious |categorical )?use[\s-]*of[\s-]*(?:deadly[\s-]*)?force(?: incident)?\b|\bcritical[\s-]+incidents?\b",
    re.I,
)
_SPELLED = [
    (re.compile(r"\bO\.?I\.?S\b"), "officer-involved shooting"),
    (re.compile(r"\bOICI\b"), "officer-involved critical incident"),
    (re.compile(r"\bOID\b"), "officer-involved death"),
    (re.compile(r"\bCUOF-ICD\b"), "categorical use of force, in-custody death"),
    (re.compile(r"\bCUOF\b"), "categorical use of force"),
    (re.compile(r"\bUOF\b"), "use of force"),
    (re.compile(r"\bLERI\b(?: \(Law Enforcement Related Injury\))?"), "law enforcement-related injury"),
    (re.compile(r"\bICD\b"), "in-custody death"),
    (re.compile(r"\bPIS\b"), "police-involved shooting"),
    (re.compile(r"\bHitandRun\b", re.I), "Hit and Run"),
    (re.compile(r"\bb/o\b", re.I), "block of"),
    (re.compile(r"\bbl(?:oc)?k\b\.?", re.I), "block"),
    (re.compile(r"\bOfcr?\b\.?"), "Officer"),
]
_BREAK = re.compile(r"\s*(\s[-\u2013\u2014]+(?=\s|$)|[-\u2013\u2014]+\s|\s[-\u2013\u2014]+(?=[A-Z])|--+|/{2,}|\s/\s|(?<=\d\d\d\d)/\s|\||:(?=\s|$)|(?<=[A-Za-z]):(?=[A-Z])|(?<=[a-z]{3})-(?=\d{3,5} [A-Z]|(?:Narrated|Audio|Radio)\b)|;|\x00)\s*")
# Left between two breaks, these say nothing about what happened.
_EMPTY = set(
    "a an and at by for from in involving of on the to with video videos footage incident incidents case media update overview narrated"
    " new full complete critical community involves reference additional recording recordings view camera cam scene raw spanish english audio ccn &"
    " body dash radio uas drone entire final first clipped warning transparency compilation officer officers officer's deputy deputies police".split()
)
_KEEP_CAPS = re.compile(r"^(?:[NSEW]|[NS][EW]|I|II|US|SR|DUII?|DWI|OWI|K-?9s?|SUV|SWAT|CPR|ATV|UTV|RV|AED|IH|FM|CR|ICE|LEO|PIT|UAS|PSA|MPH|DOC|BWC|THC|BOLO|SRO|EMS|EMT|FHP|CHP|FBI|DEA|ATF|NYC|CCTV|GPS|DNA|USPS|AR|CA|TX|FL|(?!ALSO)[A-Z]{1,4}(?:PD|SO)|(?:[A-Z]{1,4}(?:PD|SO|FD)/)+[A-Z]{1,4}(?:PD|SO|FD))$")
# "Officer Brandon Huddleston" names a camera. "Deputy Survives Shooting" is news.
_NEWS = r"(?!.*\b(?i:surviv|shoot|shot|rescu|sav(?:e|ing)|arrest|stop|help|find|respond|injur|accident|crash|pursu|involv|attack|struck|kill|catch|chas|hit|assist|deliver|recover|locat|track|stole|steal|search|seiz|investigat|bust|detain|fight|flee|confront|pull)\w*)"
# "Officers Wrangle Some Cattle" and "Deputy Shook's Takedown" are no names of officers.
_ACTS = r"(?!(?i:officers|deputies|detectives|troopers|agents)\b|.*(?:['\u2019]s [A-Z]|\b(?:With|Gives?|Hugs?|Saves?|Helps?|Rescues?|Charged|Fired|Award|Arrests?|Stops?|Finds?)\b))"
_OFFICER = re.compile(rf"^{_ACTS}{_NEWS}(?i:(?:senior )?(?:police (?=officer\b))?{_RANK})\s+(?:{_NAME}\s*){{1,3}}\d*(?:\s*\([A-Z]\d+\))?$")


def _calm(text: str, least: int = 8) -> str:
    """A title in capitals, in ordinary letters."""
    letters = [c for c in text if c.isalpha()]
    if len(letters) < least or sum(c.isupper() for c in letters) < 0.8 * len(letters):
        return text

    def word(w: str) -> str:
        bare, whose = (w[:-2], "\u2019s" if "\u2019" in w else "'s") if re.search(r"\w['\u2019]S$", w) else (w, "")
        return bare + whose if _KEEP_CAPS.match(bare.strip(".,():;!?\"\u201c\u201d")) or any(c.isdigit() for c in w) else re.sub(r"[a-z]", lambda m: m[0].upper(), w.lower(), count=1)

    return " ".join(map(word, text.split()))


_SMALL = set("a an and as at by during following for from in is of on or regarding the to with".split())


def _in_capitals(before: str) -> bool:
    """Whether every word so far has a capital: "Homicide Suspect Killed Early Thursday In"."""
    words = before.split()
    return len(words) > 2 and words[-1].lower() in _SMALL and all(not w[0].islower() or w in _SMALL for w in words)


def _kind(match: re.Match) -> str:
    """The usual phrases, always written one way."""
    words = re.sub(r"[\s-]+", " ", match.group().lower()).replace("\u2019", "'")
    words = re.sub(r"\boffice\b", "officer", words)
    words = re.sub(r"\b(officer|police|deput(?:y|ies)|trooper|agent)(?:'s|s')?s? involved\b", r"\1-involved", words).replace("deputies-", "deputy-")
    words = words.replace("off duty", "off-duty").replace("non fatal", "non-fatal").replace("nonfatal", "non-fatal").replace("in custody", "in-custody")
    words = words.replace("shooting incident", "shooting")
    return words.title().replace(" Of ", " of ") if match.group()[0].isupper() and _in_capitals(match.string[: match.start()]) else words


_STATE = rf"(?-i:{'|'.join([*STATE_NAMES, *STATE_NAMES.values()])})"


@lru_cache(maxsize=1024)
def _own_name(agency: str, city: str) -> re.Pattern:
    """The agency's name where it stands alone, not where the agency did something."""
    town, short = re.escape(city), re.escape(re.sub(r"(?:['\u2019]s)? (?:Department|Dept\.?|Office)$", "", agency) or "-")
    return re.compile(
        rf"^(?:the )?(?:{re.escape(agency)}|{short}(?:['\u2019]?s)?(?: department| dept\.?| office)|(?:{town}(?:,? [A-Z][A-Z])? )?(?:police|sheriff['\u2019]?s?)(?: department| dept\.?| office)?(?:,? {_STATE}\b)?|{town} PD|(?:city of )?{town}"
        r"|(?-i:[A-Z]{1,3}[a-z]?[A-Z]{0,2}(?:PD|SO|PS)|PCSD|SAPD|LMPD|MPD))['\u2019]?s?\b[\s,]*",
        re.I,
    )


_EDGE = " ,.:;|/&()[]\x00\u2013\u2014-"
# "LMPD WALMART OIS", but not "LMPD Officers Involved in Shooting" or "SPD Investigates K9 Incident".
_PLACE_THEN_KIND = re.compile(rf"(?:(?![A-Z]?[a-z]+['\u2019]?(?:s|ed|ing)\b)[A-Z][\w'\u2019.]*\s+){{1,3}}(?:OIS\b|(?i:incident\b|{_KIND.pattern}))")
_DANGLING = re.compile(r"(?:\s+(?:officer-involved|of|on|at|in|from|for|to|by|with|near|and|the|an?|its|caught|recorded|including))+$", re.I)
_STARTS = re.compile(
    r"^(?:(?:of|on|from|for|to|that|and|about|[Mm]edia on|[Rr]egarding|[Ss]how(?:s|ing)|[Cc]aptures?|[Cc]aptured|[Ii]n(?= (?:the )?(?:\S*[Ii]nvestigation|officer|deputy|fatal))|[Aa]fter(?= an? ))\s+(?:(?:the|(?<=[Aa]fter )an?)\s+)?)+(?=\w)"
    r"|^(?:[Tt]he|[Aa]n?)\s+(?=in-custody|officer|deputy|fatal|critical)"
)
_ENDS_IN_KIND = re.compile(r"(?:" + _KIND.pattern + r"|\b(?:OIS|OICI|OID|UOF))$", re.I)


def _cut(text: str, pattern: re.Pattern) -> str:
    """Take filing out. Inside a sentence the words stay, but a date still goes."""

    def taken(m: re.Match) -> str:
        before, after = text[: m.start()].rstrip(" "), text[m.end():].lstrip(" ")
        if (
            pattern is _ASIDE or pattern is _TALKS and _TOPIC.search(m.group()) or not before or not after or before[-1] in _EDGE or after[0] in _EDGE
            or _KIND.match(after) or _ENDS_IN_KIND.search(before) or _OFFICER.match(after) or (m.group().lower().startswith("releas") and not re.search(r"\b(?:and|or|to|then)$", before))
        ):
            return "\x00"
        # In "Viral Video from February 2025 Arrest" the month says which arrest.
        return " " if pattern in (DATE, _FILED) and not _MONTH_OF.fullmatch(m.group()) else m.group()

    return pattern.sub(taken, text)


# "Riverside Police Department Ohio"
_POLICE_OF = re.compile(rf"\b((?:Police|Sheriff)(?:['\u2019]?s)?(?: Department| Office)),? (?:{'|'.join(STATE_NAMES.values())})\b(?! State| Highway)")
_IN_SHORT = re.compile(rf"({_KIND.pattern})\s*\((?:C?UOF|OI[SD]|OICI|ICD|PIS|LERI)\)", re.I)  # "Officer Involved Shooting (OIS)"
OFCR = re.compile(r"\bOfcr?\.? ?(?=\d)", re.I)  # "MPD Ofcr1"


def spaced(text: str) -> str:
    """"CitrinitiLongBodyCam" in words, and "OIS Shooting" said once."""
    text = re.sub(r"\bOIS Shooting\b", "OIS", text)
    return re.sub(r"\b\w*[a-z][A-Z][a-z]+[A-Z][a-z]\w*", lambda m: re.sub(r"(?<=[a-z])(?=[A-Z])", " ", m[0]), text)


# Pomona puts out every briefing twice.
_SPANISH = re.compile(r"\binformaci[oó]n de la comunidad de incidentes cr[ií]ticos\b", re.I)


@lru_cache(maxsize=20000)
def parts(title: str, agency: str = "", city: str = "") -> tuple[tuple[str, str], ...]:
    """What the title says beyond filing, each part with the mark before it."""
    text = spaced(POSTED.sub("", _SPANISH.sub("Critical Incident Community Briefing", " ".join(title.replace("_", " ").split()))))
    if day := DATE.match(text):
        text = text[day.end():].lstrip(_EDGE) or text
    text = re.sub(r"^\d{1,2}\. (?=[A-Z])", "", OFCR.sub("Officer ", re.sub(r"(?<=[a-z]),(?=\d{2})", ", ", text)))
    text = re.sub(r"\b(i)nvoled\b", r"\1nvolved", _POLICE_OF.sub(r"\1", text), flags=re.I)
    text = _IN_SHORT.sub(r"\1", text)
    # "Officers involved shooting-Arroyo Park-12-23-2018"
    text = re.sub(rf"((?i:{_KIND.pattern}))-(?=[A-Z][a-z])", r"\1 - ", re.sub(r"(?<=[A-Za-z])-(?=\d{1,2}-\d{1,2}-20\d\d$)", " - ", text))
    text = re.sub(r"\b9-1-1\b", "911", re.sub(r"\b9-?1-?1(?=[A-Z][a-z])", "911 ", text))
    if len(re.findall(r"\w I(?= |$)", text)) > 1:  # "Rammed I Wrapped I Arrested I"
        text = re.sub(r"(?<=\w) I(?= |$)", " |", text)
    text = re.sub(r"\b(\d*2 (?=nd\b)|\d*3 (?=rd\b)|\d+ (?=th\b))", lambda m: m[1].strip(), re.sub(r"(?<=[A-Za-z])#(?=\d)", " #", text))
    name, found = _own_name(agency, city), []
    # "HPD Critical Incident" loses HPD. "FCSO Busts Shoplifting Ring" does not.
    rest = name.sub("", text).lstrip(_EDGE)
    own = text[: len(text) - len(rest)]
    if own and (
        any(p.match(rest) for p in (_KIND, *(spelled for spelled, _ in _SPELLED), *_FILING)) or _PLACE_THEN_KIND.match(rest) and "/" not in own
        or re.search(r"\b(?:Department|Office), *$", own)
    ):
        text = rest
    for pattern in _FILING:
        text = _cut(text, pattern)
    for pattern, words in _SPELLED:
        text = pattern.sub(words, text)
    pieces = _BREAK.split(_calm(text))
    for mark, piece in zip(["", *pieces[1::2]], pieces[::2]):
        if not re.search(r"\d", piece):
            piece = _calm(piece, 5)
        if re.fullmatch(r"(?:[A-Z][A-Z'\u2019.&-]*\s+)*[A-Z]{5,}(?:\s+[A-Z][A-Z'\u2019.&-]*)*", plain := _KIND.sub("", piece).strip()):
            piece = piece.replace(plain, _calm(plain, 5))  # "WALMART officer-involved shooting"
        piece = _KIND.sub(_kind, re.sub(r"\(\s*\)|\[\s*\]|\s+(?=[,.;:!?)])", "", piece))
        piece = _DANGLING.sub("", piece.strip(" ,.:-\u2013\u2014&/#").strip()).strip(" ,")
        rest = name.sub("", piece)
        if not rest or _KIND.match(rest) or _OFFICER.match(rest) or rest.lower() in _EMPTY:
            piece = rest
        if piece.count("[") != piece.count("]"):
            piece = re.sub(r"\s*\[[^\]]*$|^[^\[]*\]\s*", "", piece)
        if piece.count("(") != piece.count(")"):
            piece = re.sub(r"\s*[()]", ", ", piece.strip("()")).strip(" ,")
        said = {w.lower().strip(".,0123456789") for w in piece.split()} - {""}
        # A number on its own counts cameras.
        again = piece.lower() in (p.lower() for _, p in found) or _KIND.fullmatch(piece) and any(piece.lower() in p.lower() for _, p in found)
        if piece and not said <= _EMPTY and not re.fullmatch(r"\W*\d{1,3}\W*|[A-Z]{1,4}(?:PD|SO)", piece) and not again:
            found.append((mark, piece))
    return tuple(found)


# Which recording this is, when another part says what happened.
_RECORDING = re.compile(
    r"(?:and )?(?:20\d\d \d{4,6} )?(?:(?:dispatch|police|radio|metrosafe) )?(?:9-?1-?1|radio|dispatch|calls for service)(?: (?:calls?|audio|tapes?|recordings?|traffic|transmissions?|video|dispatch|and|&))*(?: #?\d+)?"
    r"|(?:[a-z]+ ){0,2}(?:security|surveillance|store|restaurant|doorbell|cell ?phone)(?: (?:camera|cam|video|footage|system|patio|interior|exterior|door|front|rear|view))+(?: #?\d+)?", re.I
)
_INITIALS = r"(?-i:[A-Z]{1,4}(?:PD|SO|PS))"
_STREET = r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Way|Court|Ct|Highway|Hwy|Parkway|Pkwy|Trail|Circle|Place|Pl|Station|Division|County|Precinct|District)"
# What follows the kind is nearly always the place, unless it is one of these.
_PLAIN = r"(?:With|Bureau|Community|Data|Death|Debrief\w*|Following|Footage|In|Injury|Investigat\w+|Involving|Near|On|Perimeter|Policy|Protocol|Public|Reflection|Report\w*|Response|Ruled|Scene|Team|Update|Vehicle)"
_KIND_THEN_PLACE = re.compile(rf"({_KIND.pattern}) (?:(Near|At|On|In|Of|From|Involving) |(?=\d|[A-Z][a-z]*\.? ?[A-Z\d]|[A-Z][a-z]+$))(?!{_PLAIN}\b)")
_LOOKED_INTO = re.compile(rf"({_KIND.pattern}),? investigations?(?=\s*(?:$|[,:(\u2013-]|(?:at|near|in|on)\b))", re.I)
_ADDRESS = re.compile(rf"\bat \d+ .*|\b\d{{2,5}} (?:[\w.]+ ){{1,4}}{_STREET}\b\.?$")


def headline(title: str, agency: str = "", city: str = "") -> str:
    """What the title says happened, or "" when it is filing from end to end."""
    said = [(m, p) for m, p in parts(title, agency, city) if not (_OFFICER.match(p) or re.fullmatch(_CHIEF, p))]
    said = [(m, p) for m, p in said if not _RECORDING.fullmatch(p)] or said
    if not any(re.search(r"[A-Za-z]{3}|\d(?:st|nd|rd|th)\b", p) for _, p in said):
        said = []
    if said:
        said[0] = ("", _STARTS.sub("", said[0][1]))
    if re.search(r"\bcritical incident" + "|\\bcommunity incident briefing" * (not said), title, re.I) and not any(_KIND.search(p) for _, p in said):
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
    if text and (episode := not re.search(r"\d\s*[-:\u2013]", title) and re.search(r"\b(ep|vol)(?:isode|ume)?\b[.:]*\s*#?0*(\d+)", title, re.I)):
        text += f", {'episode' if episode[1].lower() == 'ep' else 'volume'} {episode[2]}"
    text = re.sub(r"\bdeath in (?:police )?custody\b(?: case\b)?", "in-custody death", " ".join(text.split()), flags=re.I)
    text = re.sub(rf"({_KIND.pattern}),? \1", r"\1", re.sub(r",? N/A$", "", text), flags=re.I)
    text = re.sub(r"\bcritical incident[,:]? (?=(?:officer|deputy|trooper|police|agent)-involved)", "", text, flags=re.I)
    text = _LOOKED_INTO.sub(r"\1", re.sub(rf"((?:{_KIND.pattern})(?: investigation)?) {_INITIALS}$", r"\1", text, flags=re.I))
    text = re.sub(r"(?<=\w)(?:, (?:Officer|Deputy)|(?:[:,]? [A-Z]{2,5})?,? (?:Officer|Deputy) #?\d+)$", "", text)
    if _KIND.search(text):  # "W. Ajo & I-19 TPD"
        text = re.sub(rf"(?<=\w) {_INITIALS}$", "", text)
    text = re.sub(rf"({_KIND.pattern}) from (?:the )?(?=\d|(?![A-Z]{2,5}\b)[A-Z])", r"\1, ", text)
    text = _KIND_THEN_PLACE.sub(lambda m: m[1] + (f" {m[2].lower()} " if m[2] else ", "), text)
    before, _, last = text.rpartition(", ")
    if before and last != city and _own_name(agency, city).fullmatch(last):
        text = before
    if _own_name(agency, city).sub("", text).strip(_EDGE) in ("", "'s Office", "\u2019s Office"):
        return ""
    if text.lower() == "canine":  # of "Canine Incident 20-36249"
        text += " incident"
    return text[:1].upper() + text[1:]
