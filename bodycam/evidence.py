"""Decide whether a release really shows body camera footage.

A title such as "Officer-involved shooting" only says what happened. Proof is
what the agency wrote, or what can be read in stills from the video itself.
"""

from __future__ import annotations

import re

PROOFS = {
    "overlay": "Camera stamp visible in the video",
    "caption": "Labelled as body camera in the video",
    "title": "Named in the title",
    "description": "Named in the description",
    "page": "Named by the source",
    "viewed": "Seen in stills from the video",
}

BODY = re.compile(
    r"\bbody[\s-]*(?:worn[\s-]*)?(?:cams?\b|cameras?\b|footage\b|videos?\b)|\bbodycams?\b|\bBWCs?\b|\bAxon Body\b|\bBCam\b"
    r"|\blapel (?:cams?|cameras?|footage|videos?)\b"  # what New Mexico calls them
    # "Body and dash camera", "Body-Worn & Vehicle Dashboard Camera"
    r"|\bbody(?:[\s-]*worn)?\s*(?:and|&|/|,)\s*(?:the\s+)?(?:vehicle\s+|patrol\s+|police\s+)?(?:dash|in[\s-]?car|cruiser|car|vehicle)[\s-]*(?:board\s+)?(?:cams?|cameras?|footage|videos?)\b",
    re.I,
)

_CAMS = r"(?:body[\s-]*(?:worn[\s-]*)?cam(?:era)?s?|bodycams?|BWCs?)"
# About cameras, not from one.
_ABOUT = re.compile(
    r"\b(?:now|begin|start)\w*\s+(?:being\s+)?(?:equipped|wearing|using)\b.*\bcameras?\b|\btranslator test"
    r"|\broll[\s-]?out\b.*\bcameras?\b|\bcameras? (?:public )?roll[\s-]?out\b|\bcameras? (?:community )?meeting\b"
    r"|\bnow has\b.*\bcameras\b|\bcameras can now\b|\btransparency of body\b"
    r"|\badvances\b.*\bwith body[\s-]*(?:worn )?cameras\b"
    r"|^\s*(?:the\s+)?body[\s-]*worn\s+(?:and|&)\s+in[\s-]?car\s+cameras\s*$"
    r"|\bcameras? (?:program|policy|policies|demo|training|grant|FAQ|update)\b|\bnew body[\s-]*(?:worn )?cam(?:era)?s\b"
    rf"|\b{_CAMS} (?:pilot|project|demonstration|systems?|unit(?! block)|study|translat\w+|presentation|discussion|deployment|implementation|introduction|announcement|donations?|instructional|models|PSA|technology|transfer|intro|presser)\b"
    rf"|^\s*(?:sample|revising|next generation of)\b.*\b{_CAMS}\b|\b(?:in[\s-]?car|dash) camera technology\b"
    rf"|^\s*{_CAMS} (?:press|news) conference\s*$"
    rf"|\b(?:announc|launch|implement|equip|deploy|introduc|unveil)\w*\b(?:(?!footage|video|releas).)*\b{_CAMS}(?!.*(?:footage|videos?\b(?! systems?)|releas))"
    r"|\bannual report\b|\buse of force data\b|\binformational meeting\b|\bcameras? (?:audit|policy|program)\b|\bcam(?:era)?s for (?:deputies|officers|police)\b"
    r"|(?<!\bon )(?<!\bfrom )(?<!\bby )\bbody[\s-]*(?:worn )?cameras$|\bhow .*\bcameras? work|\bmedia availability\b.*\bcameras?\b",
    re.I,
)
# Several cameras are equipment, unless the title goes on to what they recorded.
_CAMERAS = re.compile(r"\bbody[\s-]*(?:worn[\s-]*)?cam(?:era)?s\b|\bbodycams\b", re.I)
_RECORDED = re.compile(
    r"footage|\bvideos?\b|\bclips?\b|releas|recording|redact|in action|involved|\bOIS\b|custody|incident|arrest|shooting|pursuit|rescue|caught|captur|\bshows?\b|\bfrom\b", re.I
)

# "The officer's body camera was not activated" is the opposite of proof,
# "links to the body camera footage" means it is somewhere else, and
# "Subscribe for more bodycam footage" says nothing about this video.
_DENIED = re.compile(
    r"\b(?:no(?!\.)|not|never|without(?! (?:narration|audio|sound))|unavailable|withheld|malfunction\w*|dislodg\w*|subscribe|are worn|emit|reminder|letter|qualif\w*|reviewed|reviewing|will (?:also )?review|additional|will be(?! (?:shown|played))|links? to|policy to|been released to)\b|n['\u2019]t\b", re.I
)


# What somebody said in the video: "I Can't Even Do This Sober" - bodycam
_QUOTED = re.compile(r"\u201c[^\u201d]*\u201d|\"[^\"]*\"")


_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+|\s\|\s")


def says_so(text: str) -> bool:
    """True when a sentence names a body camera without denying there is footage."""
    text = _QUOTED.sub(" ", text) if BODY.search(_QUOTED.sub(" ", text)) else text
    return any(BODY.search(s) and not _DENIED.search(s) for s in _SENTENCE.split(text))


def about_cameras(title: str) -> bool:
    return bool(_ABOUT.search(title) or _CAMERAS.search(title) and not _RECORDED.search(title))


# Somebody who talks about footage may show none.
_TALK = re.compile(
    r"\b(?:press|news) conference\b|\bmedia briefing\b|\b(?:statement|remarks) (?:on|regarding)\b|\bspeaks? (?:about|on)\b|\b(?:discuss|address)es\b", re.I
)
_SAID = re.compile(
    r"\bstatements?\b|\b(?:press|news|media) (?:conference|briefing|availability)\b|\bpresser\b"
    r"|^update on\b|\bspeaks (?:(?:to|with) .*)?about\b|\baddresses the media\b", re.I
)


