"""Our people sorted against an imported tree (`classify_diff`), on an invented family.

The tree zd-0001 knows os-0001 (child), os-0002 (father), os-0003 (mother), os-0004 (their other child),
os-0005 and os-0006 (nobody's relatives), each as `ci-00000n` / `vy-00000n` / `@In@`.
"""

from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.exchange.export.diff import DiffClasses, DiffConflict, classify_diff, similar_personas
from rodokmen.exchange.export.families import families
from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import Couple, EventFact, EventValue, ParentChild, Person
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.enums import (
    Certainty,
    DateModifier,
    DateQuality,
    DetailKind,
    FactKind,
    IdentificationState,
    MediaKind,
    ParentKind,
    PersonaRelKind,
    PersonaRole,
    RecordKind,
    RecordState,
    Sex,
    SourceKind,
    SourceQuality,
)
from rodokmen.model.ids import Agent, MediaId, PersonaId, PersonId, RecordId, RelationshipId, SourceId
from rodokmen.model.kinds import Entity
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import ImportCounts, ImportRun, Persona, Record, Source
from rodokmen.model.text import Timestamp
from rodokmen.model.values import Attribution, DateDetail, PersonaRelation, SexDetail
from rodokmen.project import init_project, load_project
from rodokmen.storage.store import Store
from tests.factories import attr, birth, identification, parent_child, person, persona, record, source, write_entity

TREE = SourceId("zd-0001")
REGISTER = "zd-0002"
RUN = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
BEFORE, AFTER = RUN - timedelta(days=1), RUN + timedelta(days=1)
TWICE = (RUN - timedelta(days=9), RUN)

type Open = Callable[..., Store]


@pytest.fixture
def open_store(tmp_path: Path) -> Iterator[Open]:
    """Write the entities to a new project and open it; they must hold together (no integrity violation)."""
    opened: list[Store] = []

    def _open(*entities: Entity) -> Store:
        init_project(tmp_path, "Test")
        for e in entities:
            write_entity(tmp_path, e)
        store = Store.open(load_project(tmp_path))
        opened.append(store)
        assert store.integrity() == ()
        return store

    yield _open
    for s in opened:
        s.close()


def run(at: datetime, sha256: str | None = None) -> ImportRun:
    """Another file every time, unless `sha256` says otherwise."""
    counts = ImportCounts(
        records_new=0, records_updated=0, records_unchanged=0, records_removed=0, personas_new=0, surnames_new=0
    )
    return ImportRun(
        at=at,
        file="dokumenty/tree.ged",
        sha256=sha256 or f"{int(at.timestamp()):064x}",
        format="gedcom-5.5.1",
        counts=counts,
    )


def tree_source(*runs: datetime) -> Source:
    changes = {"kind": SourceKind.FAMILY_TREE, "quality": SourceQuality.AUTHORED, "imports": tuple(map(run, runs))}
    return evolve(source(str(TREE)), **changes)


def child_of(*parents: int, pedigree: ParentKind | None = None) -> tuple[PersonaRelation, ...]:
    kind = PersonaRelKind.CHILD_OF
    return tuple(PersonaRelation(to=PersonaId(f"vy-{n:06d}"), kind=kind, pedigree=pedigree) for n in parents)


def gen(year: int, modifier: DateModifier = DateModifier.EXACT, quality: DateQuality = DateQuality.STATED) -> GenDate:
    return GenDate(
        original=f"{modifier.value} {year}", modifier=modifier, quality=quality, start=PartialDate(year=year)
    )


def tree_person(
    n: int,
    *parents: int,
    born: GenDate | None = None,
    died: GenDate | None = None,
    sex: Sex | None = None,
    state: RecordState = RecordState.CURRENT,
) -> tuple[Record, Persona]:
    """Record and principal persona `n` of the tree, child of the personas `parents`."""
    rec = record(f"ci-{n:06d}", str(TREE), RecordKind.FAMILY_TREE_PERSON, external_ref=f"@I{n}@")
    details = (
        *((SexDetail(kind=DetailKind.SEX, value=sex),) if sex else ()),
        *((DateDetail(kind=DetailKind.BIRTH_DATE, value=born),) if born else ()),
        *((DateDetail(kind=DetailKind.DEATH_DATE, value=died),) if died else ()),
    )
    who = evolve(persona(f"vy-{n:06d}", rec.id, relations=child_of(*parents)), details=details)
    return evolve(rec, state=state), who


