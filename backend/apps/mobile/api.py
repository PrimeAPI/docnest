"""The Android app's API (/api/mobile/v1/) and the web endpoints that pair and revoke phones.

The phone only gets what it is for: the inbox and its filing suggestions, todos, browsing,
search, reading documents, uploading, and finding and putting away paper originals. Settings,
deleting, the trash, exports and the assistant are not reachable with a phone token. Every
endpoint reuses the web API's code, so validation, audit entries and side effects are exactly
the same.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.http import FileResponse, HttpRequest, HttpResponse
from django.utils import timezone
from ninja import Field, File, Form, Query, Router, Schema, Status
from ninja.errors import HttpError
from ninja.files import UploadedFile

from apps.accounts.models import User
from apps.accounts.services import Throttled, check_key_throttle, register_key_failure
from apps.audit.service import audit, client_ip
from apps.core import api as core
from apps.core.api import overview
from apps.core.auth import require_recent_auth
from apps.documents import api as documents
from apps.documents import crypto_fields
from apps.mobile import push
from apps.mobile.auth import TOKEN_KIND, hash_code, new_code
from apps.mobile.models import MobileDevice, MobilePairing
from apps.paper import api as paper
from apps.scanners import tokens
from apps.taxonomy import api as taxonomy
from apps.taxonomy import inbox_filing
from apps.taxonomy.models import FilingSuggestion

router = Router(tags=["mobile"])  # mounted on the mobile API (phone token)
manage_router = Router(tags=["mobile"])  # mounted on the web API (signed-in browser)


# --- Pairing (web) ------------------------------------------------------------------------------


class PhoneOut(Schema):
    id: int
    name: str
    created_at: datetime
    last_used_at: datetime | None
    last_used_ip: str | None
    expires_at: datetime
    revoked_at: datetime | None
    active: bool


class PairingOut(Schema):
    id: int
    code: str
    link: str  # what the QR code holds
    expires_at: datetime


class PairingStateOut(Schema):
    paired: bool
    expired: bool
    device: PhoneOut | None


def _device_out(d: MobileDevice) -> PhoneOut:
    return PhoneOut(
        id=d.pk,
        name=d.name,
        created_at=d.created_at,
        last_used_at=d.last_used_at,
        last_used_ip=d.last_used_ip,
        expires_at=d.expires_at,
        revoked_at=d.revoked_at,
        active=d.is_active,
    )


def _user(request: HttpRequest) -> User:
    return request.user  # type: ignore[return-value]  # the web API's auth ensures a signed-in user


def _my_device(request: HttpRequest, device_id: int) -> MobileDevice:
    device = MobileDevice.objects.filter(pk=device_id, user=_user(request)).first()
    if device is None:
        raise HttpError(404, "Not found")
    return device


@manage_router.get("/devices", response=list[PhoneOut])
def list_devices(request: HttpRequest) -> list[PhoneOut]:
    return [_device_out(d) for d in MobileDevice.objects.filter(user=_user(request)).order_by("-created_at")]


@manage_router.post("/pairing", response=PairingOut)
def start_pairing(request: HttpRequest) -> PairingOut:
    """A one-time code for the phone app. A phone can read the archive, so this asks for the password."""
    require_recent_auth(request)
    MobilePairing.objects.filter(user=_user(request), device__isnull=True).delete()  # one open code at a time
    code = new_code()
    pairing = MobilePairing.objects.create(
        user=_user(request),
        code_hash=hash_code(code),
        expires_at=timezone.now() + timedelta(seconds=settings.MOBILE_PAIRING_SECONDS),
    )
    audit("mobile.pairing_started", request=request)
    return PairingOut(
        id=pairing.pk,
        code=f"{code[:5]}-{code[5:]}",
        link=f"docnest://pair?server={settings.BASE_URL}&code={code}",
        expires_at=pairing.expires_at,
    )


@manage_router.get("/pairing/{pairing_id}", response=PairingStateOut)
def pairing_state(request: HttpRequest, pairing_id: int) -> PairingStateOut:
    pairings = MobilePairing.objects.select_related("device")
    pairing = pairings.filter(pk=pairing_id, user=_user(request)).first()
    if pairing is None:
        raise HttpError(404, "Not found")
    return PairingStateOut(
        paired=pairing.device is not None,
        expired=pairing.device is None and pairing.expires_at <= timezone.now(),
        device=_device_out(pairing.device) if pairing.device else None,
    )


@manage_router.post("/devices/{device_id}/revoke", response=PhoneOut)
def revoke_device(request: HttpRequest, device_id: int) -> PhoneOut:
    device = _my_device(request, device_id)
    if device.revoked_at is None:
        device.revoked_at = timezone.now()
        device.save(update_fields=["revoked_at"])
        audit("mobile.device_revoked", request=request, target=device.name)
    return _device_out(device)


@manage_router.delete("/devices/{device_id}")
def delete_device(request: HttpRequest, device_id: int) -> dict[str, bool]:
    device = _my_device(request, device_id)
    device.delete()
    audit("mobile.device_deleted", request=request, target=device.name)
    return {"ok": True}


# --- Pairing (phone) ----------------------------------------------------------------------------


class PairIn(Schema):
    code: str = Field(max_length=40)
    device_name: str = Field(max_length=100)


class MeOut(Schema):
    username: str
    device_id: int
    device_name: str


class PairOut(Schema):
    token: str
    me: MeOut


@router.post("/pair", response=PairOut, auth=None)
def pair(request: HttpRequest, data: PairIn) -> PairOut:
    """Exchange a pairing code from the web app for this phone's token (shown only once)."""
    throttle_key = f"mobile-pair-ip:{client_ip(request)}"
    try:
        check_key_throttle(throttle_key)
    except Throttled as exc:
        raise HttpError(429, "Too many failed attempts. Try again later.") from exc
    with transaction.atomic():
        pairing = (
            MobilePairing.objects.select_for_update()
            .select_related("user")
            .filter(code_hash=hash_code(data.code), device__isnull=True, expires_at__gt=timezone.now())
            .first()
        )
        if pairing is None or not pairing.user.is_active:
            pairing = None
        else:
            token, prefix, token_hash = tokens.generate(TOKEN_KIND)
            device = MobileDevice.objects.create(
                user=pairing.user,
                name=data.device_name.strip()[:100] or "Phone",
                token_prefix=prefix,
                token_hash=token_hash,
                created_ip=client_ip(request),
            )
            pairing.device = device
            pairing.save(update_fields=["device"])
    if pairing is None:  # outside the transaction, so the failure is counted
        register_key_failure(throttle_key, settings.LOGIN_RATE_LIMIT_PER_IP)
        raise HttpError(400, "This code is wrong or has expired. Create a new one in the web app.")
    request.user = pairing.user
    request.mobile_device = device  # type: ignore[attr-defined]
    audit("mobile.device_paired", request=request, target=device.name)
    return PairOut(token=token, me=_me(device))


