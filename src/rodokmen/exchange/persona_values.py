"""The typed tree as values of our model: what the personas of an import will say. Nothing is written here.

Free-text notes of dead people are taken over word for word, although they may mention living relatives: the project
is local and publishing is guarded by the export.
"""

import re
from collections.abc import Callable, Iterable
from functools import partial
from typing import Final, Literal, NamedTuple

from rodokmen.exchange.persona_life import is_sign_of_death
from rodokmen.exchange.persona_names import NO_NAME, UnregisteredName, person_names
from rodokmen.gedcom.tree import GedAssociation, GedEvent, GedFamily, GedIndividual, GedMedia, GedTree
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.dates import GenDate, PartialDate, has_misread_year
from rodokmen.model.dates_cs import format_cs
from rodokmen.model.enums import DateModifier, DetailKind, ParentKind, Sex
from rodokmen.model.values import (
    Age,
    AgeDetail,
    DateDetail,
    PersonaDetail,
    PlaceDetail,
    PlaceRef,
    SexDetail,
    TextDetail,
)
from rodokmen.rules.privacy import LifeDates, LivingLimits, may_be_living, states_death

_BIRTHS: Final = ("BIRT", "CHR", "BAPM")
_DEATHS: Final = ("DEAT", "BURI")


class TreePerson(Frozen):
    """What the persona of one individual will say. External IDs of the individual are left out: a persona of the model
    has no place for them."""

    xref: str
    uid: str | None = None
    names: tuple[UnregisteredName, ...]  # at least one
    details: tuple[PersonaDetail, ...] = ()
    note: str | None = None
    living: bool  # reduced to names, sex and the year of birth
    restricted: bool = False  # by `RESN`; living too, and without the year: nothing else would say that it is private
    media: tuple[GedMedia, ...] = ()
    died: bool = False  # see `Persona.died`


class ChildLink(Frozen):
    """The child's persona is `child_of` the parent's one."""

    child: str  # xref
    parent: str  # xref
    pedigree: ParentKind | None = None  # `PEDI`


class TreeCouple(Frozen):
    """The partners of one family that are in the tree (at least one) and their marriage."""

    xref: str
    uid: str | None = None
    husband: str | None = None  # xref
    wife: str | None = None  # xref
    details: tuple[PersonaDetail, ...] = ()
    wife_details: tuple[PersonaDetail, ...] = ()  # her age at the wedding, when `details` are of the husband
    note: str | None = None
    media: tuple[GedMedia, ...] = ()


class TreeRelations(Frozen):
    child_of: tuple[ChildLink, ...]
    couples: tuple[TreeCouple, ...]


class Partners:
    """Who are the partners in the families of a tree and whether their data may be kept; made once per tree."""

    def __init__(self, tree: GedTree, *, limits: LivingLimits) -> None:
        """The partners of a family are those it names and those who say in `FAMS` that they belong to it."""
        of = {f.xref: {xref for xref in (f.husband, f.wife) if xref is not None} for f in tree.families.values()}
        for ind in tree.individuals.values():
            for family in ind.fams:
                of.setdefault(family, set()).add(ind.xref)
        people = tree.individuals
        dead = {x for x, ind in people.items() if not is_living(ind, limits=limits)}
        self._dead_families = {family for family, partners in of.items() if partners <= dead}
        self._known_dead_families = self._dead_families & tree.families.keys()
        self._families: dict[str, list[str]] = {}
        for family, partners in of.items():
            for partner in partners:
                self._families.setdefault(partner, []).append(family)

    def are_dead(self, family: str) -> bool:
        """No partner of the family is living, restricted or missing in the file."""
        return family in self._dead_families

    def of_person_are_dead(self, person: str) -> bool:
        """`are_dead` for every family of the person; without any family the partner is missing."""
        families = self._families.get(person, [])
        return bool(families) and all(family in self._known_dead_families for family in families)


