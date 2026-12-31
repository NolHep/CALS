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
    # "Body and dash camera", "Body-Worn & Vehicle Dashboard Camera"
    r"|\bbody(?:[\s-]*worn)?\s*(?:and|&|/|,)\s*(?:the\s+)?(?:vehicle\s+|patrol\s+|police\s+)?(?:dash|in[\s-]?car|cruiser|car|vehicle)[\s-]*(?:board\s+)?(?:cams?|cameras?|footage|videos?)\b",
    re.I,
)

# About cameras, not from one.
_ABOUT = re.compile(
    r"\b(?:now|begin|start)\w*\s+(?:being\s+)?(?:equipped|wearing|using)\b.*\bcameras?\b|\btranslator test"
    r"|\broll[\s-]?out\b.*\bcameras?\b|\bcameras? roll[\s-]?out\b|\bcameras? (?:community )?meeting\b"
    r"|\bnow has\b.*\bcameras\b|\bcameras can now\b|\b(?:BWC|body[\s-]*(?:worn )?cameras?) introduction\b"
    r"|\badvances\b.*\bwith body[\s-]*(?:worn )?cameras\b"
    r"|^\s*(?:the\s+)?body[\s-]*worn\s+(?:and|&)\s+in[\s-]?car\s+cameras\s*$"
    r"|\bcameras? (?:program|policy|policies|demo|training|grant|FAQ|update)\b|\bnew body[\s-]*(?:worn )?cameras\b"
    r"|(?<!\bon )(?<!\bfrom )(?<!\bby )\bbody[\s-]*(?:worn )?cameras$|\bhow .*\bcameras? work|\bmedia availability\b.*\bcameras?\b",
    re.I,
)

# "The officer's body camera was not activated" is the opposite of proof,
# "links to the body camera footage" means it is somewhere else, and
# "Subscribe for more bodycam footage" says nothing about this video.
_DENIED = re.compile(
    r"\b(?:no(?!\.)|not|never|without(?! (?:narration|audio|sound))|unavailable|withheld|malfunction\w*|dislodg\w*|subscribe|are worn|emit|reminder|letter|qualif\w*|reviewed|additional|will be|links? to|policy to|been released to)\b|n['\u2019]t\b", re.I
)


# What somebody said in the video: "I Can't Even Do This Sober" - bodycam
_QUOTED = re.compile(r"\u201c[^\u201d]*\u201d|\"[^\"]*\"")


def says_so(text: str) -> bool:
    """True when a sentence names a body camera without denying there is footage."""
    text = _QUOTED.sub(" ", text) if BODY.search(_QUOTED.sub(" ", text)) else text
    return any(BODY.search(s) and not _DENIED.search(s) for s in re.split(r"(?<=[.!?])\s+|\n+|\s\|\s", text))


def about_cameras(title: str) -> bool:
    return bool(_ABOUT.search(title))


# A press conference on the release of footage may show none.
_TALK = re.compile(r"\b(?:press|news) conference\b|\bmedia briefing\b", re.I)


def in_words(title: str, description: str) -> str | None:
    """Proof in what the agency wrote."""
    if says_so(title) and not _TALK.search(title):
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
    fleet = _off_by(text[:9], "AXONFLEET")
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
)


def in_picture(frames: list[list[str]]) -> str | None:
    """Proof in the text read from stills, one list of lines per still."""
    lines = [line for frame in frames for line in frame]
    if any(_axon(line) == "body" or _SERIAL.search(line.upper().replace(" ", "")) for line in lines):
        return "overlay"
    for frame in frames:
        if any(_UTILITY.search(_squash(line)) for line in frame) and any(map(_DATE.search, frame)):
            return "overlay"
        text = _squash(" ".join(frame))
        if _LABEL.search(text) and not _NO_LABEL.search(text):
            return "caption"
    return None
