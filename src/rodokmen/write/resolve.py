"""From a finding to entities: local keys become IDs, drafts become validated entities."""

import json
import re
from collections import Counter
from collections.abc import Callable, Mapping

from pydantic import AwareDatetime, JsonValue, ValidationError

from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.ids import Agent, EntityId, PersonId, id_sort_key
from rodokmen.model.kinds import Entity, EntityKind, decode_entity
from rodokmen.model.values import Attribution
from rodokmen.write.checks import is_reasoning_only
from rodokmen.write.finding import Draft, Finding, LocalKey, SearchStep, replace_references
from rodokmen.write.problems import describe_errors

_FILLED_IN = ("id", "attribution")
_COVER = re.compile(r"^cover\.(\d+)(?:\.|: )")


def resolve_keys(
    finding: Finding, new_id: Callable[[EntityKind], EntityId]
) -> tuple[dict[LocalKey, EntityId], Finding]:
    """IDs of all drafts in their order and the finding with IDs in place of the references.

    A draft without a key has its ID under `#<position>` (from 1); nothing can refer to it. The drafts keep their
    `key`, `build_entities` finds their IDs by it. All keys are checked before the first ID is used up."""
    _check_drafts(finding.drafts)
    _check_references(finding)
    ids = {_label(n, d): new_id(d.kind) for n, d in enumerate(finding.drafts, 1)}
    return ids, _replace_keys(finding, lambda key: str(ids[key]))


def build_entities(
    finding: Finding, ids: Mapping[LocalKey, EntityId], by: Agent, now: AwareDatetime
) -> tuple[Entity, ...]:
    """Entities of all drafts of a finding from `resolve_keys`; the error lists the problems of all drafts at once."""
    attribution: dict[str, JsonValue] = Attribution(by=by, at=now).model_dump(mode="json", exclude_defaults=True)
    entities: list[Entity] = []
    problems: list[str] = []
    for n, draft in enumerate(finding.drafts, 1):
        label = _label(n, draft)
        if not isinstance(draft.data, dict):
            problems.append(f"{label}: data: čekám objekt s poli entity")
            continue
        said = draft.data.get("attribution")
        allowed = ("attribution",) if is_reasoning_only(said) else ()
        if filled_in := [f for f in _FILLED_IN if f in draft.data and f not in allowed]:
            problems += [f"{label}: {f}: doplňuje aplikace, do konceptu nepatří" for f in filled_in]
            continue
        fields = _sort_partners(draft.data) if draft.kind is EntityKind.COUPLE else draft.data
        data: dict[str, JsonValue] = {**fields, "id": str(ids[label]), "attribution": attribution}
        if isinstance(said, dict):
            data["attribution"] = {**attribution, **said}
        try:
            entities.append(decode_entity(draft.kind, json.dumps(data).encode()))
        except ValidationError as exc:
            problems += [f"{label}: {problem}" for problem in describe_errors(exc, data)]
    if problems:
        raise _invalid_draft(problems)
    return tuple(entities)


def _label(position: int, draft: Draft) -> str:
    return draft.key or f"#{position}"


def _check_drafts(drafts: tuple[Draft, ...]) -> None:
    counts = Counter(d.key for d in drafts if d.key)
    if duplicates := [key for key, n in counts.items() if n > 1]:
        raise RodokmenError(
            "duplicate_key",
            f"Klíč má víc konceptů: {', '.join(duplicates)}",
            hint="dej každému konceptu vlastní klíč; nic se nezapsalo",
        )
    if site_texts := [_label(n, d) for n, d in enumerate(drafts, 1) if d.kind is EntityKind.SITE_TEXT]:
        raise RodokmenError(
            "invalid_draft",
            "; ".join(f"{label}: kind: site_text nemá ID a jako koncept se nezapisuje" for label in site_texts),
            hint="text webu uprav: rodokmen edit intro (nebo footer); koncept vynech, nic se nezapsalo",
        )


def _check_references(finding: Finding) -> None:
    defined = {d.key for d in finding.drafts}
    unknown: dict[str, None] = {}  # ordered set

    def note_unknown(key: str) -> str:
        if key not in defined:
            unknown[key] = None
        return key

    _replace_keys(finding, note_unknown)
    if unknown:
        known = ", ".join(sorted(k for k in defined if k)) or "žádné"
        raise RodokmenError(
            "unresolved_key",
            f"Neznámé lokální klíče: {', '.join(unknown)}",
            hint=f"klíč musí mít některý koncept v poli key (malá písmena bez diakritiky, číslice, _), "
            f"značka má tvar {{@klíč}}, {{@klíč|text}} nebo {{@klíč:roky}}; "
            f"definované: {known}; nic se nezapsalo",
        )


def _replace_keys(finding: Finding, replace: Callable[[str], str]) -> Finding:
    return Finding(
        drafts=tuple(Draft(kind=d.kind, key=d.key, data=replace_references(d.data, replace)) for d in finding.drafts),
        updates=tuple(
            evolve(
                u,
                set={field: replace_references(v, replace) for field, v in u.set.items()},
                append={field: tuple(replace_references(v, replace) for v in vs) for field, vs in u.append.items()},
                change_items=tuple(
                    evolve(c, set={key: replace_references(v, replace) for key, v in c.set.items()})
                    for c in u.change_items
                ),
                replace={
                    field: tuple(evolve(r, new=replace_references(r.new, replace)) for r in rs)
                    for field, rs in u.replace.items()
                },
            )
            for u in finding.updates
        ),
        search=_replace_in_step(finding.search, replace) if finding.search else None,
    )


def _replace_in_step(step: SearchStep, replace: Callable[[str], str]) -> SearchStep:
    """With the last reference gone every coverage is validated, so only `cover` can be wrong here."""
    dumped: dict[str, JsonValue] = step.model_dump(mode="json")
    data = {field: replace_references(v, replace) for field, v in dumped.items()}
    try:
        return SearchStep.model_validate(data)
    except ValidationError as exc:
        raise _invalid_draft(
            [_COVER.sub(lambda m: f"cover #{int(m[1]) + 1}: ", p) for p in describe_errors(exc, data)]
        ) from exc


def _sort_partners(data: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """`Couple.partners` sorted by ID: who writes with local keys does not know the order of the new IDs."""
    partners = data.get("partners")
    if not isinstance(partners, list):
        return data
    try:
        ids = sorted((PersonId(p) for p in partners if isinstance(p, str)), key=id_sort_key)
    except ValueError:
        return data  # validation names the problem, with the index the writer sent
    return {**data, "partners": [str(i) for i in ids]} if len(ids) == len(partners) else data


def _invalid_draft(problems: list[str]) -> RodokmenError:
    return RodokmenError(
        "invalid_draft",
        "; ".join(problems),
        hint="oprav uvedená pole a pošli celý nález znovu; nic se nezapsalo",
    )
