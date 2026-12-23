import json
from pathlib import Path

import pytest

from rodokmen.cli import main
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import AttributeValue, CoupleEvent, EventValue
from rodokmen.model.config import ProjectConfig
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.enums import Certainty, CoupleEventKind, DateModifier, DateQuality, FactKind, LifeStatus, Sex
from rodokmen.model.ids import PersonId, PlaceId
from rodokmen.model.kinds import Entity
from rodokmen.model.values import PlaceRef
from tests.factories import couple, evidence_chain, evidence_ref, fact, parent_child, person, place
from tests.project import make_project


def _day(year: int, month: int = 1, day: int = 1, **kw: object) -> GenDate:
    return GenDate.model_validate(
        {"original": f"{day}. {month}. {year}", "start": PartialDate(year=year, month=month, day=day), **kw}
    )


def _event(kind: FactKind, id: str, who: str, when: GenDate, certainty: Certainty = Certainty.DOCUMENTED) -> Entity:
    return fact(kind, id, who, value=EventValue(date=when), certainty=certainty)


def _married(id: str, a: str, b: str, when: GenDate, certainty: Certainty = Certainty.PROBABLE) -> Entity:
    event = CoupleEvent(kind=CoupleEventKind.MARRIAGE, date=when, certainty=certainty, evidence=(evidence_ref(a),))
    return couple(id, a, b, events=(event,))


def _family(child_born: GenDate, married: GenDate) -> list[Entity]:
    """os-0001 is the child of os-0002 (father) and os-0003 (mother)."""
    return [
        *evidence_chain("os-0001"),
        *evidence_chain("os-0002"),
        *evidence_chain("os-0003"),
        person("os-0001"),
        person("os-0002"),
        person("os-0003", Sex.F),
        parent_child("vz-000001", "os-0002", "os-0001", preferred=True),
        parent_child("vz-000002", "os-0003", "os-0001", preferred=True),
        _married("vz-000003", "os-0002", "os-0003", married),
        _event(FactKind.BIRTH, "tv-000001", "os-0001", child_born),
    ]


def _ideas(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    entities: list[Entity],
    *args: str,
    root: str | None = None,
) -> dict[str, list[dict[str, object]]]:
    config = ProjectConfig(data_format=1, name="Test", root_person=PersonId(root) if root else None)
    make_project(tmp_path, *entities, config=config)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exc:
        main(["ideas", *args])
    assert not exc.value.code
    out = json.loads(capsys.readouterr().out)
    assert "ověř" in out["note"]
    return {g["kind"]: g["ideas"]["items"] for g in out["groups"]}


@pytest.mark.parametrize(
    ("born", "kind"),
    [
        (_day(1849, 6, 1), "born_before_marriage"),
        (_day(1850, 3, 1), "born_soon_after"),
        (_day(1850, 10, 1), "nine_months"),
    ],
)
def test_birth_against_the_marriage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    born: GenDate,
    kind: str,
) -> None:
    found = _ideas(tmp_path, monkeypatch, capsys, _family(born, _day(1850, 1, 5)))
    assert list(found) == [kind]
    (idea,) = found[kind]
    assert idea["facts"] == ["tv-000001", "vz-000001", "vz-000002", "vz-000003"]
    assert "ci-000101" in idea["evidence"]  # pyright: ignore[reportOperatorIssue]
    assert [p["id"] for p in idea["persons"]] == ["os-0001", "os-0002", "os-0003"]  # pyright: ignore
    assert idea["certainty"] == "probable"  # the weakest of what it stands on


@pytest.mark.parametrize(
    "born",
    [
        _day(1850, 3, 1, quality=DateQuality.ABOUT),
        _day(1850, 3, 1, modifier=DateModifier.BEFORE),
        _day(1850, 3, 1, quality=DateQuality.CALCULATED),
        _day(1850, 3, 1, uncertain_reading=True),
        GenDate(original="III 1850", start=PartialDate(year=1850, month=3)),
    ],
)
def test_an_inexact_date_is_not_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], born: GenDate
) -> None:
    assert _ideas(tmp_path, monkeypatch, capsys, _family(born, _day(1850, 1, 5))) == {}


def test_a_disproved_conclusion_is_not_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    entities = _family(_day(1850, 3, 1), _day(1850, 1, 5))
    entities[-2] = _married("vz-000003", "os-0002", "os-0003", _day(1850, 1, 5), Certainty.DISPROVED)
    entities.append(_event(FactKind.DEATH, "tv-000002", "os-0001", _day(1940), Certainty.DISPROVED))
    assert _ideas(tmp_path, monkeypatch, capsys, entities) == {}