def _me(device: MobileDevice) -> MeOut:
    return MeOut(username=device.user.get_username(), device_id=device.pk, device_name=device.name)


@router.get("/me", response=MeOut)
def me(request: HttpRequest) -> MeOut:
    return _me(request.mobile_device)  # type: ignore[attr-defined]


@router.post("/logout")
def logout(request: HttpRequest) -> dict[str, bool]:
    """Unpair this phone: its token stops working immediately."""
    device: MobileDevice = request.mobile_device  # type: ignore[attr-defined]
    MobileDevice.objects.filter(pk=device.pk).update(revoked_at=timezone.now())
    audit("mobile.device_unpaired", request=request, target=device.name)
    return {"ok": True}


# --- Notifications ------------------------------------------------------------------------------


class PushKeyOut(Schema):
    key: str  # the server's public key (VAPID) the phone registers with at the push service


class PushIn(Schema):
    endpoint: str = Field(max_length=1000)
    p256dh: str = Field(max_length=100)
    auth: str = Field(max_length=50)


@router.get("/push", response=PushKeyOut)
def push_key(request: HttpRequest) -> PushKeyOut:
    return PushKeyOut(key=push.public_key())


@router.put("/push")
def push_register(request: HttpRequest, data: PushIn) -> dict[str, bool]:
    """Send this phone notifications about new documents from now on."""
    if not push.valid_registration(data.endpoint, data.p256dh, data.auth):
        raise HttpError(422, "This push registration is not valid.")
    device: MobileDevice = request.mobile_device  # type: ignore[attr-defined]
    MobileDevice.objects.filter(pk=device.pk).update(
        push_endpoint=data.endpoint, push_p256dh=data.p256dh, push_auth=data.auth
    )
    return {"ok": True}


