"""Document processing pipeline.

Stages run in order and each is idempotent. `Document.processing_stage` is the
next stage to run, so a retry resumes where the previous attempt stopped.
Until the storage stage succeeded, the (encrypted) files live in the intake
volume; after it, the storage backend holds them and the intake is cleared.

Two jobs share the work. `intake_document` builds and checks the original
(assemble, validate) within seconds, so the document can be opened right away;
it then hands over to `process_document`, which runs everything else in one go
(enhance, text recognition, analysis, storage, index). Processing takes minutes
and is limited to the configured number of documents at a time; intake has its
own small lane, so new scans are taken in meanwhile.
"""

from __future__ import annotations

import logging
import shutil
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from apps.analysis import ai, docling_fields
from apps.analysis.analyze import analyze
from apps.crypto.aead import decrypt_file, encrypt_file
from apps.documents import crypto_fields, files
from apps.documents import pages as document_pages
from apps.documents.intake import (
    archive_aad,
    archive_intake_path_for,
    enhanced_aad,
    enhanced_intake_path_for,
    intake_aad,
    intake_path_for,
    part_aad,
    part_filename,
    parts_dir_for,
    read_manifest,
    remove_parts,
)
from apps.documents.models import Document, ProcessingEvent
from apps.mail import inbox
from apps.processing import assemble, docling_backend, pdf, queue
from apps.processing.enhance_settings import EnhanceSettings
from apps.processing.models import Job, SystemState
from apps.processing.preferences import (
    get_ai_model,
    get_ai_pages,
    get_default_ocr_backend,
    get_docling_field_detection,
    get_enhance_settings,
)
from apps.search.index import IndexInput, index_document
from apps.storage.backends import StorageAuthError, StoredObject, get_backend
from apps.taxonomy.models import DocumentType, Tag

logger = logging.getLogger(__name__)

Stage = Document.Stage
ORDER: list[str] = [
    Stage.RECEIVED,
    Stage.ASSEMBLE,
    Stage.VALIDATE,
    Stage.ENHANCE,
    Stage.OCR,
    Stage.ANALYZE,
    Stage.STORE,
    Stage.INDEX,
    Stage.DONE,
]
# Steps a reprocessing run can choose; storage and indexing always follow.
STEP_STAGES: dict[str, str] = {"enhance": Stage.ENHANCE, "ocr": Stage.OCR, "analyze": Stage.ANALYZE}
# Stages of the `intake_document` job; the rest run in `process_document`.
INTAKE_STAGES = frozenset({Stage.RECEIVED, Stage.ASSEMBLE, Stage.VALIDATE})
INTAKE_STEPS = [Stage.ASSEMBLE, Stage.VALIDATE]
PROCESSING_STAGES = [Stage.ENHANCE, Stage.OCR, Stage.ANALYZE, Stage.STORE, Stage.INDEX]
DOCUMENT_JOB_KINDS = (Job.Kind.INTAKE_DOCUMENT, Job.Kind.PROCESS_DOCUMENT)
STORAGE_STATE_KEY = "storage_status"
# What a stage is called where a person reads it, so a failure names the step they know.
STAGE_LABELS: dict[str, str] = {
    Stage.RECEIVED: "intake",
    Stage.ASSEMBLE: "building the PDF",
    Stage.VALIDATE: "checking the file",
    Stage.ENHANCE: "scan enhancement",
    Stage.OCR: "text recognition",
    Stage.ANALYZE: "analysis",
    Stage.STORE: "storing",
    Stage.INDEX: "indexing",
}


def stage_label(stage: str | None) -> str:
    return STAGE_LABELS.get(stage or "", stage or "processing")


class PermanentError(Exception):
    """Processing cannot succeed by retrying (e.g. not a valid PDF)."""


class StorageUnavailable(Exception):
    """Storage needs operator action (re-login); retry later without using attempts."""


class AnalysisModelUnavailable(Exception):
    """The AI model cannot be reached or is not installed; retry later without using attempts."""


class Stopped(RuntimeError):
    """An attempt ended for a reason already described in words a reader can act on.

    Its message is shown as it is, without an exception class in front of it.
    """


class Cancelled(Exception):
    """The user asked to stop this processing attempt."""


