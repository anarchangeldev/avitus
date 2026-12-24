"""`Fact.restriction` in the export: what is private stays at home, with what would tell it."""

import json
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path, PurePosixPath

import pytest
from typer.testing import Result

from rodokmen.exchange.export.build import ExportBuild, build_export, with_head
from rodokmen.exchange.export.options import ExportOptions
from rodokmen.gedcom.lines import GedNode, serialize
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import AttributeValue, EventValue, Person
from rodokmen.model.enums import (
    FactKind,
    LifeStatus,
    MediaKind,
    NameKind,
    NoteKind,
    ParentKind,
    PersonaRole,
    RecordKind,
    Restriction,
    Sex,
)
from rodokmen.model.family import Note
from rodokmen.model.ids import MediaId, NoteId, PersonId
from rodokmen.model.kinds import Entity
from rodokmen.model.sources import Record
from rodokmen.model.values import Age, SourceLocator, Transcript
from rodokmen.project import load_project
from rodokmen.rules.privacy import DEATHS
from rodokmen.storage.store import Store
from tests.exchange import export_project as fx
from tests.factories import attr
from tests.project import open_store

V551, V7 = GedcomVersion.V551, GedcomVersion.V7
MAN = "os-0010"
SECRET = "TAJ-"
WITHHELD = (Restriction.CONFIDENTIAL, Restriction.PRIVACY)


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Store]:
    root = fx.export_project(tmp_path / "p").root
    monkeypatch.chdir(root)
    for i in (20, 21):
        (root / f"media/obrazek-{i}.jpg").write_bytes(fx.JPEG)
    with open_store(load_project(root)) as store:
        put(
            store,
            fx.human(MAN, Sex.M, LifeStatus.DECEASED),
            fx.record(20, 1, RecordKind.DEATH, title="Úmrtí Karla"),
            fx.persona(20, 20, PersonaRole.DECEASED, "Karel"),
            fx.identified(20, MAN),
            fx.name(120, MAN, "Karel", "Tichý", fx.ev(20, 20)),
            fx.event(
                121,
                MAN,
                FactKind.DEATH,
                fx.ev(20, 20),
                EventValue(date=fx.day(1890, 3, 4), age=Age(original="47 let", years=47)),
            ),
        )
        yield store


def put(store: Store, *es: Entity) -> None:
    with store.transaction() as tx:
        for e in es:
            tx.put(e)


def built(store: Store, version: GedcomVersion = V551, **more: object) -> tuple[ExportBuild, str]:
    opts = ExportOptions.model_validate({"today": date(2026, 12, 20), "version": version, **more})
    build = build_export(store, opts)
    return build, serialize(with_head(build.records, opts), version).decode()


def man(build: ExportBuild, id: str = MAN) -> GedNode:
    return next(r for r in build.records if r.xref == f"@I{int(id[3:])}@")


def secret_record(id: int = 21, kind: RecordKind = RecordKind.BIRTH) -> tuple[Entity, ...]:
    """A record with a picture and the person in it; everything in it is secret."""
    return (
        fx.picture(20, "TAJ-Výřez", kind=MediaKind.CROP),
        Record.model_validate(
            {
                **fx.record(id, 1, kind, title="TAJ-Zápis", summary="TAJ-Shrnutí", note="TAJ-Okraj").__dict__,
                "locator": SourceLocator(frame="TAJ-7"),
                "date": fx.day(1843, 7, 9),
                "transcript": Transcript(original="TAJ-Přepis", czech="TAJ-Překlad"),
                "media": ("so-000020",),
            }
        ),
        fx.persona(id, id, PersonaRole.CHILD, "TAJ-Carolus", "TAJ-Persona"),
        fx.identified(id, MAN),
    )


