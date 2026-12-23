"""How good the filing suggestions are, measured with a real AI model.

Not part of the normal run: it needs an Ollama server and takes minutes.

    DOCNEST_QUALITY_MODEL=qwen3-vl:4b-instruct pytest tests/test_filing_quality.py -s

An invented household archive, and new letters with the folders a person would accept.
"NEW:Privat/Versicherungen" accepts any new folder below that one ("NEW:" one anywhere).
"""

import os
import time
from datetime import date, timedelta

import pytest
from django.utils import timezone

from apps.analysis import ai
from apps.documents import crypto_fields
from apps.documents.models import Document, Source
from apps.processing.preferences import set_ai_model
from apps.search.index import IndexInput, index_document
from apps.taxonomy import inbox_filing
from apps.taxonomy.models import FilingSuggestion, Folder
from tests.test_filing import folder, make_doc

MODEL = os.environ.get("DOCNEST_QUALITY_MODEL", "")
WANTED = 0.7  # of a household's letters; qwen3-vl:4b-instruct reached 50 of 58 in December 2026

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(not MODEL, reason="set DOCNEST_QUALITY_MODEL to measure with a real model"),
]

# folder: [(title, sender, type)]
FILED = {
    "Arbeit/Gehalt/2025": [
        ("Verdienstabrechnung November 2025", "Muster Software GmbH", "statement"),
        ("Verdienstabrechnung Dezember 2025", "Muster Software GmbH", "statement"),
        ("Lohnsteuerbescheinigung 2025", "Muster Software GmbH", "statement"),
    ],
    "Arbeit/Verträge": [
        ("Arbeitsvertrag", "Muster Software GmbH", "contract"),
        ("Zusatzvereinbarung Homeoffice", "Muster Software GmbH", "contract"),
    ],
    "Finanzen/Kontoauszüge": [
        ("Kontoauszug Oktober 2025", "Sparkasse Nordstadt", "statement"),
        ("Kontoauszug November 2025", "Sparkasse Nordstadt", "statement"),
    ],
    "Finanzen/Kredit": [("Darlehensvertrag Ratenkredit", "Sparkasse Nordstadt", "contract")],
    "Finanzen/Steuern": [
        ("Einkommensteuerbescheid 2023", "Finanzamt Nordstadt", "notice"),
        ("Einkommensteuerbescheid 2024", "Finanzamt Nordstadt", "notice"),
    ],
    "Versicherungen/Kfz": [
        ("Beitragsrechnung Kfz-Versicherung 2025", "Nordlicht Versicherung AG", "invoice"),
        ("Versicherungsschein Kfz", "Nordlicht Versicherung AG", "contract"),
    ],
    "Versicherungen/Hausrat": [
        ("Beitragsrechnung Hausratversicherung 2025", "Nordlicht Versicherung AG", "invoice"),
        ("Versicherungsschein Hausrat", "Nordlicht Versicherung AG", "contract"),
    ],
    "Versicherungen/Krankenkasse": [
        ("Mitgliedsbescheinigung", "Gesundkasse", "notice"),
        ("Beitragsanpassung Zusatzbeitrag", "Gesundkasse", "mail"),
    ],
    "Gesundheit/Arztrechnungen": [
        ("Rechnung Zahnreinigung", "Zahnarztpraxis Dr. Klein", "invoice"),
        ("Rechnung Physiotherapie", "Praxis am Markt", "invoice"),
    ],
    "Gesundheit/Befunde": [("Laborbefund Blutbild", "Labor Mitte", "other")],
    "Wohnung/Mietvertrag": [("Mietvertrag Lindenweg", "Hausverwaltung Kern", "contract")],
    "Wohnung/Nebenkosten": [
        ("Nebenkostenabrechnung 2023", "Hausverwaltung Kern", "statement"),
        ("Nebenkostenabrechnung 2024", "Hausverwaltung Kern", "statement"),
    ],
    "Wohnung/Strom": [("Jahresabrechnung Strom 2024", "Stadtwerke Nordstadt", "invoice")],
    "Wohnung/Internet": [("Rechnung Festnetz und Internet Mai 2025", "Fernnetz GmbH", "invoice")],
    "Auto/Werkstatt": [("Rechnung Inspektion", "Autohaus Berger", "invoice")],
    "Kinder/Schule": [("Halbjahreszeugnis Klasse 3", "Grundschule Lindenhof", "notice")],
}

