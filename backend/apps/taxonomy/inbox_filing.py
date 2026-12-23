"""Filing suggestions for new documents: where each one should go, for the user to approve.

When a document in the inbox has been processed, a plan job works out its folder. Nothing
moves until the user approves (`accept`); filing it elsewhere by hand overrules the plan.

The difficulty is consistency: documents arriving together often belong together, but a
plan made for one document alone knows nothing of the folder just proposed for the next.
So:

1. **Batches are planned together.** The plan waits while documents uploaded close to the
   waiting ones (`BATCH_WINDOW`) are still being processed, up to `MAX_WAIT`. Then all of
   them are grouped at once, as the filing suggestions in `apps.taxonomy.filing` do: the
   same sender and type, similar titles.
2. **Open suggestions count as folders.** Every suggestion not yet decided is laid over the
   folder tree: the folders it would create become *proposed* folders, and its documents
   describe the folder they are going to. A later document matches them like real ones,
   and the AI model sees them marked as proposed, so it joins "Versicherungen/Kfz" instead
   of inventing "Autoversicherung". Groups planned in one run see each other the same way.
3. **Second chances.** A document nothing fitted is planned again with the next new
   documents: two of a kind may then make a folder together.

Where a document goes, strongest first:

- the user's saved filing instructions;
- **how the user filed such documents before** (`_precedent`): the folder that holds
  documents of the same sender with nearly the same title. Decided per document, so the car
  and the household invoice of one insurer part ways;
- otherwise the AI model, asked one short question per document (few alike ones together)
  with the folders to choose from as a closed list (`ai.choose_folder`), then for a new
  folder's name when none fits. Each answer is laid over the tree before the next question,
  so the second document of a kind sees the folder proposed for the first;
- without a model, the rules of the filing suggestions.

An unreachable model is waited for (`MODEL_WAIT`) before the rules decide. Year folders follow
the target's habit. The base rule of the filing suggestions holds: a document the user put
into a folder only goes deeper below it; one without a folder, or with only the folder a
scanner puts everything into, may go anywhere.
"""

from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db import connection, transaction
from django.utils import timezone

from apps.analysis import ai
from apps.crypto.aead import decrypt_text, encrypt_text
from apps.documents import alterations, crypto_fields
from apps.documents.models import Document, Source
from apps.processing import queue
from apps.processing.models import Job, SystemState
from apps.processing.preferences import get_ai_model
from apps.taxonomy import filing
from apps.taxonomy.filing import Doc, Group, Tree
from apps.taxonomy.models import FilingSuggestion, Folder
from apps.taxonomy.services import MAX_FOLDER_DEPTH, fold, folder_paths

logger = logging.getLogger(__name__)

ENABLED_KEY = "inbox_filing"
BATCH_WINDOW = timedelta(minutes=10)  # documents uploaded this close together are planned together
MAX_WAIT = timedelta(minutes=20)  # ... but a plan waits no longer than this for the rest of a batch
WAIT_SECONDS = 30
MODEL_WAIT = timedelta(hours=2)  # how long a plan waits for an AI model that cannot be reached
MODEL_RETRY_SECONDS = 300
PRECEDENT = 0.9  # from this likeness (`_likeness`) on, a filed document decides without the model
PRECEDENT_SHARE = 0.7  # ... if no other folder holds one about as like it
ALIKE = 0.8  # titles of one sender and type this alike are one question to the model
# Folder names that say nothing about what belongs in them. While nothing lies in such a folder,
# the model is not offered it: it would put everything there that fits nowhere else.
CATCH_ALL = {
    "private",
    "privat",
    "personal",
    "persoenlich",
    "allgemein",
    "allgemeines",
    "general",
    "sonstiges",
    "diverses",
    "verschiedenes",
    "misc",
    "miscellaneous",
    "other",
    "scans",
    "scan",
    "inbox",
    "eingang",
    "dokumente",
    "documents",
}
SALUTATION = re.compile(r"^\s*(?:Sehr geehrte|Guten Tag|Liebe[rs]? |Hallo |Dear )", re.M)
MAX_NEW = 2  # new folders a path may add below an existing one
MAX_PLAN = 50  # documents planned in one run; the rest in the next
MAX_LONELY = 20  # documents nothing fitted before that are tried again
LOCK = 0x646F_636E  # advisory lock: one plan at a time, also across workers
Suggestion = FilingSuggestion.State