class LeaseLost(Exception):
    """This attempt no longer owns the job."""


@contextmanager
def workspace(document: Document) -> Iterator[Path]:
    root = settings.WORK_DIR / f"doc-{document.uuid}"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, mode=0o700)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def archive_intake_path(document: Document) -> Path:
    return archive_intake_path_for(str(document.uuid))


def _archive_aad(document: Document) -> bytes:
    return archive_aad(str(document.uuid))


def _event(document: Document, stage: str, outcome: str, started: float, message: str = "") -> None:
    ProcessingEvent.objects.create(
        document=document,
        stage=stage,
        outcome=outcome,
        message=message[:500],
        duration_ms=int((time.monotonic() - started) * 1000),
    )


def _advance(document: Document, stage: str) -> None:
    document.processing_stage = stage
    document.save(update_fields=["processing_stage", "updated_at"])


def _storage_folder(document: Document) -> str:
    year = (document.uploaded_at or timezone.now()).year
    # Independent of the filing folder, so moving a document never moves files in storage.
    return f"{year}/{document.uuid}"


def _original_local(document: Document, work: Path) -> Path:
    """Plaintext original in the workspace (from intake, or from storage on reprocessing)."""
    target = work / "original.pdf"
    if target.exists():
        return target
    intake = intake_path_for(str(document.uuid))
    if intake.exists():
        decrypt_file(intake, target, aad=intake_aad(str(document.uuid)))
    elif document.storage_original:
        _download(document, StoredObject.from_json(document.storage_original), target)
    else:
        raise PermanentError("Original file is missing")
    return target


def _archive_local(document: Document, work: Path) -> Path:
    target = work / "archive.pdf"
    if target.exists():
        return target
    intake = archive_intake_path(document)
    if intake.exists():
        decrypt_file(intake, target, aad=_archive_aad(document))
    elif document.storage_archive:
        _download(document, StoredObject.from_json(document.storage_archive), target)
    else:
        raise PermanentError("Archive file is missing")
    return target


def _enhanced_local(document: Document, work: Path) -> Path | None:
    """Plaintext enhanced version, if the enhance stage produced one."""
    target = work / "enhanced.pdf"
    if target.exists():
        return target
    intake = enhanced_intake_path_for(str(document.uuid))
    if intake.exists():
        decrypt_file(intake, target, aad=enhanced_aad(str(document.uuid)))
        return target
    return None


def _sanitized_local(document: Document, work: Path) -> Path:
    """A safe processing copy; the uploaded original is never rewritten."""
    target = work / "sanitized.pdf"
    if not target.exists():
        try:
            pdf.sanitize(_original_local(document, work), target)
        except pdf.PdfRejected as exc:
            raise PermanentError(str(exc)) from exc
    return target


def _ocr_source(document: Document, work: Path) -> Path:
    """Input for OCR / Docling: the enhanced version, else a sanitized copy."""
    return _enhanced_local(document, work) or _sanitized_local(document, work)


def planned(document: Document, stage: str) -> bool:
    """Whether this run includes `stage` (a reprocessing run may leave steps out)."""
    steps = document.processing_plan.get("steps")
    step = next((name for name, s in STEP_STAGES.items() if s == stage), None)
    return not isinstance(steps, list) or step is None or step in steps


def _ocr_input(document: Document, work: Path) -> tuple[Path, bool]:
    """The file to recognise, and whether it already carries an OCR text layer.

    When this run leaves enhancement out, the current archive (the enhanced pages
    as shown) is read again rather than the raw original.
    """
    enhanced = _enhanced_local(document, work)
    if enhanced:
        return enhanced, False
    has_archive = archive_intake_path(document).exists() or bool(document.storage_archive)
    if not planned(document, Stage.ENHANCE) and has_archive:
        current = work / "current.pdf"
        _archive_local(document, work).replace(current)
        return current, True
    return _sanitized_local(document, work), False


def _processed_local(document: Document, work: Path) -> Path:
    """The processed document as shown to the user (for later stages such as the VLM)."""
    enhanced = _enhanced_local(document, work)
    if enhanced:
        return enhanced
    if (work / "archive.pdf").exists() or archive_intake_path(document).exists() or document.storage_archive:
        return _archive_local(document, work)
    return _sanitized_local(document, work)