# (title, sender, type, text, accepted folders)
NEW: list[tuple[str, str, str, str, set[str]]] = [
    ("Verdienstabrechnung Januar 2026", "Muster Software GmbH", "statement",
     "Brutto 4.200,00 Steuerklasse Sozialversicherung Auszahlung", {"Arbeit/Gehalt/2026", "Arbeit/Gehalt"}),
    ("Nachtrag zur Arbeitszeit", "Muster Software GmbH", "contract",
     "Die wöchentliche Arbeitszeit wird ab März auf 35 Stunden geändert. Alle übrigen "
     "Bestimmungen des Arbeitsvertrags bleiben unberührt.", {"Arbeit/Verträge"}),
    ("Kontoauszug Dezember 2025", "Sparkasse Nordstadt", "statement",
     "Alter Saldo Neuer Saldo Girokonto", {"Finanzen/Kontoauszüge"}),
    ("Tilgungsplan", "Sparkasse Nordstadt", "statement",
     "Ihr Ratenkredit: monatliche Rate, Restschuld, Zinsanteil, Tilgungsanteil", {"Finanzen/Kredit"}),
    ("Vorauszahlungsbescheid 2026", "Finanzamt Nordstadt", "notice",
     "Festsetzung der Vorauszahlungen zur Einkommensteuer", {"Finanzen/Steuern"}),
    ("Beitragsrechnung Kfz-Versicherung 2026", "Nordlicht Versicherung AG", "invoice",
     "Kennzeichen NS-AB 123 Haftpflicht Teilkasko SF-Klasse", {"Versicherungen/Kfz"}),
    ("Beitragsrechnung Hausratversicherung 2026", "Nordlicht Versicherung", "invoice",
     "Wohnfläche 82 qm Versicherungssumme", {"Versicherungen/Hausrat"}),
    ("Versicherungsschein Privathaftpflicht", "Nordlicht Versicherung AG", "contract",
     "Deckungssumme 50 Mio Euro Personen- und Sachschäden",
     {"NEW:Versicherungen", "Versicherungen"}),
    ("Schadenmeldung Auffahrunfall", "Gutachterbüro Weber", "mail",
     "Schaden an Ihrem Pkw, Stoßfänger hinten. Wir melden den Schaden Ihrer Kfz-Versicherung.",
     {"Versicherungen/Kfz", "Auto/Werkstatt", "Auto", "NEW:Auto"}),
    ("Bescheinigung Elterngeld-Antrag", "Gesundkasse", "notice",
     "Bescheinigung über Mutterschaftsgeld zur Vorlage bei der Elterngeldstelle",
     {"Versicherungen/Krankenkasse", "Kinder", "NEW:Kinder"}),
    ("Rechnung Wurzelbehandlung", "Zahnarztpraxis Dr. Klein", "invoice",
     "Eigenanteil gemäß GOZ", {"Gesundheit/Arztrechnungen"}),
    ("Rechnung Hautkrebsvorsorge", "Hautzentrum West", "invoice",
     "Privatärztliche Leistung nach GOÄ", {"Gesundheit/Arztrechnungen"}),
    ("MRT-Bericht Knie links", "Radiologie am Park", "other",
     "Befund: Innenmeniskus ohne Riss. Beurteilung: unauffällig", {"Gesundheit/Befunde"}),
    ("Nebenkostenabrechnung 2025", "Hausverwaltung Kern GmbH", "statement",
     "Heizkosten Wasser Müllabfuhr Nachzahlung", {"Wohnung/Nebenkosten"}),
    ("Mieterhöhung zum 1. April", "Hausverwaltung Kern", "mail",
     "Anpassung der Kaltmiete an die ortsübliche Vergleichsmiete",
     {"Wohnung/Mietvertrag", "Wohnung", "NEW:Wohnung"}),
    ("Abschlagsplan 2026", "Stadtwerke Nordstadt", "statement",
     "Ihre monatlichen Abschläge für Strom", {"Wohnung/Strom"}),
    ("Vertragsbestätigung Glasfaser", "Lichtnetz AG", "contract",
     "Ihr neuer Internetanschluss mit 500 Mbit/s", {"Wohnung/Internet"}),
    ("Rechnung Bremsen vorne", "Freie Werkstatt Yilmaz", "invoice",
     "Bremsscheiben und Bremsbeläge ersetzt, Arbeitslohn", {"Auto/Werkstatt"}),
    ("Kraftfahrzeugsteuerbescheid", "Hauptzollamt Bremen", "notice",
     "Kraftfahrzeugsteuer für das Fahrzeug NS-AB 123",
     {"Auto", "NEW:Auto", "Finanzen/Steuern", "NEW:Finanzen/Steuern"}),
    ("Einladung zum Elternabend", "Grundschule Lindenhof", "mail",
     "Klasse 4a, Raum 12", {"Kinder/Schule"}),
    ("Jahreszeugnis Klasse 3", "Grundschule Lindenhof", "notice",
     "Deutsch gut Mathematik gut Versetzung", {"Kinder/Schule"}),
    ("Beitragsbescheid Kindertagesstätte", "Stadt Nordstadt", "notice",
     "Elternbeitrag für die Betreuung Ihres Kindes in der Kita Sonnenblume",
     {"Kinder", "NEW:Kinder"}),
    ("Rentenauskunft", "Deutsche Rentenversicherung", "notice",
     "Ihre Renteninformation: Höhe der künftigen Regelaltersrente",
     {"NEW:Versicherungen", "NEW:Finanzen", "NEW:Arbeit", "NEW:"}),
    ("Buchungsbestätigung Ferienhaus Dänemark", "Nordsee Reisen", "contract",
     "Anreise 04.07. Abreise 18.07. Reisepreis", {"NEW:"}),
]  # fmt: skip

