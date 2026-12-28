"""Update of one existing entity (plan 4)."""

import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Literal, cast

from pydantic import AwareDatetime, Field, JsonValue, TypeAdapter, ValidationError

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import Identification
from rodokmen.model.enums import SiteTextKey
from rodokmen.model.family import SiteText
from rodokmen.model.ids import Agent, EntityId, IdentificationId
from rodokmen.model.kinds import Entity, encode_entity
from rodokmen.model.text import Timestamp
from rodokmen.model.values import Attribution
from rodokmen.storage.store import Transaction
from rodokmen.write.checks import check_preference, check_reason, is_reasoning_only
from rodokmen.write.items import ItemChange, changed_lists, changed_since, item_problems
from rodokmen.write.json_input import BadJson, parse_json
from rodokmen.write.media_file import check_media_file, check_media_path
from rodokmen.write.problems import describe_errors
from rodokmen.write.redirects import get_exact

_FIXED = ("id", "key", "attribution")
_FILE_FIELDS = ("path", "sha256", "size")
_PUBLISHING = ("publish", "publish_to_server")
_ITEM = re.compile(r"^(\w+)\.(\d+)")  # the start of a problem inside a list field
_INPUT: TypeAdapter[dict[str, JsonValue]] = TypeAdapter(dict[str, JsonValue])


class Replacement(Frozen):
    """A piece of a text for another one; `old` has to be in the field exactly once."""

    old: Annotated[str, Field(min_length=1)]
    new: str


class Update(Frozen):
    id: EntityId | SiteTextKey  # always an existing entity, never a local key; a site text may be the first one
    set: dict[str, JsonValue] = Field(default_factory=dict)
    append: dict[str, tuple[JsonValue, ...]] = Field(default_factory=dict)
    unset: tuple[str, ...] = ()
    change_items: tuple[ItemChange, ...] = ()
    replace: dict[str, Annotated[tuple[Replacement, ...], Field(min_length=1)]] = Field(default_factory=dict)
    # `attribution.changed` the sender has seen, "never" for none; None = not checked
    expect_changed: Timestamp | Literal["never"] | None = None


def parse_update(id: EntityId | SiteTextKey, data: bytes) -> Update:
    """The update of `id` from JSON with the fields of `Update` but `id`."""
    raw: object = None
    try:
        raw = parse_json(data)
        fields = _INPUT.validate_python(raw)
        if "id" in fields:
            raise _bad_update(id, ["id: patří do příkazu, ne do vstupu"])
        return Update.model_validate({**fields, "id": id})
    except BadJson as exc:
        raise _bad_update(id, [str(exc)]) from exc
    except ValidationError as exc:
        raise _bad_update(id, describe_errors(exc, raw)) from exc


def apply_update(tx: Transaction, u: Update, by: Agent, now: AwareDatetime, *, is_news: bool = True) -> Entity:
    """Change the entity as the transaction sees it (under the write lock, so no other process's change is lost).

    `by` changes nothing: an entity keeps its author, a change only leaves its time (`Attribution.changed`).
    An update that leaves the entity as it is writes nothing, not even the time. `is_news=False` (never from the
    user) leaves the time too: the update adds nothing the research has found out, see `apply_finding`."""
    e = _site_text(tx, u.id, by, now) if isinstance(u.id, SiteTextKey) else get_exact(tx, u.id, "uprav")
    _check_changed(e, u)
    if isinstance(e, Identification):
        _check_identification(e, u)
    if problems := _problems(e, u):
        raise _bad_update(u.id, problems)
    changes: dict[str, object] = {**u.set}
    if "attribution" in u.set:
        changes["attribution"] = e.attribution.model_dump() | cast(dict[str, object], u.set["attribution"])
    for field in u.unset:
        changes[field] = type(e).model_fields[field].get_default(call_default_factory=True)
    changes |= changed_lists(u.id, e, u.change_items)
    for field, replacements in u.replace.items():
        changes[field] = _replaced(u.id, field, e.model_dump()[field], replacements)
    for field, values in u.append.items():  # after the changes of items, whose positions are those of the old list
        changes[field] = (*cast(tuple[object, ...], changes.get(field, getattr(e, field))), *values)
    try:
        updated = evolve(e, **changes)
    except ValidationError as exc:
        raise _bad_update(u.id, _as_sent(describe_errors(exc, e.model_dump() | changes), e, u)) from exc
    if encode_entity(updated) == encode_entity(e):  # `==` would miss a moment moved to another time zone
        return e
    if (why := updated.attribution.reasoning) and why != e.attribution.reasoning:
        get_exact(tx, why, "uprav")
    check_preference(e, updated)
    check_reason(e, updated)
    if isinstance(updated, MediaFile):
        _check_media(tx, u, updated)
    if is_news:
        updated = evolve(updated, attribution=evolve(updated.attribution, changed=now))
    tx.put(updated)
    return updated


def _replaced(id: EntityId | SiteTextKey, field: str, value: object, replacements: tuple[Replacement, ...]) -> object:
    """The value with each piece replaced, one after another, wherever in its texts it is (a story, one of the
    paragraphs of a website text, the translation in a transcript)."""
    for r in replacements:
        count = sum(text.count(r.old) for text in _texts(value))
        if count != 1:
            why = "v poli není" if count == 0 else f"je v poli {count}×, přidej okolní slova"
            raise _bad_update(id, [f"{field}: hledaný text „{r.old}“ {why}"])
        value = _with_text(value, r)
    return value


