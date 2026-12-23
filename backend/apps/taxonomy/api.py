from __future__ import annotations

from datetime import date
from typing import Literal
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.db.models.functions import Lower
from django.http import HttpRequest
from django.utils.text import slugify
from ninja import Field, Router, Schema
from ninja.errors import HttpError

from apps.analysis.analyze import DISMISSED_TAGS_KEY
from apps.audit.service import audit
from apps.documents import crypto_fields
from apps.documents.models import Document
from apps.processing import queue
from apps.processing.models import Job, SystemState
from apps.taxonomy import filing, inbox_filing, senders
from apps.taxonomy.models import (
    Correspondent,
    DocumentType,
    FilingProposal,
    FilingSuggestion,
    Folder,
    MatchRule,
    Tag,
    TagAlias,
)
from apps.taxonomy.services import (
    folder_paths,
    folder_subtree,
    merge_correspondents,
    merge_tags,
    normalize_label,
)

router = Router(tags=["taxonomy"])

ACTIVE = Q(documents__deleted_at__isnull=True)


class NamedIn(Schema):
    name: str
    color: str | None = None


class FolderOut(Schema):
    id: int
    name: str
    parent_id: int | None
    path: str
    color: str
    document_count: int  # directly in this folder


class FolderIn(Schema):
    name: str
    parent_id: int | None = None
    color: str | None = None


class FolderPatch(Schema):
    name: str | None = None
    color: str | None = None
    parent_id: int | None = None
    move_to_root: bool = False


class TypeOut(Schema):
    id: int
    name: str
    slug: str
    document_count: int


class TagOut(Schema):
    id: int
    name: str
    color: str
    is_suggested: bool
    aliases: list[str]
    document_count: int


class TagPatch(Schema):
    name: str | None = None
    color: str | None = None
    confirm: bool = False
    aliases: list[str] | None = None


class MergeIn(Schema):
    target_id: int


class CorrespondentOut(Schema):
    id: int
    name: str
    aliases: list[str]
    document_count: int


class DuplicateSenderOut(Schema):
    id: int
    name: str
    document_count: int
    target_id: int
    target: str


class CorrespondentPatch(Schema):
    name: str | None = None
    aliases: list[str] | None = None


class RuleOut(Schema):
    id: int
    phrase: str
    correspondent: str | None
    document_type: str | None
    tags: list[str]


class RuleIn(Schema):
    phrase: str
    correspondent_id: int | None = None
    document_type_id: int | None = None
    tag_ids: list[int] = []


def _clean_name(value: str, max_length: int = 80) -> str:
    name = normalize_label(value)[:max_length]
    if not name:
        raise HttpError(400, "Name is required")
    return name


def _unique_slug(model: type, name: str, exclude_pk: int | None = None) -> str:
    base = slugify(name)[:70] or "item"
    slug, i = base, 2
    while model.objects.filter(slug=slug).exclude(pk=exclude_pk).exists():  # type: ignore[attr-defined]
        slug, i = f"{base}-{i}", i + 1
    return slug


# --- Folders ------------------------------------------------------------------


def _folder_name(value: str) -> str:
    name = _clean_name(value)
    if "/" in name or "\\" in name:
        raise HttpError(400, "Folder names cannot contain slashes")
    return name


def _folder_out(f: Folder, n: int, paths: dict[int, str] | None = None) -> FolderOut:
    paths = paths if paths is not None else folder_paths()
    return FolderOut(
        id=f.pk,
        name=f.name,
        parent_id=f.parent_id,
        path=paths.get(f.pk, f.name),
        color=f.color,
        document_count=n,
    )


def _save_folder(f: Folder) -> None:
    try:
        with transaction.atomic():
            f.save()
    except IntegrityError as exc:
        raise HttpError(400, "A folder with this name already exists here") from exc


@router.get("/folders", response=list[FolderOut])
def list_folders(request: HttpRequest) -> list[FolderOut]:
    paths = folder_paths()
    qs = Folder.objects.annotate(n=Count("documents", filter=ACTIVE))
    return [_folder_out(f, f.n, paths) for f in qs]