def person_values(
    ind: GedIndividual, tree: GedTree, *, limits: LivingLimits, partners: Partners | None = None
) -> TreePerson:
    """The values of one individual of `tree`; who asks for more of them passes the `partners` of the tree.

    A living person (see `is_living`) keeps only names, sex and the year of birth, a restricted one not even the year:
    an old one would make them look long dead. `event_place` stands right after
    the date of its event; a baptism, death or burial without a date has a place of its own kind.
    What no detail can carry goes to the note as `<typ>: <hodnota>, <datum>, <místo>`. Events of a couple (a marriage,
    a divorce…) written at the person are left out with their notes unless every partner is in the file and not living.
    """
    living = is_living(ind, limits=limits)
    sex = () if ind.sex is Sex.U else (SexDetail(kind=DetailKind.SEX, value=ind.sex),)
    names = person_names(ind.names)
    if living:
        born = () if ind.restricted else _birth_years(ind)
        return TreePerson(
            xref=ind.xref, uid=ind.uid, names=names, details=(*sex, *born), living=True, restricted=ind.restricted
        )
    events = ind.events
    if any(map(_is_of_couple, events)):
        partners = partners or Partners(tree, limits=limits)
        if not partners.of_person_are_dead(ind.xref):
            events = tuple(e for e in events if not _is_of_couple(e))
    name_of = partial(_name_of, tree, limits)
    details, lines = _events(events, name_of)
    return TreePerson(
        xref=ind.xref,
        uid=ind.uid,
        names=names,
        details=(*sex, *details),
        note=_note((*ind.notes, *lines, *_association_lines(ind.associations, name_of))),
        living=False,
        media=ind.media,
        died=bool(_deaths(ind)) and not any(map(is_sign_of_death, details)),
    )


def is_living(ind: GedIndividual, *, limits: LivingLimits) -> bool:
    """Restricted (`RESN`), or the common rule `may_be_living` over what the file says."""
    if ind.restricted:
        return True
    births = tuple(e.date for e in ind.events if e.tag in _BIRTHS and not e.negated and e.date is not None)
    return may_be_living(LifeDates(births, tuple(e.date for e in _deaths(ind))), limits)


def _deaths(ind: GedIndividual) -> list[GedEvent]:
    """Deaths and burials the file states. A bare `DEAT` states nothing: GEDCOM wants `Y`, a date or a place; nor does a
    date nobody can interpret."""
    return [e for e in ind.events if e.tag in _DEATHS and not e.negated and _is_stated(e)]


def _is_stated(event: GedEvent) -> bool:
    says_yes = (event.value or "").strip().upper() == "Y"
    details = (event.place, event.house_number, event.age, event.cause)
    return says_yes or any(details) or (event.date is not None and states_death(event.date))


def relations(tree: GedTree, *, limits: LivingLimits, partners: Partners | None = None) -> TreeRelations:
    """Links between the individuals of the tree, in the order of the file.

    Parents: from `FAMC` of the child, then from `CHIL` of the families; a pair is there once, with the first
    pedigree anybody states. Links to people the file does not have are left out. A living child's pedigree other than
    biological is stored as `unknown`: the adoption stays private and nobody takes the parent for a biological one.

    Couples: the conversion stored a family as one record with the personas `husband` and `wife` and one `spouse_of`
    relation from the husband. The marriage therefore belongs to that same persona: `details` and `note` are of the
    husband, or of the wife when the family has no husband. They are not repeated at the other partner, because every
    link is stored on one side only; the wife has just her own age (`wife_details`). They are empty when a partner is
    living or is missing in the file.
    """
    partners = partners or Partners(tree, limits=limits)
    return TreeRelations(
        child_of=_child_links(tree, limits),
        couples=tuple(c for f in tree.families.values() if (c := _couple(tree, f, partners, limits)) is not None),
    )


# ---------------------------------------------------------------- events

type _DateKind = Literal[
    DetailKind.BIRTH_DATE,
    DetailKind.BAPTISM_DATE,
    DetailKind.DEATH_DATE,
    DetailKind.BURIAL_DATE,
    DetailKind.MARRIAGE_DATE,
]
type _PlaceKind = Literal[
    DetailKind.BIRTH_PLACE,
    DetailKind.EVENT_PLACE,
    DetailKind.RESIDENCE,
    DetailKind.BAPTISM_PLACE,
    DetailKind.DEATH_PLACE,
    DetailKind.BURIAL_PLACE,
]
type _TextKind = Literal[DetailKind.OCCUPATION, DetailKind.RELIGION, DetailKind.OTHER]


class _Target(NamedTuple):
    """Where the parts of an event go; a part without a kind goes to the note."""

    label: str
    date: _DateKind | None = None
    place: _PlaceKind | None = None
    text: _TextKind | None = None  # `other` carries the label in its text