def _texts(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in cast(dict[str, object], value).values():
            yield from _texts(item)
    elif isinstance(value, list | tuple):
        for item in cast(tuple[object, ...], value):
            yield from _texts(item)


def _with_text(value: object, r: Replacement) -> object:
    if isinstance(value, str):
        return value.replace(r.old, r.new) if r.old in value else value
    if isinstance(value, dict):
        return {key: _with_text(item, r) for key, item in cast(dict[str, object], value).items()}
    if isinstance(value, list | tuple):
        return [_with_text(item, r) for item in cast(tuple[object, ...], value)]
    return value


def _site_text(tx: Transaction, key: SiteTextKey, by: Agent, now: AwareDatetime) -> SiteText:
    """The text to change; an empty one when the project has none yet (it has no draft of its own)."""
    return tx.site_text(key) or SiteText(key=key, attribution=Attribution(by=by, at=now))


def _check_changed(e: Entity, u: Update) -> None:
    if u.expect_changed is None:
        return
    seen = None if u.expect_changed == "never" else u.expect_changed
    if (changed := e.attribution.changed) != seen:
        now = "never" if changed is None else changed.isoformat()
        raise changed_since(u.id, f"entita se mezitím změnila (attribution.changed je {now})")


def _check_identification(e: Identification, u: Update) -> None:
    """Who the persona is belongs to `identify`: another pair is another identification, not a change of this one."""
    touched = {*u.set, *u.append, *u.unset, *u.replace, *(c.field for c in u.change_items)}
    if pair := [field for field in ("persona", "person") if field in touched]:
        raise RodokmenError(
            "already_identified",
            f"{e.id}: {', '.join(pair)} se úpravou nemění, jiná dvojice je jiné ztotožnění.",
            hint=f'tohle zamítni: rodokmen identify {e.id} --reject --reason "…", '
            'a správnou dvojici ztotožni: rodokmen identify VY OS --reason "…"',
        )
    if "state" in touched:
        raise RodokmenError(
            "already_identified",
            f"{e.id}: state se úpravou nemění, o ztotožnění rozhoduje identify (hlídá důvod a obrácené rozhodnutí).",
            hint=f"state z úpravy vynech a použij {decide_hint(e.id)}",
        )


def decide_hint(id: IdentificationId) -> str:
    """The command that changes the state of an existing identification."""
    return f'rodokmen identify {id} --accept|--reject --reason "…"'


def _check_media(tx: Transaction, u: Update, media: MediaFile) -> None:
    """What the update says about the file is true, and a private file is not published. The rest of an old record
    may change whatever its file is, and publishing of a private one may always be switched off."""
    if any(field in u.set or field in u.replace for field in _FILE_FIELDS):
        check_media_file(tx.root, media)
    elif any(field in u.set and getattr(media, field) for field in _PUBLISHING):
        check_media_path(tx.root, Path(media.path))


def _as_sent(problems: tuple[str, ...], e: Entity, u: Update) -> list[str]:
    """`coverage.<n>` of the joined list as `append.coverage.<n>` of the sent one."""

    def sent(m: re.Match[str]) -> str:
        field = m[1]
        if field not in u.append:
            return m[0]
        return f"append.{field}.{int(m[2]) - len(cast(tuple[object, ...], getattr(e, field)))}"

    return [_ITEM.sub(sent, p) for p in problems]


def _problems(e: Entity, u: Update) -> list[str]:
    """What is wrong with the update before its values are validated, `<field>: <reason>` each."""
    # each once, however many of its items change; a list may also grow in the same update
    items = dict.fromkeys(c.field for c in u.change_items if c.field not in u.append)
    named = [*u.set, *u.append, *u.unset, *u.replace, *items]
    if not named:
        return ["(celek): úprava nic nemění (chybí set, append, unset, replace i change_items)"]
    fields = type(e).model_fields
    problems: list[str] = []
    for field, count in Counter(named).items():
        if field not in fields:
            known = ", ".join(f for f in fields if f not in _FIXED)
            problems.append(f"{field}: neznámé pole; {type(e).__name__} má {known}")
        elif field == "attribution" and field in u.set:
            if not is_reasoning_only(u.set[field]):
                problems.append(f'{field}: měnit nejde, jen úvaha: {{"reasoning": "uv-…"}} (null ji zruší)')
        elif field in _FIXED:
            problems.append(f"{field}: měnit nejde")
        elif count > 1:
            problems.append(
                f"{field}: je v úpravě víckrát, "
                "nech ho jen v jedné z částí set, append, unset, replace, change_items "
                "(spolu jdou jen append a change_items)"
            )
        elif field in u.append and not isinstance(getattr(e, field), tuple):
            problems.append(f"{field}: není seznam, append nejde; použij set")
        elif field in u.unset and fields[field].is_required():
            problems.append(f"{field}: povinné pole, unset nejde; použij set")
    return problems or item_problems(e, u.change_items)


def _bad_update(id: EntityId | SiteTextKey, problems: list[str] | tuple[str, ...]) -> RodokmenError:
    return RodokmenError(
        "bad_update", f"{id}: {'; '.join(problems)}", hint="oprav uvedená pole a pošli úpravu znovu; nic se nezapsalo"
    )
