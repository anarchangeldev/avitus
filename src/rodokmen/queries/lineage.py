"""Ancestry read from the index of a `Store`, and the year of birth for the privacy rule."""

from collections.abc import Collection
from typing import NamedTuple

from rodokmen.model.base import Frozen
from rodokmen.model.enums import Certainty, ParentKind, Sex
from rodokmen.model.ids import PersonId
from rodokmen.queries.views import PersonRef, person_ref
from rodokmen.rules.integrity import id_key
from rodokmen.storage.store import Store

MAX_GENERATIONS = 200  # the longest line followed; `kekule` cuts cycles itself, a read does not check integrity
_OFFSET = {Sex.M.value: 0, Sex.F.value: 1}  # father of n is 2n, mother 2n + 1


class ParentLink(NamedTuple):
    id: str  # of the `ParentChild`
    parent: str
    sex: Sex


def preferred_parents(store: Store) -> dict[str, list[ParentLink]]:
    """By child: the preferred, not disproved biological parents."""
    parents: dict[str, list[ParentLink]] = {}
    rows = store.conn.execute(
        """select pc.child, pc.id, pc.parent, p.sex from parent_child pc join person p on p.id = pc.parent
           where pc.kind = ? and pc.preferred = 1 and pc.certainty != ?""",
        (ParentKind.BIOLOGICAL.value, Certainty.DISPROVED.value),
    )
    for child, id, parent, sex in rows:
        parents.setdefault(str(child), []).append(ParentLink(str(id), str(parent), Sex(str(sex))))
    return parents


def kekule(store: Store, root: PersonId) -> dict[PersonId, tuple[int, ...]]:
    """Kekulé numbers of `root`'s ancestors (and of `root`: 1) along preferred, not disproved biological parents.
    A person in the pedigree more than once (pedigree collapse) has more numbers. A parent who already stands on the
    line leading to their child (a cycle in the data) is not followed. Sorted by ID, numbers ascending."""
    parents = {
        child: [(link.parent, _OFFSET[link.sex.value]) for link in links if link.sex.value in _OFFSET]
        for child, links in preferred_parents(store).items()
    }
    numbers: dict[str, set[int]] = {}
    stack: list[tuple[str, int, frozenset[str]]] = [(str(root), 1, frozenset())]  # who, number, the line below
    while stack:
        who, number, below = stack.pop()
        numbers.setdefault(who, set()).add(number)
        line = below | {who}
        if len(line) > MAX_GENERATIONS:
            continue
        for parent, offset in parents.get(who, ()):
            if parent not in line:
                stack.append((parent, 2 * number + offset, line))
    return {PersonId(p): tuple(sorted(numbers[p])) for p in sorted(numbers, key=id_key)}


class AncestorLine(Frozen):
    kekule: tuple[int, ...]  # ascending; more than one = pedigree collapse
    generation: int
    person: PersonRef


def numbered_ancestors(store: Store, root: PersonId) -> list[tuple[PersonId, tuple[int, ...]]]:
    """`kekule` by the smallest number: cheap to filter and cut before the persons are named."""
    return sorted(kekule(store, root).items(), key=lambda item: item[1][0])


def generation(numbers: tuple[int, ...]) -> int:
    """Of the smallest Kekulé number: 0 the root, 1 the parents."""
    return numbers[0].bit_length() - 1


def ancestor_line(store: Store, person: PersonId, numbers: tuple[int, ...]) -> AncestorLine:
    return AncestorLine(kekule=numbers, generation=generation(numbers), person=person_ref(store, person))


def ancestors(store: Store, root: PersonId) -> tuple[AncestorLine, ...]:
    """`root` and their ancestors, one line per person, by the smallest Kekulé number."""
    return tuple(ancestor_line(store, person, numbers) for person, numbers in numbered_ancestors(store, root))


class UnknownSexParent(Frozen):
    """A preferred biological parent `kekule` cannot number: neither the father nor the mother."""

    child: PersonId
    parent: PersonRef


def unknown_sex_parents(store: Store, children: Collection[PersonId]) -> tuple[UnknownSexParent, ...]:
    """Those of `children` whose line stops at such a parent, by the child's ID."""
    rows = store.conn.execute(
        """select pc.child, pc.parent from parent_child pc join person p on p.id = pc.parent
           where pc.kind = ? and pc.preferred = 1 and pc.certainty != ? and p.sex = ?""",
        (ParentKind.BIOLOGICAL.value, Certainty.DISPROVED.value, Sex.U.value),
    )
    found = {(PersonId(child), PersonId(parent)) for child, parent in rows}
    ordered = sorted((pair for pair in found if pair[0] in children), key=lambda p: (id_key(p[0]), id_key(p[1])))
    return tuple(UnknownSexParent(child=child, parent=person_ref(store, parent)) for child, parent in ordered)