_TARGETS: Final[dict[str, _Target]] = {
    "BIRT": _Target("Narození", DetailKind.BIRTH_DATE, DetailKind.BIRTH_PLACE),
    "CHR": _Target("Křest", DetailKind.BAPTISM_DATE, DetailKind.EVENT_PLACE),
    "BAPM": _Target("Křest", DetailKind.BAPTISM_DATE, DetailKind.EVENT_PLACE),
    "DEAT": _Target("Úmrtí", DetailKind.DEATH_DATE, DetailKind.EVENT_PLACE),
    "BURI": _Target("Pohřeb", DetailKind.BURIAL_DATE, DetailKind.EVENT_PLACE),
    "MARR": _Target("Sňatek", DetailKind.MARRIAGE_DATE, DetailKind.EVENT_PLACE),
    "OCCU": _Target("Povolání", text=DetailKind.OCCUPATION),
    "RELI": _Target("Vyznání", text=DetailKind.RELIGION),
    "TITL": _Target("Titul", text=DetailKind.OTHER),
    "EDUC": _Target("Vzdělání", text=DetailKind.OTHER),
    "RESI": _Target("Bydliště", place=DetailKind.RESIDENCE),
    "EMIG": _Target("Vystěhování"),
    "IMMI": _Target("Přistěhování"),
    "CONF": _Target("Biřmování"),
    "ADOP": _Target("Adopce"),
    "DIV": _Target("Rozvod"),
    "ENGA": _Target("Zasnoubení"),
    "MARB": _Target("Ohlášky"),
    "EVEN": _Target("Událost"),
    "FACT": _Target("Údaj"),
}

_UNDATED_PLACES: Final[dict[str, _PlaceKind]] = {
    "CHR": DetailKind.BAPTISM_PLACE,
    "BAPM": DetailKind.BAPTISM_PLACE,
    "DEAT": DetailKind.DEATH_PLACE,
    "BURI": DetailKind.BURIAL_PLACE,
}  # an event_place without a date before it could be of any event


type _NameOf = Callable[[str], str | None]  # the name of an individual, None for a living one

_SOMEBODY: Final = "spojená osoba"
_ROLES: Final = {
    "witn": "svědek",
    "witness": "svědek",
    "godp": "kmotr",
    "godparent": "kmotr",
    "godfather": "kmotr",
    "godmother": "kmotra",
    "clergy": "duchovní",
    "officiator": "obřad vedl",
    "friend": "přítel",
    "nghbr": "soused",
    "neighbor": "soused",
    "neighbour": "soused",
    "chil": "dítě",
    "fath": "otec",
    "moth": "matka",
    "parent": "rodič",
    "spou": "partner",
    "husb": "manžel",
    "wife": "manželka",
    "multiple": _SOMEBODY,
    "other": _SOMEBODY,
}  # codes of `ROLE` and the usual words of `RELA`; other texts stay as written


def _events(events: Iterable[GedEvent], name_of: _NameOf) -> tuple[list[PersonaDetail], list[str]]:
    """Details and note lines of the events in their order; the place of an undated marriage stands first."""
    undated: list[PersonaDetail] = []
    details: list[PersonaDetail] = []
    lines: list[str] = []
    for event in events:
        target = _TARGETS.get(event.tag, _Target(event.tag))
        found, complete = _event_details(event, target)
        for detail in found:
            lost = detail.kind is DetailKind.EVENT_PLACE and event.date is None
            (undated if lost else details).append(detail)
        if not complete:
            lines.append(_event_line(event, target))
        lines.extend(f"{_event_name(event, target)} – poznámka: {n}" for n in event.notes if n.strip())
        for said in _association_lines(event.associations, name_of):
            lines.append(f"{_event_name(event, target)} – {said}")
    return undated + details, lines


def _event_details(event: GedEvent, target: _Target) -> tuple[list[PersonaDetail], bool]:
    """The details of an event and whether they say everything about it (otherwise it gets a note line)."""
    if event.negated:
        return [], False
    details: list[PersonaDetail] = []
    complete = event.type is None
    if event.date is not None:
        if target.date is not None:
            details.append(DateDetail(kind=target.date, value=event.date))
        else:
            complete = False
    place = _place(event)
    if place is not None:
        undated = _UNDATED_PLACES.get(event.tag) if event.date is None else None
        kind = undated or target.place
        if kind is not None:
            details.append(PlaceDetail(kind=kind, value=place))
        complete = complete and kind is not None
    value = _value(event)
    if value is not None:
        if target.text is not None:
            text = f"{target.label}: {value}" if target.text is DetailKind.OTHER else value
            details.append(TextDetail(kind=target.text, value=text))
        else:
            complete = False
    if event.age is not None:
        if event.tag == "DEAT":
            details.append(AgeDetail(kind=DetailKind.AGE, value=event.age))
        else:
            complete = False
    if event.husband_age is not None or event.wife_age is not None:
        complete = False
    if event.cause:
        if event.tag == "DEAT":
            details.append(TextDetail(kind=DetailKind.CAUSE_OF_DEATH, value=event.cause))
        else:
            complete = False
    if not details and event.tag != "BIRT":  # that it happened is worth keeping, a birth goes without saying
        complete = False
    return details, complete


