"""Which tags of a person or a family are events and attributes, and how `GedEvent` names them."""

from typing import Final

EVENT_TAGS: Final = frozenset(
    {"BIRT", "CHR", "BAPM", "DEAT", "BURI", "MARR", "OCCU", "RESI", "RELI", "EDUC"}
    | {"TITL", "EMIG", "IMMI", "CONF", "ADOP", "EVEN", "FACT", "DIV", "ENGA", "MARB"}
)
"""Tags `GedEvent.tag` keeps as they are."""

_LABELS: Final = {
    "CREM": "kremace",
    "CENS": "sčítání lidu",
    "NATI": "národnost",
    "NATU": "udělení občanství",
    "GRAD": "promoce",
    "RETI": "odchod do důchodu",
    "CHRA": "křest v dospělosti",
    "WILL": "závěť",
    "PROB": "dědické řízení",
    "NCHI": "počet dětí",
    "NMR": "počet sňatků",
    "PROP": "majetek",
    "CAST": "stav a kasta",
    "DSCR": "popis osoby",
    "BARM": "bar micva",
    "BASM": "bat micva",
    "BLES": "požehnání",
    "FCOM": "první přijímání",
    "ORDN": "svěcení",
    "ANUL": "anulování sňatku",
    "MARC": "svatební smlouva",
    "MARL": "povolení k sňatku",
    "MARS": "majetkové vyrovnání před sňatkem",
    "DIVF": "žádost o rozvod",
    "BAPL": "křest (mormonský obřad)",
    "CONL": "biřmování (mormonský obřad)",
    "ENDL": "obdarování (mormonský obřad)",
    "INIL": "iniciace (mormonský obřad)",
    "SLGC": "pečetění k rodičům (mormonský obřad)",
    "SLGS": "pečetění k partnerovi (mormonský obřad)",
}

OTHER_EVENT_TAGS: Final = frozenset(_LABELS)
"""The other standard events and attributes of GEDCOM 5.5.1 and 7 (contacts and numbers `IDNO`, `SSN` are not)."""


def event_kind(tag: str, type_text: str | None) -> tuple[str, str | None]:
    """(tag, type) of a `GedEvent`: a tag of `EVENT_TAGS` stays, any other becomes `EVEN` whose type is the Czech
    label of the tag and the `TYPE` text (`anulování sňatku – církevní`); of an unknown tag the text or the tag."""
    if tag in EVENT_TAGS:
        return tag, type_text
    label = _LABELS.get(tag)
    if label and type_text:
        return "EVEN", f"{label} – {type_text}"
    return "EVEN", label or type_text or tag or None


def is_denied(tag: str, value: str | None) -> bool:
    """`DEAT N`: some programs say so that the person has not died (GEDCOM knows only `Y`)."""
    return tag in ("DEAT", "BURI") and (value or "").strip().upper() == "N"
