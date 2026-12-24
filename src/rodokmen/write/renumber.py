"""A new ID for an entity: the way out of an add/add conflict of two clones (typy.md 9.2).

Two clones that each took the same ID wrote it into their references too, and nothing tells them apart afterwards.
So a renumber is right only where every reference to the ID means this one entity, i.e. on its branch before the
merge; a merge in progress, and one that already brought both entities together, are refused.
"""

import json
import re
from pathlib import Path, PurePosixPath
from typing import cast

from pydantic import JsonValue

from rodokmen.errors import RodokmenError
from rodokmen.git import git_output
from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import Couple
from rodokmen.model.enums import SiteTextKey
from rodokmen.model.ids import EntityId, PersonaId, PersonId, id_sort_key, parse_id
from rodokmen.model.kinds import Entity, decode_entity, kind_of, kinds_for_prefix
from rodokmen.model.lists import IdRedirect, OldUrl
from rodokmen.model.sources import Source
from rodokmen.storage.layout import entity_path, id_key
from rodokmen.storage.rows import MARK, list_refs, refs_of
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.redirects import get_exact

_NOTE = "přečíslováno: stejné ID vzniklo ve dvou klonech"
_UNFINISHED = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")
_ON_OWN_BRANCH = (
    "vrať se před sloučení a přečísluj na své větvi: {undo}, pak rodokmen renumber {id}, commit a slouč znovu"
)


class Renumbered(Frozen):
    old: str
    new: str
    references: tuple[str, ...]  # whose references changed: the other entities by ID, lists by name


def renumber(store: Store, tx: Transaction, old: EntityId) -> Renumbered:
    """Give the entity `old` a new ID in this transaction and point everything that names it there."""
    _check_git(store.root, old)
    entity = _existing(tx, old)
    new = _new_id(store, tx, old)
    references = repoint(store, tx, old, new)
    tx.delete(old)
    tx.put(_swapped(entity, old, new))
    tx.add_redirect(IdRedirect.model_validate({"old": old, "new": (new,), "note": _NOTE}))
    return Renumbered(old=old, new=new, references=references)


def repoint(store: Store, tx: Transaction, old: EntityId, new: EntityId) -> tuple[str, ...]:
    """Make everything that names `old` name `new`; whose references changed."""
    changed: list[str] = []
    for key in _referring(store, old):
        if key == old or (other := _load(store, tx, key)) is None:
            continue
        if (updated := _swapped(other, old, new)) != other:
            tx.put(updated)
            changed.append(key)
    changed += _swap_lists(tx, old, new)
    return tuple(sorted(changed, key=id_key))


def _existing(tx: Transaction, old: EntityId) -> Entity:
    try:
        return get_exact(tx, old)
    except RodokmenError as exc:
        if exc.code != "duplicate_id":  # both `vz` files: the sides are merged, their references are one
            raise
        raise _merged(old) from exc


def _new_id(store: Store, tx: Transaction, old: EntityId) -> EntityId:
    """Above the IDs of every branch too (the other clone's, once fetched), or the next merge clashes again."""
    folders = [str(entity_path(kind, "x").parent) for kind in kinds_for_prefix(old.prefix)]
    names = git_output(store.root, "log", "--all", "--format=", "--name-only", "--", *folders) or ""
    numbers = (int(m) for m in re.findall(rf"/{old.prefix}-(\d+)\.json", names))
    store.raise_counter(old.prefix, max(numbers, default=0))
    return tx.new_id(type(old))


def _check_git(root: Path, old: EntityId) -> None:
    paths = git_output(root, "rev-parse", *(a for name in _UNFINISHED for a in ("--git-path", name)))
    if paths is None:  # not a repository: there are no clones to clash
        return
    if any((root / path).exists() for path in paths.splitlines()):
        raise RodokmenError(
            "git_in_progress",
            f"V repozitáři je rozdělané sloučení (nebo rebase): odkazy na {old} z obou stran jsou už pohromadě "
            "a nejde poznat, které patří které entitě.",
            hint=_ON_OWN_BRANCH.format(undo="git merge --abort (u rebase git rebase --abort)", id=old),
        )
    if any(_versions_added(root, entity_path(kind, old)) > 1 for kind in kinds_for_prefix(old.prefix)):
        raise _merged(old)


def _versions_added(root: Path, path: PurePosixPath) -> int:
    """How many different files were ever added at `path` on the way to HEAD."""
    options = ("--full-history", "--diff-filter=A", "--format=", "--raw", "--no-abbrev")
    out = git_output(root, "log", "HEAD", *options, "--", str(path)) or ""
    return len({line.split()[3] for line in out.splitlines() if line.startswith(":")})


