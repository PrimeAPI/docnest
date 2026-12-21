"""Phone tokens (`dn_mob_<prefix>_<secret>`) for the mobile API, and one-time pairing codes.

Phone tokens are accepted only on /api/mobile/v1/; session cookies are never accepted there,
and phone tokens never on the web or upload API.
"""

from __future__ import annotations

import hashlib
import secrets
from typing import Any

from django.conf import settings
from django.http import HttpRequest
from django.utils import timezone
from ninja.errors import HttpError
from ninja.security import HttpBearer

from apps.accounts.services import Throttled, check_key_throttle, register_key_failure
from apps.audit.service import client_ip
from apps.mobile.models import MobileDevice
from apps.scanners import tokens

TOKEN_KIND = "dn_mob_"  # noqa: S105 - public prefix, not a secret
# No 0/O, 1/I/L: the code may be typed in by hand.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 10  # ~49 bits; single use, valid for two minutes, failures throttled per IP


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def normalize_code(code: str) -> str:
    return "".join(c for c in code.upper() if c.isalnum())


def hash_code(code: str) -> str:
    return hashlib.sha256(normalize_code(code).encode()).hexdigest()


class PhoneTokenAuth(HttpBearer):
    def authenticate(self, request: HttpRequest, token: str) -> Any:
        ip = client_ip(request)
        throttle_key = f"mobile-ip:{ip}"
        try:
            check_key_throttle(throttle_key)
        except Throttled as exc:
            raise HttpError(429, "Too many failed attempts") from exc
        prefix = tokens.parse_prefix(token, TOKEN_KIND)
        devices = MobileDevice.objects.select_related("user")
        device = devices.filter(token_prefix=prefix).first() if prefix else None
        if device is None or not tokens.matches(token, device.token_hash):
            register_key_failure(throttle_key, settings.LOGIN_RATE_LIMIT_PER_IP)
            return None
        if not device.is_active or not device.user.is_active:
            return None
        now = timezone.now()
        if device.last_used_at is None or (now - device.last_used_at).total_seconds() > 60:
            MobileDevice.objects.filter(pk=device.pk).update(last_used_at=now, last_used_ip=ip)
        request.user = device.user
        request.mobile_device = device  # type: ignore[attr-defined]
        return device


phone_auth = PhoneTokenAuth()