def linked(n: int, sex: Sex = Sex.M) -> tuple[Entity, ...]:
    """Our person `n`, accepted as the tree persona `n`."""
    return person(f"os-{n:04d}", sex), identification(f"zt-{n:04d}", f"vy-{n:06d}", f"os-{n:04d}")


def tree_family(*runs: datetime) -> tuple[Entity, ...]:
    return (
        tree_source(*runs),
        *tree_person(1, 2, 3),
        *tree_person(2),
        *tree_person(3),
        *tree_person(4, 2, 3),
        *tree_person(5),
        *tree_person(6),
        *linked(1),
        *linked(2),
        *linked(3, Sex.F),
        *linked(4, Sex.F),
        *linked(5),
        *linked(6),
    )


def parent(n: int, who: int, child: int, **changes: object) -> ParentChild:
    """`who` is the preferred biological parent of `child`, by the tree."""
    link = parent_child(f"vz-{n:06d}", f"os-{who:04d}", f"os-{child:04d}", preferred=True)
    return evolve(link, **({"evidence": (EvidenceRef(record=RecordId("ci-000001")),)} | changes))


def stamp(at: Timestamp | None, changed: Timestamp | None = None) -> Attribution:
    return Attribution(by=Agent("claude"), at=at, changed=changed)


def register(*, at: Timestamp | None = None, changed: Timestamp | None = None) -> tuple[Entity, ...]:
    """A parish register with one entry whose principal is our os-0005; only the record has a time."""
    return (
        source(REGISTER),
        evolve(record("ci-000050", REGISTER), attribution=stamp(at, changed)),
        persona("vy-000050", "ci-000050"),
        identification("zt-0050", "vy-000050", "os-0005"),
    )


def media(id: str, at: Timestamp | None) -> MediaFile:
    return MediaFile(
        id=MediaId(id),
        kind=MediaKind.PHOTO,
        path=f"media/{id}.jpg",
        sha256="0" * 64,
        size=1,
        mime="image/jpeg",
        attribution=stamp(at),
    )


def ids(*numbers: int) -> tuple[PersonId, ...]:
    return tuple(PersonId(f"os-{n:04d}") for n in numbers)


def everyone(store: Store) -> frozenset[PersonId]:
    return frozenset(PersonId(r[0]) for r in store.conn.execute("select id from person"))


def classify(store: Store, *, changed_since: date | None = None) -> DiffClasses:
    return classify_diff(store, TREE, everyone(store), changed_since=changed_since)


# --- in the tree, new, anchors ---------------------------------------------------------------------------------


def test_new_father_and_new_child_with_their_anchors(open_store: Open) -> None:
    store = open_store(
        *tree_family(),
        person("os-0010"),
        person("os-0011"),
        parent(1, 10, 5),  # a father of os-0005
        parent(2, 6, 11),  # a child of os-0006
    )
    d = classify(store)
    assert d.new == ids(10, 11)
    assert d.anchors == ids(5, 6)
    assert d.in_tree == {p: (PersonaId(f"vy-{n:06d}"),) for n, p in enumerate(ids(1, 2, 3, 4, 5, 6), 1)}
    assert (d.changed, d.occupied, d.maybe_occupied, d.similar, d.conflicts) == ((), {}, {}, {}, ())


def test_whole_family_of_a_new_child_is_anchored(open_store: Open) -> None:
    family = [parent(n, p, c) for n, (p, c) in enumerate([(2, 1), (3, 1), (2, 4), (3, 4), (2, 10), (3, 10)], 1)]
    assert classify(open_store(*tree_family(), person("os-0010"), *family)).anchors == ids(1, 2, 3, 4)


def test_half_sibling_is_in_another_family(open_store: Open) -> None:
    links = [parent(1, 2, 1), parent(2, 3, 1), parent(3, 2, 10)]
    assert classify(open_store(*tree_family(), person("os-0010"), *links)).anchors == ids(2)


def test_new_partner_anchors_the_other_one(open_store: Open) -> None:
    def couple(n: int, a: int, b: int, certainty: Certainty) -> Couple:
        evidence = (EvidenceRef(record=RecordId("ci-000001")),)
        partners = (PersonId(f"os-{a:04d}"), PersonId(f"os-{b:04d}"))
        rid = RelationshipId(f"vz-{n:06d}")
        return Couple(id=rid, partners=partners, certainty=certainty, evidence=evidence, attribution=attr())

    store = open_store(
        *tree_family(),
        person("os-0010", Sex.F),
        couple(1, 5, 10, Certainty.PROBABLE),
        couple(2, 6, 10, Certainty.DISPROVED),
    )
    assert classify(store).anchors == ids(5)