@router.post("/folders", response=FolderOut)
def create_folder(request: HttpRequest, data: FolderIn) -> FolderOut:
    if data.parent_id is not None and not Folder.objects.filter(pk=data.parent_id).exists():
        raise HttpError(400, "Unknown parent folder")
    f = Folder(name=_folder_name(data.name), parent_id=data.parent_id, color=(data.color or "slate")[:20])
    _save_folder(f)
    audit("folder.created", request=request, target=f.name)
    return _folder_out(f, 0)


@router.patch("/folders/{folder_id}", response=FolderOut)
def update_folder(request: HttpRequest, folder_id: int, data: FolderPatch) -> FolderOut:
    f = Folder.objects.filter(pk=folder_id).first()
    if f is None:
        raise HttpError(404, "Not found")
    if data.name is not None:
        f.name = _folder_name(data.name)
    if data.color:
        f.color = data.color[:20]
    if data.move_to_root:
        f.parent = None
    elif data.parent_id is not None:
        if not Folder.objects.filter(pk=data.parent_id).exists():
            raise HttpError(400, "Unknown parent folder")
        if data.parent_id in folder_subtree([f.pk]):
            raise HttpError(400, "A folder cannot be moved into itself")
        f.parent_id = data.parent_id
    _save_folder(f)
    if data.parent_id is not None or data.move_to_root:
        audit("folder.moved", request=request, target=f.name)
    return _folder_out(f, f.documents.filter(deleted_at__isnull=True).count())


@router.delete("/folders/{folder_id}")
def delete_folder(request: HttpRequest, folder_id: int) -> dict[str, bool]:
    f = Folder.objects.filter(pk=folder_id).first()
    if f is None:
        raise HttpError(404, "Not found")
    if Document.objects.filter(folder_id__in=folder_subtree([f.pk]), deleted_at__isnull=True).exists():
        raise HttpError(400, "The folder (or a subfolder) still contains documents")
    f.delete()  # subfolders cascade; trashed documents become unfiled
    audit("folder.deleted", request=request, target=f.name)
    return {"ok": True}


# --- Filing suggestions ----------------------------------------------------------


class FilingOptionsIn(Schema):
    instructions: str = Field("", max_length=1000)  # cut to what the model is given
    year_folders: bool = True
    new_folders: bool = True


class FilingOptionsOut(Schema):
    instructions: str
    year_folders: bool
    new_folders: bool


class FilingSuggestIn(FilingOptionsIn):
    ids: list[UUID]
    remember: bool = False  # keep these options as the default for next time


class FilingDocOut(Schema):
    id: UUID
    title: str
    document_date: date | None
    correspondent: str | None
    document_type: str | None
    folder_path: str  # where it lies now ("" = unfiled)


class FilingGroupOut(Schema):
    anchor_id: int | None  # deepest existing folder of the target; null = top level
    anchor_path: str
    new: list[str]  # folders to create below the anchor
    reason: str
    documents: list[FilingDocOut]


class FilingProposalOut(Schema):
    id: int
    state: str
    error: str
    note: str
    named_by: str
    understood: list[str]  # how the AI model read the instructions
    options: FilingOptionsOut
    groups: list[FilingGroupOut]
    unassigned: list[FilingDocOut]


class FilingMoveIn(Schema):
    ids: list[UUID]
    anchor_id: int | None = None
    new: list[str] = []


class FilingApplyIn(Schema):
    moves: list[FilingMoveIn]


class FilingApplyOut(Schema):
    moved: int
    created: int


