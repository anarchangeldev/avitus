"""Data format migrations (typy.md 9.9): numbered steps over the raw JSON of each entity file.

The only place where the app works with an untyped dictionary (`JsonValue`). Adding an enum value or an optional
field needs no migration; renaming, removing or moving a field does. A step turns format `source` into
`source + 1`; `rodokmen migrate` chains them up to `project.DATA_FORMAT` and validates the result with the
current model."""

from collections.abc import Callable

from pydantic import JsonValue

from rodokmen.model.base import Frozen
from rodokmen.model.kinds import EntityKind


class Migration(Frozen):
    source: int
    apply: Callable[[EntityKind, JsonValue], JsonValue]  # the file's kind (its folder) and JSON in format `source`


MIGRATIONS: tuple[Migration, ...] = ()