# A second household: self-employed, filed by sender or by project,
# few documents per folder, some folders empty.
FILED_2 = {
    "Selbstständigkeit/Eingangsrechnungen": [
        ("Rechnung Serverhosting September", "Wolkenhost GmbH", "invoice"),
        ("Rechnung Büromaterial", "Papier Paulsen", "invoice"),
    ],
    "Selbstständigkeit/Finanzamt": [
        ("Umsatzsteuerbescheid 2024", "Finanzamt Seestadt", "notice"),
        ("Dauerfristverlängerung Umsatzsteuer", "Finanzamt Seestadt", "notice"),
    ],
    "Selbstständigkeit/Projekt Leuchtturm": [
        ("Rahmenvertrag Leuchtturm", "Kontor Medien KG", "contract"),
        ("Leistungsbeschreibung Leuchtturm", "Kontor Medien KG", "mail"),
    ],
    "Haus/Bau und Handwerker": [("Angebot Dachsanierung", "Dachdecker Olsen", "other")],
    "Haus/Grundsteuer und Abgaben": [("Grundsteuerbescheid 2025", "Stadt Seestadt", "notice")],
    "Haus/Energie": [("Abrechnung Gas 2024", "Küstengas AG", "invoice")],
    "Haus/Garantien": [("Kaufbeleg Waschmaschine", "Elektro Hansen", "invoice")],
    "Altersvorsorge": [("Standmitteilung Riester-Rente 2024", "Lebensruh Versicherung", "statement")],
    "Hund": [("Impfpass Bello", "Tierarztpraxis Möwe", "other")],
    "Urlaub": [],
    "Ehrenamt/Segelverein": [("Beitragsrechnung Segelverein 2025", "Segelverein Seestadt e.V.", "invoice")],
    "Ausweise und Urkunden": [("Geburtsurkunde", "Standesamt Seestadt", "notice")],
}