def _download(document: Document, ref: StoredObject, target: Path) -> None:
    try:
        get_backend().get(ref, target)
    except StorageAuthError as exc:
        raise StorageUnavailable(str(exc)) from exc


# --- Stages -------------------------------------------------------------------


def stage_assemble(document: Document, work: Path) -> None:
    """Build the original PDF from uploaded scanner parts (page images / several files)."""
    doc_uuid = str(document.uuid)
    directory = parts_dir_for(doc_uuid)
    if not directory.exists():
        return  # uploaded as a single PDF: nothing to assemble
    manifest = read_manifest(directory)
    batch = str(manifest["batch"])

    def materializer(position: int) -> Callable[[], Path]:
        def materialize() -> Path:
            target = work / f"part-{position:05d}"
            decrypt_file(directory / part_filename(position), target, aad=part_aad(batch, position))
            return target

        return materialize

    parts = [(str(e["kind"]), materializer(int(e["position"]))) for e in manifest["parts"]]
    original = work / "original.pdf"
    try:
        result = assemble.assemble(parts, original, assemble.AssemblyOptions.from_json(manifest["options"]))
    except assemble.AssemblyFailed as exc:
        raise PermanentError(str(exc)) from exc
    finally:
        for leftover in work.glob("part-*"):
            leftover.unlink(missing_ok=True)
    # The assembled PDF is the document's original from here on; the raw parts can go.
    encrypt_file(original, intake_path_for(doc_uuid), aad=intake_aad(doc_uuid))
    remove_parts(doc_uuid)
    document.size = original.stat().st_size
    fields = ["size"]
    if manifest["options"].get("skip_blank_pages"):
        document.enhancement = {**document.enhancement, "scanner_remove_blank": True}
        fields.append("enhancement")
    document.save(update_fields=fields)
    logger.debug("assembled scan", extra={"document": doc_uuid, "pages": result.page_count})


def stage_validate(document: Document, work: Path) -> None:
    src = _original_local(document, work)
    sanitized = work / "sanitized.pdf"
    try:
        result = pdf.sanitize(src, sanitized)
    except pdf.PdfRejected as exc:
        raise PermanentError(str(exc)) from exc
    # Only the processing copy is sanitized. Preserve the exact uploaded bytes as original.
    encrypt_file(
        sanitized, enhanced_intake_path_for(str(document.uuid)), aad=enhanced_aad(str(document.uuid))
    )
    document.page_count = result.page_count
    document.original_page_count = result.page_count
    document.save(update_fields=["page_count", "original_page_count"])
    # The original can be opened from now on; the enhancement replaces this preview later.
    thumb = pdf.thumbnail(sanitized)
    if thumb:
        crypto_fields.set_thumbnail(document, thumb)


def enhancement_settings(document: Document) -> EnhanceSettings:
    """Settings for the next enhance run: a one-off override, else the system settings."""
    override = document.enhancement.get("override")
    options = EnhanceSettings.from_json(override, base=get_enhance_settings()) if override else None
    options = options or get_enhance_settings()
    if document.enhancement.get("scanner_remove_blank") and not options.remove_blank:
        options = EnhanceSettings.from_json({"remove_blank": True}, base=options)
    return options


def stage_enhance(document: Document, work: Path) -> None:
    from apps.processing import enhance  # image libraries are only needed in the worker

    uuid = str(document.uuid)
    src = _sanitized_local(document, work)
    target = work / "enhanced.pdf"
    target.unlink(missing_ok=True)
    enhanced_intake_path_for(uuid).unlink(missing_ok=True)
    options = enhancement_settings(document)
    if options.enabled:
        result = enhance.enhance(src, target, options, work)
        summary: dict[str, object] = dict(result.summary())
        message = result.describe()
        if result.changed:
            encrypt_file(target, enhanced_intake_path_for(uuid), aad=enhanced_aad(uuid))
        else:
            encrypt_file(src, enhanced_intake_path_for(uuid), aad=enhanced_aad(uuid))
        page_count = result.page_count
    else:
        encrypt_file(src, enhanced_intake_path_for(uuid), aad=enhanced_aad(uuid))
        summary, message = {}, "Scan enhancement is switched off"
        page_count = document.original_page_count or document.page_count
    state = {k: v for k, v in document.enhancement.items() if k != "override"}
    document.enhancement = {**state, "settings": options.to_json(), "summary": summary}
    document.page_count = page_count
    document.save(update_fields=["enhancement", "page_count"])
    # The document can be read from now on; show its (enhanced) first page in lists too.
    thumb = pdf.thumbnail(_ocr_source(document, work))
    if thumb:
        crypto_fields.set_thumbnail(document, thumb)
    ProcessingEvent.objects.create(document=document, stage=Stage.ENHANCE, outcome="info", message=message)