def test_anchors_are_the_members_of_the_exported_families(open_store: Open) -> None:
    """An adoptive father who is a couple with the mother uses their family, so their other child is an anchor too."""
    wedded = Couple(
        id=RelationshipId("vz-000009"),
        partners=(PersonId("os-0002"), PersonId("os-0003")),
        certainty=Certainty.PROBABLE,
        evidence=(EvidenceRef(record=RecordId("ci-000001")),),
        attribution=attr(),
    )
    adopted = parent(1, 2, 10, kind=ParentKind.ADOPTIVE, preferred=False)
    links = (adopted, parent(2, 3, 10), parent(3, 2, 1), parent(4, 3, 1))
    store = open_store(*tree_family(), person("os-0010"), wedded, *links)
    d = classify(store)
    members = {m for f in families(store, everyone(store)).families if set(d.new) & {*f.members} for m in f.members} - {
        *d.new
    }
    assert set(d.anchors) == members == set(ids(1, 2, 3))


def test_links_that_make_no_family(open_store: Open) -> None:
    store = open_store(
        *tree_family(),
        *(person(f"os-{n:04d}") for n in (10, 11, 12, 13)),
        parent(1, 10, 1, preferred=False, certainty=Certainty.DISPROVED),
        parent(2, 11, 4),
        parent(3, 12, 6, preferred=False),  # only a candidate beside the preferred os-0005
        parent(4, 5, 6),
        parent(5, 13, 5, kind=ParentKind.STEP),
    )
    assert classify(store).anchors == ids(4)


def test_adoptive_parent_makes_a_family_and_is_not_in_a_taken_place(open_store: Open) -> None:
    store = open_store(*tree_family(), person("os-0010"), parent(1, 10, 1, kind=ParentKind.ADOPTIVE, preferred=False))
    d = classify(store)
    assert (d.anchors, d.occupied) == (ids(1), {})


def test_only_an_accepted_current_principal_is_in_the_tree(open_store: Open) -> None:
    family = record("ci-000020", str(TREE), RecordKind.FAMILY_TREE_FAMILY, external_ref="@F1@")
    store = open_store(
        tree_source(),
        source(REGISTER),
        *tree_person(1),
        *tree_person(2, state=RecordState.REMOVED_IN_SOURCE),
        person("os-0001"),
        identification("zt-0001", "vy-000001", "os-0001", IdentificationState.PROPOSED),
        *linked(2),
        person("os-0003"),  # only the husband of a family
        family,
        evolve(persona("vy-000020", "ci-000020"), role=PersonaRole.HUSBAND),
        identification("zt-0020", "vy-000020", "os-0003"),
        person("os-0004"),  # in another source
        record("ci-000050", REGISTER),
        persona("vy-000050", "ci-000050"),
        identification("zt-0050", "vy-000050", "os-0004"),
    )
    d = classify(store)
    assert (d.new, d.in_tree) == (ids(1, 2, 3, 4), {})


def test_lost_identifications_of_new_people(open_store: Open) -> None:
    gone = tree_person(7, state=RecordState.REMOVED_IN_SOURCE)
    store = open_store(*tree_family(), *gone, *linked(7), *tree_person(8), *linked(8))
    assert classify(store).lost == {PersonId("os-0007"): (PersonaId("vy-000007"),)}
    store.conn.execute("delete from persona where id = 'vy-000008'")
    assert tuple(classify(store).lost) == ids(7, 8)


def test_persons_limit_everything(open_store: Open) -> None:
    store = open_store(
        *tree_family(), person("os-0010"), person("os-0011"), parent(1, 10, 5), parent(2, 6, 11), parent(3, 10, 6)
    )
    d = classify_diff(store, TREE, frozenset(ids(5, 6, 11)))
    assert (d.new, d.anchors, tuple(d.in_tree)) == (ids(11), ids(6), ids(5, 6))


def test_unknown_source_is_an_error(open_store: Open) -> None:
    with pytest.raises(RodokmenError) as e:
        classify_diff(open_store(*tree_family()), SourceId("zd-0099"), frozenset())
    assert e.value.code == "not_found"