def _proposal_out(proposal: FilingProposal) -> FilingProposalOut:
    result = proposal.result or {}
    wanted = [*(u for g in result.get("groups", []) for u in g["documents"]), *result.get("unassigned", [])]
    docs = {
        str(d.uuid): d
        for d in Document.objects.filter(uuid__in=wanted, deleted_at__isnull=True).select_related(
            "correspondent", "document_type"
        )
    }
    paths = folder_paths()

    def out(uuids: list[str]) -> list[FilingDocOut]:
        return [
            FilingDocOut(
                id=d.uuid,
                title=crypto_fields.get_title(d) or "Processing…",
                document_date=d.document_date,
                correspondent=d.correspondent.name if d.correspondent else None,
                document_type=d.document_type.name if d.document_type else None,
                folder_path=paths.get(d.folder_id, "") if d.folder_id else "",
            )
            for u in uuids
            if (d := docs.get(u)) is not None
        ]

    groups = []
    for g in result.get("groups", []):
        anchor = g.get("anchor_id")
        if anchor is not None and anchor not in paths:
            continue  # the folder was deleted meanwhile
        documents = out(g["documents"])
        if documents:
            groups.append(
                FilingGroupOut(
                    anchor_id=anchor,
                    anchor_path=paths.get(anchor, "") if anchor is not None else "",
                    new=g.get("new", []),
                    reason=g.get("reason", ""),
                    documents=documents,
                )
            )
    return FilingProposalOut(
        id=proposal.pk,
        state=proposal.state,
        error=proposal.error,
        note=result.get("note", ""),
        named_by=result.get("named_by", ""),
        understood=result.get("understood", []),
        options=_options_out(filing.Options.from_store(proposal.options)),
        groups=groups,
        unassigned=out(result.get("unassigned", [])),
    )


def _options_out(options: filing.Options) -> FilingOptionsOut:
    return FilingOptionsOut(
        instructions=options.instructions, year_folders=options.year_folders, new_folders=options.new_folders
    )


@router.get("/filing/preferences", response=FilingOptionsOut)
def filing_preferences(request: HttpRequest) -> FilingOptionsOut:
    """The instructions and switches saved as the default for suggestions."""
    return _options_out(filing.load_preferences())


@router.put("/filing/preferences", response=FilingOptionsOut)
def save_filing_preferences(request: HttpRequest, data: FilingOptionsOut) -> FilingOptionsOut:
    """Applied to the suggestions for new documents, and the default for requested ones."""
    options = filing.Options(data.instructions, data.year_folders, data.new_folders)
    filing.save_preferences(options)
    audit("filing.preferences", request=request)
    return _options_out(options)


@router.post("/filing/suggestions", response=FilingProposalOut)
def suggest_filing(request: HttpRequest, data: FilingSuggestIn) -> FilingProposalOut:
    """Start grouping the selected documents into subfolders; poll the result."""
    ids = [str(i) for i in data.ids[: filing.MAX_DOCUMENTS]]
    if not ids:
        raise HttpError(400, "Select documents first")
    options = filing.Options(data.instructions, data.year_folders, data.new_folders)
    if data.remember:
        filing.save_preferences(options)
    proposal = FilingProposal.objects.create(documents=ids, options=options.to_store())
    queue.enqueue(Job.Kind.SUGGEST_FILING, payload={"proposal": proposal.pk}, priority=10)
    return _proposal_out(proposal)


@router.get("/filing/suggestions/{proposal_id}", response=FilingProposalOut)
def get_filing_suggestion(request: HttpRequest, proposal_id: int) -> FilingProposalOut:
    proposal = FilingProposal.objects.filter(pk=proposal_id).first()
    if proposal is None:
        raise HttpError(404, "Not found")
    return _proposal_out(proposal)


@router.post("/filing/apply", response=FilingApplyOut)
def apply_filing(request: HttpRequest, data: FilingApplyIn) -> dict[str, int]:
    moves = [filing.Move([str(i) for i in m.ids], m.anchor_id, m.new) for m in data.moves[:200]]
    try:
        moved, created = filing.apply(moves)
    except filing.ApplyError as exc:
        raise HttpError(400, str(exc)) from exc
    audit("filing.applied", request=request, count=moved, folders_created=created)
    return {"moved": moved, "created": created}