@router.post("/push/test")
def push_test(request: HttpRequest) -> dict[str, bool]:
    """Send this phone a notification now, the same way as for a new document."""
    device: MobileDevice = request.mobile_device  # type: ignore[attr-defined]
    try:
        if not device.push_endpoint:
            raise push.PushGone
        push.send(device, {"title": "Notifications work", "sender": "This is a test from your DocNest"})
    except push.PushGone as exc:
        raise HttpError(409, "This phone is not registered yet. Reopen the app and try again.") from exc
    except push.PushFailed as exc:
        raise HttpError(502, f"Not sent: {exc}.") from exc
    return {"ok": True}


# --- Reading and filing -------------------------------------------------------------------------


class CountsOut(Schema):
    inbox: int
    todo: int
    processing: int
    failed: int
    paper: int  # paper originals not put away yet


@router.get("/counts", response=CountsOut)
def counts(request: HttpRequest) -> CountsOut:
    o = overview(request)
    return CountsOut(
        inbox=o.new, todo=o.todo, processing=o.processing, failed=o.failed, paper=o.paper_pending
    )


class InboxItem(Schema):
    document: documents.DocumentListItem
    suggestion: documents.FilingSuggestionOut | None


class InboxOut(Schema):
    items: list[InboxItem]
    total: int
    planning: bool  # suggestions are being worked out right now


@router.get("/inbox", response=InboxOut)
def inbox(request: HttpRequest) -> InboxOut:
    """New documents, newest first, each with where DocNest suggests filing it."""
    page = documents.list_documents(
        request, documents.DocumentFilters(status=["new"], sort="-uploaded", page=1, page_size=100)
    )
    by_doc = {
        s.document.uuid: s
        for s in FilingSuggestion.objects.filter(
            document__uuid__in=[i.id for i in page.items], state=FilingSuggestion.State.PENDING
        ).select_related("document")
    }
    folders = inbox_filing.Folders()
    items = []
    for item in page.items:
        s = by_doc.get(item.id)
        suggestion = None
        if s is not None:
            anchor, new = folders.current(s.anchor_id, s.new)
            suggestion = documents.FilingSuggestionOut(
                anchor_id=anchor,
                anchor_path=folders.path(anchor),
                new=new,
                reason=inbox_filing.reason(s, s.document),
                named_by=s.named_by,
            )
        items.append(InboxItem(document=item, suggestion=suggestion))
    return InboxOut(items=items, total=page.total, planning=inbox_filing.planning())


class FileIn(Schema):
    # accept: where the suggestion says · folder: into `folder_id` (null = no folder)
    # dismiss: reject the suggestion, the document stays where it is
    action: Literal["accept", "folder", "dismiss"]
    folder_id: int | None = None
    status: Literal["new", "todo", "done"] | None = None  # e.g. "done" takes it out of the inbox