# --- changed ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("at", "changed", "expected"),
    [
        (AFTER, None, ids(5)),
        (BEFORE, None, ()),
        (RUN, None, ()),
        (None, None, ()),
        (BEFORE, AFTER, ids(5)),
        (AFTER.date(), None, ids(5)),
        (RUN.date(), None, ()),  # the same day without a time: cannot be told, so old
    ],
)
def test_changed_by_a_record_since_the_last_import(
    open_store: Open, at: datetime | date | None, changed: datetime | None, expected: tuple[PersonId, ...]
) -> None:
    store = open_store(*tree_family(*TWICE), *register(at=at, changed=changed))
    assert classify(store).changed == expected


def test_the_day_of_the_import_is_the_local_one(open_store: Open) -> None:
    """Imported after midnight here, still the day before in UTC; a bare date of that day is not known to be later."""
    midnight = datetime(2026, 3, 1, 23, 30, tzinfo=UTC)
    store = open_store(*tree_family(BEFORE, midnight), *register(at=date(2026, 3, 2)))
    assert classify(store).changed == ()


@pytest.mark.parametrize("runs", [(), (RUN,)])
@pytest.mark.parametrize("at", [BEFORE, None])
def test_before_the_second_import_everything_counts(
    open_store: Open, runs: tuple[datetime, ...], at: datetime | None
) -> None:
    """Nothing could have been merged between two imports yet; the time does not matter."""
    d = classify(open_store(*tree_family(*runs), *register(at=at)))
    assert (d.changed, d.counted_since) == (ids(5), None)


@pytest.mark.parametrize(
    ("files", "since"),
    [("a", None), ("aa", None), ("aaa", None), ("ab", 1), ("abb", 1), ("aab", 2), ("aba", 2)],
)
def test_the_same_file_again_is_no_other_import(open_store: Open, files: str, since: int | None) -> None:
    """What was found out between two imports of one file is not in the tree."""
    times = [RUN + timedelta(days=n) for n in range(len(files))]
    runs = tuple(run(at, file * 64) for at, file in zip(times, files, strict=True))
    tree = [evolve(e, imports=runs) if isinstance(e, Source) else e for e in tree_family()]
    d = classify(open_store(*tree, *register(at=times[-1] + timedelta(days=1))))
    assert (d.changed, d.counted_since) == (ids(5), None if since is None else times[since])


@pytest.mark.parametrize("runs", [(), (RUN,), TWICE])
@pytest.mark.parametrize(
    ("at", "days", "found"),
    [(BEFORE, 0, True), (BEFORE, 1, False), (BEFORE.date(), 0, True), (BEFORE.date(), 1, False), (None, 0, False)],
)
def test_changed_since_a_day(
    open_store: Open, runs: tuple[datetime, ...], at: datetime | date | None, days: int, found: bool
) -> None:
    """The day itself counts, whatever the imports say."""
    since = clock.local(BEFORE).date() + timedelta(days=days)
    store = open_store(*tree_family(*runs), *register(at=at))
    assert classify(store, changed_since=since).changed == (ids(5) if found else ())


def test_a_new_identification_with_an_old_record_is_a_change(open_store: Open) -> None:
    old = register(at=BEFORE)
    store = open_store(*tree_family(*TWICE), *old[:-1], evolve(old[-1], attribution=stamp(AFTER)))
    assert classify(store).changed == ids(5)


def test_changes_through_facts_and_relationships(open_store: Open) -> None:
    outside = (EvidenceRef(record=RecordId("ci-000050")),)
    late = stamp(AFTER)
    facts = [
        evolve(birth("tv-000001", "os-0001", evidence=outside), attribution=late),
        evolve(birth("tv-000002", "os-0002", evidence=outside), attribution=late, certainty=Certainty.DISPROVED),
        evolve(birth("tv-000003", "os-0006", evidence=(EvidenceRef(record=RecordId("ci-000006")),)), attribution=late),
    ]
    store = open_store(
        *tree_family(*TWICE),
        source(REGISTER),
        record("ci-000050", REGISTER),
        *facts,
        parent(1, 3, 4, evidence=outside, attribution=late),
    )
    assert classify(store).changed == ids(1, 3, 4)