# --- Filing suggestions for new documents (the inbox) -----------------------------


class InboxFilingDocOut(FilingDocOut):
    reason: str  # why it belongs there; may quote titles


class InboxFilingGroupOut(Schema):
    anchor_id: int | None  # deepest existing folder of the target; null = top level
    anchor_path: str
    new: list[str]  # folders approving creates below the anchor
    reasons: list[str]
    named_by: str  # "ai" when the AI model chose the target of any of its documents
    documents: list[InboxFilingDocOut]


class InboxFilingOut(Schema):
    enabled: bool
    planning: bool  # a plan is queued or running
    waiting: int  # documents in the inbox without a suggestion yet (some may still be processed)
    groups: list[InboxFilingGroupOut]


class InboxFilingTargetIn(Schema):
    anchor_id: int | None = None
    new: list[str] = []


class InboxFilingDecideIn(Schema):
    ids: list[UUID]
    action: Literal["accept", "dismiss", "reopen"]  # reopen: offer it again, after an undo
    target: InboxFilingTargetIn | None = None  # accept: somewhere else than suggested
    status: Literal["done", "todo"] | None = None  # accept: also mark them, which empties the inbox


class InboxFilingDecideOut(Schema):
    moved: int
    created: int
    dismissed: int


class InboxFilingSettingsIn(Schema):
    enabled: bool


@router.get("/filing/inbox", response=InboxFilingOut)
def inbox_filing_overview(request: HttpRequest) -> InboxFilingOut:
    """Open suggestions for documents in the inbox, by target: one folder, all its documents."""
    suggestions = (
        FilingSuggestion.objects.filter(
            state=FilingSuggestion.State.PENDING,
            document__deleted_at__isnull=True,
            document__status=Document.Status.NEW,
        )
        .select_related("document", "document__correspondent", "document__document_type")
        .order_by("document__document_date", "document__uploaded_at")
    )
    folders = inbox_filing.Folders()
    groups: dict[tuple[int | None, tuple[str, ...]], InboxFilingGroupOut] = {}
    for s in suggestions:
        d = s.document
        anchor, new = folders.current(s.anchor_id, s.new)
        key = (anchor, tuple(n.casefold() for n in new))
        group = groups.setdefault(
            key,
            InboxFilingGroupOut(
                anchor_id=anchor,
                anchor_path=folders.path(anchor),
                new=new,
                reasons=[],
                named_by="rules",
                documents=[],
            ),
        )
        why = inbox_filing.reason(s, d)
        if why and why not in group.reasons:
            group.reasons.append(why)
        if s.named_by == "ai":
            group.named_by = "ai"
        group.documents.append(
            InboxFilingDocOut(
                reason=why,
                id=d.uuid,
                title=crypto_fields.get_title(d) or "Processing…",
                document_date=d.document_date,
                correspondent=d.correspondent.name if d.correspondent else None,
                document_type=d.document_type.name if d.document_type else None,
                folder_path=folders.path(d.folder_id),
            )
        )
    waiting = (
        Document.objects.filter(
            deleted_at__isnull=True, status=Document.Status.NEW, filing_suggestion__isnull=True
        )
        .exclude(processing_state=Document.State.FAILED)  # planned once it is processed after all
        .count()
    )
    return InboxFilingOut(
        enabled=inbox_filing.enabled(),
        planning=inbox_filing.planning(),
        waiting=waiting,
        groups=sorted(
            groups.values(), key=lambda g: (g.anchor_path.casefold(), [n.casefold() for n in g.new])
        ),
    )