# --- Switch ----------------------------------------------------------------------------------


def enabled() -> bool:
    value = SystemState.objects.filter(key=ENABLED_KEY).values_list("value", flat=True).first()
    return not isinstance(value, dict) or value.get("enabled") is not False


def set_enabled(on: bool) -> None:
    SystemState.objects.update_or_create(key=ENABLED_KEY, defaults={"value": {"enabled": on}})
    if on:
        schedule()


# --- Asking for a plan -------------------------------------------------------------------------


def request(document_id: int) -> None:
    """A document finished processing: plan its filing once the rest of its batch is processed."""
    status = Document.objects.filter(pk=document_id).values_list("status", flat=True).first()
    if status != Document.Status.NEW or not enabled():
        return
    # Reprocessed: its title or sender may have changed. A decision of the user stays.
    FilingSuggestion.objects.filter(
        document_id=document_id, state__in=[Suggestion.PENDING, Suggestion.NONE]
    ).delete()
    if not FilingSuggestion.objects.filter(document_id=document_id).exists():
        schedule()


def schedule(since: str | None = None, delay: int = 0) -> None:
    """Queue a plan unless one is waiting already (a running one may have read its documents)."""
    if Job.objects.filter(kind=Job.Kind.PLAN_FILING, state=Job.State.QUEUED).exists():
        return
    queue.enqueue(
        Job.Kind.PLAN_FILING,
        payload={"since": since or timezone.now().isoformat()},
        delay=delay,
        priority=5,
    )


def planning() -> bool:
    return Job.objects.filter(
        kind=Job.Kind.PLAN_FILING, state__in=[Job.State.QUEUED, Job.State.RUNNING]
    ).exists()


def _awaiting() -> list[Document]:
    return list(
        Document.objects.filter(
            deleted_at__isnull=True,
            status=Document.Status.NEW,
            processing_state=Document.State.DONE,
            filing_suggestion__isnull=True,
        ).order_by("uploaded_at")[:MAX_PLAN]
    )


def _batch_still_processing(docs: list[Document]) -> bool:
    low = min(d.uploaded_at for d in docs) - BATCH_WINDOW
    high = max(d.uploaded_at for d in docs) + BATCH_WINDOW
    return Document.objects.filter(
        deleted_at__isnull=True,
        processing_state__in=[Document.State.PENDING, Document.State.RUNNING],
        uploaded_at__range=(low, high),
    ).exists()


@contextmanager
def _lock() -> Iterator[bool]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [LOCK])
        got = bool(cursor.fetchone()[0])
    try:
        yield got
    finally:
        if got:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [LOCK])


def run(payload: dict[str, object]) -> None:
    """The plan job: wait for the batch, then plan every document that waits."""
    raw = payload.get("since")
    since = datetime.fromisoformat(raw) if isinstance(raw, str) else timezone.now()
    if not enabled():
        return
    with _lock() as got:
        if not got:
            schedule(since.isoformat(), WAIT_SECONDS)
            return
        fresh = _awaiting()
        if not fresh:
            return
        if timezone.now() - since < MAX_WAIT and _batch_still_processing(fresh):
            logger.debug("filing plan waits for its batch", extra={"documents": len(fresh)})
            schedule(since.isoformat(), WAIT_SECONDS)
            return
        try:
            plan(fresh, wait_for_model=timezone.now() - since < MODEL_WAIT)
        except (ai.ModelUnavailable, ai.ModelCrashed) as exc:
            logger.warning("filing waits for the AI model", extra={"error": str(exc)[:300]})
            schedule(since.isoformat(), MODEL_RETRY_SECONDS)
            return
    if len(fresh) >= MAX_PLAN:
        schedule()


