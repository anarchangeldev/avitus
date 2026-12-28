"""Writing a whole finding in one transaction (plan 4, decision 3)."""

from collections import Counter
from collections.abc import Callable, Sequence

from pydantic import AwareDatetime, JsonValue, ValidationError

from rodokmen.errors import RodokmenError
from rodokmen.model.common import MediaFile, Place, Surname
from rodokmen.model.conclusions import AttributeFact, EventFact, Identification
from rodokmen.model.ids import Agent, SearchId, SourceId, SurnameId
from rodokmen.model.kinds import Entity, EntityKind, entity_key, id_class, kind_of
from rodokmen.model.research import Lead
from rodokmen.model.sources import Source
from rodokmen.output import Output, with_note
from rodokmen.queries.facts import AnyFact
from rodokmen.queries.house_places import unlocated
from rodokmen.queries.similar_names import SimilarNames
from rodokmen.rules.warnings.forgotten import lacks_surnames, reminders
from rodokmen.rules.warnings.same_source import same_hint, same_message, same_sources
from rodokmen.rules.warnings.stale_texts import texts_to_recheck
from rodokmen.storage.layout import entity_path
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.checks import check_preference, check_reason
from rodokmen.write.conclusions import check_new_identifications
from rodokmen.write.edit import Update, apply_update
from rodokmen.write.finding import Finding
from rodokmen.write.json_input import BadJson, parse_json
from rodokmen.write.media import check_new_media
from rodokmen.write.media_file import check_media_file
from rodokmen.write.problems import describe_errors, note_failure, note_unfinished
from rodokmen.write.redirects import check_references
from rodokmen.write.resolve import build_entities, resolve_keys
from rodokmen.write.search import apply_search_step, finish_search_step

_DONE = "Nález je zapsaný, znovu ho neposílej."
_SIMILAR_SHOWN = 3  # the rest is in `surname similar`


class FindingResult(Output):
    created: dict[str, str]  # local key -> ID; a draft without a key is "#<position>", from 1
    updated: tuple[str, ...]
    search: SearchId | None
    written: int  # files
    note: str | None = None  # the data are written, but something after them failed
    reminders: tuple[str, ...] = ()  # what is easily forgotten; nothing has to be done

    def as_text(self) -> str:
        lines = [f"Zapsáno souborů: {self.written}"]
        if self.created:
            lines.append(f"Nové: {', '.join(f'{key} = {id}' for key, id in self.created.items())}")
        if self.updated:
            lines.append(f"Upravené: {', '.join(self.updated)}")
        if self.search:
            lines.append(f"Hledání: {self.search}")
        lines += [f"Připomínka: {reminder}" for reminder in self.reminders]
        return with_note("\n".join(lines), self.note)


def parse_finding(data: bytes) -> Finding:
    """The finding from JSON; one that would write nothing is an error too."""
    raw: JsonValue = None
    if data.strip():
        try:
            raw = parse_json(data)
            finding = Finding.model_validate(raw)
        except BadJson as exc:
            raise _bad_finding(str(exc)) from exc
        except ValidationError as exc:
            raise _bad_finding("; ".join(describe_errors(exc, raw))) from exc
        step = finding.search
        if finding.drafts or finding.updates or (step and (step.cover or step.end)):
            return finding
    raise RodokmenError(
        "usage", "Nález je prázdný, není co zapsat.", hint="pošli aspoň drafts, updates nebo search s cover či end"
    )