@router.post("/filing/inbox/decide", response=InboxFilingDecideOut)
def inbox_filing_decide(request: HttpRequest, data: InboxFilingDecideIn) -> dict[str, int]:
    """Approve suggestions (the documents move, folders are created) or dismiss them."""
    ids = [str(i) for i in data.ids[: filing.MAX_DOCUMENTS]]
    if data.action == "dismiss":
        n = inbox_filing.dismiss(ids)
        audit("filing.inbox_dismissed", request=request, count=n)
        return {"moved": 0, "created": 0, "dismissed": n}
    if data.action == "reopen":
        audit("filing.inbox_reopened", request=request, count=inbox_filing.reopen(ids))
        return {"moved": 0, "created": 0, "dismissed": 0}
    target = (data.target.anchor_id, data.target.new) if data.target else None
    try:
        moved, created = inbox_filing.accept(ids, target, status=data.status)
    except filing.ApplyError as exc:
        raise HttpError(400, str(exc)) from exc
    audit("filing.inbox_accepted", request=request, count=moved, folders_created=created)
    return {"moved": moved, "created": created, "dismissed": 0}


@router.post("/filing/inbox/plan", response=InboxFilingOut)
def inbox_filing_plan(request: HttpRequest) -> InboxFilingOut:
    """Plan the documents in the inbox that have no suggestion yet (e.g. from before it was on)."""
    if inbox_filing.enabled():
        inbox_filing.schedule()
    return inbox_filing_overview(request)


@router.put("/filing/inbox/settings", response=InboxFilingOut)
def inbox_filing_settings(request: HttpRequest, data: InboxFilingSettingsIn) -> InboxFilingOut:
    inbox_filing.set_enabled(data.enabled)
    audit("filing.inbox_settings", request=request, enabled=data.enabled)
    return inbox_filing_overview(request)


# --- Document types ---------------------------------------------------------------


@router.get("/document-types", response=list[TypeOut])
def list_types(request: HttpRequest) -> list[TypeOut]:
    qs = DocumentType.objects.annotate(n=Count("document", filter=Q(document__deleted_at__isnull=True)))
    return [TypeOut(id=t.pk, name=t.name, slug=t.slug, document_count=t.n) for t in qs]


@router.post("/document-types", response=TypeOut)
def create_type(request: HttpRequest, data: NamedIn) -> TypeOut:
    name = _clean_name(data.name)
    try:
        t = DocumentType.objects.create(name=name, slug=_unique_slug(DocumentType, name))
    except IntegrityError as exc:
        raise HttpError(400, "A document type with this name exists") from exc
    return TypeOut(id=t.pk, name=t.name, slug=t.slug, document_count=0)


@router.patch("/document-types/{type_id}", response=TypeOut)
def update_type(request: HttpRequest, type_id: int, data: NamedIn) -> TypeOut:
    t = DocumentType.objects.filter(pk=type_id).first()
    if t is None:
        raise HttpError(404, "Not found")
    t.name = _clean_name(data.name)
    try:
        t.save()
    except IntegrityError as exc:
        raise HttpError(400, "A document type with this name exists") from exc
    return TypeOut(id=t.pk, name=t.name, slug=t.slug, document_count=t.document_set.count())


@router.delete("/document-types/{type_id}")
def delete_type(request: HttpRequest, type_id: int) -> dict[str, bool]:
    deleted, _ = DocumentType.objects.filter(pk=type_id).delete()
    if not deleted:
        raise HttpError(404, "Not found")
    return {"ok": True}


# --- Tags -----------------------------------------------------------------------


def _tag_out(t: Tag, n: int | None = None) -> TagOut:
    return TagOut(
        id=t.pk,
        name=t.name,
        color=t.color,
        is_suggested=t.is_suggested,
        aliases=sorted(a.alias for a in t.aliases.all()),
        document_count=n if n is not None else t.documents.filter(deleted_at__isnull=True).count(),
    )


@router.get("/tags", response=list[TagOut])
def list_tags(request: HttpRequest) -> list[TagOut]:
    qs = Tag.objects.prefetch_related("aliases").annotate(n=Count("documents", filter=ACTIVE, distinct=True))
    return [_tag_out(t, t.n) for t in qs]


