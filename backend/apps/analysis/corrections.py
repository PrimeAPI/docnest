"""What the user corrected on earlier documents like this one.

A correction is worth more than any guess: when the user gave the last letters of this kind
another type, or took a tag off them, the next one is read the same way, whatever the AI
model says. "Of this kind" is the same sender and a strongly overlapping vocabulary, as for
series, measured on the blind-index hashes: no text is compared.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from apps.analysis import series
from apps.documents.models import Document, DocumentTag, Source
from apps.search.index import idf_weighted_overlap

PEERS = 100  # the latest documents of the sender that are compared
CLOSEST = 5


@dataclass
class Corrections:
    document_type_id: int | None = None
    add_tags: set[int] = field(default_factory=set)
    drop_tags: set[int] = field(default_factory=set)


def learned(document: Document, signature: set[int]) -> Corrections:
    if document.correspondent_id is None or not signature:
        return Corrections()
    peers = {
        d.pk: d
        for d in Document.objects.filter(
            correspondent_id=document.correspondent_id, deleted_at__isnull=True, field_sources__isnull=False
        )
        .exclude(pk=document.pk)
        .only("pk", "document_type_id", "field_sources")
        .order_by("-uploaded_at")[:PEERS]
    }
    corrected = {
        pk: d for pk, d in peers.items() if Source.USER in (d.source_of("document_type"), d.source_of("tags"))
    }
    if not corrected:
        return Corrections()
    signatures = series._signatures(list(corrected))
    doc_freq, n_docs = series._doc_freq(signature.union(*signatures.values()))
    n_docs = max(n_docs, len(signatures) + 1)
    likeness = {
        pk: idf_weighted_overlap(signature, other, doc_freq, n_docs) for pk, other in signatures.items()
    }
    close = sorted(
        (pk for pk in likeness if likeness[pk] >= series.AUTO_ASSIGN), key=lambda pk: -likeness[pk]
    )
    found = Corrections()

    types = Counter(
        corrected[pk].document_type_id
        for pk in close[:CLOSEST]
        if corrected[pk].source_of("document_type") == Source.USER and corrected[pk].document_type_id
    )
    if types:
        found.document_type_id = types.most_common(1)[0][0]

    tagged = [pk for pk in close if corrected[pk].source_of("tags") == Source.USER][:CLOSEST]
    if tagged:
        has = Counter(DocumentTag.objects.filter(document_id__in=tagged).values_list("tag_id", flat=True))
        removed = Counter(t for pk in tagged for t in corrected[pk].field_sources.get("tags_removed", []))
        found.add_tags = {t for t, n in has.items() if n * 2 > len(tagged)}
        found.drop_tags = {t for t, n in removed.items() if n > has.get(t, 0)}
    return found