def test_changes_through_media(open_store: Open) -> None:
    photo_of = {"os-0001": "so-000001", "os-0002": "so-000002"}
    with_media = [
        evolve(e, media=(photo_of[e.id],)) if isinstance(e, Person) and e.id in photo_of else e
        for e in tree_family(*TWICE)
    ]
    entry = register(at=BEFORE)
    store = open_store(
        *with_media,
        media("so-000001", AFTER),
        media("so-000002", BEFORE),
        media("so-000003", AFTER),
        entry[0],
        evolve(entry[1], media=("so-000003",)),  # a new scan of an old record
        *entry[2:],
    )
    assert classify(store).changed == ids(1, 5)


def test_an_anchor_with_news_is_in_both_classes(open_store: Open) -> None:
    store = open_store(*tree_family(*TWICE), *register(at=AFTER), person("os-0010"), parent(1, 10, 5))
    d = classify(store)
    assert (d.anchors, d.changed) == (ids(5), ids(5))


def test_a_new_person_is_never_changed(open_store: Open) -> None:
    entry = register(at=AFTER)
    store = open_store(tree_source(*TWICE), person("os-0005"), *entry)
    assert classify(store).changed == ()


# --- occupied and similar --------------------------------------------------------------------------------------


def tree_child_of(*parents: tuple[Record, Persona]) -> tuple[Entity, ...]:
    """os-0001 is in the tree, a child of `parents` there; our os-0010 (father) and os-0011 (mother) are new."""
    numbers = [who.id.number for _, who in parents]
    return (
        tree_source(),
        *tree_person(1, *numbers),
        *(e for p in parents for e in p),
        *linked(1),
        person("os-0010"),
        person("os-0011", Sex.F),
        parent(1, 10, 1),
        parent(2, 11, 1),
    )


def places(**taken: str) -> dict[PersonId, PersonaId]:
    return {PersonId({"father": "os-0010", "mother": "os-0011"}[k]): PersonaId(v) for k, v in taken.items()}


@pytest.mark.parametrize(
    ("sexes", "occupied", "maybe"),
    [
        ((Sex.F, Sex.M), places(father="vy-000003", mother="vy-000002"), {}),
        ((None, Sex.F), places(father="vy-000002", mother="vy-000003"), {}),  # the other place is what is left
        ((Sex.U, Sex.M), places(father="vy-000003", mother="vy-000002"), {}),
        ((Sex.F,), places(mother="vy-000002"), {}),  # the place of the father is free
        ((None, None), places(father="vy-000002", mother="vy-000002"), {}),  # both taken, by whom is not known
        ((None,), {}, places(father="vy-000002", mother="vy-000002")),  # one of the two places
        ((Sex.U,), {}, places(father="vy-000002", mother="vy-000002")),
    ],
)
def test_place_taken_in_the_tree(
    open_store: Open,
    sexes: tuple[Sex | None, ...],
    occupied: dict[PersonId, PersonaId],
    maybe: dict[PersonId, PersonaId],
) -> None:
    d = classify(open_store(*tree_child_of(*(tree_person(n, sex=sex) for n, sex in enumerate(sexes, 2)))))
    assert (d.occupied, d.maybe_occupied) == (occupied, maybe)


def test_sex_of_our_person_when_the_tree_gives_none(open_store: Open) -> None:
    d = classify(open_store(*tree_child_of(tree_person(2)), *linked(2, Sex.F)))
    assert (d.occupied, d.maybe_occupied) == (places(mother="vy-000002"), {})


def test_sex_in_the_tree_wins_over_our_person(open_store: Open) -> None:
    d = classify(open_store(*tree_child_of(tree_person(2, sex=Sex.M)), *linked(2, Sex.F)))
    assert d.occupied == places(father="vy-000002")


def test_the_unmatched_one_of_two_unknown_parents_is_named(open_store: Open) -> None:
    d = classify(open_store(*tree_child_of(tree_person(2), tree_person(3)), *linked(2, Sex.U)))
    assert d.occupied == places(father="vy-000003", mother="vy-000003")


@pytest.mark.parametrize("one_parent", [True, False])
def test_new_parent_of_unknown_sex(open_store: Open, one_parent: bool) -> None:
    tree_parents = (tree_person(2, sex=Sex.M), tree_person(3, sex=Sex.F))[: 1 if one_parent else 2]
    child = tree_person(1, *(who.id.number for _, who in tree_parents))
    parents = [e for p in tree_parents for e in p]
    store = open_store(tree_source(), *child, *parents, *linked(1), person("os-0010", Sex.U), parent(1, 10, 1))
    d = classify(store)
    there = places(father="vy-000002")
    assert (d.occupied, d.maybe_occupied) == (({}, there) if one_parent else (there, {}))