@router.post("/tags", response=TagOut)
def create_tag(request: HttpRequest, data: NamedIn) -> TagOut:
    name = _clean_name(data.name)
    if Tag.objects.filter(name__iexact=name).exists() or TagAlias.objects.filter(alias__iexact=name).exists():
        raise HttpError(400, "This tag (or an alias of it) already exists")
    t = Tag.objects.create(name=name, color=data.color or "slate")
    return _tag_out(t, 0)


@router.patch("/tags/{tag_id}", response=TagOut)
def update_tag(request: HttpRequest, tag_id: int, data: TagPatch) -> TagOut:
    t = Tag.objects.filter(pk=tag_id).first()
    if t is None:
        raise HttpError(404, "Not found")
    with transaction.atomic():
        if data.name is not None:
            new = _clean_name(data.name)
            if new.lower() != t.name.lower():
                if Tag.objects.filter(name__iexact=new).exclude(pk=t.pk).exists():
                    raise HttpError(400, "Another tag has this name — merge them instead")
                TagAlias.objects.filter(alias__iexact=new).delete()
                # keep the old name as alias so future matches land on this tag
                if not TagAlias.objects.filter(alias__iexact=t.name).exists():
                    TagAlias.objects.create(tag=t, alias=t.name)
            t.name = new
        if data.color:
            t.color = data.color[:20]
        if data.confirm:
            t.is_suggested = False
        t.save()
        if data.aliases is not None:
            TagAlias.objects.filter(tag=t).delete()
            for alias in {normalize_label(a) for a in data.aliases if normalize_label(a)}:
                if alias.lower() == t.name.lower():
                    continue
                if Tag.objects.filter(name__iexact=alias).exists():
                    raise HttpError(400, f"'{alias}' is already a tag — merge it instead")
                TagAlias.objects.filter(alias__iexact=alias).delete()
                TagAlias.objects.create(tag=t, alias=alias)
    return _tag_out(t)


@router.post("/tags/{tag_id}/merge", response=TagOut)
def merge_tag(request: HttpRequest, tag_id: int, data: MergeIn) -> TagOut:
    source = Tag.objects.filter(pk=tag_id).first()
    target = Tag.objects.filter(pk=data.target_id).first()
    if source is None or target is None:
        raise HttpError(404, "Not found")
    merge_tags(source, target)
    target.is_suggested = False
    target.save(update_fields=["is_suggested"])
    audit("tag.merged", request=request, target=target.name, source=source.name)
    return _tag_out(target)


@router.delete("/tags/{tag_id}")
def delete_tag(request: HttpRequest, tag_id: int) -> dict[str, bool]:
    t = Tag.objects.filter(pk=tag_id).first()
    if t is None:
        raise HttpError(404, "Not found")
    names = [t.name, *(a.alias for a in t.aliases.all())]
    # Remember deleted names so the built-in keyword tagging does not recreate them.
    row, _ = SystemState.objects.get_or_create(key=DISMISSED_TAGS_KEY, defaults={"value": {"names": []}})
    row.value = {"names": sorted(set(row.value.get("names", [])) | set(names))}
    row.save()
    t.delete()
    audit("tag.deleted", request=request, target=names[0])
    return {"ok": True}


# --- Correspondents ---------------------------------------------------------------


@router.get("/correspondents", response=list[CorrespondentOut])
def list_correspondents(request: HttpRequest) -> list[CorrespondentOut]:
    qs = Correspondent.objects.annotate(
        n=Count("document", filter=Q(document__deleted_at__isnull=True))
    ).order_by(Lower("name"))
    return [CorrespondentOut(id=c.pk, name=c.name, aliases=c.aliases, document_count=c.n) for c in qs]


@router.post("/correspondents", response=CorrespondentOut)
def create_correspondent(request: HttpRequest, data: NamedIn) -> CorrespondentOut:
    name = _clean_name(data.name, 150)
    try:
        c = Correspondent.objects.create(name=name)
    except IntegrityError as exc:
        raise HttpError(400, "This correspondent exists") from exc
    return CorrespondentOut(id=c.pk, name=c.name, aliases=[], document_count=0)


