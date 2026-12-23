"""Children read from an index of births, sorted into likely families. Preparation for reading, never evidence.

Nothing here is written to the database. The baptism itself says who the parents were; this says which to read first.
"""

from collections.abc import Iterator
from datetime import date as Day
from itertools import pairwise
from typing import Annotated, Final

from pydantic import Field, TypeAdapter, ValidationError, field_validator

from rodokmen.errors import RodokmenError
from rodokmen.given_names import is_variant
from rodokmen.model.base import Frozen
from rodokmen.model.dates import GenDate
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import DateModifier
from rodokmen.output import Output
from rodokmen.text_norm import normalize
from rodokmen.write.json_input import BadJson, parse_json

_TWINS: Final = 5  # days: twins may be baptized a few days apart
_PREGNANCY: Final = 270  # days between two births of one mother
_MOTHERHOOD: Final = 26  # years from the first child to the last
_LONG_GAP: Final = 8  # years without a child worth a question


class IndexChild(Frozen):
    """One line of an index; what it does not say stays out."""

    date: str
    given: Annotated[str, Field(min_length=1)]
    father: str | None = None  # given name only
    mother: str | None = None
    house: str | None = None
    note: str | None = None  # page, spelling of the surname

    @field_validator("date")
    @classmethod
    def _year_known(cls, text: str) -> str:
        read = parse_cs(text)
        if read.start is None or read.modifier is not DateModifier.EXACT:
            raise ValueError(f"datum „{text}“ nejde přečíst, napiš třeba 17. 7. 1872 nebo 1872")
        return text

    @property
    def born(self) -> GenDate:
        return parse_cs(self.date)

    @property
    def days(self) -> tuple[Day, Day]:
        """The first and the last day the birth could have been."""
        start = self.born.start
        assert start is not None  # `_year_known`
        calendar = self.born.calendar
        return start.first_day(calendar), start.last_day(calendar)

    def as_text(self) -> str:
        parents = " a ".join(p for p in (self.father, self.mother) if p)
        house = f"č. {self.house}" if self.house else ""
        return ", ".join(p for p in (f"{self.date} {self.given}", parents, house, self.note) if p)


class Family(Frozen):
    children: tuple[IndexChild, ...]  # by the date
    father: str | None
    mother: str | None
    houses: tuple[str, ...]
    check: tuple[str, ...]


class Unsure(Frozen):
    child: IndexChild
    families: tuple[int, ...]  # the numbers of those it may belong to, from 1; () = nothing to go by


class Families(Output):
    families: tuple[Family, ...]
    unsure: tuple[Unsure, ...]

    def as_text(self) -> str:
        lines = ["Návrh, ne doklad: do databáze se nic nezapsalo, rodiče potvrdí až křest."]
        for number, family in enumerate(self.families, 1):
            parents = f"{family.father or '?'} a {family.mother or '?'}"
            houses = f", č. {', '.join(family.houses)}" if family.houses else ""
            lines += ["", f"Rodina {number}: {parents}{houses}, dětí {len(family.children)}"]
            lines += [f"  {child.as_text()}" for child in family.children]
            lines += [f"  Ověř: {text}" for text in family.check]
        if self.unsure:
            lines += ["", "Nezařazené:"]
        for item in self.unsure:
            fits = f"může patřit do rodiny {', '.join(map(str, item.families))}" if item.families else "není podle čeho"
            lines.append(f"  {item.child.as_text()}: {fits}")
        return "\n".join(lines)


def read_children(data: bytes) -> tuple[IndexChild, ...]:
    hint = '[{"date": "17. 7. 1872", "given": "Theresia", "father": "Wenzel", "mother": "Anna", "house": "268"}]'
    try:
        children = TypeAdapter(tuple[IndexChild, ...]).validate_python(parse_json(data))
    except BadJson as exc:
        raise RodokmenError("bad_input", str(exc), hint) from exc
    except ValidationError as exc:
        wrong = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])
        raise RodokmenError("bad_input", f"Řádky rejstříku nejdou přečíst: {wrong}", hint) from exc
    if not children:
        raise RodokmenError("usage", "Seznam dětí je prázdný.", hint)
    return children


