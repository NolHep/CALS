"""Read the text in stills from YouTube videos, looking for a camera's stamp.

YouTube keeps three stills from inside every video, a quarter, a half and three
quarters of the way through. Cameras print their name in the top right corner,
so that part of the large still is read first, then the whole small one for
captions. The text reader needs a few hundred megabytes, so
it runs in a process of its own that ends when the work is done.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys

import httpx

from .evidence import in_picture

log = logging.getLogger(__name__)

_STILL = "https://i.ytimg.com/vi/{}/{}{}.jpg"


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


def read(video_ids: list[str]) -> dict[str, str | None]:
    """The proof found in each video, or None. Videos that could not be read are left out."""
    return dict(json.loads(line) for line in _run(video_ids).stdout.splitlines())


def _main() -> None:
    import cv2
    import numpy as np
    from rapidocr_onnxruntime import RapidOCR

    reader = RapidOCR(use_angle_cls=False)
    with httpx.Client(timeout=20, headers={"User-Agent": "bodycam-map/0.1"}) as client:
        for video in sys.stdin.read().split():
            proof, stills = None, 0
            try:
                for size, n in [(size, n) for size in ("maxres", "hq") for n in (2, 3, 1)]:
                    response = client.get(_STILL.format(video, size, n))
                    if response.status_code != 200:
                        continue
                    picture = cv2.imdecode(np.frombuffer(response.content, np.uint8), cv2.IMREAD_COLOR)
                    stills += 1
                    height, width = picture.shape[:2]
                    if size == "maxres":
                        picture = picture[: height // 2, width // 2 :]
                    else:  # YouTube adds black bars above and below a wide picture.
                        picture = picture[height // 8 : height * 7 // 8]
                    found, _ = reader(picture)
                    proof = in_picture([[line[1] for line in found or []]])
                    if proof:
                        break
            except httpx.HTTPError:
                continue
            if stills:
                print(json.dumps([video, proof]), flush=True)


if __name__ == "__main__":
    _main()
