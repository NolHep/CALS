"""Tell the browsers that follow a place or an agency about new footage.

Web Push needs no account and no address: the browser gives out an address at
its maker's push service, and a message is encrypted so that only that browser
can read it (RFC 8030, 8291 and 8292).
"""

from __future__ import annotations

import base64
import json
import logging
import re
import secrets
import time
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, hmac, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .catalog import RECENT, Catalog, Incident
from .store import Store, stamp

log = logging.getLogger(__name__)

# Messages go only to these, or a stranger could have this server call any address.
_SERVICES = re.compile(r"(?:^|\.)(?:fcm\.googleapis\.com|push\.services\.mozilla\.com|push\.apple\.com|notify\.windows\.com)$")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _bytes(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _public(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _own_key(store: Store) -> ec.EllipticCurvePrivateKey:
    """This site's key, made on first use. Followers are tied to it, so it is kept."""
    kept = store.setting("push_key")
    if not kept:
        kept = _b64(ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big"))
        store.set_setting("push_key", kept)
    return ec.derive_private_key(int.from_bytes(_bytes(kept), "big"), ec.SECP256R1())


def public_key(store: Store) -> str:
    return _b64(_public(_own_key(store)))


def known_service(endpoint: str) -> bool:
    parts = urlparse(endpoint)
    try:
        port = parts.port
    except ValueError:
        return False
    return parts.scheme == "https" and port in (None, 443) and not parts.username and bool(_SERVICES.search(parts.hostname or ""))


def usable(key: str, secret: str) -> bool:
    try:
        encrypt(b"", key, secret)
        return True
    except (ValueError, InvalidTag):
        return False


def _hmac(key: bytes, data: bytes) -> bytes:
    h = hmac.HMAC(key, hashes.SHA256())
    h.update(data)
    return h.finalize()


def encrypt(message: bytes, key: str, secret: str, *, salt: bytes | None = None, own: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    """The message as one aes128gcm record that only the browser with this key can read."""
    theirs, auth = _bytes(key), _bytes(secret)
    if len(auth) != 16:
        raise ValueError("a browser's secret has 16 bytes")
    salt = salt or secrets.token_bytes(16)
    own = own or ec.generate_private_key(ec.SECP256R1())
    ours = _public(own)
    shared = own.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))
    material = _hmac(_hmac(auth, shared), b"WebPush: info\0" + theirs + ours + b"\x01")
    mixed = _hmac(salt, material)
    content_key = _hmac(mixed, b"Content-Encoding: aes128gcm\0\x01")[:16]
    nonce = _hmac(mixed, b"Content-Encoding: nonce\0\x01")[:12]
    # A 2 marks the last record.
    return salt + (4096).to_bytes(4, "big") + bytes([len(ours)]) + ours + AESGCM(content_key).encrypt(nonce, message + b"\x02", None)


def signature(own: ec.EllipticCurvePrivateKey, endpoint: str, site: str, now: float) -> str:
    """Says which site is sending, so that the push service can turn a bad one away."""
    parts = urlparse(endpoint)
    claims = {"aud": f"{parts.scheme}://{parts.netloc}", "exp": int(now) + 12 * 3600, "sub": site}
    signed = ".".join(_b64(json.dumps(x, separators=(",", ":")).encode()) for x in ({"typ": "JWT", "alg": "ES256"}, claims))
    r, s = decode_dss_signature(own.sign(signed.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={signed}.{_b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={_b64(_public(own))}"


def _about(i: Incident) -> set[str]:
    """What somebody can follow to hear of this incident."""
    return {*(f"agency/{p}" for p in i.publishers), *(path[1:] for path in i.places)}


def _message(catalog: Catalog, site: str, about: str, news: list[Incident]) -> dict:
    kind, _, rest = about.partition("/")
    if kind == "agency":
        name, path = catalog.publishers[rest].name, f"/{about}"
    else:
        place = catalog.place(kind, rest)
        name, path = place.name, place.path
    first = news[0]
    if len(news) == 1:
        return {"title": name, "body": first.headline, "url": site + first.path}
    return {"title": f"{name}: {len(news)} new incidents", "body": f"{first.headline} and {len(news) - 1} more", "url": site + path}


def tell_followers(catalog: Catalog, store: Store, site: str, client: httpx.Client | None = None) -> int:
    """Send what was confirmed since the last time. Returns how many messages went out."""
    fresh = store.unannounced([v["id"] for i in catalog.incidents if i.confirmed for v in i.videos if v["proof"]])
    if not fresh:
        return 0
    since = stamp(datetime.now(timezone.utc) - RECENT)
    news: dict[str, list[Incident]] = defaultdict(list)
    for i in catalog.incidents:
        if i.published >= since and any(v["id"] in fresh for v in i.videos):
            for about in _about(i):
                news[about].append(i)
    sent = 0
    waiting = [f for f in store.followers() if f["about"] in news] if site else []
    if waiting:
        own = _own_key(store)
        with client or httpx.Client(timeout=20) as http:
            for f in waiting:
                if f["about"].startswith("agency/") and f["about"].partition("/")[2] not in catalog.publishers:
                    continue
                sent += _send(http, store, own, site, f, _message(catalog, site, f["about"], news[f["about"]]))
    # Only now, so that a crash in between repeats a message instead of losing it.
    store.announce(fresh)
    return sent


def _send(http: httpx.Client, store: Store, own: ec.EllipticCurvePrivateKey, site: str, f: dict, message: dict) -> bool:
    try:
        r = http.post(
            f["endpoint"],
            content=encrypt(json.dumps(message).encode(), f["key"], f["secret"]),
            headers={
                "Authorization": signature(own, f["endpoint"], site, time.time()), "Content-Encoding": "aes128gcm",
                "Content-Type": "application/octet-stream", "TTL": str(2 * 24 * 3600), "Urgency": "low",
            },
        )
    except httpx.HTTPError as exc:
        log.warning("a push service could not be reached: %s", type(exc).__name__)
        return False
    if r.status_code in (404, 410):
        store.unfollow(f["endpoint"])  # That browser is gone.
    elif not r.is_success:
        log.warning("%s refused a message: %s", urlparse(f["endpoint"]).hostname, r.status_code)
    return r.is_success