def stage_ocr(document: Document, work: Path) -> None:
    src, has_ocr_layer = _ocr_input(document, work)
    archive = work / "archive.pdf"
    archive.unlink(missing_ok=True)
    backend = document.ocr_backend or get_default_ocr_backend()
    docling_problem = ""
    if backend == Document.OcrBackend.DOCLING:
        try:
            result = docling_backend.convert(src)
        except docling_backend.DoclingFailed as exc:
            # Keep the document usable: recognise it with OCRmyPDF instead of failing the run,
            # and say so — the document then has text and a searchable archive, but no structure.
            logger.warning(
                "Docling failed; recognising with OCRmyPDF instead", extra={"document": str(document.uuid)}
            )
            docling_problem = f"Docling could not read this document ({exc}); OCRmyPDF was used"[:500]
            backend = Document.OcrBackend.OCRMYPDF
            archive.unlink(missing_ok=True)
        else:
            # Docling produces a structured document rather than a searchable PDF.
            # Keep the (enhanced) input as the archive and expose its richer output separately.
            shutil.copyfile(src, archive)
            crypto_fields.set_content(
                document,
                result.markdown,
                structured=result.structured,
                layout=result.layout,
                content_format="markdown",
            )
            document.ocr_backend = backend
            document.save(update_fields=["ocr_backend"])
            thumb = pdf.thumbnail(archive)
            if thumb:
                crypto_fields.set_thumbnail(document, thumb)
            encrypt_file(archive, archive_intake_path(document), aad=_archive_aad(document))
            return
    if backend != Document.OcrBackend.OCRMYPDF:
        raise PermanentError(f"Unknown OCR backend: {backend}")

    message = docling_problem
    # OCRmyPDF straightens and rotates on its own only where DocNest's enhancement did not.
    used = EnhanceSettings.from_json(document.enhancement.get("settings") or {"enabled": False})
    try:
        pdf.ocr(
            src,
            archive,
            deskew=not (used.enabled and used.deskew),
            rotate=not (used.enabled and used.rotate),
            redo=has_ocr_layer,
        )
    except pdf.OcrFailed as exc:
        # Keep the document usable: archive = original, text from any existing text layer.
        logger.warning("OCR failed, continuing without text layer", extra={"document": str(document.uuid)})
        shutil.copyfile(src, archive)
        message = f"{message}. {exc}"[:500] if message else str(exc)
    text = pdf.extract_text(archive)
    crypto_fields.set_content(document, text, content_format="text")
    document.ocr_backend = backend
    document.save(update_fields=["ocr_backend"])
    thumb = pdf.thumbnail(archive)
    if thumb:
        crypto_fields.set_thumbnail(document, thumb)
    encrypt_file(archive, archive_intake_path(document), aad=_archive_aad(document))
    if message:
        ProcessingEvent.objects.create(document=document, stage=Stage.OCR, outcome="warning", message=message)


