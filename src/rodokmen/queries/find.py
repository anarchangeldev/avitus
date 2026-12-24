"""`person find`: persons (and personas) by name, through the `name` table of the index."""

from dataclasses import dataclass

from rodokmen.errors import RodokmenError
from rodokmen.labels import PERSONA_STATE
from rodokmen.model.common import Surname
from rodokmen.model.conclusions import NameFact
from rodokmen.model.enums import Certainty
from rodokmen.model.ids import FactId, PersonaId, PersonId
from rodokmen.model.kinds import EntityKind
from rodokmen.output import Output
from rodokmen.queries.names import registry_forms
from rodokmen.queries.similar_names import SimilarNames, SimilarSurnames
from rodokmen.queries.views import Clipped, PersonaLine, PersonRef, clip, person_ref, persona_line
from rodokmen.rules.integrity import id_key
from rodokmen.stem import surname_stem
from rodokmen.storage.store import Store
from rodokmen.text_norm import normalize

_EXACT, _STEM, _PART, _GIVEN = range(4)  # ranks of a match, the best first
# words of a surname that say nothing on their own: „z Lobkovic“, „von der …“
_PARTICLES = frozenset(
    [
        "z",
        "ze",
        "zu",
        "von",
        "van",
        "der",
        "den",
        "de",
        "di",
        "da",
        "del",
        "la",
        "le",
        "y",
        "a",
        "i",
        "und",
        "of",
        "al",
        "el",
    ]
)


class FindOutput(Output):
    persons: Clipped[PersonRef]
    personas: Clipped[PersonaLine] | None
    similar: tuple[SimilarSurnames, ...] = ()  # surnames that may be the one asked for in another spelling

    def as_text(self) -> str:
        lines = ["Osoby:" if self.persons.items else "Žádná osoba nenalezena."]
        lines += [f"- {p.id} {p.name} {p.years}".rstrip() for p in self.persons.items]
        lines += _more(self.persons.more)
        if self.personas is not None:
            lines.append("Persony:" if self.personas.items else "Žádná persona nenalezena.")
            lines += [f"- {p.id} {p.name} ({p.record}, {PERSONA_STATE[p.state]})" for p in self.personas.items]
            lines += _more(self.personas.more)
        if self.similar:
            lines += ["Možná týž rod psaný jinak:", *(f"- {pair.as_text()}" for pair in self.similar)]
        return "\n".join(lines)


def _more(more: int) -> list[str]:
    return [f"… a dalších {more} (--detail)"] if more else []


@dataclass(frozen=True)
class _Name:
    """One row of the `name` table."""

    given: str | None
    surname: str | None
    stem: str | None
    fact: str | None


@dataclass(frozen=True)
class _Query:
    surname: str  # the last words, normalized
    stems: frozenset[str]
    feminines: frozenset[str]
    given: tuple[str, ...]  # the words before them

    def rank(self, names: list[_Name]) -> int | None:
        """How well the names of one owner match, or None; a given name may come from another of the names than
        the surname (a married name is often written without it)."""
        by_surname: int | None = None
        if any(n.surname == self.surname for n in names):
            by_surname = _EXACT
        elif any(n.stem in self.stems or n.surname in self.feminines for n in names):
            by_surname = _STEM
        elif any(self._in_longer(n.surname) for n in names):
            by_surname = _PART
        parts = [part for n in names for part in (n.given or "").split()]
        if self.given:
            return by_surname if all(any(p.startswith(g) for p in parts) for g in self.given) else None
        if by_surname is None and any(p.startswith(self.surname) for p in parts):
            return _GIVEN
        return by_surname

    def _in_longer(self, surname: str | None) -> bool:
        """The surname asked for is some of the words of a longer one; one word goes by its stems and feminine too."""
        words = _words(surname or "")
        wanted = _words(self.surname)
        if len(words) <= len(wanted) or _PARTICLES.issuperset(wanted):
            return False
        if len(wanted) == 1:
            own = [w for w in words if w not in _PARTICLES]
            return any(w == wanted[0] or w in self.feminines or surname_stem(w) in self.stems for w in own)
        return any(words[i : i + len(wanted)] == wanted for i in range(len(words) - len(wanted) + 1))


def _words(surname: str) -> list[str]:
    return surname.replace("-", " ").split()


def find_persons(store: Store, text: str, *, personas: bool = False, limit: int | None) -> FindOutput:
    """Persons by the names of their facts that are neither negated nor disproved; the last words are the surname
    (it may have spaces, so every split is tried), the others given names, a single word may be either. Some words
    of a longer surname find it too, behind the whole ones.
    `personas` adds the matching personas, identified or not."""
    queries = _queries(store, text)
    persons = clip([PersonId(i) for i in _matching(store, queries, "person")], limit)
    lines = None
    if personas:
        found = clip([PersonaId(i) for i in _matching(store, queries, "persona")], limit)
        lines = Clipped(items=tuple(persona_line(store, i) for i in found.items), more=found.more)
    names = SimilarNames(store)
    return FindOutput(
        persons=Clipped(items=tuple(person_ref(store, i) for i in persons.items), more=persons.more),
        personas=lines,
        similar=tuple(names.pairs(names.asked({q.surname for q in queries}))),
    )


def _queries(store: Store, text: str) -> list[_Query]:
    """One query per split of the words into given names and a surname."""
    words = normalize(text).split()
    if not words:
        raise RodokmenError("usage", "Prázdné hledání.", hint='rodokmen person find "jméno příjmení"')
    registry = [s for s in store.iter(EntityKind.SURNAME) if isinstance(s, Surname)]
    return [_query(store, registry, tuple(words[:i]), " ".join(words[i:])) for i in range(len(words))]


def _query(store: Store, registry: list[Surname], given: tuple[str, ...], surname: str) -> _Query:
    stems, feminines = registry_forms(store, registry, surname)
    return _Query(surname=surname, stems=stems, feminines=feminines, given=given)


def _matching(store: Store, queries: list[_Query], owner_kind: str) -> list[str]:
    """IDs of the matching owners, best match first, then by ID."""
    owners: dict[str, list[_Name]] = {}
    rows = store.conn.execute(
        """select n.owner, n.given_norm, n.surname_norm, n.stem, n.fact from name n
           left join fact f on f.id = n.fact
           where n.owner_kind = ? and coalesce(f.negated, 0) = 0""",
        (owner_kind,),
    )
    for owner, given, surname, stem, fact in rows:
        owners.setdefault(str(owner), []).append(_Name(given, surname, stem, fact))
    ranked: list[tuple[int, str]] = []
    for owner, names in owners.items():
        if _rank(queries, names) is None:
            continue
        # the index has no certainty: only the facts of owners that could match are read
        rank = _rank(queries, [n for n in names if n.fact is None or not _disproved(store, FactId(n.fact))])
        if rank is not None:
            ranked.append((rank, owner))
    return [owner for _, owner in sorted(ranked, key=lambda r: (r[0], id_key(r[1])))]


def _rank(queries: list[_Query], names: list[_Name]) -> int | None:
    """The best rank over the splits."""
    return min((r for q in queries if (r := q.rank(names)) is not None), default=None)


def _disproved(store: Store, fact: FactId) -> bool:
    return store.get_as(NameFact, fact).certainty is Certainty.DISPROVED