@pytest.mark.parametrize("version", [V551, V7])
@pytest.mark.parametrize("restriction", WITHHELD)
def test_withheld_fact_stays_at_home(store: Store, version: GedcomVersion, restriction: Restriction) -> None:
    fact = fx.attribute(
        122, MAN, FactKind.OCCUPATION, fx.ev(21, 21), AttributeValue(text="TAJ-kat"), description="TAJ-Popis"
    )
    put(store, *secret_record(), evolve(fact, restriction=restriction))
    build, text = built(store, version)
    assert SECRET not in text
    assert man(build).all("OCCU") == ()
    assert build.stats.facts_withheld == 1
    (told,) = [w for w in build.warnings if "--with-restricted" in w]
    assert "zůstaly doma: 1" in told
    assert not any(path.name == "obrazek-20.jpg" for path in map(PurePosixPath, build.media.values()))

    build, text = built(store, version, restricted=True)
    (job,) = man(build).all("OCCU")
    assert job.value == "TAJ-kat"
    (resn,) = job.all("RESN")
    assert resn.value == (restriction.value.upper() if version is V7 else restriction.value)
    assert "TAJ-Shrnutí" in text
    assert any(path.name == "obrazek-20.jpg" for path in map(PurePosixPath, build.media.values()))
    assert build.stats.facts_withheld == 0 and not any("--with-restricted" in w for w in build.warnings)


@pytest.mark.parametrize(("version", "value"), [(V551, "locked"), (V7, "LOCKED")])
def test_locked_fact_is_exported_with_its_mark(store: Store, version: GedcomVersion, value: str) -> None:
    fact = fx.attribute(122, MAN, FactKind.OCCUPATION, fx.ev(20, 20), AttributeValue(text="kovář"))
    put(store, evolve(fact, restriction=Restriction.LOCKED))
    build, _ = built(store, version)
    (job,) = man(build).all("OCCU")
    assert [r.value for r in job.all("RESN")] == [value]
    assert build.stats.facts_withheld == 0


def test_nothing_restricted_says_nothing(store: Store) -> None:
    build, text = built(store)
    assert (
        man(build).all("RESN") == ()
        and "Omezení" not in text
        and not any("--with-restricted" in w for w in build.warnings)
    )


def test_withheld_birth_is_told_by_nothing_else(store: Store) -> None:
    """Not by the baptism, the same date from another record, nor the age at death."""
    birth = EventValue(date=fx.day(1843, 7, 9))
    secret = evolve(fx.event(122, MAN, FactKind.BIRTH, fx.ev(21, 21), birth), restriction=Restriction.PRIVACY)
    put(
        store,
        *secret_record(),
        secret,
        fx.event(123, MAN, FactKind.BIRTH, fx.ev(20, 20), birth),
        fx.event(124, MAN, FactKind.BAPTISM, fx.ev(20, 20), EventValue(date=fx.day(1843, 7, 10))),
    )
    build, text = built(store)
    assert SECRET not in text and "1843" not in text
    him = man(build)
    assert not any(him.all(tag) for tag in ("BIRT", "BAPM", "CHR"))
    (death,) = him.all("DEAT")
    assert death.first("DATE") is not None and death.first("AGE") is None
    assert (build.stats.facts_withheld, build.stats.facts_beside) == (1, 2)


def test_another_birth_date_stays_public(store: Store) -> None:
    secret = fx.event(122, MAN, FactKind.BIRTH, fx.ev(21, 21), EventValue(date=fx.day(1843, 7, 9)))
    put(
        store,
        *secret_record(),
        evolve(secret, restriction=Restriction.PRIVACY, preferred=True),
        fx.event(123, MAN, FactKind.BIRTH, fx.ev(20, 20), EventValue(date=fx.day(1842))),
    )
    build, _ = built(store)
    (birth,) = man(build).all("BIRT")
    date_line = birth.first("DATE")
    assert date_line is not None and date_line.value == "1842"


def test_withheld_death_hides_the_burial_and_keeps_the_privacy(store: Store) -> None:
    """The person is written as before: the export knows of the death, the file does not say it."""
    death = store.get(fx.FactId("tv-000121"))
    put(
        store,
        evolve(death, restriction=Restriction.CONFIDENTIAL),
        fx.event(122, MAN, FactKind.BURIAL, fx.ev(20, 20), EventValue(date=fx.day(1890, 3, 6))),
    )
    build, text = built(store)
    him = man(build)
    assert him.all("DEAT") == () and him.all("BURI") == ()
    assert him.first("NAME") is not None
    assert "1890" not in text


