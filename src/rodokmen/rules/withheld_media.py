"""Which files go out with none of the withheld ones, because they show a part of them or they are a part of these."""

from collections.abc import Iterable, Mapping, Set

from rodokmen.model.common import MediaFile
from rodokmen.model.ids import MediaId


def with_cuttings(files: Mapping[MediaId, MediaFile], withheld: Iterable[MediaId]) -> Set[MediaId]:
    """`withheld`, everything cut out of them, and what they were cut out of (its other cuttings stay)."""
    pending = list(withheld)
    cuttings: dict[MediaId, list[MediaId]] = {}
    for file in files.values():
        if file.derived_from is not None:
            cuttings.setdefault(file.derived_from, []).append(file.id)
    hidden: set[MediaId] = set()
    while pending:
        this = pending.pop()
        if this not in hidden:
            hidden.add(this)
            pending.extend(cuttings.get(this, ()))
    for this in tuple(hidden):
        origin = files[this].derived_from
        while origin is not None and origin not in hidden:
            hidden.add(origin)
            origin = files[origin].derived_from
    return hidden
