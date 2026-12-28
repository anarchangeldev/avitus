"""Free texts of the export: marks (`{os-0012|teta}`) as plain words, a mark to something private only as its label.

A text that names a withheld person outside the marks does not go out at all; `carriers` tells whose texts these were.
Phones and e-mails never go out; `with_contacts` tells whose texts had them."""

import re
from typing import Final

from rodokmen.exchange.export.data import ExportData
from rodokmen.exchange.export.places import bounds_of, name_at
from rodokmen.gedcom.text import scrub_contacts
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import AttributeFact, EventFact, NameFact
from rodokmen.model.dates import GenDate
from rodokmen.model.dates_cs import format_cs
from rodokmen.model.enums import FactKind
from rodokmen.model.ids import EntityId, PersonId, PlaceId, RecordId, SourceId
from rodokmen.model.text import replace_marks
from rodokmen.model.values import PlaceRef
from rodokmen.queries.facts import AnyFact, name_text
from rodokmen.rules.integrity import id_key

_EMPTY_BRACKETS: Final = re.compile(r"[ \t]*\([ \t]*\)")  # what is left of „({os-0012:roky})“


class Marks:
    def __init__(self, data: ExportData) -> None:
        self._data = data
        self._done: dict[str, tuple[str, int]] = {}  # with the number of contacts; a record is cited many times
        self._withheld: dict[str, bool] = {}
        self._carriers: set[EntityId] = set()
        self._with_contacts: set[EntityId] = set()

    def plain(self, text: str, of: EntityId) -> str:
        """`text` of the entity `of`, as it goes out; empty when it names a withheld person."""
        if self._is_withheld(text, of):
            return ""
        if text not in self._done:
            self._done[text] = scrub_contacts(self._replaced(text))
        out, contacts = self._done[text]
        if contacts:
            self._with_contacts.add(of)
        return out

    def has_contact(self, text: str, of: EntityId) -> bool:
        """Whether `text` of the entity `of` has a contact, so that it must not go out at all."""
        found = scrub_contacts(text)[1] > 0
        if found:
            self._with_contacts.add(of)
        return found

    def with_contacts(self) -> tuple[EntityId, ...]:
        """Whose texts went out without a contact."""
        return tuple(sorted(self._with_contacts, key=id_key))

    def date(self, date: GenDate, of: EntityId) -> GenDate:
        """Without the words of the source when they name a withheld person."""
        return evolve(date, original="") if self._is_withheld(date.original, of) else date

    def place(self, place: PlaceRef, of: EntityId) -> PlaceRef | None:
        """Like `date`; None when nothing else is known of the place."""
        original = None if self._is_withheld(place.original or "", of) else place.original
        within = None if self._is_withheld(place.sub_location or "", of) else place.sub_location
        if not (place.place or original or place.house_number):
            return None
        return evolve(place, original=original, sub_location=within)

    def fact[F: AnyFact](self, fact: F) -> F:
        """The fact without the words of the source on its dates and place that name a withheld person."""
        if isinstance(fact, NameFact):
            return fact
        date, place = fact.value.date, fact.value.place
        changed: dict[str, object] = {
            "date": self.date(date, fact.id) if date is not None else None,
            "place": self.place(place, fact.id) if place is not None else None,
        }
        if isinstance(fact, AttributeFact) and (period := fact.value.period) is not None:
            ends = {"start": period.start, "end": period.end}
            changed["period"] = evolve(
                period, **{end: self.date(d, fact.id) if d is not None else None for end, d in ends.items()}
            )
        return evolve(fact, value=evolve(fact.value, **changed))

    def _is_withheld(self, text: str, of: EntityId) -> bool:
        if text not in self._withheld:
            self._withheld[text] = bool(text) and self.names_withheld(text)
        if self._withheld[text]:
            self._carriers.add(of)
        return self._withheld[text]

    def names_withheld(self, text: str) -> bool:
        """Whether `text` names a withheld person outside a mark."""
        return self._data.withheld_names.found_in(replace_marks(text, _cut))

    def carriers(self) -> tuple[EntityId, ...]:
        return tuple(sorted(self._carriers, key=id_key))

    def _replaced(self, text: str) -> str:
        emptied = False

        def render(id: EntityId, own: str | None, form: str | None) -> str:
            nonlocal emptied
            value = self._render(id, own, form)
            emptied = emptied or not value
            return value

        out = replace_marks(text, render)
        return _EMPTY_BRACKETS.sub("", out) if emptied else out

    def _render(self, id: EntityId, own: str | None, form: str | None) -> str:
        now = self._data.current(id)
        hidden = next((label for i in (id, *now) if (label := self._data.label(i)) is not None), None)
        if hidden is not None:
            return "" if form else hidden
        if own is not None:
            return own
        target = now[0] if len(now) == 1 else id
        if form:
            return self._form(target, form) if isinstance(target, PersonId) else ""
        return self._name(target) or str(target)

    def _name(self, id: EntityId) -> str | None:
        data = self._data
        match id:
            case PersonId():
                return self._person_name(id)
            case PlaceId():
                return data.places[id].current_name if id in data.places else None
            case RecordId():
                return data.records[id].title if id in data.records else None
            case SourceId():
                return data.sources[id].title if id in data.sources else None
            case _:
                return None

    def _person_name(self, id: PersonId) -> str | None:
        person = self._data.everyone.get(id)
        if person is not None and person.display_name:
            return person.display_name
        fact = self._data.birth_name(id)
        return (name_text(fact.value.name) or None) if fact is not None else None

    def _form(self, id: PersonId, form: str) -> str:
        """As on the website: `roky` „1840–1901“, `rok_narozeni`, `narozeni`/`umrti` (date and place), `hodnost`."""
        match form:
            case "roky":
                born, died = self._year(id, FactKind.BIRTH), self._year(id, FactKind.DEATH)
                if born and died:
                    return f"{born}–{died}"
                return f"* {born}" if born else f"† {died}" if died else ""
            case "rok_narozeni":
                return self._year(id, FactKind.BIRTH)
            case "narozeni" | "umrti":
                fact = self._event(id, FactKind.BIRTH if form == "narozeni" else FactKind.DEATH)
                return self._date_and_place(fact) if fact is not None else ""
            case _:
                ranks = [f for f in self._data.of_kind(id, FactKind.RANK) if isinstance(f, AttributeFact)]
                last = max(ranks, key=lambda f: _start(f.value.date), default=None)
                return (last.value.text or "") if last is not None else ""

    def _event(self, id: PersonId, kind: FactKind) -> EventFact | None:
        return next((f for f in self._data.of_kind(id, kind) if isinstance(f, EventFact)), None)

    def _year(self, id: PersonId, kind: FactKind) -> str:
        fact = self._event(id, kind)
        start = fact.value.date.start if fact is not None and fact.value.date is not None else None
        return "" if start is None else str(start.year)

    def _date_and_place(self, fact: EventFact) -> str:
        ref, when = fact.value.place, bounds_of(fact.value.date)
        place = ""
        if ref is not None:
            place = name_at(self._data.places[ref.place], when) if ref.place is not None else ref.original or ""
        return " ".join(filter(None, (format_cs(fact.value.date) if fact.value.date else "", place)))


def _start(date: GenDate | None) -> tuple[int, int, int, int]:
    return (0, 0, 0, 0) if date is None or date.start is None else date.sort_key()


def _cut(id: EntityId, own: str | None, form: str | None) -> str:
    """A word no name has, so that the words around a mark do not join into a name."""
    return " 0 "
