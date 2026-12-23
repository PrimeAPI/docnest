"""Notifications on paired phones (apps/mobile/push.py)."""

import io
import json
import urllib.error

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from django.utils import timezone

from apps.documents.models import Document
from apps.mobile import push
from apps.mobile.models import MobileDevice
from apps.processing import pipeline
from apps.processing.models import Job
from apps.processing.worker import Worker
from tests.pdfs import text_pdf
from tests.test_filing import make_doc
from tests.test_mobile import J, M, phone  # noqa: F401 - fixture

pytestmark = pytest.mark.django_db

# RFC 8291, appendix A
PHONE_KEY = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"
REGISTRATION = {"endpoint": push.ENDPOINT_PREFIX + "abc", "p256dh": PHONE_KEY, "auth": AUTH}


@pytest.fixture
def sent(monkeypatch) -> list:
    """The messages handed to the push service, before encryption."""
    messages: list = []
    monkeypatch.setattr(push, "send", lambda device, message: messages.append(message))
    return messages


@pytest.fixture
def registered(phone):  # noqa: F811
    assert phone.put(f"{M}/push", REGISTRATION, content_type=J).status_code == 200
    return phone


def test_encryption_matches_the_standard():
    number = int.from_bytes(push.unb64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big")
    got = push.encrypt(
        b"When I grow up, I want to be a watermelon",
        PHONE_KEY,
        AUTH,
        sender=ec.derive_private_key(number, ec.SECP256R1()),
        salt=push.unb64("DGv6ra1nlYgDCS1FRnbzlw"),
    )
    assert push.b64(got) == (
        "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6Tlz"
        "AC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"
    )


def test_request_is_signed_and_shows_nothing(registered, monkeypatch):
    seen = []

    def urlopen(request, timeout):
        seen.append(request)
        return io.BytesIO()

    monkeypatch.setattr(push.urllib.request, "urlopen", urlopen)
    assert registered.post(f"{M}/push/test").status_code == 200
    (request,) = seen
    assert request.full_url == REGISTRATION["endpoint"]
    assert request.headers["Urgency"] == "high"
    assert b"DocNest" not in request.data
    scheme, rest = request.headers["Authorization"].split(" ", 1)
    token, key = (part.split("=", 1)[1] for part in rest.split(", "))
    assert scheme == "vapid" and key == registered.get(f"{M}/push").json()["key"]
    signed, signature = token.rsplit(".", 1)
    raw = push.unb64(signature)
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), push.unb64(key))
    public.verify(der, signed.encode(), ec.ECDSA(hashes.SHA256()))
    assert json.loads(push.unb64(signed.split(".")[1]))["aud"] == "https://fcm.googleapis.com"


@pytest.mark.parametrize(
    "change",
    [
        {"endpoint": "https://intranet.local/fcm/send/x"},
        {"endpoint": "https://fcm.googleapis.com.evil.example/fcm/send/x"},
        {"p256dh": "AAAA"},
        {"auth": "AAAA"},
    ],
)
def test_only_a_real_registration_is_accepted(phone, change):  # noqa: F811
    assert phone.put(f"{M}/push", {**REGISTRATION, **change}, content_type=J).status_code == 422
    assert phone.post(f"{M}/push/test").status_code == 409


def test_a_scan_is_announced_once_after_processing(registered, scanner, client, sent):
    r = client.post(
        "/api/upload/v1/documents",
        {"file": io.BytesIO(text_pdf(["Rechnung der Nordlicht Versicherung AG", "Beitrag 2026"]))},
        HTTP_AUTHORIZATION=f"Bearer {scanner[1]}",
    )
    assert r.status_code in (200, 201, 202), r.content
    Worker().run_until_empty()
    document = Document.objects.get()
    assert [m["id"] for m in sent] == [str(document.uuid)]
    assert sent[0]["title"] and not sent[0]["problem"]

    pipeline.restart_from(document, Document.Stage.ANALYZE)
    pipeline.enqueue(document)
    Worker().run_until_empty()
    assert Document.objects.get().processing_state == "done"
    assert len(sent) == 1  # reprocessing is not news


def test_a_document_that_cannot_be_read_is_announced_too(registered, sent, monkeypatch):
    document = make_doc("Scan", None)
    pipeline.restart_from(document, Document.Stage.OCR)

    def broken(*_args):
        raise pipeline.PermanentError("broken")

    monkeypatch.setitem(pipeline.STAGES, Document.Stage.OCR, broken)
    pipeline.enqueue(document)
    Worker().run_until_empty()
    assert len(sent) == 1 and "could not read" in sent[0]["problem"]


def test_filed_meanwhile_or_signed_out_sends_nothing(registered, sent):
    filed, waiting = make_doc("A", None), make_doc("B", None)
    push.announce(filed)
    push.announce(waiting)
    Document.objects.filter(pk=filed.pk).update(status="done")
    Worker().run_until_empty()
    assert [m["title"] for m in sent] == ["B"]

    MobileDevice.objects.update(revoked_at=timezone.now())
    push.announce(waiting)
    assert not Job.objects.filter(state=Job.State.QUEUED).exists()


@pytest.mark.parametrize(("code", "keeps", "state"), [(503, True, "queued"), (410, False, "done")])
def test_an_outage_is_retried_and_a_dead_registration_forgotten(registered, monkeypatch, code, keeps, state):
    def urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, code, "", {}, None)

    monkeypatch.setattr(push.urllib.request, "urlopen", urlopen)
    push.announce(make_doc("A", None))
    Worker().run_once()
    assert Job.objects.get(kind=Job.Kind.NOTIFY_PHONE).state == state
    assert bool(MobileDevice.objects.get().push_endpoint) is keeps