def test_lives_ages_and_the_year_of_an_epidemic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    entities = [
        *_family(_day(1832, 12, 24), _day(1831, 1, 5)),
        _event(FactKind.BIRTH, "tv-000002", "os-0002", _day(1780)),
        _event(FactKind.BIRTH, "tv-000003", "os-0003", _day(1813, 1, 1)),
        _event(FactKind.DEATH, "tv-000004", "os-0002", _day(1870)),
        _event(FactKind.DEATH, "tv-000005", "os-0003", _day(1833, 1, 10)),
        _event(FactKind.DEATH, "tv-000006", "os-0001", GenDate(original="1918", start=PartialDate(year=1918))),
    ]
    found = _ideas(tmp_path, monkeypatch, capsys, entities)
    assert set(found) == {
        "born_at_christmas",
        "young_marriage",
        "old_marriage",
        "age_gap",
        "long_life",
        "mother_died",
        "epidemic",
    }
    assert "španělská chřipka" in str(found["epidemic"][0]["text"])
    assert "90" in str(found["long_life"][0]["text"])


def test_more_marriages_house_generations_collapse_oldest_and_trades(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    house = PlaceRef(place=PlaceId("mi-0001"), house_number="7")
    lived = AttributeValue(place=house)
    entities: list[Entity] = [place("mi-0001", "Testov")]
    for i in range(1, 6):
        entities += [*evidence_chain(f"os-000{i}"), person(f"os-000{i}", Sex.F if i == 5 else Sex.M)]
    entities += [
        parent_child("vz-000001", "os-0002", "os-0001", preferred=True),
        parent_child("vz-000002", "os-0003", "os-0002", preferred=True),
        # os-0004 is a grandparent twice: through the father and through the mother
        parent_child("vz-000003", "os-0005", "os-0001", preferred=True),
        parent_child("vz-000004", "os-0004", "os-0005", preferred=True),
        parent_child("vz-000005", "os-0004", "os-0002", preferred=False, certainty=Certainty.DISPUTED),
        parent_child("vz-000006", "os-0004", "os-0003", preferred=True),
        _married("vz-000007", "os-0002", "os-0005", _day(1860)),
        _married("vz-000008", "os-0003", "os-0005", _day(1865)),
        *(fact(FactKind.RESIDENCE, f"tv-00001{i}", f"os-000{i}", value=lived) for i in (1, 2, 3)),
        fact(FactKind.OCCUPATION, "tv-000020", "os-0003", value=AttributeValue(text="mlynář")),
        fact(FactKind.NAME, "tv-000021", "os-0003"),
        fact(FactKind.SOCIAL_STATUS, "tv-000023", "os-0003", value=AttributeValue(text="sedlák")),
        _event(FactKind.BIRTH, "tv-000022", "os-0004", _day(1700)),
    ]
    found = _ideas(tmp_path, monkeypatch, capsys, entities, root="os-0001")
    assert [p["id"] for p in found["many_marriages"][0]["persons"]][:1] == ["os-0005"]  # pyright: ignore
    assert "3 generace" in str(found["same_house"][0]["text"])
    assert found["same_house"][0]["facts"][:3] == ["tv-000011", "tv-000012", "tv-000013"]  # pyright: ignore
    assert found["ancestor_twice"][0]["persons"][0]["id"] == "os-0004"  # pyright: ignore
    assert found["oldest"][0]["persons"][0]["id"] == "os-0004"  # pyright: ignore
    assert "Testovský: mlynář, sedlák" in str(found["trades"][0]["text"])


def test_the_living_are_marked_and_the_list_is_clipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    entities: list[Entity] = []
    for i in range(1, 13):
        id = f"os-{i:04d}"
        alive = evolve(person(id), life=LifeStatus.LIVING if i == 1 else LifeStatus.DECEASED)
        entities += [*evidence_chain(id), alive]
        entities.append(_event(FactKind.BIRTH, f"tv-{i:06d}", id, _day(1900, 12, 24)))
    found = _ideas(tmp_path, monkeypatch, capsys, entities)
    assert len(found["born_at_christmas"]) == 10
    assert found["born_at_christmas"][0]["persons"][0]["may_live"] is True  # pyright: ignore
    assert found["born_at_christmas"][1]["persons"][0]["may_live"] is False  # pyright: ignore
    with pytest.raises(SystemExit):
        main(["--text", "ideas", "--detail"])
    text = capsys.readouterr().out
    assert text.count("24. 12. 1900") == 12
    assert "může žít" in text
    assert "ověř" in text.splitlines()[-1]


def test_nothing_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    entities = _family(_day(1850, 3, 1), _day(1850, 1, 5))
    make_project(tmp_path, *entities)
    monkeypatch.chdir(tmp_path)
    before = {p: p.read_bytes() for p in (tmp_path / "data").rglob("*.json")}
    with pytest.raises(SystemExit):
        main(["ideas"])
    assert {p: p.read_bytes() for p in (tmp_path / "data").rglob("*.json")} == before