def stage_analyze(document: Document, work: Path) -> None:
    text = crypto_fields.get_content(document)
    model_fields, how = _model_fields(document, work, text)
    if document.ocr_backend != Document.OcrBackend.DOCLING:
        analyze(document, text, model_fields=model_fields)
        _record_analysis(document, how)
        return

    structure = crypto_fields.get_structure(document)
    layout = crypto_fields.get_layout(document)
    detected = docling_fields.detect(structure, layout)
    evidence_lines = [
        line.get("text", "")
        for page in layout.get("pages", [])
        if isinstance(page, dict)
        for line in page.get("lines", [])
        if isinstance(line, dict) and isinstance(line.get("text"), str)
    ]
    evidence = "\n".join([*evidence_lines, text])
    mode = get_docling_field_detection()
    logger.debug(
        "docling field detection",
        extra={"document": str(document.uuid), "mode": mode, "low_confidence": detected.low_confidence},
    )
    # The AI model reads more than Docling's small extraction model; never run both.
    if model_fields is None and (mode == "vlm" or (mode == "hybrid" and detected.low_confidence)):
        try:
            vlm = docling_backend.extract_fields(_processed_local(document, work))
            detected = docling_fields.merge_vlm(detected, vlm.sender, vlm.title, evidence)
        except docling_backend.DoclingFailed:
            logger.warning(
                "Docling VLM field extraction failed; using layout detection",
                extra={"document": str(document.uuid)},
            )
            ProcessingEvent.objects.create(
                document=document,
                stage=Stage.ANALYZE,
                outcome="warning",
                message="VLM field extraction failed; layout detection was used",
            )
    analyze(document, text, detected_fields=detected, context_text=evidence, model_fields=model_fields)
    _record_analysis(document, how)


def _record_analysis(document: Document, how: dict[str, str]) -> None:
    """Keep with the extracted data how the document was read, shown on the document page."""
    document.refresh_from_db()
    extracted = crypto_fields.get_extracted(document)
    crypto_fields.set_extracted(document, {**extracted, "analysis": how})
    document.save(update_fields=["extracted_enc"])


def _model_fields(document: Document, work: Path, text: str) -> tuple[ai.ModelFields | None, dict[str, str]]:
    """Ask the AI model, when one is chosen, to read the document's first pages.

    Returns its reading (None: use the rules) and how the document was read.
    """
    plan = document.processing_plan
    model = plan["ai_model"] if isinstance(plan.get("ai_model"), str) else get_ai_model()
    if not model or not ai.configured():
        logger.debug(
            "analysis by rules",
            extra={
                "document": str(document.uuid),
                "reason": "no AI model chosen" if not model else "no Ollama server configured",
            },
        )
        return None, {"by": "rules"}
    src = _processed_local(document, work)
    page_limit = get_ai_pages()
    page_count = document.page_count or 0
    pages = range(1, min(page_count or 1, page_limit) + 1)
    images = [
        image for page in pages if (image := pdf.render_page(src, page, long_edge=settings.AI_IMAGE_SIZE))
    ]
    if page_count > page_limit:
        # Stored OCR text has no reliable page separators. Use page-scoped text so
        # short opening pages cannot let later pages slip into the model's prompt.
        text_src = (
            _archive_local(document, work) if document.ocr_backend == Document.OcrBackend.OCRMYPDF else src
        )
        embedded = document_pages.page_texts(text_src, last_page=page_limit)
        recognized = document_pages.recognized_texts(document)
        text = "\n\n".join(
            recognized[n]
            if document.ocr_backend == Document.OcrBackend.DOCLING and recognized[n].strip()
            else embedded[n]
            if n < len(embedded) and embedded[n].strip()
            else recognized[n]
            for n in range(page_limit)
        )
    types = [ai.DocumentType(slug=t.slug, name=t.name) for t in DocumentType.objects.all()]
    # The user's own tags first, the most used first: the model should reuse those.
    tags = list(
        Tag.objects.annotate(uses=Count("documenttag"))
        .order_by("is_suggested", "-uses", "name")
        .values_list("name", flat=True)[: ai.MAX_KNOWN_TAGS]
    )
    context = _mail_context(document)
    logger.debug(
        "asking the AI model",
        extra={
            "document": str(document.uuid),
            "model": model,
            "model_from": "reprocess choice" if isinstance(plan.get("ai_model"), str) else "settings",
            "page_limit": page_limit,
            "images": len(images),
            "image_kb": sum(len(i) for i in images) // 1024,
            "text_chars": len(text),
            "types": len(types),
            "known_tags": len(tags),
            "mail_context_chars": len(context),
        },
    )
    started = time.monotonic()
    try:
        fields = ai.analyze(model, images=images, text=text, types=types, tags=tags, context=context)
    except (ai.ModelUnavailable, ai.ModelCrashed) as exc:
        # A model that cannot be reached, and one that stops while running (out of memory, or a
        # shared server under load), are both worth waiting for. Never guess with the rules instead.
        logger.warning(
            "AI model unavailable; the job waits and retries",
            extra={"document": str(document.uuid), "model": model, "error": str(exc)[:300]},
        )
        raise AnalysisModelUnavailable(str(exc)) from exc
    except ai.ModelFailed as exc:
        logger.warning(
            "AI analysis failed; using rule-based detection",
            extra={"document": str(document.uuid), "model": model, "error": str(exc)[:300]},
        )
        ProcessingEvent.objects.create(
            document=document,
            stage=Stage.ANALYZE,
            outcome="warning",
            message=f"AI analysis with {model} failed, rule-based detection was used: {exc}"[:500],
        )
        return None, {"by": "rules", "model": model, "problem": str(exc)[:300]}
    seconds = time.monotonic() - started
    logger.debug(
        "AI model answered",
        extra={
            "document": str(document.uuid),
            "model": model,
            "seconds": round(seconds, 1),
            # Which fields it filled, never their values: those are document content.
            "filled": ",".join(
                name
                for name in ("sender", "recipient", "title", "document_date", "document_type", "tags")
                if getattr(fields, name)
            )
            or "none",
        },
    )
    ProcessingEvent.objects.create(
        document=document,
        stage=Stage.ANALYZE,
        outcome="info",
        message=f"Read by the AI model {model} in {seconds:.0f} s",
    )
    return fields, {"by": "ai", "model": model}


