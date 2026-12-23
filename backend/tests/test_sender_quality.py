"""How reliably letters from one sender end up under one name, measured with a real AI model.

Not part of the normal run (see test_filing_quality.py):

    DOCNEST_QUALITY_MODEL=qwen3-vl:4b-instruct pytest tests/test_sender_quality.py -s
"""

import os
import subprocess
from collections import defaultdict
from datetime import date

import pytest

from apps.analysis import ai
from apps.analysis.analyze import analyze
from apps.documents.models import Document
from apps.processing.preferences import set_ai_model
from apps.taxonomy.models import DocumentType
from tests.letters import Sender, letter
from tests.test_filing import make_doc

MODEL = os.environ.get("DOCNEST_QUALITY_MODEL", "")
WANTED = 0.85

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(not MODEL, reason="set DOCNEST_QUALITY_MODEL to measure with a real model"),
]

# sender: its names, each letter as (logo, line above the address window, footer)
ADDRESS = "Hafenstraße 12, 20457 Hamburg"
SENDERS: dict[str, list[tuple[str, str, str]]] = {
    "KVN Sachversicherung AG": [
        ("KVN", f"KVN, {ADDRESS}", "Ihr Team der KVN"),
        ("KVN", f"KVN Sachversicherung AG, {ADDRESS}", "KVN Sachversicherung AG, Vorstand: M. Beispiel, HRB 1234"),
        ("KVN Versicherungen", f"KVN, {ADDRESS}", "KVN Sachversicherung AG, Sitz Hamburg, HRB 1234"),
        ("KVN", f"KVN Sachversicherung, {ADDRESS}", "Telefon 040 123456"),
    ],
    "KVN Lebensversicherung AG": [
        ("KVN", f"KVN Lebensversicherung AG, {ADDRESS}", "KVN Lebensversicherung AG, Sitz Hamburg, HRB 99"),
        ("KVN", f"KVN, {ADDRESS}", "KVN Lebensversicherung AG, Sitz Hamburg, HRB 99"),
    ],
    "Nordstrom Energie GmbH": [
        ("NORDSTROM", f"Nordstrom Energie GmbH, {ADDRESS}", "Nordstrom Energie GmbH, Geschäftsführer: A. Muster"),
        ("Nordstrom", f"Nordstrom, {ADDRESS}", "Service 0800 123456"),
        ("Nordstrom Energie", f"Nordstrom Energie, {ADDRESS}", "Nordstrom Energie GmbH, Amtsgericht Hamburg"),
    ],
    "Fernnetz Deutschland GmbH": [
        ("fernnetz", f"Fernnetz Deutschland GmbH, {ADDRESS}", "Fernnetz Deutschland GmbH, HRB 555"),
        ("fernnetz", f"Fernnetz, {ADDRESS}", "Kundenservice 0800 111222"),
        ("Fernnetz", f"Postfach 1000, {ADDRESS}", "Fernnetz Deutschland GmbH, Sitz Hamburg"),
    ],
    "Sparkasse Nordstadt": [
        ("Sparkasse Nordstadt", f"Sparkasse Nordstadt, {ADDRESS}", "Sparkasse Nordstadt, BIC NORDDE22"),
        ("Sparkasse", f"Sparkasse Nordstadt, {ADDRESS}", "Sparkasse Nordstadt, Anstalt des öffentlichen Rechts"),
    ],
    "Sparkasse Weststadt": [
        ("Sparkasse", f"Sparkasse Weststadt, {ADDRESS}", "Sparkasse Weststadt, Anstalt des öffentlichen Rechts"),
    ],
    "Finanzamt Bremen": [
        ("Finanzamt Bremen", f"Finanzamt Bremen, {ADDRESS}", "Finanzamt Bremen, Sprechzeiten Mo bis Fr 8 bis 12 Uhr"),
        ("FINANZAMT BREMEN", f"Finanzamt Bremen, {ADDRESS}", "Bankverbindung: Bundesbank Hamburg"),
    ],
    "Finanzamt Delmenhorst": [
        ("Finanzamt Delmenhorst", f"Finanzamt Delmenhorst, {ADDRESS}", "Sprechzeiten nach Vereinbarung"),
    ],
    "Autohaus Berger GmbH & Co. KG": [
        ("Autohaus Berger", f"Autohaus Berger, {ADDRESS}", "Autohaus Berger GmbH & Co. KG, HRA 77"),
        ("BERGER", f"Autohaus Berger GmbH & Co. KG, {ADDRESS}", "Autohaus Berger GmbH & Co. KG, HRA 77"),
        ("Autohaus Berger", f"Autohaus Berger, {ADDRESS}", "Öffnungszeiten Mo bis Fr 7 bis 18 Uhr"),
    ],
    "Wohnbau Hansa eG": [
        ("Wohnbau Hansa", f"Wohnbau Hansa eG, {ADDRESS}", "Wohnbau Hansa eG, Genossenschaftsregister 12"),
        ("Hansa", f"Wohnbau Hansa, {ADDRESS}", "Ihre Wohnbau Hansa"),
    ],
    "Zahnarztpraxis Dr. Klein": [
        ("Zahnarztpraxis Dr. Klein", f"Zahnarztpraxis Dr. Klein, {ADDRESS}", "Termine nach Vereinbarung"),
        ("Dr. Klein", f"Zahnarztpraxis Dr. Klein, {ADDRESS}", "Zahnarztpraxis Dr. Klein, Steuernummer 60/123/456"),
    ],
}  # fmt: skip
SUBJECTS = [
    "Beitragsrechnung 2026",
    "Änderung Ihres Vertrags",
    "Ihre Unterlagen",
    "Mitteilung zum Kundenkonto",
]


def page_image(pdf: bytes) -> bytes:
    return subprocess.run(
        ["pdftoppm", "-r", "110", "-png", "-singlefile"], input=pdf, capture_output=True, check=True
    ).stdout


def page_text(pdf: bytes) -> str:
    return subprocess.run(
        ["pdftotext", "-layout", "-", "-"], input=pdf, capture_output=True, check=True
    ).stdout.decode()


def test_senders_with_a_real_model():
    set_ai_model(MODEL)
    assert MODEL in {m.name for m in ai.list_models()}, "the model server must be reachable"
    types = list(DocumentType.objects.all())
    found: dict[str, list[str]] = defaultdict(list)
    ids: dict[int, str] = {}
    # Every sender's first letter, then every second one, …: spellings arrive mixed, as in life.
    rounds = [(name, i, s) for i in range(4) for name, all_ in SENDERS.items() for s in all_[i : i + 1]]
    for name, i, (logo, line, footer) in rounds:
        pdf = letter(
            Sender(logo, line, footer),
            SUBJECTS[i],
            "wir haben Ihre Angaben geprüft und aktualisiert.",
            date(2026, 1, 5 + i),
        )
        text = page_text(pdf)
        doc = make_doc("Scan", None)
        analyze(doc, text, model_fields=ai.analyze(MODEL, images=[page_image(pdf)], text=text, types=types))
        ids[doc.pk] = name
    for doc in Document.objects.select_related("correspondent").order_by("pk"):
        found[ids[doc.pk]].append(doc.correspondent.name if doc.correspondent else "-")
    right = sum(names.count(name) for name, names in found.items())
    for name, names in found.items():
        print(f"{'ok ' if set(names) == {name} else 'BAD'} {name}: {names}")
    print(
        f"{right}/{len(ids)} letters under the full name, {len({n for v in found.values() for n in v})} senders for {len(SENDERS)}"
    )
    assert right / len(ids) >= WANTED