def _event_line(event: GedEvent, target: _Target) -> str:
    place = _place(event)
    parts = (
        "neproběhlo" if event.negated else None,
        _value(event),
        format_cs(event.date) if event.date is not None else None,
        place.original if place is not None else None,
        f"č. {place.house_number}" if place is not None and place.house_number else None,
        f"věk {event.age.original}" if event.age is not None else None,
        f"věk muže {event.husband_age.original}" if event.husband_age is not None else None,
        f"věk ženy {event.wife_age.original}" if event.wife_age is not None else None,
        f"příčina: {event.cause}" if event.cause else None,
    )
    return f"{_event_name(event, target)}: {', '.join(p for p in parts if p) or 'bez bližších údajů'}"


def _event_name(event: GedEvent, target: _Target) -> str:
    if event.type is None:
        return target.label
    return event.type if event.tag in ("EVEN", "FACT") else f"{target.label} ({event.type})"


def _value(event: GedEvent) -> str | None:
    """The text of the event; `Y` of an event only says that it happened."""
    value = (event.value or "").strip()
    is_attribute = _TARGETS.get(event.tag, _Target("")).text is not None or event.tag in ("RESI", "FACT")
    return None if not value or (value == "Y" and not is_attribute) else value


def _association_lines(associations: Iterable[GedAssociation], name_of: _NameOf) -> list[str]:
    """`svědek: Jan Novák (soused)`; who is living in the tree stays without the name and the notes."""
    lines: list[str] = []
    for a in associations:
        role = _ROLES.get((a.role or "").casefold(), a.role or _SOMEBODY)
        name = a.name if a.person is None else name_of(a.person)
        notes = "; ".join(n.strip() for n in a.notes if n.strip()) if name is not None else ""
        lines.append(f"{role}: {name or 'žijící osoba'}" + (f" ({notes})" if notes else ""))
    return lines


def _name_of(tree: GedTree, limits: LivingLimits, xref: str) -> str | None:
    """None for a living person."""
    ind = tree.individuals[xref]
    if is_living(ind, limits=limits):
        return None
    return next((n.original for n in ind.names if n.original), NO_NAME)


def _place(event: GedEvent) -> PlaceRef | None:
    if not event.place and not event.house_number:
        return None
    return PlaceRef(original=event.place or None, house_number=event.house_number or None)


def _note(lines: Iterable[str]) -> str | None:
    """Joined lines; braces would be marks pointing to our entities (`MarkedText`), a foreign text has none."""
    text = "\n".join(line.strip() for line in lines if line.strip())
    return text.replace("{", "(").replace("}", ")") or None


# ---------------------------------------------------------------- living


def _known_dates(ind: GedIndividual, *tags: str) -> list[GenDate]:
    """Interpreted dates of the events that happened."""
    dates = [e.date for e in ind.events if e.tag in tags and not e.negated and e.date is not None]
    return [date for date in dates if date.start is not None]


def _birth_years(ind: GedIndividual) -> list[DateDetail]:
    years = [year for date in _known_dates(ind, "BIRT") if (year := _year_only(date)) is not None]
    return [DateDetail(kind=DetailKind.BIRTH_DATE, value=year) for year in dict.fromkeys(years)]


def _year_only(date: GenDate) -> GenDate | None:
    """The date without the month and the day, in `original` too; None when nobody can tell the year from the text."""
    if date.start is None or has_misread_year(date):
        return None
    start = PartialDate(year=date.start.year)
    end = PartialDate(year=date.end.year) if date.end is not None else None
    one_year = start == end  # "between May and June 1950"
    year = GenDate(
        original="",
        modifier=DateModifier.EXACT if one_year else date.modifier,
        quality=date.quality,
        start=start,
        end=None if one_year else end,
        calendar=date.calendar,
        uncertain_reading=date.uncertain_reading,
    )
    return evolve(year, original=format_cs(year))