# --- Planning ----------------------------------------------------------------------------------


@dataclass
class Planned:
    anchor_id: int | None  # deepest existing folder
    new: list[str]  # folders to create below it
    reason: str
    named_by: str


def plan(fresh: list[Document], *, wait_for_model: bool = False) -> dict[int, Planned | None]:
    """Plan `fresh` documents, together with earlier ones nothing fitted; store and return the plans.

    `wait_for_model`: raise when the AI model cannot be reached instead of letting the rules decide.
    """
    lonely = Document.objects.filter(
        deleted_at__isnull=True, status=Document.Status.NEW, filing_suggestion__state=Suggestion.NONE
    ).order_by("-uploaded_at")[:MAX_LONELY]
    documents = {d.pk: d for d in [*fresh, *lonely]}
    docs = filing._load_docs([str(d.uuid) for d in documents.values()])
    pending = list(
        FilingSuggestion.objects.filter(state=Suggestion.PENDING, document__deleted_at__isnull=True)
        .exclude(document_id__in=list(documents))
        .select_related("document")
    )
    # Documents with an open suggestion lie where it sends them, not where they are now.
    tree = Tree(exclude={*documents, *(s.document_id for s in pending)})
    pending_docs = {d.pk: d for d in filing._load_docs([str(s.document.uuid) for s in pending])}
    for s in pending:
        if (doc := pending_docs.get(s.document_id)) is not None:
            _overlay(tree, s.anchor_id, s.new, [doc])

    options = filing.load_preferences()
    model = get_ai_model() if ai.configured() else ""
    wishes = ai.FilingWishes([], None)
    if options.instructions and model:
        try:
            wishes = ai.read_filing_wishes(model, options.instructions)
        except (ai.ModelUnavailable, ai.ModelFailed, ai.ModelCrashed) as exc:
            if wait_for_model and not isinstance(exc, ai.ModelFailed):
                raise
            logger.warning("the AI model could not read the filing instructions", extra={"error": str(exc)})

    plans: dict[int, Planned | None] = {d.pk: None for d in docs}
    by_base: dict[int | None, list[Doc]] = defaultdict(list)
    for d in docs:
        if d.title:
            by_base[_base(documents[d.pk])].append(d)
    for base, members in by_base.items():
        for g in _plan_base(members, tree, base, options, model, wishes, wait_for_model):
            anchor, new = tree.real(g.anchor_id, g.new)
            joins = g.anchor_id is not None and g.anchor_id in tree.proposed
            reason = g.reason + (" — joins a folder proposed for other new documents" if joins else "")
            for d in g.docs:
                if d.folder_id != anchor or new:
                    plans[d.pk] = Planned(anchor, new, reason, "ai" if g.by_model else "rules")
            # What this base was given, the next one sees.
            _overlay(tree, anchor, new, g.docs)
    _store(documents, plans)
    logger.info(
        "filing planned",
        extra={"documents": len(plans), "suggested": sum(p is not None for p in plans.values())},
    )
    return plans


def _base(document: Document) -> int | None:
    """Below which folder a document must stay: the one the user chose, not the scanner's."""
    return document.folder_id if document.source_of("folder") == Source.USER else None


def _overlay(tree: Tree, anchor: int | None, new: list[str], docs: list[Doc]) -> None:
    if anchor is not None and anchor not in tree.folders:
        return
    pk = anchor
    for name in new:
        pk = tree.propose(pk, name)
    if pk is not None:
        for d in docs:
            tree.describe(pk, d)