@router.post("/documents/{doc_id}/file", response=documents.DocumentDetail)
def file_document(request: HttpRequest, doc_id: UUID, data: FileIn) -> documents.DocumentDetail:
    """File one document and set its status in one step (the inbox's main action)."""
    document = documents.get_document(doc_id)
    if data.action == "folder":
        documents.update_document(
            request,
            doc_id,
            documents.DocumentPatch(folder_id=data.folder_id, clear_folder=data.folder_id is None),
        )
    else:
        pending = FilingSuggestion.objects.filter(document=document, state=FilingSuggestion.State.PENDING)
        if not pending.exists():
            raise HttpError(409, "There is no open suggestion for this document any more")
        taxonomy.inbox_filing_decide(request, taxonomy.InboxFilingDecideIn(ids=[doc_id], action=data.action))
    if data.status is not None:
        documents.update_document(request, doc_id, documents.DocumentPatch(status=data.status))
    return documents.to_detail(documents.get_document(doc_id))


class DocumentPatchIn(Schema):
    status: Literal["new", "todo", "done"] | None = None
    is_important: bool | None = None
    # Correcting what DocNest read from the document
    title: str | None = Field(None, max_length=300)
    document_date: date | None = None
    clear_document_date: bool = False
    document_type_id: int | None = None
    correspondent_id: int | None = None
    correspondent_name: str | None = Field(None, max_length=150)  # a sender DocNest does not know yet
    clear_correspondent: bool = False
    # The paper original
    has_paper: bool | None = None
    paper_location_id: int | None = None  # put away on top of that location's stack
    clear_paper_location: bool = False


@router.patch("/documents/{doc_id}", response=documents.DocumentDetail)
def update_document(request: HttpRequest, doc_id: UUID, data: DocumentPatchIn) -> documents.DocumentDetail:
    return documents.update_document(request, doc_id, documents.DocumentPatch(**data.dict()))


class BulkIn(Schema):
    ids: list[UUID] = Field(max_length=documents.MAX_SELECTION)
    action: Literal["move", "status_done", "status_todo", "status_new", "important", "unimportant"]
    folder_id: int | None = None  # with move; null = out of every folder


@router.post("/bulk", response=documents.BulkOut)
def bulk_update(request: HttpRequest, data: BulkIn) -> dict[str, int]:
    """Several documents at once (selected in a folder). No deleting from the phone."""
    action = documents.BulkAction(ids=data.ids, action=data.action, folder_id=data.folder_id)
    return documents.bulk_update(request, action)


class DocumentQuery(Schema):
    q: str = Field("", max_length=200)
    folder: int | None = None
    unfiled: bool = False
    status: list[Literal["new", "todo", "done"]] = Field(default_factory=list)
    important: bool | None = None
    sort: Literal["relevance", "uploaded", "-uploaded", "date", "-date", "title", "-title"] = "relevance"
    page: int = Field(1, ge=1)
    page_size: int = Field(30, ge=1, le=100)


@router.get("/documents", response=documents.DocumentPage)
def list_documents(request: HttpRequest, filters: Query[DocumentQuery]) -> documents.DocumentPage:
    """Search (with `q`) or browse one folder (only the documents directly in it)."""
    by_title = filters.sort in ("title", "-title")
    f = documents.DocumentFilters(
        q=filters.q,
        folder=[filters.folder] if filters.folder is not None else [],
        unfiled=filters.unfiled,
        status=filters.status,
        important=filters.important,
        sort="relevance" if by_title else filters.sort,  # type: ignore[arg-type]  # title is not among them
        page=filters.page,
        page_size=filters.page_size,
    )
    if f.sort == "relevance" and not f.q.strip():
        f.sort = "-uploaded"
    if by_title and not f.q.strip():
        return _by_title(f, descending=filters.sort == "-title")
    return documents.list_documents(request, f)


TITLE_SORT_LIMIT = 5000  # titles are encrypted, so sorting by them reads every title of the list


