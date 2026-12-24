"""Which texts of the website a finding may have made out of date. A reminder, never an obstacle to writing."""

import re
from collections.abc import Collection, Iterator
from typing import Final

from rodokmen.model.conclusions import Couple, FactBase, Identification, NameFact, ParentChild, Person
from rodokmen.model.enums import IdentificationState
from rodokmen.model.family import Article, Note
from rodokmen.model.ids import EntityId, PersonId
from rodokmen.model.kinds import EntityKind
from rodokmen.rules.privacy import is_withheld
from rodokmen.rules.warnings.base import each
from rodokmen.storage.store import Store

_SHOWN: Final = 8
_MARK: Final = re.compile(r"\{(os-\d+)")


def texts_to_recheck(store: Store, written: Collection[object]) -> tuple[str, ...]:
    """Public stories and notes about the people of the finding or about their families, but not those it wrote."""
    people = set(_people(written))
    if not people:
        return ()
    subjects: set[EntityId] = {*people, *_surnames(store, people)}
    done = {e.id for e in written if isinstance(e, Article | Note)}
    texts = [str(t.id) for t in _public_texts(store) if t.id not in done and _is_about(t, subjects)]
    new_person = any(isinstance(e, Person) for e in written)
    if new_person:
        texts.insert(0, "intro")
    if not texts:
        return ()
    more = f" a další ({len(texts) - _SHOWN})" if len(texts) > _SHOWN else ""
    return (
        f"platí po nálezu ještě texty na webu? {', '.join(texts[:_SHOWN])}{more} → rodokmen edit; "
        "velkou zajímavost napiš jako příběh (article) se zdrojem",
    )


def _people(written: Collection[object]) -> Iterator[PersonId]:
    for e in written:
        if isinstance(e, Person):
            yield e.id
        elif isinstance(e, FactBase):
            yield e.person
        elif isinstance(e, Identification):
            # a new rejection or a proposal changes nothing that is told; a decision turned to a rejection does
            if e.state is IdentificationState.ACCEPTED or (
                e.state is IdentificationState.REJECTED and e.attribution.changed is not None
            ):
                yield e.person
        elif isinstance(e, ParentChild):
            yield from (e.parent, e.child)
        elif isinstance(e, Couple):
            yield from e.partners


def _surnames(store: Store, people: Collection[PersonId]) -> Iterator[EntityId]:
    for fact in each(store, EntityKind.FACT, NameFact):
        if fact.person in people and (surname := fact.value.name.surname_id):
            yield surname


def _public_texts(store: Store) -> Iterator[Article | Note]:
    yield from (a for a in each(store, EntityKind.ARTICLE, Article) if a.public)
    yield from (n for n in each(store, EntityKind.NOTE, Note) if n.public and not is_withheld(n))


def _is_about(text: Article | Note, subjects: Collection[EntityId]) -> bool:
    if isinstance(text, Note) and any(about in subjects for about in text.about):
        return True
    teaser = (text.teaser or "") if isinstance(text, Article) else ""
    named = set(_MARK.findall(f"{text.text}\n{teaser}"))
    return any(str(s) in named for s in subjects)
