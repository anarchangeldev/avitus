"""Sources that are one book entered twice: what was read in it is then split between them."""

from collections.abc import Collection, Iterator
from itertools import combinations
from typing import Final

from rodokmen.model.ids import SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Source
from rodokmen.project import Project
from rodokmen.rules.warnings.base import ResearchWarning, WarningRule, each
from rodokmen.storage.store import Store

_DESCRIBED: Final = {
    "kind": "druh",
    "repository": "archiv",
    "shelfmark": "signatura",
    "fond": "fond",
    "inventory_number": "inventární číslo",
}


def same_sources(store: Store, about: Collection[SourceId] | None = None) -> list[tuple[Source, Source]]:
    """All pairs, or those with one of `about`; the older one first."""
    sources = [s for s in each(store, EntityKind.SOURCE, Source) if s.url or s.shelfmark]
    return [
        (a, b)
        for a, b in combinations(sources, 2)
        if (about is None or a.id in about or b.id in about) and is_same(a, b)
    ]


def is_same(a: Source, b: Source) -> bool:
    """The same address or the same shelfmark of one archive, and nothing against it."""
    address = a.url is not None and a.url == b.url
    shelfmark = None not in (a.repository, a.shelfmark) and (a.repository, a.shelfmark) == (b.repository, b.shelfmark)
    return (address or shelfmark) and not described_differently(a, b)


def described_differently(a: Source, b: Source) -> list[str]:
    """What both say and each otherwise, in Czech."""
    return [
        name
        for field, name in _DESCRIBED.items()
        if None not in (one := (getattr(a, field), getattr(b, field))) and one[0] != one[1]
    ]


def same_message(a: Source, b: Source) -> str:
    return f"{a.id} a {b.id} jsou nejspíš tatáž kniha („{a.title}“ a „{b.title}“)"


def same_hint(a: Source, b: Source) -> str:
    return f"rodokmen source merge {a.id} {b.id}; jsou-li dvě, doplň jim signatury (shelfmark)"


def _same_source(store: Store, _: Project) -> Iterator[ResearchWarning]:
    for a, b in same_sources(store):
        yield ResearchWarning(rule="same_source", ids=(a.id, b.id), message=same_message(a, b), hint=same_hint(a, b))


SAME_SOURCE_RULES: tuple[tuple[str, WarningRule], ...] = (("same_source", _same_source),)
