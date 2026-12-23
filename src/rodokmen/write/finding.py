"""A finding: everything one `write` stores in one transaction (plan 4, decisions 2 and 3)."""

import re
from collections.abc import Callable
from typing import Annotated, Literal

from pydantic import Discriminator, JsonValue, StringConstraints, Tag

from rodokmen.model.base import Frozen
from rodokmen.model.enums import SearchResult
from rodokmen.model.ids import SearchId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.research import Coverage
from rodokmen.write.edit import Update

LocalKey = Annotated[str, StringConstraints(pattern=r"^@[a-z0-9_]+$")]
# A reference is wider than a definition (`LocalKey`), so that a typo like "@Otec" is reported, not stored as text.
_REFERENCE = re.compile(r"@\w+")
# {@key}, {@key|text} and {@key:form}; any other "{@" or "{ @" is a malformed mark
_MARK = re.compile(r"\{(?P<key>@\w+)(?=(?:\|[^{}|]+|:[a-z_]+)?\})|\{\s*@[^\s{}|:]*")


def replace_references(value: JsonValue, replace: Callable[[str], str]) -> JsonValue:
    """The value with `replace` applied to every reference to a local key; keys of objects stay as they are.

    A malformed mark is passed to `replace` with its brace ("{@otec"), so it can never be a known key."""
    if isinstance(value, str):
        if _REFERENCE.fullmatch(value):
            return replace(value)
        return _MARK.sub(lambda m: "{" + replace(m["key"]) if m["key"] else replace(m.group()), value)
    if isinstance(value, list):
        return [replace_references(v, replace) for v in value]
    if isinstance(value, dict):
        return {k: replace_references(v, replace) for k, v in value.items()}
    return value


def _cover_tag(value: JsonValue | Coverage) -> Literal["coverage", "keyed"]:
    """Only an object with a reference stays raw; everything else is validated as `Coverage` right away."""
    if not isinstance(value, dict):
        return "coverage"
    found: list[str] = []

    def note(key: str) -> str:
        found.append(key)
        return key

    replace_references(value, note)
    return "keyed" if found else "coverage"


class Draft(Frozen):
    """A new entity without `id` and `attribution` (but for `attribution.reasoning`); `@key` of any draft may stand
    for its ID (not for `SiteText`)."""

    kind: EntityKind
    key: LocalKey | None = None
    data: JsonValue


class SearchEnd(Frozen):
    result: SearchResult
    finding: str
    next_step: str | None = None


class SearchStep(Frozen):
    search: SearchId | Literal["current"] = "current"
    cover: tuple[
        Annotated[
            Annotated[Coverage, Tag("coverage")] | Annotated[dict[str, JsonValue], Tag("keyed")],
            Discriminator(_cover_tag),
        ],
        ...,
    ] = ()  # an object = coverage that refers to local keys, `resolve_keys` turns it into `Coverage`
    end: SearchEnd | None = None

    @property
    def coverages(self) -> tuple[Coverage, ...]:
        """`cover` of a step from `resolve_keys`; a coverage that still refers to local keys raises ValueError."""
        done = tuple(c for c in self.cover if isinstance(c, Coverage))
        if len(done) != len(self.cover):
            raise ValueError("pokrytí obsahuje lokální klíče, nález nejdřív musí projít resolve_keys")
        return done


class Finding(Frozen):
    drafts: tuple[Draft, ...] = ()
    updates: tuple[Update, ...] = ()
    search: SearchStep | None = None
