from datetime import date, timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from apps.accounts import services
from apps.audit.models import AuditLog
from apps.documents.models import Document
from apps.mobile.models import MobileDevice, MobilePairing
from apps.taxonomy.models import FilingSuggestion, Folder
from tests.conftest import PASSWORD
from tests.pdfs import text_pdf
from tests.test_filing import folder, make_doc

pytestmark = pytest.mark.django_db
J = "application/json"
M = "/api/mobile/v1"


def start_pairing(api: Client) -> dict:
    r = api.post("/api/v1/mobile/pairing")
    assert r.status_code == 200, r.content
    return r.json()


def pair(code: str, name: str = "Pixel 9") -> tuple[int, dict]:
    r = Client().post(f"{M}/pair", {"code": code, "device_name": name}, content_type=J)
    return r.status_code, r.json()


@pytest.fixture
def phone(api) -> Client:
    """A client that sends a freshly paired phone token (and no cookies)."""
    status, body = pair(start_pairing(api)["code"])
    assert status == 200, body
    return Client(HTTP_AUTHORIZATION=f"Bearer {body['token']}")


def new_doc(title: str, where: Folder | None = None, **kwargs) -> Document:
    return make_doc(title, where, **kwargs)


# --- Pairing ---------------------------------------------------------------------------------------


def test_pairing_flow(api):
    p = start_pairing(api)
    assert p["link"].startswith("docnest://pair?server=") and p["code"].replace("-", "") in p["link"]
    assert api.get(f"/api/v1/mobile/pairing/{p['id']}").json()["paired"] is False

    status, body = pair(p["code"].lower())  # typed by hand: case and dash do not matter
    assert status == 200
    assert body["token"].startswith("dn_mob_") and body["me"]["username"] == "alice"
    state = api.get(f"/api/v1/mobile/pairing/{p['id']}").json()
    assert state["paired"] is True and state["device"]["name"] == "Pixel 9"
    assert [d["name"] for d in api.get("/api/v1/mobile/devices").json()] == ["Pixel 9"]
    # The token is stored only as a hash
    assert body["token"] not in str(MobileDevice.objects.values_list().get())


def test_code_works_once_and_expires(api):
    p = start_pairing(api)
    assert pair(p["code"])[0] == 200
    assert pair(p["code"])[0] == 400  # used

    p = start_pairing(api)
    MobilePairing.objects.filter(pk=p["id"]).update(expires_at=timezone.now() - timedelta(seconds=1))
    assert pair(p["code"])[0] == 400
    assert api.get(f"/api/v1/mobile/pairing/{p['id']}").json()["expired"] is True


def test_a_new_code_replaces_the_open_one(api):
    first = start_pairing(api)
    second = start_pairing(api)
    assert pair(first["code"])[0] == 400
    assert pair(second["code"])[0] == 200


def test_pairing_needs_a_recent_password(api):
    session = api.session
    session[services.REAUTH_AT_KEY] = 0
    session.save()
    assert api.post("/api/v1/mobile/pairing").status_code == 403


def test_pairing_needs_a_signed_in_browser(db):
    assert Client().post("/api/v1/mobile/pairing").status_code == 401


def test_wrong_codes_are_throttled(api, settings):
    settings.LOGIN_RATE_LIMIT_PER_IP = 3
    for _ in range(3):
        assert pair("AAAAAAAAAA")[0] == 400
    good = start_pairing(api)
    assert pair(good["code"])[0] == 429


# --- Token separation --------------------------------------------------------------------------------


def test_phone_token_only_works_on_the_mobile_api(phone, api):
    assert phone.get(f"{M}/me").json()["device_name"] == "Pixel 9"
    token = phone.defaults["HTTP_AUTHORIZATION"]
    assert Client(HTTP_AUTHORIZATION=token).get("/api/v1/documents").status_code == 401
    assert Client(HTTP_AUTHORIZATION=token).get("/api/upload/v1/ping").status_code == 401
    # A signed-in browser session is not accepted on the mobile API
    assert api.get(f"{M}/me").status_code == 401
    assert Client().get(f"{M}/inbox").status_code == 401
    assert Client(HTTP_AUTHORIZATION="Bearer dn_mob_000000000000_nope").get(f"{M}/me").status_code == 401


def test_revoked_idle_and_unpaired_phones_are_signed_out(api, phone, settings):
    device = MobileDevice.objects.get()
    r = api.post(f"/api/v1/mobile/devices/{device.pk}/revoke")
    assert r.json()["active"] is False
    assert phone.get(f"{M}/me").status_code == 401

    MobileDevice.objects.update(revoked_at=None, last_used_at=timezone.now() - timedelta(days=31))
    settings.MOBILE_IDLE_DAYS = 30
    assert phone.get(f"{M}/me").status_code == 401
    MobileDevice.objects.update(last_used_at=timezone.now())
    assert phone.get(f"{M}/me").status_code == 200

    assert phone.post(f"{M}/logout").status_code == 200
    assert phone.get(f"{M}/me").status_code == 401


