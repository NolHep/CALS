"""Read the text in stills from YouTube videos, looking for a camera's stamp.

YouTube keeps three stills from inside every video. Cameras print their name and
the time in the top right corner, so that part of the large stills is read
first, then the whole small ones for captions. The picture that stands for the
video is read last: agencies put the kind and the place on a title card. The
text reader needs a few hundred megabytes, so it runs in a process of its own
that ends when the work is done.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
from functools import lru_cache

import httpx

from .evidence import in_picture

log = logging.getLogger(__name__)

_STILL = "https://i.ytimg.com/vi/{}/{}{}.jpg"
PICTURES = [*((size, n) for size in ("maxres", "hq") for n in (2, 3, 1)), ("hq", "default")]


def _run(video_ids: list[str]) -> subprocess.CompletedProcess:
    done = subprocess.run(
        [sys.executable, "-m", "bodycam.stills"], input="\n".join(video_ids),
        capture_output=True, text=True, timeout=60 + 30 * len(video_ids), check=False,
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


def read(video_ids: list[str]) -> dict[str, tuple[str | None, list[list[str]], list[str]]]:
    """For each video the proof found, or None, the text of each still that can show
    the camera's clock, and the text on its title card. Videos that could not be
    read are left out."""
    return {video: (proof, corners, card) for video, proof, corners, card in map(json.loads, _run(video_ids).stdout.splitlines())}


# What a camera's name may look like when a small picture is read in a hurry.
_HINT = re.compile(r"B[O0]DY|CAM|W[O0]RN|BWC|AX[O0]N|BWL|V[3578]00|M500|LE[45]")


def _main() -> None:
    import cv2
    import numpy as np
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
    def reader(size: str) -> RapidOCR:
        # A camera's stamp is a few small lines, read best when the corner is not blown up.
        side = {"maxres": 480, "hq": 448}.get(size)
        return RapidOCR(use_angle_cls=False, **({"det_model_path": None, "det_limit_side_len": side} if side else {}))

    reader("maxres")
    with httpx.Client(timeout=20, headers={"User-Agent": "bodycam-map/0.1"}) as client:
        for video in sys.stdin.read().split():
            proof, stills, missing, corners, card = None, 0, 0, [], []
            try:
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
                    if size == "maxres":
                        picture = picture[: len(picture) // 3, width // 2 :]
                    found, _ = reader(size)(picture)
                    lines = [line[1] for line in found or []]
                    if size == "hq" and not in_picture([lines]) and _HINT.search(" ".join(lines).upper()):
                        found, _ = reader("whole")(picture)
                        lines = [line[1] for line in found or []]
                    # Older videos have only the small stills.
                    if size == "maxres" or in_picture([lines]) == "overlay":
                        corners.append(lines)
                    if n == "default":
                        card = lines
                    proof = proof or in_picture([lines])
            except httpx.HTTPError:
                continue
            # A video that was taken down has no pictures, and there is nothing to wait for.
            if stills or missing == len(PICTURES):
                print(json.dumps([video, proof, corners, card]), flush=True)


if __name__ == "__main__":
    _main()