def _plan_base(
    members: list[Doc],
    tree: Tree,
    base: int | None,
    options: filing.Options,
    model: str,
    wishes: ai.FilingWishes,
    wait_for_model: bool,
) -> list[Group]:
    hits: Counter[int] = Counter()
    unassigned: list[Doc] = []
    groups, members = filing._apply_wishes(wishes.rules, members, tree, base, options, hits, unassigned)
    rest: list[Doc] = []
    for d in members:
        known = _precedent(d, tree, base)
        if known is None:
            rest.append(d)
        else:
            groups.append(Group([d], known[1], anchor_id=known[0], matched=True))
    if model and rest:
        chosen, rest = _ask_model(model, _alike(rest), tree, base, options, wishes.style, wait_for_model)
        groups.extend(chosen)
    by_rules = filing.group_documents(rest)
    for g in by_rules:
        filing.place(g, tree, base)
    filing._name_with_rules(by_rules, tree, base, options)
    placed: list[Group] = []
    for g in filing._merge_same_target([*groups, *(g for g in by_rules if g.matched or g.new)]):
        # A new folder for one document only when the model chose it from the whole tree.
        if g.new and len(g.docs) < filing.MIN_NEW_FOLDER and not (g.wished or g.by_model):
            continue
        placed.extend(filing.split_years(g, tree, options))
    return placed


# --- How the user filed such documents before


def _same_word(a: str, b: str) -> float:
    """1 when equal; one inside the other counts by how much of it that is: "versicherung" says
    little about "hausratversicherung". Not merely alike words: "Grundsteuerbescheid" and
    "Hundesteuerbescheid" differ in the letters that matter."""
    if a == b:
        return 1.0
    short, long = sorted((a, b), key=len)
    return len(short) / len(long) if len(short) >= 5 and short in long else 0.0


def _title_likeness(a: set[str], b: set[str]) -> float:
    """Share of the title words two titles have in common, 0 to 1."""
    if not a or not b:
        return 0.0
    shared = sum(max(_same_word(x, y) for y in b) for x in a)
    return min(1.0, 2 * shared / (len(a) + len(b)))


def _likeness(d: Doc, f: filing.Filed) -> float:
    same_sender = 0.45 if d.corr_id and d.corr_id == f.corr_id else 0.0
    same_type = 0.15 if d.type_id and d.type_id == f.type_id else 0.0
    return same_sender + same_type + 0.4 * _title_likeness(set(d.words), f.words)


def _precedent(d: Doc, tree: Tree, base: int | None) -> tuple[int, str] | None:
    """(folder, reason) when documents just like this one lie in one folder below `base`."""
    closest: dict[int, tuple[float, str]] = {}  # per folder: one exact match beats many similar ones
    for f in tree.filed:
        likeness = _likeness(d, f)
        if likeness < 0.5:
            continue
        pk: int | None = f.folder_id
        while pk is not None and pk in tree.folders and filing.YEAR.match(tree.folders[pk].name):
            pk = tree.folders[pk].parent_id
        if pk is None or pk == base or not _is_below(tree, pk, base):
            continue
        if likeness > closest.get(pk, (0.0, ""))[0]:
            closest[pk] = (likeness, f.title)
    if not closest:
        return None
    best = max(closest, key=lambda pk: closest[pk][0])
    likeness, title = closest[best]
    weight = {pk: value**12 for pk, (value, _) in closest.items()}  # 0.9 counts a third of 1.0
    if likeness < PRECEDENT or weight[best] < PRECEDENT_SHARE * sum(weight.values()):
        return None
    return best, f"like “{title}”"


def _is_below(tree: Tree, pk: int | None, base: int | None) -> bool:
    if base is None:
        return True
    while pk is not None and pk in tree.folders:
        pk = tree.folders[pk].parent_id
        if pk == base:
            return True
    return False


# --- Asking the model