def _by_title(f: documents.DocumentFilters, descending: bool) -> documents.DocumentPage:
    """A folder sorted by title. The database cannot sort encrypted titles, so this sorts here."""
    qs = documents.apply_filters(documents.Document.objects.filter(deleted_at__isnull=True), f)
    docs = list(documents.base_queryset().filter(pk__in=qs.values("pk"))[:TITLE_SORT_LIMIT])
    docs.sort(key=lambda d: (crypto_fields.get_title(d) or "").casefold(), reverse=descending)
    start = (f.page - 1) * f.page_size
    paths = documents.folder_paths()
    return documents.DocumentPage(
        items=[documents.to_list_item(d, paths=paths) for d in docs[start : start + f.page_size]],
        total=len(docs),
        page=f.page,
        page_size=f.page_size,
    )


@router.get("/todos", response=list[documents.DocumentListItem])
def todos(request: HttpRequest) -> list[documents.DocumentListItem]:
    """Documents marked todo: important ones first, then by document date (newest first)."""
    page = documents.list_documents(
        request, documents.DocumentFilters(status=["todo"], sort="-date", page=1, page_size=100)
    )
    return sorted(page.items, key=lambda d: not d.is_important)


@router.get("/documents/{doc_id}", response=documents.DocumentDetail)
def document_detail(request: HttpRequest, doc_id: UUID) -> documents.DocumentDetail:
    return documents.document_detail(request, doc_id)


@router.get("/documents/{doc_id}/file")
def document_file(request: HttpRequest, doc_id: UUID) -> FileResponse:
    """The PDF as it is shown in DocNest (enhanced, text layer). Documents in the trash are not served."""
    return documents.serve_document_file(request, documents.get_document(doc_id), "archive", False)


@router.get("/documents/{doc_id}/thumbnail")
def document_thumbnail(request: HttpRequest, doc_id: UUID) -> HttpResponse:
    return documents.document_thumbnail(request, doc_id)


@router.get("/folders", response=list[taxonomy.FolderOut])
def folders(request: HttpRequest) -> list[taxonomy.FolderOut]:
    return taxonomy.list_folders(request)


@router.get("/document-types", response=list[taxonomy.TypeOut])
def document_types(request: HttpRequest) -> list[taxonomy.TypeOut]:
    return taxonomy.list_types(request)


@router.get("/correspondents", response=list[taxonomy.CorrespondentOut])
def correspondents(request: HttpRequest) -> list[taxonomy.CorrespondentOut]:
    return taxonomy.list_correspondents(request)


# --- Paper originals ---------------------------------------------------------------------------
# Finding a sheet and putting scanned paper away. Locations can be created, not changed or deleted.


@router.get("/paper/locations", response=list[paper.LocationOut])
def paper_locations(request: HttpRequest) -> list[paper.LocationOut]:
    return paper.list_locations(request)


@router.post("/paper/locations", response=paper.LocationOut)
def paper_new_location(request: HttpRequest, data: paper.LocationIn) -> paper.LocationOut:
    return paper.create_location(request, data)


@router.get("/paper/pending", response=paper.PendingOut)
def paper_pending(request: HttpRequest) -> paper.PendingOut:
    return paper.pending(request)


@router.post("/paper/locations/{location_id}/place", response=paper.PlaceOut)
def paper_place(request: HttpRequest, location_id: int, data: paper.PlaceIn) -> paper.PlaceOut:
    return paper.place(request, location_id, data)


@router.get("/processing", response=core.ProcessingQueueOut)
def processing(request: HttpRequest) -> core.ProcessingQueueOut:
    """What is being processed, waiting, and recently finished (as in the web app)."""
    return core.processing_queue(request)


@router.post("/upload", response={200: documents.WebUploadOut, 202: documents.WebUploadOut})
def upload(request: HttpRequest, file: File[UploadedFile], folder_id: Form[int | None] = None) -> Status:
    """A PDF or photo shared to the app. Same intake and processing as a web upload."""
    result: Status = documents.web_upload(request, file, folder_id=folder_id)
    return result