def test_a_certain_place_beats_a_possible_one(open_store: Open) -> None:
    store = open_store(
        *tree_child_of(tree_person(2)), *tree_person(4, 5), *tree_person(5, sex=Sex.M), *linked(4), parent(3, 10, 4)
    )
    d = classify(store)
    assert (d.occupied, d.maybe_occupied) == (places(father="vy-000005"), places(mother="vy-000002"))


@pytest.mark.parametrize(
    ("kind", "taken"),
    [
        (ParentKind.BIOLOGICAL, True),
        (ParentKind.PUTATIVE, True),
        (ParentKind.UNKNOWN, True),
        (ParentKind.ADOPTIVE, False),
        (ParentKind.FOSTER, False),
        (ParentKind.STEP, False),
    ],
)
def test_new_parent_of_the_birth_family(open_store: Open, kind: ParentKind, taken: bool) -> None:
    def new_father(*tree_parent: tuple[Record, Persona]) -> tuple[Entity, ...]:
        link = parent(1, 10, 1, kind=kind, preferred=kind is ParentKind.BIOLOGICAL)
        child = tree_person(1, *(who.id.number for _, who in tree_parent))
        return (tree_source(), *child, *(e for p in tree_parent for e in p), *linked(1), person("os-0010"), link)

    assert classify(open_store(*new_father(tree_person(2, sex=Sex.M)))).occupied == (
        places(father="vy-000002") if taken else {}
    )


@pytest.mark.parametrize("kind", [ParentKind.PUTATIVE, ParentKind.UNKNOWN])
def test_new_putative_or_unknown_parent_may_be_in_a_taken_place(open_store: Open, kind: ParentKind) -> None:
    store = open_store(
        tree_source(),
        *tree_person(1, 2),
        *tree_person(2),
        *linked(1),
        person("os-0010"),
        parent(1, 10, 1, kind=kind, preferred=False),
    )
    assert classify(store).maybe_occupied == places(father="vy-000002")


def with_pedigrees(child_parents: dict[int, ParentKind | None], sexes: dict[int, Sex | None]) -> tuple[Entity, ...]:
    """`tree_child_of` with a pedigree on each link of os-0001 to its tree parents."""
    relations = tuple(link for n, pedigree in child_parents.items() for link in child_of(n, pedigree=pedigree))
    entities = tree_child_of(*(tree_person(n, sex=sexes[n]) for n in child_parents))
    return tuple(
        evolve(e, relations=relations) if isinstance(e, Persona) and e.id == "vy-000001" else e for e in entities
    )


@pytest.mark.parametrize(
    ("pedigree", "sure", "maybe"),
    [
        (None, True, False),
        (ParentKind.BIOLOGICAL, True, False),
        (ParentKind.PUTATIVE, True, False),
        (ParentKind.UNKNOWN, False, True),
        (ParentKind.ADOPTIVE, False, False),
        (ParentKind.FOSTER, False, False),
        (ParentKind.STEP, False, False),
    ],
)
def test_pedigree_of_the_tree_parent(open_store: Open, pedigree: ParentKind | None, sure: bool, maybe: bool) -> None:
    d = classify(open_store(*with_pedigrees({2: pedigree}, {2: Sex.M})))
    there = places(father="vy-000002")
    assert (d.occupied, d.maybe_occupied) == (there if sure else {}, there if maybe else {})


def test_a_parent_of_unknown_pedigree_proves_nothing_about_the_other(open_store: Open) -> None:
    # vy-000002 need not be a parent by birth, so vy-000003 of unknown sex may be either parent
    d = classify(open_store(*with_pedigrees({2: ParentKind.UNKNOWN, 3: None}, {2: Sex.F, 3: None})))
    assert (d.occupied, d.maybe_occupied) == ({}, places(father="vy-000003", mother="vy-000002"))


@pytest.mark.parametrize("unknown_first", [True, False])
def test_a_link_stated_twice_does_not_depend_on_the_order(open_store: Open, unknown_first: bool) -> None:
    links = (*child_of(2, pedigree=ParentKind.UNKNOWN), *child_of(2, pedigree=ParentKind.BIOLOGICAL))
    relations = links if unknown_first else links[::-1]
    entities = [
        evolve(e, relations=relations) if isinstance(e, Persona) and e.id == "vy-000001" else e
        for e in tree_child_of(tree_person(2, sex=Sex.M))
    ]
    d = classify(open_store(*entities))
    assert (d.occupied, d.maybe_occupied) == (places(father="vy-000002"), {})


