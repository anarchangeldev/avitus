"""The GEDCOM versions the project reads and writes."""

from enum import StrEnum


class GedcomVersion(StrEnum):
    V551 = "5.5.1"
    V7 = "7.0"