def _alike(docs: list[Doc]) -> list[Group]:
    """Documents that are one question: sender and type are the same, the titles alike."""
    groups: list[Group] = []
    for d in docs:
        for g in groups:
            first = g.docs[0]
            if (d.corr_id, d.type_id) == (first.corr_id, first.type_id) and _title_likeness(
                set(d.words), set(first.words)
            ) >= ALIKE:
                g.docs.append(d)
                break
        else:
            groups.append(Group([d], ""))
    return groups


def _ask_model(
    model: str,
    groups: list[Group],
    tree: Tree,
    base: int | None,
    options: filing.Options,
    style: str | None,
    wait_for_model: bool,
) -> tuple[list[Group], list[Doc]]:
    """(groups the model found a folder for, documents left to the rules)."""
    chosen: list[Group] = []
    rest: list[Doc] = []
    below = _path(tree, base, None)
    for number, g in enumerate(groups):
        first = g.docs[0]
        document = ai.NewDocument(
            titles=[d.title for d in g.docs],
            sender=first.corr_name,
            doc_type=first.type_name,
            text=_text(first),
        )
        folders = _listing(tree, base, g)
        try:
            path, about = ai.choose_folder(
                model,
                folders=[f for f in folders if f.examples or not _is_catch_all(f.path)],
                document=document,
                below=below,
                allow_new=options.new_folders,
            )
            inside = path if options.new_folders and _only_holds_folders(tree, base, path) else None
            if path == ai.NEW_FOLDER or inside:
                named = ai.name_new_folder(
                    model, folders=folders, document=document, below=below, inside=inside, style=style
                )
                path = named or inside or ai.NO_FOLDER
        except ai.ModelFailed as exc:
            logger.warning("AI filing failed for a document; the rules decide", extra={"error": str(exc)})
            rest.extend(g.docs)
            continue
        except (ai.ModelUnavailable, ai.ModelCrashed) as exc:
            if wait_for_model:
                raise
            logger.warning("AI filing is not possible; the rules decide", extra={"error": str(exc)})
            rest.extend(d for left in groups[number:] for d in left.docs)
            break
        target = None
        if path != ai.NO_FOLDER:
            target = resolve(path, tree, base, allow_new=options.new_folders)
        if target is None:
            rest.extend(g.docs)
            continue
        g.anchor_id, g.new = target
        g.matched, g.by_model = not g.new, True
        g.reason = about or "chosen by the AI model"
        chosen.append(g)
        # The next question sees the folder this one makes.
        parent = g.anchor_id
        for name in g.new:
            parent = tree.propose(parent, name)
        if parent is not None and g.new:
            tree._example(parent, first.title)
    return chosen, rest


def _is_catch_all(path: str) -> bool:
    return fold(path.rsplit("/", 1)[-1]) in CATCH_ALL


def _only_holds_folders(tree: Tree, base: int | None, path: str) -> bool:
    """A folder the user keeps free of loose documents ("Versicherungen" with one folder per policy)."""
    target = resolve(path, tree, base, allow_new=False)
    if target is None or target[0] is None:
        return False
    return bool(tree.subfolders(target[0])) and not tree.profiles[target[0]].examples


def _text(d: Doc) -> str:
    document = Document.objects.filter(pk=d.pk).first()
    text = crypto_fields.get_content(document) if document else ""
    # The model reads only a few lines: they start at the subject, not at the letterhead.
    if salutation := SALUTATION.search(text):
        text = text[max(0, salutation.start() - 120) :]
    return text


def _path(tree: Tree, pk: int | None, base: int | None) -> str:
    """ "Privat/Versicherungen": the names from below `base` down to `pk`."""
    names = []
    while pk is not None and pk != base:
        names.append(tree.folders[pk].name)
        pk = tree.folders[pk].parent_id
    return "/".join(reversed(names))