NEW_2: list[tuple[str, str, str, str, set[str]]] = [
    ("Rechnung Serverhosting Oktober", "Wolkenhost GmbH", "invoice", "Domain, virtueller Server",
     {"Selbstständigkeit/Eingangsrechnungen"}),
    ("Rechnung Buchhaltungssoftware", "Zahlenwerk Software", "invoice",
     "Jahreslizenz für Selbstständige und Freiberufler", {"Selbstständigkeit/Eingangsrechnungen"}),
    ("Umsatzsteuerbescheid 2025", "Finanzamt Seestadt", "notice", "Festsetzung Umsatzsteuer",
     {"Selbstständigkeit/Finanzamt"}),
    ("Abnahmeprotokoll Leuchtturm Phase 2", "Kontor Medien KG", "other",
     "Die Leistungen des Projekts Leuchtturm wurden abgenommen", {"Selbstständigkeit/Projekt Leuchtturm"}),
    ("Rechnung Heizungswartung", "Sanitär Brandt", "invoice", "Wartung der Gasheizung, Arbeitszeit, Anfahrt",
     {"Haus/Bau und Handwerker"}),
    ("Grundsteuerbescheid 2026", "Stadt Seestadt", "notice", "Hebesatz Messbetrag",
     {"Haus/Grundsteuer und Abgaben"}),
    ("Gebührenbescheid Abfallentsorgung", "Stadt Seestadt", "notice", "Restmüll Biotonne Jahresgebühr",
     {"Haus/Grundsteuer und Abgaben"}),
    ("Hundesteuerbescheid", "Stadt Seestadt", "notice", "Steuer für einen Hund", {"Hund"}),
    ("Stromliefervertrag", "Windkraft Nord eG", "contract", "Lieferung von Ökostrom für Ihr Haus",
     {"Haus/Energie"}),
    ("Garantieurkunde Geschirrspüler", "Elektro Hansen", "other", "24 Monate Garantie", {"Haus/Garantien"}),
    ("Standmitteilung Riester-Rente 2025", "Lebensruh Versicherung", "statement", "Vertragsguthaben Zulagen",
     {"Altersvorsorge"}),
    ("Renteninformation 2026", "Deutsche Rentenversicherung", "notice",
     "Höhe Ihrer künftigen Regelaltersrente", {"Altersvorsorge"}),
    ("Rechnung Zahnsteinentfernung", "Tierarztpraxis Möwe", "invoice", "Patient: Bello, Hund, Narkose",
     {"Hund"}),
    ("Buchungsbestätigung Fähre", "Fährlinie Skagen", "contract", "Überfahrt 2 Personen 1 Pkw, Kabine",
     {"Urlaub"}),
    ("Einladung Jahreshauptversammlung", "Segelverein Seestadt", "mail", "Tagesordnung Vorstandswahl",
     {"Ehrenamt/Segelverein"}),
    ("Personalausweis Abholbenachrichtigung", "Bürgeramt Seestadt", "mail",
     "Ihr neuer Personalausweis liegt bereit", {"Ausweise und Urkunden"}),
    ("Knöllchen Falschparken", "Ordnungsamt Seestadt", "notice", "Verwarnungsgeld 25 Euro Parkverstoß",
     {"NEW:"}),
    ("Aufnahmebestätigung Fitnessstudio", "Kraftraum Seestadt", "contract",
     "Mitgliedschaft 24 Monate, Monatsbeitrag", {"NEW:"}),
]  # fmt: skip

# A third one: a student, flat folders, some English names.
FILED_3 = {
    "Uni": [("Immatrikulationsbescheinigung Wintersemester", "Universität Talheim", "notice")],
    "Uni/Prüfungen": [("Notenspiegel Bachelor Informatik", "Universität Talheim", "statement")],
    "BAföG": [("BAföG-Bescheid 2025", "Studierendenwerk Talheim", "notice")],
    "Jobs": [
        ("Arbeitsvertrag Werkstudent", "Datenfluss GmbH", "contract"),
        ("Gehaltsabrechnung Oktober 2025", "Datenfluss GmbH", "statement"),
    ],
    "WG": [
        ("Untermietvertrag Zimmer", "Lena Vogt", "contract"),
        ("Rechnung Internetanschluss", "Kabelblitz GmbH", "invoice"),
    ],
    "Bank": [("Kontoeröffnung Girokonto", "Direktbank Süd AG", "contract")],
    "Fahrrad": [("Kaufvertrag Trekkingrad", "Radhaus Talheim", "contract")],
    "Health": [("Versicherungsbescheinigung Studierende", "Gesundkasse", "notice")],
    "Tickets": [("Abo-Bestätigung Deutschlandticket", "Verkehrsbetriebe Talheim", "contract")],
}