@router.get("/correspondents/duplicates", response=list[DuplicateSenderOut])
def duplicate_correspondents(request: HttpRequest) -> list[DuplicateSenderOut]:
    """Senders that look like another spelling of one that is known by a fuller name."""
    return [
        DuplicateSenderOut(
            id=c.pk, name=c.name, document_count=c.document_set.count(), target_id=keep.pk, target=keep.name
        )
        for c, keep in senders.duplicates()
    ]


@router.patch("/correspondents/{corr_id}", response=CorrespondentOut)
def update_correspondent(request: HttpRequest, corr_id: int, data: CorrespondentPatch) -> CorrespondentOut:
    c = Correspondent.objects.filter(pk=corr_id).first()
    if c is None:
        raise HttpError(404, "Not found")
    if data.name is not None:
        new = _clean_name(data.name, 150)
        if new != c.name and c.name not in c.aliases:
            c.aliases = [*c.aliases, c.name]
        c.name = new
    if data.aliases is not None:
        c.aliases = sorted({normalize_label(a)[:150] for a in data.aliases if normalize_label(a)} - {c.name})
    try:
        c.save()
    except IntegrityError as exc:
        raise HttpError(400, "Another correspondent has this name — merge them instead") from exc
    return CorrespondentOut(id=c.pk, name=c.name, aliases=c.aliases, document_count=c.document_set.count())


@router.post("/correspondents/{corr_id}/merge", response=CorrespondentOut)
def merge_correspondent(request: HttpRequest, corr_id: int, data: MergeIn) -> CorrespondentOut:
    source = Correspondent.objects.filter(pk=corr_id).first()
    target = Correspondent.objects.filter(pk=data.target_id).first()
    if source is None or target is None or source.pk == target.pk:
        raise HttpError(404, "Not found")
    merge_correspondents(source, target)
    return CorrespondentOut(
        id=target.pk, name=target.name, aliases=target.aliases, document_count=target.document_set.count()
    )


@router.delete("/correspondents/{corr_id}")
def delete_correspondent(request: HttpRequest, corr_id: int) -> dict[str, bool]:
    deleted, _ = Correspondent.objects.filter(pk=corr_id).delete()
    if not deleted:
        raise HttpError(404, "Not found")
    return {"ok": True}


# --- Match rules ------------------------------------------------------------------------


def _rule_out(r: MatchRule) -> RuleOut:
    return RuleOut(
        id=r.pk,
        phrase=r.phrase,
        correspondent=r.correspondent.name if r.correspondent else None,
        document_type=r.document_type.name if r.document_type else None,
        tags=[t.name for t in r.tags.all()],
    )


@router.get("/rules", response=list[RuleOut])
def list_rules(request: HttpRequest) -> list[RuleOut]:
    return [
        _rule_out(r)
        for r in MatchRule.objects.select_related("correspondent", "document_type").prefetch_related("tags")
    ]


@router.post("/rules", response=RuleOut)
def create_rule(request: HttpRequest, data: RuleIn) -> RuleOut:
    phrase = normalize_label(data.phrase)[:200]
    if len(phrase) < 3:
        raise HttpError(400, "The phrase must have at least 3 characters")
    if not (data.correspondent_id or data.document_type_id or data.tag_ids):
        raise HttpError(400, "A rule must set a correspondent, a type or tags")
    r = MatchRule.objects.create(
        phrase=phrase, correspondent_id=data.correspondent_id, document_type_id=data.document_type_id
    )
    r.tags.set(Tag.objects.filter(pk__in=data.tag_ids))
    return _rule_out(r)


@router.delete("/rules/{rule_id}")
def delete_rule(request: HttpRequest, rule_id: int) -> dict[str, bool]:
    deleted, _ = MatchRule.objects.filter(pk=rule_id).delete()
    if not deleted:
        raise HttpError(404, "Not found")
    return {"ok": True}
