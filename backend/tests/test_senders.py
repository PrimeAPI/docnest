import json
from datetime import date

import pytest

from apps.analysis.analyze import _choose_correspondent
from apps.documents.models import Source
from apps.taxonomy import senders
from apps.taxonomy.models import Correspondent, MatchRule
from tests.test_filing import make_doc

pytestmark = pytest.mark.django_db
VRK = "VRK Sachversicherung AG"


def choose(model_sender: str | None, text: str = "") -> str | None:
    found = _choose_correspondent(text, [], None, model_sender)
    return found.name if found else None


@pytest.mark.parametrize(
    ("short", "full", "same"),
    [
        ("VRK", VRK, True),
        ("vrk", VRK, True),
        ("VRK Sachversicherung", VRK, True),
        ("Versicherer im Raum der Kirchen", VRK, True),
        ("VRK", "Versicherer im Raum der Kirchen Sachversicherung AG", True),
        ("VRK Versicherungen", VRK, True),
        ("Nordlicht Versicherung", "Nordlicht Energie GmbH", False),
        ("Allianz", "Allianz Versicherungs-AG", True),
        ("Deutsche Bank", "Deutsche Bank AG", True),
        ("VRK Lebensversicherung AG", VRK, False),
        ("Sparkasse", "Sparkasse Nordstadt", False),
        ("Finanzamt", "Finanzamt Bremen", False),
        ("Deutsche", "Deutsche Post AG", False),
        ("Finanzamt Bremen", "Finanzamt Delmenhorst", False),
        ("", VRK, False),
        ("AG", VRK, False),
    ],
)
def test_which_spellings_mean_the_same_sender(short, full, same):
    assert senders.shortens(short, full) is same


def test_every_spelling_ends_up_at_the_full_name():
    for spelling in ["VRK", VRK, "VRK", "Versicherer im Raum der Kirchen", "VRK Sachversicherung"]:
        found = choose(spelling)
    assert found == VRK
    assert Correspondent.objects.count() == 1


def test_the_first_letter_already_gets_the_full_name_from_its_footer():
    assert choose("VRK", f"VRK\nBeitragsrechnung\n{VRK}, Kölnische Straße 108, Kassel") == VRK


def test_two_companies_of_one_group_stay_apart():
    life = "VRK Lebensversicherung AG"
    assert choose(VRK) == VRK
    assert choose(life) == life
    assert choose("VRK", f"VRK\n{life}, Kassel") == life
    assert choose("VRK", f"VRK\n{VRK}, Kassel") == VRK


def test_a_short_name_goes_to_the_company_that_usually_writes():
    make_doc("Rentenmitteilung", None, sender="VRK Lebensversicherung AG")
    Correspondent.objects.update(aliases=["VRK"])
    for title in ["Beitragsrechnung", "Versicherungsschein"]:
        make_doc(title, None, sender=VRK)
    assert choose(None, "") is None
    assert senders.resolve("VRK").name == VRK


def test_a_name_the_user_chose_is_kept():
    doc = make_doc("Beitragsrechnung", None, sender="VRK")
    doc.set_source("correspondent", Source.USER)
    doc.save()
    assert choose(VRK) == "VRK"


def test_duplicates_are_offered_and_joined(api):
    rule = MatchRule.objects.create(phrase="Kfz", correspondent=Correspondent.objects.create(name="VRK"))
    doc = make_doc("Beitragsrechnung", None, sender="VRK", day=date(2026, 1, 2))
    make_doc("Versicherungsschein", None, sender=VRK)
    make_doc("Kontoauszug", None, sender="Sparkasse Nordstadt")
    [double] = api.get("/api/v1/correspondents/duplicates").json()
    assert (double["name"], double["target"], double["document_count"]) == ("VRK", VRK, 1)
    r = api.post(
        f"/api/v1/correspondents/{double['id']}/merge",
        json.dumps({"target_id": double["target_id"]}),
        content_type="application/json",
    )
    assert (r.json()["document_count"], r.json()["aliases"]) == (2, ["VRK"])
    doc.refresh_from_db()
    rule.refresh_from_db()
    assert doc.correspondent.name == rule.correspondent.name == VRK
    assert api.get("/api/v1/correspondents/duplicates").json() == []


def test_a_short_name_two_companies_share_is_left_to_the_user():
    for name in ["VRK", VRK, "VRK Lebensversicherung AG"]:
        Correspondent.objects.create(name=name)
    assert senders.duplicates() == []


def test_similar_documents_share_sender_wording_or_folder(api):
    from apps.search.index import IndexInput, index_document

    def indexed(title, sender, text):
        d = make_doc(title, None, sender=sender)
        index_document(d.pk, IndexInput(title=title, content=text, meta=""))
        return d

    car = "Kennzeichen Haftpflicht Teilkasko Schadenfreiheitsklasse Beitrag Fahrzeug"
    here = indexed("Beitragsrechnung Kfz 2026", VRK, car)
    before = indexed("Beitragsrechnung Kfz 2025", VRK, car)
    indexed("Kontoauszug", "Sparkasse Nordstadt", "Saldo Girokonto Buchung")
    found = api.get(f"/api/v1/documents/{here.uuid}/similar").json()
    assert [d["id"] for d in found] == [str(before.uuid)]
