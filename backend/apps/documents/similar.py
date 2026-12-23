"""Documents about the same matter, shown beside an open one."""

from __future__ import annotations

from django.db.models import Q, QuerySet

from apps.analysis.series import _doc_freq, _signatures
from apps.documents.models import Document, DocumentTag
from apps.search.index import idf_weighted_overlap, signature_of

SHOWN = 6
CANDIDATES = 400  # shortcut: the newest ones that share something, raise it when older ones are missed
CLOSE = 0.25


def find(document: Document, qs: QuerySet[Document]) -> list[Document]:
    """The closest first: wording, and what they share (sender, folder, tags, type)."""
    tags = set(document.documenttag_set.values_list("tag_id", flat=True))
    shared = Q(documenttag__tag__in=tags)
    if document.correspondent_id:
        shared |= Q(correspondent_id=document.correspondent_id)
    if document.folder_id:
        shared |= Q(folder_id=document.folder_id)
    others = {
        d.pk: d
        for d in Document.objects.filter(shared, deleted_at__isnull=True)
        .exclude(pk=document.pk)
        .only("pk", "correspondent_id", "folder_id", "document_type_id", "document_date", "uploaded_at")
        .order_by("-uploaded_at")
        .distinct()[:CANDIDATES]
    }
    if not others:
        return []
    their_tags: dict[int, set[int]] = {}
    for pk, tag in DocumentTag.objects.filter(document_id__in=others).values_list("document_id", "tag_id"):
        their_tags.setdefault(pk, set()).add(tag)
    signature = signature_of(document.pk)
    signatures = _signatures(list(others))
    freq, n_docs = _doc_freq(signature)

    def closeness(d: Document) -> float:
        # How much of this document's own wording the other one has, rare words counting most.
        common = signature & signatures.get(d.pk, set())
        score = idf_weighted_overlap(signature, common, freq, max(n_docs, 1))
        score += 0.15 * (
            document.correspondent_id is not None and d.correspondent_id == document.correspondent_id
        )
        score += 0.15 * (document.folder_id is not None and d.folder_id == document.folder_id)
        score += 0.05 * (d.document_type_id == document.document_type_id)
        return score + 0.1 * min(2, len(tags & their_tags.get(d.pk, set())))

    scores = {pk: closeness(d) for pk, d in others.items()}
    best = sorted((pk for pk in scores if scores[pk] >= CLOSE), key=lambda pk: -scores[pk])[:SHOWN]
    found = qs.in_bulk(best)
    return [found[pk] for pk in best if pk in found]