NEW_3: list[tuple[str, str, str, str, set[str]]] = [
    ("Gehaltsabrechnung November 2025", "Datenfluss GmbH", "statement", "Stundenlohn Brutto Netto", {"Jobs"}),
    ("Kündigungsbestätigung", "Datenfluss GmbH", "mail", "Ihr Arbeitsverhältnis endet zum 31. März", {"Jobs"}),
    ("Arbeitszeugnis", "Café Morgenrot", "other", "war als Aushilfe im Service tätig", {"Jobs"}),
    ("Immatrikulationsbescheinigung Sommersemester", "Universität Talheim", "notice", "Fachsemester 5",
     {"Uni"}),
    ("Prüfungsergebnis Lineare Algebra", "Universität Talheim", "notice", "Note 2,3 bestanden",
     {"Uni/Prüfungen"}),
    ("Rückmeldung und Semesterbeitrag", "Universität Talheim", "invoice", "Bitte überweisen Sie 312 Euro",
     {"Uni"}),
    ("BAföG-Bescheid 2026", "Studierendenwerk Talheim", "notice", "Bewilligungszeitraum Förderbetrag",
     {"BAföG"}),
    ("Aufforderung zur Mitwirkung", "Studierendenwerk Talheim", "mail",
     "Für Ihren Antrag auf Ausbildungsförderung fehlen Unterlagen", {"BAföG"}),
    ("Rechnung Reparatur Schaltung", "Zweirad Lutz", "invoice", "Schaltwerk und Kette ersetzt", {"Fahrrad"}),
    ("Kreditkartenabrechnung", "Direktbank Süd", "statement", "Umsätze und Saldo der Karte", {"Bank"}),
    ("Beitragsbescheid studentische Krankenversicherung", "Gesundkasse", "notice", "Monatsbeitrag", {"Health"}),
    ("Rezept Physiotherapie", "Praxis Dr. Sommer", "other", "6 Einheiten Krankengymnastik", {"Health"}),
    ("Jahresabrechnung Strom", "Talstrom GmbH", "invoice", "Verbrauch der Wohnung in kWh", {"WG"}),
    ("Festsetzungsbescheid Rundfunkbeitrag", "Beitragsservice", "notice",
     "Rundfunkbeitrag für Ihre Wohnung", {"WG", "NEW:"}),
    ("Einkommensteuerbescheid 2025", "Finanzamt Talheim", "notice", "Erstattung 412 Euro", {"NEW:"}),
    ("Teilnahmebestätigung Erste-Hilfe-Kurs", "Rettungsdienst Talheim", "other", "9 Unterrichtseinheiten",
     {"NEW:", "Health"}),
]  # fmt: skip

HOUSEHOLDS = {"family": (FILED, NEW), "freelancer": (FILED_2, NEW_2), "student": (FILED_3, NEW_3)}


def _path(s: FilingSuggestion | None) -> tuple[str, bool]:
    if s is None or s.state != FilingSuggestion.State.PENDING:
        return "", False
    folders = inbox_filing.Folders()
    parts = [p for p in folders.path(s.anchor_id).split(" / ") if p]
    return "/".join([*parts, *s.new]), bool(s.new)


def _accepted(path: str, new: bool, wanted: set[str]) -> bool:
    if path in wanted:
        return True
    parents = [w.removeprefix("NEW:") for w in wanted if w.startswith("NEW:")]
    return new and any((not p and "/" not in path) or (p and path.startswith(f"{p}/")) for p in parents)


def _index(doc: Document, text: str) -> None:
    crypto_fields.set_content(doc, text)
    index_document(doc.pk, IndexInput(title=crypto_fields.get_title(doc), content=text))


@pytest.mark.parametrize("household", HOUSEHOLDS)
def test_new_documents_go_where_a_person_would_file_them(settings, household):
    filed, letters = HOUSEHOLDS[household]
    settings.OLLAMA_URL = os.environ.get("DOCNEST_QUALITY_URL", "http://ollama:11434")
    set_ai_model(MODEL)
    assert MODEL in [m.name for m in ai.list_models()]  # else the rules would be measured instead
    for path, docs in filed.items():
        where: Folder | None = None
        for name in path.split("/"):
            where = folder(name, where)
        for title, sender, kind in docs:
            doc = make_doc(title, where, sender=sender, type_slug=kind, day=date(2025, 6, 1))
            doc.set_source("folder", Source.USER)
            doc.status = Document.Status.DONE
            doc.save()
            _index(doc, f"{sender}\n{title}")
    new = []
    for title, sender, kind, text, wanted in letters:
        doc = make_doc(title, None, sender=sender, type_slug=kind, day=date(2026, 1, 15))
        _index(doc, f"{sender}\n{title}\n{text}")
        new.append((doc, title, wanted))

    started = time.monotonic()
    inbox_filing.run({"since": (timezone.now() - timedelta(hours=1)).isoformat()})
    seconds = time.monotonic() - started

    right = 0
    for doc, title, wanted in new:
        s = FilingSuggestion.objects.filter(document=doc).first()
        path, is_new = _path(s)
        ok = _accepted(path, is_new, wanted)
        right += ok
        print(f"{'ok ' if ok else 'BAD'} {title:45} -> {path or '(none)'}{' [new]' if is_new else ''}")
        if not ok and s is not None:
            print(f"      wanted {sorted(wanted)}; {inbox_filing.reason(s, doc)}")
    print(f"{right}/{len(new)} right for {household} with {MODEL} in {seconds:.0f} s")
    assert right / len(new) >= WANTED