# ---------------------------------------------------------------- couples

_COUPLE_TAGS: Final = frozenset({"MARR", "DIV", "ENGA", "MARB", "ANUL", "MARC", "MARL", "MARS", "DIVF", "SLGS"})
_COUPLE_WORDS: Final = re.compile(
    r"sňat|svatb|svateb|oddav|manžel|partner|rozvod|rozved|rozluk|separat|separac|zasnoub|ohlášk|majetkov"
    r"|za neplatn|marri|wedding|divorc|engage|annul|spouse",
    re.IGNORECASE,
)


def _is_of_couple(event: GedEvent) -> bool:
    """An event about the partner too. The readers turn the less common tags into `EVEN` with a text as the type, so
    a general event is recognised by its words."""
    if event.tag in _COUPLE_TAGS or event.type in _COUPLE_TAGS:
        return True
    texts = (event.type, event.value) if event.tag in ("EVEN", "FACT") else ()
    return any(_COUPLE_WORDS.search(text) for text in texts if text)


# ---------------------------------------------------------------- relations


def _child_links(tree: GedTree, limits: LivingLimits) -> tuple[ChildLink, ...]:
    families_of: dict[str, list[tuple[str, ParentKind | None]]] = {
        ind.xref: [(link.family, link.pedigree) for link in ind.famc] for ind in tree.individuals.values()
    }
    for family in tree.families.values():
        for child in family.children:
            if child in families_of:
                families_of[child].append((family.xref, None))
    pedigree_of: dict[tuple[str, str], ParentKind | None] = {}
    for child, families in families_of.items():
        for xref, pedigree in families:
            family = tree.families.get(xref)
            for parent in (family.husband, family.wife) if family is not None else ():
                if parent is not None and parent != child and parent in tree.individuals:
                    pedigree_of[child, parent] = pedigree_of.get((child, parent)) or pedigree
    links: list[ChildLink] = []
    for (child, parent), pedigree in pedigree_of.items():
        if pedigree not in (None, ParentKind.BIOLOGICAL) and is_living(tree.individuals[child], limits=limits):
            pedigree = ParentKind.UNKNOWN
        links.append(ChildLink(child=child, parent=parent, pedigree=pedigree))
    return tuple(links)


def _couple(tree: GedTree, family: GedFamily, partners: Partners, limits: LivingLimits) -> TreeCouple | None:
    husband = family.husband if family.husband in tree.individuals else None
    wife = family.wife if family.wife in tree.individuals else None
    if husband is None and wife is None:
        return None
    couple = TreeCouple(xref=family.xref, uid=family.uid, husband=husband, wife=wife)
    if not partners.are_dead(family.xref):
        return couple
    events, husband_age, wife_age = _wedding_ages(
        family.events, has_husband=husband is not None, has_wife=wife is not None
    )
    name_of = partial(_name_of, tree, limits)
    details, lines = _events(events, name_of)
    first, second = (husband_age, wife_age) if husband is not None else (wife_age, ())
    return evolve(
        couple,
        details=(*details, *first),
        wife_details=second,
        note=_note((*family.notes, *lines, *_association_lines(family.associations, name_of))),
        media=family.media,
    )


def _wedding_ages(
    events: tuple[GedEvent, ...], *, has_husband: bool, has_wife: bool
) -> tuple[tuple[GedEvent, ...], tuple[AgeDetail, ...], tuple[AgeDetail, ...]]:
    """The ages of the partners at their only wedding, and the events without them. With more weddings nobody could
    tell which one an age belongs to: then, as at any other event, it stays there and goes to the note."""
    weddings = [e for e in events if e.tag == "MARR" and not e.negated]
    if len(weddings) != 1:
        return events, (), ()
    (wedding,) = weddings
    husband, wife = wedding.husband_age if has_husband else None, wedding.wife_age if has_wife else None
    rest = evolve(
        wedding,
        husband_age=None if has_husband else wedding.husband_age,
        wife_age=None if has_wife else wedding.wife_age,
    )
    return tuple(rest if e is wedding else e for e in events), _age_details(husband), _age_details(wife)


def _age_details(age: Age | None) -> tuple[AgeDetail, ...]:
    return () if age is None else (AgeDetail(kind=DetailKind.AGE, value=age),)