def test_two_fathers_in_the_tree_leave_the_place_of_a_new_parent_of_unknown_sex_open(open_store: Open) -> None:
    store = open_store(
        tree_source(),
        *tree_person(1, 2, 3),
        *tree_person(2, sex=Sex.M),
        *tree_person(3, sex=Sex.M),
        *linked(1),
        person("os-0010", Sex.U),
        parent(1, 10, 1),
    )
    d = classify(store)
    assert (d.occupied, d.maybe_occupied) == ({}, places(father="vy-000002"))


def test_the_unmatched_one_of_two_fathers_is_named(open_store: Open) -> None:
    fathers = tree_person(2, sex=Sex.M), tree_person(3, sex=Sex.M)
    d = classify(open_store(*tree_child_of(*fathers), *linked(2)))
    assert d.occupied == places(father="vy-000003")


def test_a_parent_removed_from_the_tree_leaves_the_place_free(open_store: Open) -> None:
    store = open_store(
        tree_source(),
        *tree_person(1, 2),
        *tree_person(2, state=RecordState.REMOVED_IN_SOURCE),
        *linked(1),
        person("os-0010"),
        parent(1, 10, 1),
    )
    d = classify(store)
    assert (d.occupied, d.maybe_occupied) == ({}, {})


def test_only_parents_take_a_place(open_store: Open) -> None:
    rec, who = tree_person(1)
    sibling = PersonaRelation(to=PersonaId("vy-000002"), kind=PersonaRelKind.SIBLING_OF)
    child = (rec, evolve(who, relations=(sibling,)))
    store = open_store(tree_source(), *child, *tree_person(2), *linked(1), person("os-0010"), parent(1, 10, 1))
    d = classify(store)
    assert (d.occupied, d.maybe_occupied) == ({}, {})


def test_similar_asks_only_about_new_people(open_store: Open) -> None:
    store = open_store(
        *tree_family(),
        *tree_person(7, sex=Sex.M),
        *tree_person(8),
        *tree_person(9, 7),
        *linked(9),
        person("os-0010"),
        person("os-0011"),
        parent(1, 10, 9),
    )
    asked: list[PersonId] = []

    def similar_of(who: PersonId) -> tuple[PersonaId, ...]:
        asked.append(who)
        # vy-000001 is somebody else already, vy-000007 stands in the place of os-0010
        return tuple(PersonaId(p) for p in ("vy-000008", "vy-000007", "vy-000001")) if who == "os-0010" else ()

    d = classify_diff(store, TREE, everyone(store), similar_of=similar_of)
    assert asked == list(ids(10, 11))
    assert d.occupied == {PersonId("os-0010"): PersonaId("vy-000007")}
    assert d.similar == {PersonId("os-0010"): (PersonaId("vy-000008"),)}


# --- conflicts -------------------------------------------------------------------------------------------------


def dated(n: int, kind: FactKind, when: GenDate, **changes: object) -> EventFact:
    base = birth(f"tv-{n:06d}", "os-0001", evidence=(EvidenceRef(record=RecordId("ci-000001")),))
    return evolve(base, **({"kind": kind, "certainty": Certainty.DOCUMENTED, "value": EventValue(date=when)} | changes))


def test_conflicts_of_birth_and_death(open_store: Open) -> None:
    store = open_store(
        tree_source(),
        *tree_person(1, born=gen(1851), died=gen(1899)),
        *linked(1),
        dated(1, FactKind.BIRTH, gen(1850)),
        dated(2, FactKind.DEATH, gen(1900, DateModifier.AFTER)),
    )
    who, tree_persona = PersonId("os-0001"), PersonaId("vy-000001")
    assert classify(store).conflicts == (
        DiffConflict(person=who, persona=tree_persona, kind=FactKind.BIRTH, ours="exact 1850", tree="exact 1851"),
        DiffConflict(person=who, persona=tree_persona, kind=FactKind.DEATH, ours="after 1900", tree="exact 1899"),
    )