def _mail_context(document: Document) -> str:
    """The email a document arrived with: its attachments come first, the email's own pages last."""
    mail = inbox.document_mail(document)
    return inbox.context_text(mail) if mail is not None else ""


def stage_store(document: Document, work: Path) -> None:
    backend = get_backend()
    folder = _storage_folder(document)
    try:
        if not document.storage_original or archive_intake_path(document).exists():
            archive = _archive_local(document, work)
            if not document.storage_original:
                original = _original_local(document, work)
                ref_original = backend.put(original, folder, "original.pdf")
                document.storage_original = ref_original.to_json()
                document.save(update_fields=["storage_original"])
            ref_archive = backend.put(archive, folder, "archive.pdf")
            document.storage_archive = ref_archive.to_json()
            document.save(update_fields=["storage_archive"])
            files.evict(document)  # a reprocessed archive must not be served from the view cache
    except StorageAuthError as exc:
        SystemState.objects.update_or_create(
            key=STORAGE_STATE_KEY,
            defaults={"value": {"ok": False, "needs_reauth": True, "message": str(exc)}},
        )
        raise StorageUnavailable(str(exc)) from exc
    # Verified in permanent storage: the intake copies can go.
    intake_path_for(str(document.uuid)).unlink(missing_ok=True)
    archive_intake_path(document).unlink(missing_ok=True)
    enhanced_intake_path_for(str(document.uuid)).unlink(missing_ok=True)
    document.intake_path = ""
    document.save(update_fields=["intake_path"])


def stage_index(document: Document, work: Path) -> None:
    reindex(document)
    from apps.documents import pages

    try:  # pictures and fingerprints of the pages: helpful, not essential
        pages.build(document, _archive_local(document, work))
    except Exception:
        logger.warning(
            "could not make page fingerprints", extra={"document": str(document.uuid)}, exc_info=True
        )


def reindex(document: Document) -> None:
    document = Document.objects.select_related("correspondent", "document_type", "series").get(pk=document.pk)
    meta = [t.name for t in document.tags.all()]
    meta += [a.alias for t in document.tags.all() for a in t.aliases.all()]
    if document.correspondent:
        meta.append(document.correspondent.name)
    if document.document_type:
        meta.append(document.document_type.name)
    if document.series:
        meta.append(document.series.name)
    meta.append(crypto_fields.get_original_filename(document))
    index_document(
        document.pk,
        IndexInput(
            title=crypto_fields.get_title(document),
            content=crypto_fields.get_content(document),
            meta=[m for m in meta if m],
        ),
    )


