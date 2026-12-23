"""Notifications on paired phones when a new document is in the inbox.

They travel the way every reliable Android notification does, through Google's push service
(FCM): Android itself keeps that one connection open, so they arrive with the app closed and
the phone asleep. DocNest talks to it with the Web Push standard, as websites do for Chrome:
the server signs with its own key (VAPID, RFC 8292), so no Firebase project or Google account
is needed, and the content is encrypted for the one phone (RFC 8291). Google sees that a
message was sent, never what it says.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
import urllib.error
import urllib.request

from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from apps.crypto import keys
from apps.documents import crypto_fields
from apps.documents.models import Document
from apps.mobile.models import MobileDevice
from apps.processing import queue
from apps.processing.models import Job

logger = logging.getLogger(__name__)

SERVICE = "https://fcm.googleapis.com"
ENDPOINT_PREFIX = f"{SERVICE}/fcm/send/"  # nothing else is ever contacted: a phone supplies this URL
KEEP_SECONDS = 28 * 24 * 3600  # how long Google holds a message for a phone that is off (its maximum)
TIMEOUT_SECONDS = 20
ATTEMPTS = 30  # with the queue's growing pauses: about a day without internet
MAX_TITLE = 200
P256_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


class PushFailed(Exception):
    """Not delivered to the push service this time; worth another try."""


class PushGone(Exception):
    """The push service no longer knows this phone; it registers again when the app is opened."""


# --- Web Push (RFC 8291 encryption, RFC 8292 sender signature) ----------------------------------


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _point(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def _server_key() -> ec.EllipticCurvePrivateKey:
    """Derived from the master key, so there is nothing to set up, store or back up."""
    number = int.from_bytes(keys.derive(keys.Purpose.PUSH), "big") % (P256_ORDER - 1) + 1
    return ec.derive_private_key(number, ec.SECP256R1())


def public_key() -> str:
    """What a phone registers with: only messages signed by this server reach it."""
    return b64(_point(_server_key().public_key()))


def _hkdf(salt: bytes, key: bytes, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(key)


def encrypt(
    message: bytes,
    p256dh: str,
    auth: str,
    *,
    sender: ec.EllipticCurvePrivateKey | None = None,
    salt: bytes | None = None,
) -> bytes:
    """`message` as only the phone with these keys can read it (one aes128gcm record)."""
    phone = unb64(p256dh)
    sender = sender or ec.generate_private_key(ec.SECP256R1())
    salt = salt or os.urandom(16)
    own = _point(sender.public_key())
    shared = sender.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), phone))
    secret = _hkdf(unb64(auth), shared, b"WebPush: info\0" + phone + own, 32)
    key = _hkdf(salt, secret, b"Content-Encoding: aes128gcm\0", 16)
    nonce = _hkdf(salt, secret, b"Content-Encoding: nonce\0", 12)
    header = salt + (4096).to_bytes(4, "big") + bytes([len(own)]) + own
    return header + AESGCM(key).encrypt(nonce, message + b"\x02", None)


def _authorization() -> str:
    claims = {
        "aud": SERVICE,
        "exp": int(time.time()) + 12 * 3600,
        "sub": "https://github.com/PrimeAPI/docnest",  # a contact is required; not this server's address
    }
    token = ".".join(b64(json.dumps(part).encode()) for part in ({"typ": "JWT", "alg": "ES256"}, claims))
    r, s = decode_dss_signature(_server_key().sign(token.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={token}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={public_key()}"


def valid_registration(endpoint: str, p256dh: str, auth: str) -> bool:
    if not endpoint.startswith(ENDPOINT_PREFIX):
        return False
    try:
        encrypt(b"", p256dh, auth)
        return len(unb64(auth)) == 16
    except (ValueError, InvalidKey):
        return False


def send(device: MobileDevice, message: dict[str, str | None]) -> None:
    request = urllib.request.Request(  # noqa: S310 - checked against ENDPOINT_PREFIX on registration
        device.push_endpoint,
        data=encrypt(json.dumps(message).encode(), device.push_p256dh, device.push_auth),
        headers={
            "Authorization": _authorization(),
            "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream",
            "TTL": str(KEEP_SECONDS),
            "Urgency": "high",  # wakes a sleeping phone at once instead of at its next pause
            "User-Agent": "DocNest/0.1",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS):  # noqa: S310
            return
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 410):
            raise PushGone from exc
        raise PushFailed(f"the push service answered HTTP {exc.code}") from exc
    except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
        raise PushFailed(f"the push service cannot be reached ({type(exc).__name__})") from exc


# --- What is sent -------------------------------------------------------------------------------


def announce(document: Document) -> None:
    """Queue a notification about `document` for every phone that wants them."""
    if document.status != Document.Status.NEW or document.deleted_at is not None:
        return
    devices = MobileDevice.objects.exclude(push_endpoint="").select_related("user")
    for device in devices:
        if device.is_active and device.user.is_active:
            queue.enqueue(
                Job.Kind.NOTIFY_PHONE,
                payload={"device": device.pk, "document": document.pk},
                priority=10,
                max_attempts=ATTEMPTS,
            )


def run(payload: dict[str, int]) -> None:
    """Send one queued notification, unless it has become pointless meanwhile."""
    device = MobileDevice.objects.select_related("user").filter(pk=payload["device"]).first()
    document = (
        Document.objects.select_related("correspondent")
        .filter(pk=payload["document"], status=Document.Status.NEW, deleted_at__isnull=True)
        .first()
    )
    if device is None or document is None or not device.push_endpoint:
        return
    if not device.is_active or not device.user.is_active:
        return
    failed = document.processing_state == Document.State.FAILED
    try:
        send(
            device,
            {
                "id": str(document.uuid),
                "title": crypto_fields.get_title(document)[:MAX_TITLE],
                "sender": document.correspondent.name[:MAX_TITLE] if document.correspondent else None,
                "problem": "DocNest could not read this document." if failed else None,
            },
        )
    except PushGone:
        logger.info("push registration expired", extra={"device": device.pk})
        # Only this registration: the phone may have sent a new one in the meantime.
        MobileDevice.objects.filter(pk=device.pk, push_endpoint=device.push_endpoint).update(push_endpoint="")