def test_withheld_name_is_nowhere(store: Store) -> None:
    """Nor as the shown name of the person, nor in a caption."""
    him = store.get_as(Person, fx.PersonId(MAN))
    secret = fx.name(122, MAN, "Felix", "Utajený", fx.ev(21, 21), kind=NameKind.ALIAS, preferred=False)
    put(
        store,
        *secret_record(),
        evolve(secret, restriction=Restriction.PRIVACY),
        fx.picture(21, "Felix Utajený na trhu", kind=MediaKind.PHOTO),
        evolve(him, display_name="Felix Utajený", media=(fx.MediaId("so-000021"),)),
    )
    build, text = built(store)
    assert "Utajený" not in text and SECRET not in text
    assert [n.value for n in man(build).all("NAME")] == ["Karel /Tichý/"]
    _, text = built(store, restricted=True)
    assert "Utajený" in text and "Omezení: soukromé" in text


def test_withheld_adoption_is_not_told_by_the_family(store: Store) -> None:
    adoption = fx.event(122, MAN, FactKind.ADOPTION, fx.ev(21, 21), EventValue(date=fx.day(1850)))
    parent = evolve(fx.child_of(50, MAN, fx.GRANDFATHER, 20), kind=ParentKind.ADOPTIVE)
    put(store, *secret_record(), parent)
    put(store, adoption)
    assert "adopted" in built(store)[1]
    put(store, evolve(adoption, restriction=Restriction.CONFIDENTIAL))
    build, text = built(store)
    assert "adopted" not in text and "ADOP" not in text and "1850" not in text
    assert man(build).all("FAMC") != ()


def test_note_link_to_a_withheld_fact_says_nothing(store: Store) -> None:
    fact = fx.attribute(122, MAN, FactKind.OCCUPATION, fx.ev(21, 21), AttributeValue(text="TAJ-kat"))
    put(
        store,
        *secret_record(),
        evolve(fact, restriction=Restriction.PRIVACY),
        fx.note(20, "Viz {tv-000122} a {ci-000021}.", MAN),
    )
    _, text = built(store)
    assert SECRET not in text and "neuvedený údaj" in text


def test_living_people_included_still_keep_their_secrets(store: Store) -> None:
    fact = fx.attribute(122, fx.DAUGHTER, FactKind.OCCUPATION, fx.ev(2, 2), AttributeValue(text="Utajená"))
    put(store, evolve(fact, restriction=Restriction.CONFIDENTIAL))
    assert "Utajená" not in built(store, living=True)[1]


def test_command_counts_what_stayed_at_home(store: Store, cli: Callable[[list[str]], Result]) -> None:
    fact = fx.attribute(122, MAN, FactKind.OCCUPATION, fx.ev(20, 20), AttributeValue(text="Utajená"))
    put(store, evolve(fact, restriction=Restriction.CONFIDENTIAL))
    store.close()
    result = cli(["export", "gedcom", "--no-media"])
    assert json.loads(result.stdout)["facts_withheld"] == 1


