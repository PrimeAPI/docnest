import pytest

from apps.analysis.ai import ModelFields
from apps.analysis.analyze import analyze
from apps.documents import crypto_fields
from apps.documents.models import Source
from apps.search.index import IndexInput, index_document
from apps.taxonomy.models import Correspondent, DocumentType, Tag
from apps.taxonomy.services import find_correspondent, without_legal_form
from tests.test_filing import make_doc

pytestmark = pytest.mark.django_db
J = "application/json"
TEXT = "Stadtwerke Nordstadt Abschlagsplan Strom Zählernummer Verbrauch monatlicher Abschlag Vertragskonto"


def letter(text: str, sender: str = "Stadtwerke Nordstadt"):
    doc = make_doc("Abschlagsplan", None, sender=sender, type_slug="notice")
    crypto_fields.set_content(doc, text)
    index_document(doc.pk, IndexInput(title="Abschlagsplan", content=text))
    return doc


def read(doc, text: str) -> None:
    """The AI model reads it wrong, the same way every time."""
    fields = ModelFields(sender="Stadtwerke Nordstadt", document_type="notice", tags=["Behörde", "Strom"])
    analyze(doc, text, model_fields=fields)
    doc.refresh_from_db()


def test_a_corrected_type_and_tags_hold_for_the_next_letter_like_it(api):
    first = letter(TEXT + " 2025")
    read(first, TEXT + " 2025")
    assert first.document_type.slug == "notice"
    wrong, home = Tag.objects.get(name="Behörde"), Tag.objects.create(name="Wohnung")
    power = Tag.objects.get(name="Strom")
    invoice = DocumentType.objects.get(slug="invoice")
    api.patch(
        f"/api/v1/documents/{first.uuid}",
        {"document_type_id": invoice.pk, "tag_ids": [power.pk, home.pk]},
        content_type=J,
    )
    assert not first.tags.filter(pk=wrong.pk).exists()

    second = letter(TEXT + " 2026")
    read(second, TEXT + " 2026")
    assert second.document_type == invoice and second.source_of("document_type") == Source.AUTO
    assert {t.name for t in second.tags.all()} == {"Strom", "Wohnung"}

    # Another kind of letter from the same sender is read on its own.
    other = "Einladung Tag der offenen Tür Kraftwerk Führung Anmeldung Programm Kinder Bratwurst"
    third = letter(other)
    read(third, other)
    assert third.document_type.slug == "notice" and "Behörde" in {t.name for t in third.tags.all()}


def test_a_legal_form_does_not_make_another_sender():
    shop = Correspondent.objects.create(name="Autohaus Berger GmbH & Co. KG")
    assert find_correspondent("Autohaus Berger") == shop
    assert find_correspondent("autohaus berger gmbh") == shop
    assert find_correspondent("Autohaus Bergmann GmbH") is None
    names = {
        "Segelverein Seestadt e.V.": "Segelverein Seestadt",
        "Nordlicht Versicherung AG": "Nordlicht Versicherung",
        "Agentur für Arbeit": "Agentur für Arbeit",
        "Stadt Seestadt": "Stadt Seestadt",
        "Müller & Co": "Müller",
        "AG": "AG",
    }
    assert {n: without_legal_form(n) for n in names} == names