def test_changing_the_password_signs_out_phones(api, phone):
    r = api.post(
        "/api/v1/account/password",
        {"current_password": PASSWORD, "new_password": "Another-Strong-Passw0rd!"},
        content_type=J,
    )
    assert r.status_code == 200, r.content
    assert phone.get(f"{M}/me").status_code == 401


def test_devices_of_other_users_are_invisible(api, phone, django_user_model):
    other = django_user_model.objects.create(username="bob")
    d = MobileDevice.objects.create(user=other, name="Bob's", token_prefix="x" * 12, token_hash="0" * 64)
    assert len(api.get("/api/v1/mobile/devices").json()) == 1
    assert api.post(f"/api/v1/mobile/devices/{d.pk}/revoke").status_code == 404
    assert api.delete(f"/api/v1/mobile/devices/{d.pk}").status_code == 404


def test_phone_actions_are_audited_with_the_device(phone):
    device = MobileDevice.objects.get()
    doc = new_doc("Stromrechnung")
    phone.get(f"{M}/documents/{doc.uuid}")
    phone.patch(f"{M}/documents/{doc.uuid}", {"status": "done"}, content_type=J)
    entry = AuditLog.objects.filter(action="document.updated").get()
    assert entry.actor_label == "alice" and entry.session_ref == f"m{device.pk}"
    assert AuditLog.objects.filter(action="mobile.device_paired", session_ref=f"m{device.pk}").exists()


def test_the_phone_cannot_delete_or_change_settings(phone):
    doc = new_doc("Vertrag")
    assert phone.delete(f"{M}/documents/{doc.uuid}").status_code == 405
    assert (
        phone.post(f"{M}/bulk", {"ids": [str(doc.uuid)], "action": "delete"}, content_type=J).status_code
        == 422
    )
    assert phone.get(f"{M}/settings/ai").status_code == 404
    assert Document.objects.filter(pk=doc.pk, deleted_at__isnull=True).exists()


# --- Inbox and filing --------------------------------------------------------------------------------


def test_inbox_shows_new_documents_with_their_suggestion(phone):
    insurance = folder("Versicherungen")
    doc = new_doc("Kfz-Versicherung Beitrag")
    FilingSuggestion.objects.create(
        document=doc, state=FilingSuggestion.State.PENDING, anchor=insurance, new=["Kfz"]
    )
    plain = new_doc("Brief ohne Vorschlag")
    done = new_doc("Erledigt")
    Document.objects.filter(pk=done.pk).update(status=Document.Status.DONE)

    body = phone.get(f"{M}/inbox").json()
    by_title = {i["document"]["title"]: i for i in body["items"]}
    assert set(by_title) == {"Kfz-Versicherung Beitrag", "Brief ohne Vorschlag"}
    s = by_title["Kfz-Versicherung Beitrag"]["suggestion"]
    assert s["anchor_path"] == "Versicherungen" and s["new"] == ["Kfz"]
    assert by_title["Brief ohne Vorschlag"]["suggestion"] is None
    assert phone.get(f"{M}/counts").json()["inbox"] == 2
    assert plain.uuid


def test_accept_suggestion_and_mark_done(phone):
    insurance = folder("Versicherungen")
    doc = new_doc("Kfz-Versicherung Beitrag")
    FilingSuggestion.objects.create(
        document=doc, state=FilingSuggestion.State.PENDING, anchor=insurance, new=["Kfz"]
    )
    r = phone.post(f"{M}/documents/{doc.uuid}/file", {"action": "accept", "status": "done"}, content_type=J)
    assert r.status_code == 200, r.content
    assert r.json()["folder"]["path"] == "Versicherungen / Kfz" or r.json()["folder"]["name"] == "Kfz"
    doc.refresh_from_db()
    assert doc.folder.name == "Kfz" and doc.folder.parent == insurance and doc.status == "done"
    assert phone.get(f"{M}/inbox").json()["items"] == []
    # Nothing left to accept
    r = phone.post(f"{M}/documents/{doc.uuid}/file", {"action": "accept"}, content_type=J)
    assert r.status_code == 409