def _merged(old: EntityId) -> RodokmenError:
    return RodokmenError(
        "already_merged",
        f"{old} vzniklo dvakrát a obě strany už jsou sloučené: nejde poznat, které odkazy patří které entitě.",
        hint=_ON_OWN_BRANCH.format(undo="vrať sloučení (git reset na commit před ním)", id=old),
    )


def _referring(store: Store, old: EntityId) -> list[str]:
    """Keys of the entities that name `old`; the lists are rewritten on their own."""
    rows = store.conn.execute("select distinct src from ref where dst = ?", (old,))
    keys = {str(r[0]) for r in rows}
    if isinstance(old, PersonaId):  # the import history is not in the index (`rows.refs_of`)
        rows = store.conn.execute("select id from entity where kind = 'source'")
        keys |= {str(r[0]) for r in rows}
    return sorted((k for k in keys if "/" not in k), key=id_key)


def _load(store: Store, tx: Transaction, key: str) -> Entity | None:
    if key in SiteTextKey:
        return store.site_text(SiteTextKey(key))
    return tx.get(parse_id(key))


def _swapped(entity: Entity, old: EntityId, new: EntityId) -> Entity:
    """`entity` with `old` replaced by `new`: its own ID, the references and the marks in its texts."""
    data = cast(dict[str, JsonValue], entity.model_dump(mode="json"))
    if data.get("id") == old:
        data["id"] = new
    _set_references(data, refs_of(entity), old, new)
    if isinstance(entity, Couple) and len(entity.partners) == 2:  # they are kept in ID order
        partners = cast(list[str], data["partners"])
        ordered = sorted(partners, key=lambda p: id_sort_key(PersonId(p)))
        data["partners"] = [*ordered]
    if isinstance(entity, Source):
        for run in cast(list[dict[str, list[str]]], data["imports"]):
            run["edited"] = [new if p == old else p for p in run["edited"]]
    return decode_entity(kind_of(entity), _marks_swapped(data, old, new).encode())


def _swap_lists(tx: Transaction, old: EntityId, new: EntityId) -> list[str]:
    """Old URLs and earlier redirects that lead to the entity follow it; the names of the lists that changed."""
    redirects, old_urls = tx.redirects(), tx.old_urls()  # an earlier repoint may have changed them
    new_redirects = tuple(_swapped_item(r, list_refs((r,)), old, new) for r in redirects)
    new_old_urls = tuple(_swapped_item(u, list_refs((u,)), old, new) for u in old_urls)
    changed = [
        name
        for name, before, after in (
            ("id_redirects", redirects, new_redirects),
            ("old_urls", old_urls, new_old_urls),
        )
        if before != after
    ]
    if changed:
        tx.rewrite_lists(new_redirects, new_old_urls)
    return changed


def _swapped_item[I: (IdRedirect, OldUrl)](
    item: I, refs: tuple[tuple[str, str], ...], old: EntityId, new: EntityId
) -> I:
    data = cast(dict[str, JsonValue], item.model_dump(mode="json"))
    fields = tuple((target, path.removeprefix("0.")) for target, path in refs)
    _set_references(data, fields, old, new)
    return type(item).model_validate_json(_marks_swapped(data, old, new))


def _set_references(
    data: dict[str, JsonValue], refs: tuple[tuple[str, str], ...], old: EntityId, new: EntityId
) -> None:
    """Set the fields that `rows` found to refer to `old` (dotted paths, marks have none). A list of IDs that has
    `new` already names it once."""
    lists: list[list[object]] = []
    for target, path in refs:
        if target != old or path == MARK:
            continue
        *parents, last = path.split(".")
        at: object = data
        for step in parents:
            at = cast(list[object], at)[int(step)] if isinstance(at, list) else cast(dict[str, object], at)[step]
        if isinstance(at, list):
            cast(list[object], at)[int(last)] = str(new)
            lists.append(cast(list[object], at))
        else:
            cast(dict[str, object], at)[last] = str(new)
    for ids in lists:  # only now: the paths above are positions
        first = ids.index(str(new))
        ids[:] = [item for i, item in enumerate(ids) if i == first or item != str(new)]


def _marks_swapped(data: dict[str, JsonValue], old: EntityId, new: EntityId) -> str:
    """JSON of `data` with the marks `{old…}` pointing at `new`."""
    return re.sub(rf"\{{{old}(?=[|:}}])", f"{{{new}", json.dumps(data, ensure_ascii=False))