def propose(children: tuple[IndexChild, ...]) -> Families:
    """Whoever is described best goes first; a child that fits more families equally well stays out."""
    groups: list[list[IndexChild]] = []
    unsure: list[IndexChild] = []
    for child in sorted(children, key=lambda c: (-_known(c), c.days)):
        ranked = [(_support(child, group), group) for group in groups if _fits(child, group)]
        best = max((support for support, _ in ranked), default=0)
        if best == 0 and _known(child) > 0:
            groups.append([child])
        elif best > 0 and [support for support, _ in ranked].count(best) == 1:
            next(group for support, group in ranked if support == best).append(child)
        else:
            unsure.append(child)
    for group in groups:
        group.sort(key=lambda c: c.days)
    groups.sort(key=lambda g: g[0].days)
    return Families(
        families=tuple(_family(group, groups) for group in groups),
        unsure=tuple(
            Unsure(child=child, families=tuple(n for n, group in enumerate(groups, 1) if _fits(child, group)))
            for child in sorted(unsure, key=lambda c: c.days)
        ),
    )


def _known(child: IndexChild) -> int:
    return sum(value is not None for value in (child.father, child.mother, child.house))


def _fits(child: IndexChild, group: list[IndexChild]) -> bool:
    return all(
        _agree(child.father, other.father) and _agree(child.mother, other.mother) and _one_mother(child, other)
        for other in group
    )


def _support(child: IndexChild, group: list[IndexChild]) -> int:
    father = any(child.father and other.father for other in group)  # `_fits` said that they agree
    mother = any(child.mother and other.mother for other in group)
    house = child.house is not None and any(child.house == other.house for other in group)
    return 2 * father + 2 * mother + house


def _agree(a: str | None, b: str | None) -> bool:
    return a is None or b is None or _same_name(a, b)


def _same_name(a: str, b: str) -> bool:
    """The first names decide: an index rarely writes the others."""
    first, second = (normalize(name).split()[:1] for name in (a, b))
    return first == second or (bool(first and second) and is_variant(first[0], second[0]))


def _one_mother(a: IndexChild, b: IndexChild) -> bool:
    """Could one woman have borne both? What the dates leave open counts as yes."""
    (a_first, a_last), (b_first, b_last) = sorted((a.days, b.days))
    nearest, farthest = max((b_first - a_last).days, 0), (b_last - a_first).days
    if nearest > _MOTHERHOOD * 365:
        return False
    return nearest <= _TWINS or farthest >= _PREGNANCY


def _family(group: list[IndexChild], groups: list[list[IndexChild]]) -> Family:
    father = next((c.father for c in group if c.father), None)
    mother = next((c.mother for c in group if c.mother), None)
    houses = tuple(dict.fromkeys(c.house for c in group if c.house))
    return Family(
        children=tuple(group), father=father, mother=mother, houses=houses, check=tuple(_checks(group, groups))
    )


def _checks(group: list[IndexChild], groups: list[list[IndexChild]]) -> Iterator[str]:
    for n, child in enumerate(group):
        for later in group[n + 1 :]:
            if _same_name(child.given, later.given):
                yield (
                    f"{child.given} ({child.date}) a {later.given} ({later.date}): "
                    "první nejspíš zemřel(a) malý(á), nebo jde o dvě rodiny"
                )
    for child, later in pairwise(group):
        years = (later.days[0] - child.days[1]).days // 365
        if years >= _LONG_GAP:
            yield f"mezi {child.date} a {later.date} je {years} let bez dítěte"
    for other in groups:
        if other is group or other[-1].days > group[0].days:
            continue
        father, before = (next((c.father for c in g if c.father), None) for g in (group, other))
        houses = {c.house for c in group if c.house} & {c.house for c in other if c.house}
        if father and before and houses and _same_name(father, before):
            yield f"stejný otec i dům jako dřívější rodina ({before}, č. {min(houses)}): možná druhé manželství"