def apply_finding(
    store: Store,
    finding: Finding,
    by: Agent,
    now: AwareDatetime,
    *,
    check: Callable[[Transaction], None] | None = None,
    updates_are_news: bool = True,
) -> FindingResult:
    """Write the drafts, then the updates, then the search step: everything, or nothing.

    An update sees the drafts and the updates before it, the search step sees them all. The current search and the
    log change only after the data are written; when that fails, the finding is still written, so the result says so
    in `note` instead of an error (a repeated write would create everything twice).

    `check` runs first, under the write lock: a caller who computed the finding from what it read before looks there
    whether that still holds. An error it raises stops the write, nothing is written.

    `updates_are_news=False` leaves `Attribution.changed` of the updated entities alone: what they get from a foreign
    tree is not to be offered to that tree as something new (`exchange.export.diff`)."""
    notes: list[str] = []
    with note_unfinished(_DONE, notes), store.transaction() as tx:
        if check is not None:
            check(tx)
        needed = Counter(id_class(d.kind) for d in finding.drafts if d.kind is not EntityKind.SITE_TEXT)
        ids, finding = resolve_keys(finding, lambda kind: tx.new_id(id_class(kind), block=needed[id_class(kind)]))
        entities = build_entities(finding, ids, by, now)
        for e in entities:
            tx.put(e)
        check_references(tx, entities)
        check_new_identifications(store, [e for e in entities if isinstance(e, Identification)])
        for e in entities:
            check_preference(None, e)
            check_reason(None, e)
        media = [e for e in entities if isinstance(e, MediaFile)]
        check_new_media(store, media)
        for m in media:
            check_media_file(store.root, m)
        updates = [_update(tx, u, by, now, is_news=updates_are_news) for u in finding.updates]
        search = apply_search_step(tx, finding.search, store.root, by, now) if finding.search else None
        redirects = tx.redirects()
    written = tx.result.written
    if finding.search and search:
        with note_failure(_DONE, notes):
            finish_search_step(store.root, finding.search, search, now, redirects)
    touched = [*entities, *updates]
    return FindingResult(
        created={key: str(id) for key, id in ids.items()},
        updated=tuple(dict.fromkeys(entity_key(e) for e in updates if _path(e) in written)),
        search=search,
        written=len(written),
        note="\n".join(notes) or None,
        reminders=(
            *reminders(
                store,
                touched,
                search_ended=finding.search is not None and finding.search.end is not None,
                lead_written=any(isinstance(e, Lead) for e in touched),
            ),
            *lacks_surnames(store, finding.search.coverages if finding.search else ()),
            *texts_to_recheck(store, touched),
            *_similar(store, {e.id for e in entities if isinstance(e, Surname)}),
            *_same_books(store, {e.id for e in entities if isinstance(e, Source)}),
            *_without_a_point(store, [e for e in touched if isinstance(e, EventFact | AttributeFact)]),
        ),
    )


def _without_a_point(store: Store, facts: Sequence[AnyFact]) -> list[str]:
    houses = unlocated(store, store.config, facts) if facts else {}
    names = [f"{store.get_as(Place, id).current_name} č. {n}" for id in houses for n in sorted(houses[id], key=int)]
    if not names:
        return []
    return [f"domy bez polohy na mapě: {', '.join(names)} → rodokmen place geocode --houses"]


def _similar(store: Store, new: set[SurnameId]) -> list[str]:
    """Surnames already in the register that the new ones may only be another spelling of."""
    pairs = SimilarNames(store).pairs(new)[:_SIMILAR_SHOWN] if new else []
    return [f"možná jeden rod: {pair.as_text()}" for pair in pairs]


def _same_books(store: Store, new: set[SourceId]) -> list[str]:
    """Sources already in the database that the new ones are only another entry of."""
    pairs = same_sources(store, new) if new else []
    return [f"{same_message(a, b)} → {same_hint(a, b)}" for a, b in pairs]


def _update(tx: Transaction, u: Update, by: Agent, now: AwareDatetime, *, is_news: bool) -> Entity:
    """`apply_update` whose error asks for the whole finding, not for the update alone."""
    try:
        return apply_update(tx, u, by, now, is_news=is_news)
    except RodokmenError as err:
        first = "oprav uvedená pole" if err.code == "bad_update" or not err.hint else err.hint
        hint = f"{first}; pak pošli celý nález znovu, nic se nezapsalo"
        raise RodokmenError(err.code, err.message, hint) from err


def _path(e: Entity) -> str:
    return str(entity_path(kind_of(e), entity_key(e)))


def _bad_finding(problem: str) -> RodokmenError:
    return RodokmenError("bad_finding", problem, hint="oprav uvedené místo a pošli celý nález znovu; nic se nezapsalo")
