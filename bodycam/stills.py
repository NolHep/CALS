"""Read the text in stills from videos, looking for a camera's stamp.

YouTube keeps three stills from inside every video. Cameras print their name and
the time in the top right corner, so that part of the large stills is read
first, then the whole small ones for captions. The picture that stands for the
video is read last: agencies put the kind and the place on a title card. A video
file on an agency's own server has no stills, so pictures are taken out of it.
The text reader needs a few hundred megabytes, so it runs in a process of its own
that ends when the work is done.
"""

from __future__ import annotations

import json
import logging
import os
import re
import ssl
import subprocess
import sys
import time
from collections.abc import Iterator
from functools import lru_cache

import certifi
import httpx

from .evidence import in_picture

log = logging.getLogger(__name__)

_STILL = "https://i.ytimg.com/vi/{}/{}{}.jpg"
PICTURES = [*((size, n) for size in ("maxres", "hq") for n in (2, 3, 1)), ("hq", "default")]


def _run(videos: list[str]) -> subprocess.CompletedProcess:
    done = subprocess.run(
        [sys.executable, "-m", "bodycam.stills"], input="\n".join(videos),
        capture_output=True, text=True, timeout=60 + sum(600 if "/" in v else 30 for v in videos), check=False,
    )
    if done.returncode:
        log.warning("stills could not be read: %s", (done.stderr.strip().splitlines() or ["no reason given"])[-1])
    return done


def works() -> bool:
    """Whether the text reader starts here. It needs system libraries that a server may lack."""
    try:
        return _run([]).returncode == 0
    except subprocess.TimeoutExpired:
        log.warning("stills could not be read: the reader took too long to start")
        return False


def read(videos: list[str]) -> dict[str, tuple[str | None, list[list[str]], list[str], int | None]]:
    """For each video, by its ID on YouTube or the address of its file: the proof
    found, or None, the text of each still that can show the camera's clock, the text
    on its title card, and the number of the still that says more than that card.
    Videos that could not be read are left out."""
    return {video: tuple(found) for video, *found in map(json.loads, _run(videos).stdout.splitlines())}


def _plain(grey) -> float:
    """How much of a picture, 320 by 180, is one shade. A logo or a slide mostly is, a view is not."""
    squares = grey[:176].reshape(22, 8, 40, 8).swapaxes(1, 2).reshape(-1, 64)
    return float((squares.std(axis=1) < 3).mean())


def in_front(card, stills: dict) -> int | None:
    """Which still from the camera to show in a list, where the agency's own
    picture is only a logo or a title. None leaves that picture."""
    if _plain(card) < 0.25 or any(abs(s.astype(int) - card).mean() <= 12 for s in stills.values()):
        return None
    clear = {n: s.std() - 60 * _plain(s) for n, s in stills.items() if s.mean() >= 35 and s.std() >= 25 and _plain(s) < 0.4}
    return max(clear, key=clear.get, default=None)


# A slide about a person, laid over the footage. Not a picture for a list.
SLIDE = re.compile(r"arrest|warrant|wanted|offen[sc]e|charge|d\.?o\.?b\b", re.I)
# What a camera's name may look like when a small picture is read in a hurry.
_HINT = re.compile(r"B[O0]DY|CAM|W[O0]RN|BWC|AX[O0]N|BWL|V[3578]00|M500|LE[45]")


Lines = list[str]
Found = tuple[str | None, list[Lines], Lines, int | None]


