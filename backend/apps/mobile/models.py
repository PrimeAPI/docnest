from __future__ import annotations

from datetime import datetime, timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


class MobileDevice(models.Model):
    """A phone paired with a user's account. Its token works only on the mobile API (/api/mobile/v1/)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="mobile_devices"
    )
    name = models.CharField(max_length=100)
    token_prefix = models.CharField(max_length=16, unique=True)  # public part, used for lookup
    token_hash = models.CharField(max_length=64)  # SHA-256 of the full token
    created_at = models.DateTimeField(default=timezone.now)
    created_ip = models.GenericIPAddressField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    last_used_ip = models.GenericIPAddressField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    # Where notifications for this phone go, and the keys only it can read them with ("" = none)
    push_endpoint = models.CharField(max_length=1000, blank=True)
    push_p256dh = models.CharField(max_length=100, blank=True)
    push_auth = models.CharField(max_length=50, blank=True)

    @property
    def expires_at(self) -> datetime:
        """A phone that is not used for a while is signed out (like an idle browser session)."""
        return (self.last_used_at or self.created_at) + timedelta(days=settings.MOBILE_IDLE_DAYS)

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None and self.expires_at > timezone.now()


class MobilePairing(models.Model):
    """A one-time code shown in the web app (as QR code) that a phone exchanges for its token."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    code_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    device = models.ForeignKey(
        MobileDevice, null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