def _listing(tree: Tree, base: int | None, group: Group) -> list[ai.TreeFolder]:
    """The folders below `base` the model may choose from; the likeliest when there are many."""
    below: list[int] = []
    level: list[int | None] = [base]
    while level:  # year folders are the year rule's business, and so is what lies in them
        found = [
            c for p in level for c in tree.children.get(p, []) if not filing.YEAR.match(tree.folders[c].name)
        ]
        below.extend(found)
        level = list(found)
    if len(below) > ai.MAX_PLACE_FOLDERS:
        likely = sorted(below, key=lambda pk: -filing._score(group, tree.profiles[pk])[0])[
            : ai.MAX_PLACE_FOLDERS // 2
        ]
        keep = set(tree.children.get(base, []))
        for pk in likely:
            up: int | None = pk
            while up is not None and up != base:
                keep.add(up)
                up = tree.folders[up].parent_id
        below = [pk for pk in below if pk in keep][: ai.MAX_PLACE_FOLDERS]
    out = [
        ai.TreeFolder(
            path=_path(tree, pk, base),
            count=tree.profiles[pk].total,
            examples=list(tree.profiles[pk].examples),
            proposed=pk in tree.proposed,
        )
        for pk in below
    ]
    return sorted(out, key=lambda f: f.path.casefold())


def _child(tree: Tree, parent: int | None, name: str) -> int | None:
    folded = fold(name)
    return next(
        (pk for pk in tree.children.get(parent, []) if fold(tree.folders[pk].name) == folded),
        None,
    )


def resolve(
    path: str, tree: Tree, base: int | None, *, allow_new: bool = True
) -> tuple[int | None, list[str]] | None:
    """(anchor, new folders) for a path the model gave, or None when it cannot be used.

    The path is read below `base`; its first name may also be a folder deeper down
    ("Versicherungen" for "Privat/Versicherungen"). Years are left to the year rule.
    """
    names = filing.clean_names(n for n in path.replace("\\", "/").split("/") if n.strip())
    while names and filing.YEAR.match(names[-1]):
        names.pop()
    if base is not None and names and fold(names[0]) == fold(tree.folders[base].name):
        names = names[1:]  # repeated the folder the documents are in
    if not names:
        return None
    anchor: int | None = base
    first = _child(tree, base, names[0])
    if first is None:
        first = filing._find_below(tree, base, names[0])
    if first is not None:
        anchor, names = first, names[1:]
        while names and (child := _child(tree, anchor, names[0])) is not None:
            anchor, names = child, names[1:]
    if len(names) > MAX_NEW or (names and not allow_new) or (anchor is None and not names):
        return None
    if any(len(n) > ai.MAX_FOLDER_NAME or filing.YEAR.match(n) for n in names):
        return None
    if tree.depth(anchor) + len(names) > MAX_FOLDER_DEPTH:
        return None
    return anchor, names


# --- Storing and reading -------------------------------------------------------------------------


def _aad(document: Document) -> bytes:
    return b"filing-reason:" + str(document.uuid).encode()


def _store(documents: dict[int, Document], plans: dict[int, Planned | None]) -> None:
    with transaction.atomic():
        decided = set(
            FilingSuggestion.objects.filter(
                document_id__in=list(plans), state__in=[Suggestion.ACCEPTED, Suggestion.DISMISSED]
            ).values_list("document_id", flat=True)
        )
        for pk, p in plans.items():
            if pk in decided:
                continue  # the user decided while the plan ran
            FilingSuggestion.objects.update_or_create(
                document_id=pk,
                defaults={
                    "state": Suggestion.PENDING if p else Suggestion.NONE,
                    "anchor_id": p.anchor_id if p else None,
                    "new": p.new if p else [],
                    "reason_enc": encrypt_text(p.reason, aad=_aad(documents[pk])) if p else None,
                    "named_by": p.named_by if p else "",
                    "created_at": timezone.now(),
                },
            )


def reason(suggestion: FilingSuggestion, document: Document) -> str:
    return decrypt_text(suggestion.reason_enc, aad=_aad(document)) if suggestion.reason_enc else ""