STAGES: dict[str, Callable[[Document, Path], None]] = {
    Stage.ASSEMBLE: stage_assemble,
    Stage.VALIDATE: stage_validate,
    Stage.ENHANCE: stage_enhance,
    Stage.OCR: stage_ocr,
    Stage.ANALYZE: stage_analyze,
    Stage.STORE: stage_store,
    Stage.INDEX: stage_index,
}


def enqueue(document: Document) -> Job | None:
    """Queue the job that runs the document's next stage."""
    kind = (
        Job.Kind.INTAKE_DOCUMENT if document.processing_stage in INTAKE_STAGES else Job.Kind.PROCESS_DOCUMENT
    )
    priority = queue.BACKGROUND if document.processing_plan.get("background") else 0
    return queue.enqueue(kind, document=document, priority=priority)


def run(document_id: int, *, intake_only: bool = False, check: Callable[[], None] = lambda: None) -> None:
    """Run the outstanding stages of a document.

    With `intake_only`, stop once the original exists and queue the processing.
    """
    check()
    document = Document.objects.get(pk=document_id)
    doc = str(document.uuid)
    logger.debug(
        "pipeline run",
        extra={
            "document": doc,
            "stage": document.processing_stage,
            "state": document.processing_state,
            "plan": document.processing_plan,
            "intake_only": intake_only,
            "ocr_backend": document.ocr_backend or f"default ({get_default_ocr_backend()})",
            "pages": document.page_count,
        },
    )
    if document.deleted_at is not None:
        logger.debug("pipeline skipped: document is deleted", extra={"document": doc})
        return
    first_time = not _was_finished(document.pk)
    if document.processing_stage == Stage.RECEIVED:
        _advance(document, Stage.ASSEMBLE)
    Document.objects.filter(pk=document.pk).update(
        processing_state=Document.State.RUNNING, processing_error=""
    )

    with workspace(document) as work:
        while document.processing_stage != Stage.DONE:
            check()
            stage = document.processing_stage
            if intake_only and stage not in INTAKE_STAGES:
                with transaction.atomic():
                    Document.objects.filter(pk=document.pk).update(processing_state=Document.State.PENDING)
                    job = enqueue(document)
                logger.debug(
                    "intake finished; processing handed over",
                    extra={"document": doc, "next_stage": stage, "job": job.pk if job else None},
                )
                return
            if not planned(document, stage):
                logger.debug("stage %s skipped: not part of this run", stage, extra={"document": doc})
                _advance(document, ORDER[ORDER.index(stage) + 1])
                continue
            started = time.monotonic()
            logger.debug("stage %s started", stage, extra={"document": doc})
            try:
                STAGES[stage](document, work)
            except AnalysisModelUnavailable as exc:
                logger.debug(
                    "stage %s waits for the AI model",
                    stage,
                    extra={
                        "document": doc,
                        "seconds": round(time.monotonic() - started, 1),
                        "error": str(exc),
                    },
                )
                raise  # waiting, not failing: the worker retries later
            except Exception as exc:
                logger.debug(
                    "stage %s failed",
                    stage,
                    extra={"document": doc, "seconds": round(time.monotonic() - started, 1)},
                    exc_info=True,
                )
                _event(document, stage, "failed", started, _describe(exc))
                raise
            logger.debug(
                "stage %s finished",
                stage,
                extra={"document": doc, "seconds": round(time.monotonic() - started, 1)},
            )
            _event(document, stage, "ok", started)
            check()
            document.refresh_from_db()
            _advance(document, ORDER[ORDER.index(stage) + 1])

    check()
    logger.debug("pipeline finished", extra={"document": doc})
    with transaction.atomic():
        Document.objects.filter(pk=document.pk).update(
            processing_state=Document.State.DONE,
            processing_error="",
            processing_plan={},
            updated_at=timezone.now(),
        )
    if first_time:
        announce_new(document.pk)
    from apps.taxonomy import inbox_filing

    try:  # where it should be filed: a suggestion, never a reason for processing to fail
        inbox_filing.request(document.pk)
    except Exception:
        logger.warning("could not ask for a filing plan", extra={"document": doc}, exc_info=True)


def _was_finished(document_id: int) -> bool:
    return ProcessingEvent.objects.filter(document_id=document_id, stage=Stage.INDEX, outcome="ok").exists()