def test_file_elsewhere_or_dismiss(phone):
    elsewhere = folder("Wohnung")
    doc = new_doc("Nebenkosten 2026")
    FilingSuggestion.objects.create(document=doc, state=FilingSuggestion.State.PENDING, new=["Strom"])
    r = phone.post(
        f"{M}/documents/{doc.uuid}/file",
        {"action": "folder", "folder_id": elsewhere.pk, "status": "todo"},
        content_type=J,
    )
    assert r.status_code == 200, r.content
    doc.refresh_from_db()
    assert doc.folder == elsewhere and doc.status == "todo"
    assert FilingSuggestion.objects.get(document=doc).state != FilingSuggestion.State.PENDING

    other = new_doc("Werbung")
    FilingSuggestion.objects.create(document=other, state=FilingSuggestion.State.PENDING, new=["Werbung"])
    r = phone.post(f"{M}/documents/{other.uuid}/file", {"action": "dismiss"}, content_type=J)
    assert r.status_code == 200
    assert FilingSuggestion.objects.get(document=other).state == FilingSuggestion.State.DISMISSED
    assert (
        phone.post(
            f"{M}/documents/{other.uuid}/file", {"action": "folder", "folder_id": 999999}, content_type=J
        ).status_code
        == 400
    )


# --- Reading -----------------------------------------------------------------------------------------


def test_todos_important_first(phone):
    a = new_doc("Rechnung bezahlen", day=date(2026, 1, 1))
    b = new_doc("Steuer", day=date(2026, 5, 1))
    c = new_doc("Wichtig", day=date(2025, 1, 1))
    Document.objects.filter(pk__in=[a.pk, b.pk, c.pk]).update(status=Document.Status.TODO)
    Document.objects.filter(pk=c.pk).update(is_important=True)
    assert [d["title"] for d in phone.get(f"{M}/todos").json()] == ["Wichtig", "Steuer", "Rechnung bezahlen"]


def test_browse_a_folder_and_open_a_document(phone):
    home = folder("Wohnung")
    inside = new_doc("Mietvertrag", home)
    new_doc("Anderswo")
    names = [f["name"] for f in phone.get(f"{M}/folders").json()]
    assert "Wohnung" in names
    page = phone.get(f"{M}/documents", {"folder": home.pk}).json()
    assert [d["title"] for d in page["items"]] == ["Mietvertrag"]
    unfiled = phone.get(f"{M}/documents", {"unfiled": True}).json()
    assert [d["title"] for d in unfiled["items"]] == ["Anderswo"]

    assert inside.read_at is None
    detail = phone.get(f"{M}/documents/{inside.uuid}").json()
    assert detail["title"] == "Mietvertrag"
    inside.refresh_from_db()
    assert inside.read_at is not None


def test_trashed_documents_are_not_served(phone):
    doc = new_doc("Alt")
    Document.objects.filter(pk=doc.pk).update(deleted_at=timezone.now())
    assert phone.get(f"{M}/documents/{doc.uuid}").status_code == 404
    assert phone.get(f"{M}/documents/{doc.uuid}/file").status_code == 404


def test_star_and_status(phone):
    doc = new_doc("Bescheid")
    r = phone.patch(f"{M}/documents/{doc.uuid}", {"is_important": True, "status": "todo"}, content_type=J)
    assert r.json()["is_important"] is True and r.json()["status"] == "todo"


def test_upload_from_the_phone(phone):
    pdf = text_pdf(["Shared from the phone"])
    r = phone.post(f"{M}/upload", {"file": SimpleUploadedFile("share.pdf", pdf, "application/pdf")})
    assert r.status_code == 202, r.content
    doc = Document.objects.get(uuid=r.json()["id"])
    assert doc.status == Document.Status.NEW
    assert AuditLog.objects.filter(action="upload.accepted", target=str(doc.uuid)).exists()


def test_correct_what_docnest_read(phone):
    doc = new_doc("Rechnung", sender="Falsch GmbH", type_slug="invoice", day=date(2026, 1, 1))
    types = {t["slug"]: t["id"] for t in phone.get(f"{M}/document-types").json()}
    assert "Falsch GmbH" in [c["name"] for c in phone.get(f"{M}/correspondents").json()]
    r = phone.patch(
        f"{M}/documents/{doc.uuid}",
        {
            "title": "Zahnreinigung 2026",
            "document_date": "2026-12-12",
            "correspondent_name": "Dr. Beispiel",
            "document_type_id": next(i for s, i in types.items() if s != "invoice"),
        },
        content_type=J,
    )
    assert r.status_code == 200, r.content
    body = r.json()
    assert body["title"] == "Zahnreinigung 2026" and body["document_date"] == "2026-12-12"
    assert body["correspondent"]["name"] == "Dr. Beispiel" and body["document_type"]["id"] != types["invoice"]
    r = phone.patch(
        f"{M}/documents/{doc.uuid}",
        {"clear_document_date": True, "clear_correspondent": True},
        content_type=J,
    )
    assert r.json()["document_date"] is None and r.json()["correspondent"] is None


