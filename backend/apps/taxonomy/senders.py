"""When two spellings name the same sender: "VRK" on the logo, "VRK Sachversicherung AG" in the footer."""

from __future__ import annotations

import re
from collections import Counter

from apps.taxonomy.models import Correspondent
from apps.taxonomy.services import find_correspondent, fold, normalize_label, without_legal_form

# Alone, these are a kind of sender, not its name: "Sparkasse" is not short for "Sparkasse Nordstadt".
KINDS = {
    fold(w)
    for w in [
        "der",
        "die",
        "das",
        "neue",
        "erste",
        "herr",
        "frau",
        "familie",
        "firma",
        "dr",
        "prof",
        "stadt",
        "gemeinde",
        "kreis",
        "landkreis",
        "land",
        "amt",
        "finanzamt",
        "amtsgericht",
        "landgericht",
        "jobcenter",
        "bundesamt",
        "bundesagentur",
        "bundesministerium",
        "landesamt",
        "polizei",
        "zoll",
        "hauptzollamt",
        "sparkasse",
        "volksbank",
        "raiffeisenbank",
        "bank",
        "bausparkasse",
        "versicherung",
        "versicherungen",
        "krankenkasse",
        "stadtwerke",
        "deutsche",
        "deutscher",
        "deutsches",
        "europäische",
        "praxis",
        "arztpraxis",
        "zahnarztpraxis",
        "gemeinschaftspraxis",
        "hautarztpraxis",
        "kanzlei",
        "rechtsanwalt",
        "rechtsanwälte",
        "notar",
        "steuerberater",
        "steuerkanzlei",
        "hausverwaltung",
        "wohnungsbau",
        "autohaus",
        "werkstatt",
        "apotheke",
        "klinik",
        "klinikum",
        "krankenhaus",
        "labor",
        "radiologie",
        "universität",
        "hochschule",
        "schule",
        "grundschule",
        "gymnasium",
        "kita",
        "kindergarten",
        "verein",
        "verband",
        "hotel",
        "verlag",
        "service",
        "kundenservice",
    ]
}
INSURER = {"versicherung", "versicherungen"}
LEGAL = (
    r"(?:gGmbH|GmbH(?:\s*&\s*Co\.?\s*KG(?:aA)?)?|mbH|AG(?:\s*&\s*Co\.?\s*KG(?:aA)?)?|Aktiengesellschaft|SE"
    r"|KGaA|KG|OHG|UG(?:\s*\(haftungsbeschränkt\))?|eG|e\.\s?G\.|e\.\s?V\.|e\.\s?K\.|VVaG|a\.\s?G\.)"
)


def _words(name: str) -> list[str]:
    """ "Allianz Versicherungs-AG" → ["Allianz", "Versicherungs"]."""
    return [w for w in without_legal_form(re.sub(r"-(?=AG\b)", " ", name)).split() if fold(w)]


def _folded(words: list[str]) -> list[str]:
    return [fold(w) for w in words]


def _initials(words: list[str], short: str) -> list[str] | None:
    """`words` with its beginning written as `short`: Versicherer im Raum der Kirchen → VRK."""
    if not (3 <= len(short) <= 6 and short.isupper()):
        return None
    letters = ""
    for i, word in enumerate(words):
        if word[0].isupper():
            letters += word[0]
        if letters == short and i:
            return [short, *words[i + 1 :]]
        if not short.startswith(letters):
            return None
    return None


def _starts(a: list[str], b: list[str]) -> bool:
    if len(a) > 1 and a[-1] in INSURER and any("versicherung" in w for w in b[len(a) - 1 :]):
        a = a[:-1]  # "VRK Versicherungen" is how VRK Sachversicherung AG calls itself in public
    return b[: len(a)] == a and (len(a) > 1 or (len(a[0]) >= 3 and a[0] not in KINDS))


def shortens(short: str, full: str) -> bool:
    """Is `short` how one says `full` for short, or the same name written differently?"""
    a, b = _words(short), _words(full)
    if not a or not b:
        return False
    if _starts(_folded(a), _folded(b)):
        return True
    a = _initials(a, b[0]) or a
    b = _initials(b, a[0]) or b
    return _starts(_folded(a), _folded(b))


def full_name(name: str, text: str) -> str:
    """The name as the letter writes it out, legal form included: "VRK" → "VRK Sachversicherung AG"."""
    name = normalize_label(name)
    words = without_legal_form(name).split()
    if not words or without_legal_form(name) != name:
        return name
    found = _written_out(words, text)
    if not found and len(words) == 2 and fold(words[1]) in INSURER:
        found = [n for n in _written_out(words[:1], text) if "versicherung" in fold(n)]
    return Counter(found).most_common(1)[0][0][:150] if found else name


def _written_out(words: list[str], text: str) -> list[str]:
    start = r"\s+".join(re.escape(w) for w in words)
    # Only a single word may be followed by more of the name; "Sparkasse Nordstadt" is complete.
    more = r"(?:[ \t]+(?:&|und|für|der|[A-ZÄÖÜ][\w.\-]*)){0,4}?" if len(words) == 1 else ""
    pattern = re.compile(rf"(?<![\w-])(?i:{start}){more}(?:[ \t,]+|(?<=\w)-){LEGAL}(?![\w])")
    return [" ".join(m.group(0).split()) for m in pattern.finditer(text)]


def resolve(name: str, text: str = "") -> Correspondent | None:
    """The known sender an automatically read `name` means, whichever of its spellings is known."""
    name = full_name(name, text)
    known = find_correspondent(name)
    everyone = list(Correspondent.objects.all())
    longer = [c for c in everyone if shortens(name, c.name)]
    # An alias two companies could claim ("VRK") does not settle which one it is.
    if known is not None and (len(longer) < 2 or known not in longer or fold(known.name) == fold(name)):
        return known
    if len(longer) > 1:
        # "VRK" with two VRK companies known: the one the letter names, else the usual one.
        folded = "".join(fold(w) for w in text.split())
        longer = [c for c in longer if fold(without_legal_form(c.name)) in folded] or longer
        longer.sort(key=lambda c: -c.document_set.count())
    if longer:
        return longer[0]
    # Not by its aliases: once "VRK" is one of VRK Sachversicherung's, VRK Lebensversicherung is another.
    shorter = [c for c in everyone if shortens(c.name, name)]
    if not shorter:
        return None
    known = max(shorter, key=lambda c: len(c.name))
    if not _chosen_by_user(known):
        known.aliases = sorted({*known.aliases, known.name})
        known.name = name[:150]
        known.save(update_fields=["name", "aliases"])
    return known


def _chosen_by_user(correspondent: Correspondent) -> bool:
    return correspondent.document_set.filter(field_sources__correspondent="user").exists()


def duplicates() -> list[tuple[Correspondent, Correspondent]]:
    """(double, the sender to keep) for known senders that are one: the user confirms joining them."""
    everyone = list(Correspondent.objects.all())
    pairs = []
    joined: set[int] = set()
    for c in sorted(everyone, key=lambda c: len(c.name)):
        longer = [o for o in everyone if o.pk != c.pk and o.pk not in joined and shortens(c.name, o.name)]
        # Two possible companies: only the user can tell which one is meant.
        if longer and all(
            shortens(a.name, b.name) or shortens(b.name, a.name) for a in longer for b in longer
        ):
            pairs.append((c, max(longer, key=lambda o: len(o.name))))
            joined.add(c.pk)
    return pairs