def announce_new(document_id: int) -> None:
    """Tell the phones, once processing ended for the first time: never for a reprocessed one."""
    from apps.mobile import push

    try:  # never a reason for processing to fail
        document = Document.objects.get(pk=document_id)
        if document.processing_state == Document.State.FAILED and _was_finished(document_id):
            return
        push.announce(document)
    except Exception:
        logger.warning("could not queue notifications", extra={"document": document_id}, exc_info=True)


def restart_from(document: Document, stage: str, plan: dict[str, object] | None = None) -> None:
    """Prepare a document for reprocessing from `stage` (used by the reprocess action)."""
    logger.debug(
        "document reset for reprocessing",
        extra={"document": str(document.uuid), "from_stage": stage, "plan": plan or {}},
    )
    document.processing_stage = stage
    document.processing_state = Document.State.PENDING
    document.processing_error = ""
    document.processing_plan = plan or {}
    document.save(
        update_fields=["processing_stage", "processing_state", "processing_error", "processing_plan"]
    )


CANCELLED = "Cancelled — use Reprocess to finish"


def cancel_jobs(job_ids: list[int] | None = None) -> int:
    """Stop document processing; intake must finish preserving the original first.

    Running jobs remain active until their supervisor has killed and reaped the process.
    This prevents reprocessing from racing a process that is still writing files.
    """
    cancellable = [Job.Kind.PROCESS_DOCUMENT, Job.Kind.REINDEX_DOCUMENT]
    n = 0
    with transaction.atomic():
        jobs = (
            Job.objects.select_for_update(skip_locked=True)
            .filter(
                state__in=[Job.State.QUEUED, Job.State.RUNNING],
                kind__in=cancellable,
                cancel_requested=False,
            )
            .exclude(document__processing_stage__in=INTAKE_STAGES)
        )
        if job_ids is not None:
            jobs = jobs.filter(pk__in=job_ids)
        for job in jobs.select_related("document").select_for_update(skip_locked=True, of=("self",)):
            Job.objects.filter(pk=job.pk).update(cancel_requested=True, updated_at=timezone.now())
            n += 1
            job.cancel_requested = True
            if job.state == Job.State.QUEUED:
                finish_cancellation(job)
    return n


def finish_cancellation(job: Job) -> bool:
    """Acknowledge cancellation only after execution has stopped."""
    with transaction.atomic():
        current = (
            Job.objects.select_for_update()
            .filter(
                pk=job.pk,
                lease_token=job.lease_token,
                cancel_requested=True,
                state__in=[Job.State.QUEUED, Job.State.RUNNING],
            )
            .first()
        )
        if current is None:
            return False
        if current.document_id and current.kind in DOCUMENT_JOB_KINDS:
            document = Document.objects.select_for_update().get(pk=current.document_id)
            _settle_cancelled(document, running=current.state == Job.State.RUNNING)
        now = timezone.now()
        Job.objects.filter(pk=current.pk).update(
            state=Job.State.FAILED,
            last_error="Cancelled",
            finished_at=now,
            locked_by="",
            locked_until=None,
            updated_at=now,
        )
        return True


def _settle_cancelled(document: Document, *, running: bool = False) -> None:
    uuid = str(document.uuid)
    untouched = document.processing_stage == Stage.DONE or (
        not running
        and document.processing_stage != Stage.INDEX
        and bool(document.storage_original)
        and not archive_intake_path(document).exists()
        and not enhanced_intake_path_for(uuid).exists()
    )
    if untouched:
        Document.objects.filter(pk=document.pk).update(
            processing_state=Document.State.DONE,
            processing_stage=Stage.DONE,
            processing_error="",
            processing_plan={},
        )
    else:
        Document.objects.filter(pk=document.pk).update(
            processing_state=Document.State.FAILED, processing_error=CANCELLED, processing_plan={}
        )
    ProcessingEvent.objects.create(
        document=document, stage=document.processing_stage, outcome="warning", message="Processing cancelled"
    )


def _describe(exc: Exception) -> str:
    # Messages are written by us or by tools describing failures — never document text.
    return f"{type(exc).__name__}: {exc}"[:500]