class Folders:
    """The folder tree as it is now, for showing and comparing targets."""

    def __init__(self) -> None:
        self.paths = folder_paths()
        self.by_name: dict[tuple[int | None, str], int] = {
            (parent, name.casefold()): pk
            for pk, name, parent in Folder.objects.values_list("pk", "name", "parent_id")
        }

    def current(self, anchor_id: int | None, new: list[str]) -> tuple[int | None, list[str]]:
        """A target once folders it would create exist (another suggestion was approved)."""
        names = list(new)
        while names and (pk := self.by_name.get((anchor_id, names[0].casefold()))) is not None:
            anchor_id, names = pk, names[1:]
        return anchor_id, names

    def path(self, anchor_id: int | None) -> str:
        return self.paths.get(anchor_id, "") if anchor_id is not None else ""


# --- The user's decision ----------------------------------------------------------------------


def accept(
    uuids: list[str], target: tuple[int | None, list[str]] | None = None, *, status: str | None = None
) -> tuple[int, int]:
    """Move documents where their suggestion says, or to `target` (anchor, new folders) instead.

    `status`: also set it, in the same step ("done" takes a document out of the inbox).
    Returns (moved, created folders). The user decides here, so any folder may be the target,
    also for a document that has no suggestion.
    """
    moved = created = 0
    with transaction.atomic():
        parents: dict[int, int | None] = dict(Folder.objects.values_list("pk", "parent_id"))
        suggestions = {
            s.document_id: s
            for s in FilingSuggestion.objects.select_for_update().filter(document__uuid__in=uuids)
        }
        for document in Document.objects.select_for_update().filter(uuid__in=uuids, deleted_at__isnull=True):
            s = suggestions.get(document.pk)
            if target is None and (s is None or s.state != Suggestion.PENDING):
                continue
            anchor, new = target or (s.anchor_id, s.new)  # type: ignore[union-attr]
            folder, made = filing.ensure_target(anchor, filing.clean_names(new), parents)
            created += made
            before = alterations.snapshot(document)
            if document.folder_id != folder.pk:
                document.folder = folder
                moved += 1
            document.set_source("folder", Source.USER)
            if status is not None:
                document.status = status
                document.set_source("status", Source.USER)
            document.save(update_fields=["folder", "status", "field_sources", "updated_at"])
            alterations.record_edit(document, before)
            if s is not None:
                s.state, s.anchor, s.new, s.decided_at = Suggestion.ACCEPTED, folder, [], timezone.now()
                s.save(update_fields=["state", "anchor", "new", "decided_at"])
    return moved, created


def dismiss(uuids: list[str]) -> int:
    return FilingSuggestion.objects.filter(
        document__uuid__in=uuids, state__in=[Suggestion.PENDING, Suggestion.NONE]
    ).update(state=Suggestion.DISMISSED, decided_at=timezone.now())


def reopen(uuids: list[str]) -> int:
    """After an undo: ask again. The folder the documents went to exists by now, so it is the target."""
    return FilingSuggestion.objects.filter(document__uuid__in=uuids, state=Suggestion.ACCEPTED).update(
        state=Suggestion.PENDING, decided_at=None
    )


def filed_by_user(document_ids: list[int], folder_id: int | None) -> None:
    """The user put documents into a folder themselves: their suggestions are settled."""
    open_ = list(
        FilingSuggestion.objects.filter(
            document_id__in=document_ids, state__in=[Suggestion.PENDING, Suggestion.NONE]
        )
    )
    if not open_:
        return
    folders = Folders()
    for s in open_:
        anchor, rest = folders.current(s.anchor_id, s.new)
        hit = s.state == Suggestion.PENDING and not rest and anchor == folder_id
        s.state = Suggestion.ACCEPTED if hit else Suggestion.DISMISSED
        s.decided_at = timezone.now()
        s.save(update_fields=["state", "decided_at"])
