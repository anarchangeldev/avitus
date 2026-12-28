"""Which surname stems and forms belong together."""

from collections.abc import Iterable

from rodokmen.model.common import Surname
from rodokmen.stem import surname_stem
from rodokmen.storage.store import Store
from rodokmen.text_norm import normalize


def related_stems(store: Store, stem: str) -> frozenset[str]:
    """The stem and all stems of every `Surname` that lists it, also those its personas are written with (a common
    ending is not listed, see K1); an empty stem pairs with nothing."""
    if not stem:
        return frozenset()
    rows = store.conn.execute(
        """with family as (select surname from surname_stem where stem = :stem
                           union select surname_id from persona_name where stem = :stem and surname_id is not null)
           select stem from surname_stem where surname in family
           union select stem from persona_name where surname_id in family and stem is not null""",
        {"stem": stem},
    )
    return frozenset({stem, *(str(r[0]) for r in rows)}) - {""}


def registry_forms(store: Store, registry: Iterable[Surname], surname: str) -> tuple[frozenset[str], frozenset[str]]:
    """The stems a normalized `surname` goes by and the feminine forms of the register that go with them. A
    registry feminine may have a stem of its own: it and the stems of its surname find each other."""
    stems = related_stems(store, surname_stem(surname))
    listed = stems  # what a stem of an entry is compared with: not what entries add, which depends on their order
    feminines: set[str] = set()
    for entry in registry:
        if entry.feminine is None:
            continue
        feminine = normalize(entry.feminine)
        if feminine == surname or not listed.isdisjoint(entry.stems):
            feminines.add(feminine)
            stems |= frozenset(entry.stems) - {""}
    return stems, frozenset(feminines)