def _on_youtube(video: str, client: httpx.Client, reader) -> Found | None:
    import cv2
    import numpy as np

    proof, stills, missing, corners, card, stamped, front = None, 0, 0, [], [], {}, None
    for size, n in PICTURES:
        if size == "hq" and proof and n != "default":
            continue
        response = client.get(_STILL.format(video, size, n))
        if response.status_code != 200:
            missing += response.status_code == 404
            continue
        picture = cv2.imdecode(np.frombuffer(response.content, np.uint8), cv2.IMREAD_COLOR)
        stills += 1
        height, width = picture.shape[:2]
        if height * 4 == width * 3:  # YouTube adds black bars above and below a wide picture.
            picture = picture[height // 8 : height * 7 // 8]
        small = _small(picture)
        lines = reader(size, _corner(picture) if size == "maxres" else picture)
        if size == "hq" and not in_picture([lines]) and _HINT.search(" ".join(lines).upper()):
            lines = reader("whole", picture)
        # Older videos have only the small stills.
        stamp = in_picture([lines]) == "overlay"
        if size == "maxres" or stamp:
            corners.append(lines)
        if n == "default":
            card, front = lines, None if stamp else in_front(small, stamped)
        elif stamp and not SLIDE.search(" ".join(lines)):
            stamped[n] = small
        proof = proof or in_picture([lines])
    # A video that was taken down has no pictures, and there is nothing to wait for.
    return (proof, corners, card, front) if stills or missing == len(PICTURES) else None


OPENING = 70  # seconds in which a file can still be telling what happened


def moments(length: float) -> Iterator[float]:
    """When to look into a video file, in seconds. Cards at its start say what
    happened, and one before each part whose camera comes next. They stay for
    about six seconds."""
    at = 2.0
    while at < length:
        yield at
        at += 4 if at < OPENING else max(4.0, length / 150)


def _in_file(address: str, reader) -> Found | None:
    """The same out of a video file. Only the parts that are looked at are loaded."""
    import cv2

    video, began = cv2.VideoCapture(address), time.monotonic()
    rate = video.get(cv2.CAP_PROP_FPS)
    proof, corners, card, seen = None, [], [], 0
    for at in moments(video.get(cv2.CAP_PROP_FRAME_COUNT) / rate if rate else 0):
        enough = len(corners) >= 3 or proof and seen >= 30
        if at > OPENING and enough or time.monotonic() - began > 480:
            break
        video.set(cv2.CAP_PROP_POS_MSEC, 1000 * at)
        there, picture = video.read()
        if not there:
            continue
        seen += 1
        height, width = picture.shape[:2]
        if width > 1280:
            picture = cv2.resize(picture, (1280, height * 1280 // width), interpolation=cv2.INTER_AREA)
        title = at <= OPENING and _plain(_small(picture)) > 0.5
        lines = reader("maxres", _corner(picture)) if not title else []
        if in_picture([lines]) == "overlay":
            proof = "overlay"
            corners.append(lines)
        elif title or not proof:
            lines = reader("whole", picture)
            proof = proof or in_picture([lines])
            card += [line for line in lines if title and line not in card]
    video.release()
    return (proof, corners, card, None) if seen else None


def _small(picture):
    import cv2

    return cv2.cvtColor(cv2.resize(picture, (320, 180), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)


def _corner(picture):
    """Where cameras print their stamp."""
    return picture[: len(picture) // 3, picture.shape[1] // 2 :]


def _main() -> None:
    # A file is opened by OpenCV, which checks no certificate unless told to.
    trusted = ssl.get_default_verify_paths().cafile or certifi.where()
    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", f"tls_verify;1|ca_file;{trusted}")
    import cv2
    import onnxruntime

    class OneThread(onnxruntime.SessionOptions):
        """The pictures are small. With a thread for every core of a large server
        the threads wait for each other, and reading takes fifty times the work."""

        def __init__(self) -> None:
            super().__init__()
            self.intra_op_num_threads = self.inter_op_num_threads = 1

    onnxruntime.SessionOptions = OneThread
    cv2.setNumThreads(1)
    from rapidocr_onnxruntime import RapidOCR

    @lru_cache
    def load(size: str) -> RapidOCR:
        # A camera's stamp is a few small lines, read best when the corner is not blown up.
        side = {"maxres": 480, "hq": 448}.get(size)
        return RapidOCR(use_angle_cls=False, **({"det_model_path": None, "det_limit_side_len": side} if side else {}))

    def reader(size: str, picture) -> Lines:
        found, _ = load(size)(picture)
        return [line[1] for line in found or []]

    load("maxres")
    with httpx.Client(timeout=20, headers={"User-Agent": "bodycam-map/0.1"}) as client:
        for video in sys.stdin.read().split():
            try:
                found = _in_file(video, reader) if "/" in video else _on_youtube(video, client, reader)
            except httpx.HTTPError:
                continue
            if found:
                print(json.dumps([video, *found]), flush=True)


if __name__ == "__main__":
    _main()