def test_bulk_move_and_status(phone):
    home = folder("Wohnung")
    a, b, c = new_doc("A"), new_doc("B"), new_doc("C")
    ids = [str(a.uuid), str(b.uuid)]
    r = phone.post(f"{M}/bulk", {"ids": ids, "action": "move", "folder_id": home.pk}, content_type=J)
    assert r.json() == {"updated": 2}
    r = phone.post(f"{M}/bulk", {"ids": ids, "action": "status_done"}, content_type=J)
    assert r.json() == {"updated": 2}
    assert set(Document.objects.filter(folder=home, status="done").values_list("pk", flat=True)) == {
        a.pk,
        b.pk,
    }
    c.refresh_from_db()
    assert c.folder is None and c.status == "new"
    # Deleting stays a web-app action
    r = phone.post(f"{M}/bulk", {"ids": ids, "action": "delete"}, content_type=J)
    assert r.status_code == 422


def test_sort_a_folder(phone):
    home = folder("Wohnung")
    new_doc("beta", home, day=date(2026, 3, 1))
    new_doc("Alpha", home, day=date(2026, 1, 1))
    new_doc("Gamma", home, day=date(2026, 2, 1))

    def titles(sort):
        return [
            d["title"] for d in phone.get(f"{M}/documents", {"folder": home.pk, "sort": sort}).json()["items"]
        ]

    assert titles("title") == ["Alpha", "beta", "Gamma"]
    assert titles("-title") == ["Gamma", "beta", "Alpha"]
    assert titles("date") == ["Alpha", "Gamma", "beta"]
    assert titles("-date") == ["beta", "Gamma", "Alpha"]
    assert titles("uploaded") == ["beta", "Alpha", "Gamma"]
    page = phone.get(f"{M}/documents", {"folder": home.pk, "sort": "title", "page": 2, "page_size": 2}).json()
    assert [d["title"] for d in page["items"]] == ["Gamma"] and page["total"] == 3


def test_processing_queue(phone):
    r = phone.get(f"{M}/processing")
    assert r.status_code == 200
    assert {"running", "queued", "history", "queued_total"} <= r.json().keys()


def test_find_and_put_away_paper(phone):
    from tests.test_paper import make_doc as paper_doc

    old = paper_doc("Old letter", 3, minutes=0)
    home = folder("Wohnung")
    a = paper_doc("Lease", 2, minutes=10)
    a.folder = home
    a.save()
    b = paper_doc("Receipt", 1, minutes=20)
    paper_doc("Born digital", 1, minutes=30, has_paper=False)
    assert phone.get(f"{M}/counts").json()["paper"] == 3

    pending = phone.get(f"{M}/paper/pending").json()
    assert [(d["title"], d["folder"]) for d in pending["documents"]] == [
        ("Old letter", None),
        ("Lease", "Wohnung"),
        ("Receipt", None),
    ]
    r = phone.post(f"{M}/paper/locations", {"name": "Binder 1"}, content_type=J)
    binder = r.json()
    assert r.status_code == 200 and binder["path"] == "Binder 1"
    # Everything but the Wohnung pile goes into the binder
    r = phone.post(
        f"{M}/paper/locations/{binder['id']}/place", {"ids": [str(old.uuid), str(b.uuid)]}, content_type=J
    )
    assert r.json()["placed"] == 2 and r.json()["location"]["sheets"] == 4
    assert [d["title"] for d in phone.get(f"{M}/paper/pending").json()["documents"]] == ["Lease"]
    assert [loc["name"] for loc in phone.get(f"{M}/paper/locations").json()] == ["Binder 1"]

    # Where the old letter lies: under the receipt, 1 sheet from the top
    paper = phone.get(f"{M}/documents/{old.uuid}").json()["paper"]
    assert paper["location_path"] == "Binder 1"
    assert paper["position"]["index_from_top"] == 2 and paper["position"]["sheets_above"] == 1
    assert paper["position"]["above"]["title"] == "Receipt"

    # Put one away by hand, and say another has no paper original
    r = phone.patch(f"{M}/documents/{a.uuid}", {"paper_location_id": binder["id"]}, content_type=J)
    assert r.json()["paper"]["position"]["index_from_top"] == 1
    r = phone.patch(f"{M}/documents/{b.uuid}", {"has_paper": False}, content_type=J)
    assert r.json()["paper"] == {
        "has_paper": False,
        "location_id": None,
        "location_path": None,
        "placed_at": None,
        "position": None,
    }
    # Locations are only created from the phone
    assert phone.delete(f"{M}/paper/locations/{binder['id']}").status_code in (404, 405)