_PLAYED = re.compile(r"\b(?:contain|includ|show|play|portion)\w*", re.I)
# "Chief Davis releases body-worn camera footage", "OIS BWC Release", "Update and body
# worn camera footage": a talk held to release it. "Discusses release of" is not.
_GIVEN = re.compile(
    rf"\b(?:releas(?:e[sd]?|ing)|provid(?:es?|ing)|reviews?|shar(?:es?|ing))\b[^.;]{{0,60}}?(?:{BODY.pattern})"
    rf"|(?:{BODY.pattern})[^.]{{0,30}}\b(?:released?|provided)\b"
    rf"|\b(?:updates?|details|information|statement|conference)(?:,| and| &| with)(?: the)? (?:{BODY.pattern})",
    re.I,
)
_ABOUT_RELEASE = re.compile(
    r"\b(?:discus\w*|remarks|questions?|comments?|regarding|concerning|about|on|related to|respon\w+ to|reacts? to|calls? for|demand\w*|request\w*"
    r"|motion|court|judge|order\w*|delay\w*|decision|before|prior to|whether|why|when|how)\b[^.]{0,25}\breleas",
    re.I,
)
# "#bodycam" is there to be found by. Television crews' films carry it too.
_HASHTAG = re.compile(r"#\w+")
# Released with footage, which the text goes on to describe.
_CALL = re.compile(r"\b9-?1-?1\s*(?:calls?|audio)\b", re.I)


def is_talk(title: str) -> bool:
    """True for a press conference or a statement. The footage may be played in it."""
    return bool(_SAID.search(title))


def _gives(text: str) -> bool:
    return bool(_GIVEN.search(text)) and says_so(text) and not _ABOUT_RELEASE.search(text)


def in_words(title: str, description: str) -> str | None:
    """Proof in what the agency wrote."""
    title, description = _HASHTAG.sub(" ", title), _HASHTAG.sub(" ", description)
    if _CALL.search(title) and not says_so(title):
        return None
    if _TALK.search(title) or is_talk(title) and not says_so(title):
        if _gives(title):
            return "title"
        return "description" if any((_PLAYED.search(s) or _gives(s)) and says_so(s) for s in _SENTENCE.split(description)) else None
    if says_so(title):
        return "title"
    return "description" if says_so(description) else None


# Text read from a picture is imperfect: "AXON BODY 3" can come back as
# "AXONB0DY3" or "SXONBOOY3". Letters that look alike are made the same, and
# two wrong letters are allowed.
_ALIKE = str.maketrans("0QD51", "OOOSI")


def _squash(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _off_by(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1]


def _axon(line: str) -> str | None:
    """Which Axon camera stamped this line: "body", "dash" or neither."""
    text = _squash(line).translate(_ALIKE)
    if len(text) < 8:
        return None
    worn = min(_off_by(text[:8], "AXONBOOY"), _off_by(text[:8], "AXONFLEX"))
    # Its car cameras have serial numbers of their own.
    fleet = 0 if worn and re.search(r"FX[68B]", text) else _off_by(text[:9], "AXONFLEET")
    if min(worn, fleet) > 2:
        return None
    return "dash" if fleet <= worn else "body"


# Motorola and WatchGuard print the camera's serial number: BWL7-110651,
# BWC2-125052 and V500-020046 are worn, M500-028376 is in a car. VieVu's worn
# camera prints LE5-010018.
_SERIAL = re.compile(r"[B8]W[LC][0-9]-?[0-9O]{4}|\bV[3578]00-?[0-9]{5}|LE[45S]-[0-9O]{6}")
# Utility prints its name and the time. Only its worn camera does.
_UTILITY = re.compile(r"^.?[A-Z]?TILITY$")
_DATE = re.compile(r"\b\d\d-\d\d-\d{4}")
_LABEL = re.compile(r"B[O0]DY(?:W[O0]RN|CAM)|BWC(?![0-9])")
_NO_LABEL = re.compile(
    r"(?:NOT|WITHOUT|NEVER|PROHIBITS)[A-Z]{0,30}(?:BODYWORN|BODYCAM|BWC)"
    r"|BODYWORNCAMERAS?(?:THATARE|SELFACTIV|ARE)"  # stock text on how the cameras work
    r"|(?:BODYWORN|BODYCAM|BWC)[A-Z]{0,40}(?:NOTACT|NOTREC|NOTEQU|WASNOT|WERENOT|DIDNOT|UNAVAIL|MALFUNC|POLICY|PROGRAM)"
    r"|EQUIPPEDWITH[A-Z]{0,9}(?:BODYWORN|BODYCAM|BWC)"  # said, and written below the picture
)
# "Body Worn Cameras" on a slide is what the talk is about.
_CAMERAS_ONLY = re.compile(r"^\W*(?:\w+(?:\s\w+)?'s\s+)?b[o0]dy[\s-]*w[o0]rn\s*cameras\b(?!.*(?:footage|video|clip|record))", re.I)


def in_picture(frames: list[list[str]]) -> str | None:
    """Proof in the text read from stills, one list of lines per still."""
    lines = [line for frame in frames for line in frame]
    if any(_axon(line) == "body" or _SERIAL.search(line.upper().replace(" ", "")) for line in lines):
        return "overlay"
    for frame in frames:
        if any(_UTILITY.search(_squash(line)) for line in frame) and any(map(_DATE.search, frame)):
            return "overlay"
        text = _squash(" ".join(line for line in frame if not _CAMERAS_ONLY.search(line)))
        if _LABEL.search(text) and not _NO_LABEL.search(text):
            return "caption"
    return None
