"""What the user chooses about an export."""

from datetime import date
from enum import StrEnum
from typing import Final, Self

from pydantic import model_validator

from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import Frozen
from rodokmen.model.ids import PersonId, SourceId

GED: Final = "rodokmen.ged"  # in a folder or a ZIP


class ExportTarget(StrEnum):
    GENERIC = "generic"
    FTB = "ftb"  # Family Tree Builder, the only way to MyHeritage with pictures


class ExportOptions(Frozen):
    today: date
    version: GedcomVersion = GedcomVersion.V551
    living: bool = False  # also the data of living and recently deceased people
    restricted: bool = False  # also facts with a private or confidential restriction (`Fact.restriction`)
    root: PersonId | None = None  # only this person and their ancestors
    house_in_place: bool = False  # the house number also in `PLAC` (MyHeritage does not show `ADDR`)
    with_media: bool = True
    with_scans: bool = False  # also whole pages, which show entries of other people
    target: ExportTarget = ExportTarget.GENERIC
    diff: SourceId | None = None  # only what this imported tree does not have, and the people it joins
    with_changed: bool = False  # with `diff` also people of the tree with news (see `changed_since`)
    changed_since: date | None = None  # with `diff` news is what is from this day on, whatever the imports say

    @model_validator(mode="after")
    def _ftb_reads_551(self) -> Self:
        if self.target is ExportTarget.FTB and self.version is not GedcomVersion.V551:
            raise ValueError("Family Tree Builder čte jen GEDCOM 5.5.1")
        return self

    @model_validator(mode="after")
    def _changed_against_a_tree(self) -> Self:
        if self.with_changed and self.diff is None:
            raise ValueError("with_changed jen s diff")
        if self.changed_since is not None and self.diff is None:
            raise ValueError("changed_since jen s diff")
        return self