@pytest.mark.parametrize(
    ("kind", "fact", "role"),
    [
        (RecordKind.BIRTH, FactKind.BIRTH, PersonaRole.CHILD),
        (RecordKind.BIRTH, FactKind.BAPTISM, PersonaRole.CHILD),
        (RecordKind.INDEX, FactKind.BIRTH, PersonaRole.CHILD),
        (RecordKind.DEATH, FactKind.DEATH, PersonaRole.DECEASED),
        (RecordKind.DEATH, FactKind.BURIAL, PersonaRole.PRINCIPAL),
        (RecordKind.GRAVESTONE, FactKind.DEATH, PersonaRole.DEPICTED),
        (RecordKind.OBITUARY, FactKind.DEATH, PersonaRole.MENTION),
        (RecordKind.GRAVESTONE, FactKind.BIRTH, PersonaRole.DEPICTED),
    ],
)
def test_other_records_of_a_withheld_event_stay_at_home(
    store: Store, kind: RecordKind, fact: FactKind, role: PersonaRole
) -> None:
    """They are only identified with the person, no fact stands on them."""
    secret = evolve(
        fx.event(122, MAN, fact, fx.ev(1), EventValue(date=fx.day(1843, 7, 9))), restriction=Restriction.PRIVACY
    )
    other = secret_record(21, kind)
    persona = evolve(other[2], role=role)
    put(store, *(persona if e is other[2] else e for e in other))
    assert "TAJ-Shrnutí" in built(store)[1]
    put(store, secret)
    build, text = built(store)
    assert SECRET not in text and "1843" not in text
    count = 1 + (fact in DEATHS)  # his record of death from the project too
    assert not any(path.name == "obrazek-20.jpg" for path in map(PurePosixPath, build.media.values()))
    assert build.stats.records_beside == count
    assert any(f"téhož narození nebo úmrtí: {count}" in w for w in build.warnings)
    assert "TAJ-Shrnutí" in built(store, restricted=True)[1]


def test_record_of_another_event_is_not_withheld(store: Store) -> None:
    secret = fx.event(122, MAN, FactKind.BIRTH, fx.ev(1), EventValue(date=fx.day(1843, 7, 9)))
    his_child = secret_record()
    put(store, *(evolve(e, role=PersonaRole.FATHER) if e is his_child[2] else e for e in his_child))
    put(store, evolve(secret, restriction=Restriction.PRIVACY))
    build, text = built(store)
    assert "TAJ-Shrnutí" in text and "Úmrtí Karla" in text and build.stats.records_beside == 0


def test_date_counted_through_a_hidden_fact_is_hidden_too(store: Store) -> None:
    """The confirmation was counted from the baptism, which is hidden only beside the birth, and so on."""

    def counted(id: int, kind: FactKind, year: int, source: int) -> Entity:
        when = evolve(fx.day(year), derived_from=fx.FactId(f"tv-{source:06}"))
        return fx.event(id, MAN, kind, fx.ev(1), EventValue(date=when))

    secret = fx.event(125, MAN, FactKind.BIRTH, fx.ev(1), EventValue(date=fx.day(1843, 7, 9)))
    put(
        store,
        counted(122, FactKind.EMIGRATION, 1869, 123),
        counted(123, FactKind.CONFIRMATION, 1857, 124),
        fx.event(124, MAN, FactKind.BAPTISM, fx.ev(1), EventValue(date=fx.day(1843, 7, 10))),
        evolve(secret, restriction=Restriction.PRIVACY),
    )
    build, text = built(store)
    assert not any(year in text for year in ("1843", "1857", "1869"))
    assert (build.stats.facts_withheld, build.stats.facts_beside) == (1, 3)


@pytest.mark.parametrize("version", [V551, V7])
@pytest.mark.parametrize("restriction", WITHHELD)
def test_restricted_picture_and_note_stay_at_home(
    store: Store, version: GedcomVersion, restriction: Restriction
) -> None:
    file = evolve(fx.picture(20, "TAJ-Výřez", kind=MediaKind.PHOTO), restriction=restriction)
    pictured = evolve(store.get_as(Person, PersonId(MAN)), media=(MediaId("so-000020"),))
    said = Note(
        id=NoteId("po-0901"), kind=NoteKind.CONTEXT, text="TAJ-Poznámka", about=(PersonId(MAN),), public=True,
        restriction=restriction, attribution=attr(),
    )  # fmt: skip
    put(store, file, pictured, said)
    build, text = built(store, version)
    assert SECRET not in text and "so-000020" not in str(build.media)

    build, text = built(store, version, restricted=True)
    assert "TAJ-Výřez" in text and "TAJ-Poznámka" in text and "so-000020" in str(build.media)