@pytest.mark.parametrize(
    "facts",
    [
        [dated(1, FactKind.BIRTH, gen(1850), certainty=Certainty.PROBABLE)],
        [dated(1, FactKind.BIRTH, gen(1850), negated=True)],
        [dated(1, FactKind.BIRTH, gen(1851))],
        [dated(1, FactKind.BIRTH, gen(1900, DateModifier.BEFORE))],
        [dated(1, FactKind.BIRTH, GenDate(original="nečitelné"))],
        [dated(1, FactKind.BIRTH, gen(1850), preferred=True), dated(2, FactKind.BIRTH, gen(1851))],
        [dated(1, FactKind.BAPTISM, gen(1850))],
    ],
    ids=["probable", "negated", "same", "overlap", "unreadable", "one of two agrees", "baptism"],
)
def test_no_conflict(open_store: Open, facts: list[EventFact]) -> None:
    store = open_store(tree_source(), *tree_person(1, born=gen(1851)), *linked(1), *facts)
    assert classify(store).conflicts == ()


def test_conflict_shows_the_preferred_fact(open_store: Open) -> None:
    store = open_store(
        tree_source(),
        *tree_person(1, born=gen(1870)),
        *linked(1),
        dated(1, FactKind.BIRTH, gen(1850)),
        dated(2, FactKind.BIRTH, gen(1851), preferred=True),
    )
    assert [c.ours for c in classify(store).conflicts] == ["exact 1851"]


@pytest.mark.parametrize(
    ("ours", "ours_quality", "tree", "tree_quality", "conflict"),
    [
        (1850, DateQuality.STATED, 1851, DateQuality.STATED, True),
        (1850, DateQuality.ABOUT, 1851, DateQuality.STATED, False),
        (1850, DateQuality.STATED, 1851, DateQuality.CALCULATED, False),
        (1850, DateQuality.ESTIMATED, 1855, DateQuality.STATED, False),
        (1850, DateQuality.ABOUT, 1856, DateQuality.STATED, True),  # 31 Dec 1850 to 1 Jan 1856: over 5 years
        (1856, DateQuality.STATED, 1850, DateQuality.ABOUT, True),
        (1855, DateQuality.STATED, 1850, DateQuality.ABOUT, False),
    ],
)
def test_an_inexact_date_needs_a_gap(
    open_store: Open, ours: int, ours_quality: DateQuality, tree: int, tree_quality: DateQuality, conflict: bool
) -> None:
    store = open_store(
        tree_source(),
        *tree_person(1, born=gen(tree, quality=tree_quality)),
        *linked(1),
        dated(1, FactKind.BIRTH, gen(ours, quality=ours_quality)),
    )
    assert bool(classify(store).conflicts) is conflict


def between(first: int, last: int) -> GenDate:
    return GenDate(
        original=f"{first}-{last}",
        modifier=DateModifier.BETWEEN,
        start=PartialDate(year=first),
        end=PartialDate(year=last),
    )


@pytest.mark.parametrize(
    ("tree", "conflict"),
    [
        (gen(1855, DateModifier.AFTER), False),
        (gen(1856, DateModifier.AFTER), True),
        (gen(1845, DateModifier.BEFORE), False),
        (gen(1844, DateModifier.BEFORE), True),
        (between(1855, 1860), False),
        (between(1856, 1860), True),
        (between(1840, 1844), True),
    ],
)
def test_the_gap_of_an_inexact_date_from_a_range(open_store: Open, tree: GenDate, conflict: bool) -> None:
    about_1850 = dated(1, FactKind.BIRTH, gen(1850, quality=DateQuality.ABOUT))
    store = open_store(tree_source(), *tree_person(1, born=tree), *linked(1), about_1850)
    assert bool(classify(store).conflicts) is conflict


# --- speed ---


def test_no_query_goes_through_the_records_of_the_tree_for_every_row(open_store: Open) -> None:
    store = open_store(*tree_family(RUN), person("os-0010"), parent(1, 10, 5))
    asked: list[str] = []
    store.conn.set_trace_callback(asked.append)
    similar_personas(store, TREE)
    classify(store)
    store.conn.set_trace_callback(None)
    queries = [q for q in asked if "r.source =" in q]
    assert len(queries) >= 3
    for query in queries:
        plan = [str(row[3]) for row in store.conn.execute(f"explain query plan {query}")]
        assert not any("(source=" in step for step in plan), plan
        assert not any(step.startswith("SCAN") for step in plan[1:]), plan
