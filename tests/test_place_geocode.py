"""rodokmen place geocode: the candidates and the draft for `write`; nothing is written into the data."""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from itertools import count
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.commands.place import PlaceGeocodeOutput, run_place_geocode
from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.common import Place, PlaceName
from rodokmen.model.enums import CoordsSource, PlaceKind
from rodokmen.model.ids import Agent, EntityId, PlaceId
from rodokmen.model.kinds import Entity, EntityKind, encode_entity
from rodokmen.model.values import Coords
from rodokmen.net.http import Request, Response
from rodokmen.net.transport import UrllibTransport
from rodokmen.write.edit import apply_update
from rodokmen.write.finding import Finding
from rodokmen.write.resolve import build_entities, resolve_keys
from tests.archives.fakes import FakeFetcher
from tests.factories import place
from tests.project import make_project, open_store

NOW = datetime(2026, 1, 2, 10, 0, tzinfo=UTC)


def hits(*spots: tuple[float, str]) -> str:
    return json.dumps(
        [{"lat": str(lat), "lon": "15", "display_name": n, "class": "place", "type": "village"} for lat, n in spots]
    )


def coords(lat: float) -> Coords:
    return Coords(lat=lat, lon=15, source=CoordsSource.OSM)


@pytest.fixture
def fake() -> FakeFetcher:
    fake = FakeFetcher()
    fake.on(lambda sent: True, hits((49, "Lhota, okres Jedna")))
    return fake


def folder(tmp_path: Path, *entities: Entity) -> Path:
    return make_project(tmp_path / "project", *entities).root


def files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in (root / "data").rglob("*") if p.is_file()}


def built(draft: Finding) -> Entity:
    """The draft through the validation of plan 4."""
    number = count(100)

    def new_id(kind: EntityKind) -> EntityId:
        return PlaceId(f"mi-{next(number):04d}")

    sent = Finding.model_validate_json(draft.model_dump_json())
    ids, resolved = resolve_keys(sent, new_id)
    [entity] = build_entities(resolved, ids, Agent("claude"), NOW)
    return entity


def test_new_village_gets_a_place_draft_and_nothing_is_written(tmp_path: Path, fake: FakeFetcher) -> None:
    root = folder(tmp_path, place("mi-0001", "Testov", coords=coords(49.1)))
    before = files(root)

    result = run_place_geocode(root, "Lhota, Testov", fetcher=fake)

    assert result.draft is not None and result.draft.updates == ()
    entity = built(result.draft)
    assert json.loads(encode_entity(entity)) | {"attribution": None} == {
        "id": "mi-0100",
        "kind": "village",
        "names": [{"text": "Lhota"}],
        "coords": {"lat": 49.0, "lon": 15.0, "source": "osm", "label": "Lhota, okres Jedna"},
        "attribution": None,
    }
    assert result.warnings == ()
    assert [(c.display_name, c.from_place) for c in result.candidates] == [("Lhota, okres Jedna", "Testov")]
    assert files(root) == before


@pytest.mark.parametrize(
    ("type", "kind"),
    [
        ("city", PlaceKind.MUNICIPALITY),
        ("town", PlaceKind.MUNICIPALITY),
        ("municipality", PlaceKind.MUNICIPALITY),
        ("village", PlaceKind.VILLAGE),
        ("hamlet", PlaceKind.SETTLEMENT),
        ("suburb", PlaceKind.TOWN_PART),
        ("quarter", PlaceKind.TOWN_PART),
        ("city_district", PlaceKind.TOWN_PART),
        ("borough", PlaceKind.TOWN_PART),
        ("neighbourhood", PlaceKind.TOWN_PART),
        ("farm", PlaceKind.UNKNOWN),
    ],
)
@pytest.mark.parametrize("border", [False, True])
def test_kind_of_a_new_place_follows_osm(tmp_path: Path, type: str, kind: PlaceKind, border: bool) -> None:
    spot = {"lat": "49", "lon": "15", "display_name": "Lhota"}
    border_of = {"class": "boundary", "type": "administrative", "addresstype": type}
    fake = FakeFetcher()
    fake.on(lambda sent: True, json.dumps([spot | (border_of if border else {"class": "place", "type": type})]))

    result = run_place_geocode(folder(tmp_path), "Lhota", fetcher=fake)

    assert result.draft is not None and result.candidates[0].osm_type == type
    entity = built(result.draft)
    assert isinstance(entity, Place) and entity.kind is kind


@pytest.mark.parametrize("known", [False, True])
def test_a_hit_that_is_no_settlement_gets_no_draft(tmp_path: Path, known: bool) -> None:
    pub = {"lat": "49", "lon": "15", "display_name": "U Lípy", "class": "amenity", "type": "pub"}
    fake = FakeFetcher()
    fake.on(lambda sent: True, json.dumps([pub]))
    root = folder(tmp_path, *([place("mi-0001", "Lípa")] if known else []))

    result = run_place_geocode(root, "Lípa", fetcher=fake)

    assert result.draft is None and result.candidates[0].osm_type == "pub"
    assert any("není obec" in warning for warning in result.warnings)
    assert any("ručně" in note for note in result.notes)
    assert not any("přepíše" in line for line in (*result.warnings, *result.notes))


def test_existing_place_gets_an_update_and_is_not_measured_against(tmp_path: Path, fake: FakeFetcher) -> None:
    old = place("mi-0001", "LHÓTA", coords=coords(49.01))
    root = folder(tmp_path, old)

    result = run_place_geocode(root, "Lhota", fetcher=fake)

    assert result.draft is not None and result.draft.drafts == ()
    [update] = result.draft.updates
    assert update.id == "mi-0001" and set(update.set) == {"coords"}
    assert result.warnings == ()  # its own old coordinates are not "another place"
    assert result.candidates[0].km is None
    assert [(p.id, p.kind, p.coords) for p in result.existing] == [("mi-0001", PlaceKind.VILLAGE, old.coords)]
    assert any("mi-0001" in note and "už souřadnice" in note for note in result.notes)


def test_the_update_passes_the_apply_step_of_write(tmp_path: Path, fake: FakeFetcher) -> None:
    project = make_project(tmp_path / "project", place("mi-0001", "Lhota"))
    draft = run_place_geocode(project.root, "Lhota", fetcher=fake).draft
    assert draft is not None
    [update] = Finding.model_validate_json(draft.model_dump_json()).updates

    with open_store(project) as store:
        with store.transaction() as tx:
            apply_update(tx, update, Agent("claude"), NOW)
        saved = store.get_as(Place, PlaceId("mi-0001"))

    assert saved.coords == Coords(lat=49, lon=15, source=CoordsSource.OSM, label="Lhota, okres Jedna")


@pytest.mark.parametrize(
    ("lat", "source", "label"),
    [
        (50.5, CoordsSource.OSM, "z OpenStreetMap"),
        (49.001, CoordsSource.MANUAL, "zadané ručně"),
        (49.001, CoordsSource.RUIAN, "z RÚIAN"),
    ],
)
def test_replacing_coordinates_that_matter_is_a_warning(
    tmp_path: Path, fake: FakeFetcher, lat: float, source: CoordsSource, label: str
) -> None:
    root = folder(tmp_path, place("mi-0001", "Lhota", coords=Coords(lat=lat, lon=15, source=source)))

    result = run_place_geocode(root, "Lhota", fetcher=fake)

    assert result.draft is not None
    [warning] = result.warnings
    km = "166.8" if lat == 50.5 else "0.1"
    for wanted in ("mi-0001", f"{float(lat)}, 15.0", label, f"{km} km", "přepíše"):
        assert wanted in warning
    assert result.as_text().startswith("!!! ")


@pytest.mark.parametrize(("lat", "warned"), [(49.044, False), (49.046, True)])
def test_old_osm_point_warns_over_5_km(tmp_path: Path, fake: FakeFetcher, lat: float, warned: bool) -> None:
    root = folder(tmp_path, place("mi-0001", "Lhota", coords=coords(lat)))

    assert bool(run_place_geocode(root, "Lhota", fetcher=fake).warnings) is warned


def test_picked_place_of_another_name_is_a_warning(tmp_path: Path, fake: FakeFetcher) -> None:
    root = folder(tmp_path, place("mi-0001", "Praha", kind=PlaceKind.MUNICIPALITY))

    result = run_place_geocode(root, "Lhota", place="mi-0001", fetcher=fake)

    assert result.draft is not None
    assert any("mi-0001" in w and "„Praha“" in w and "„Lhota“" in w for w in result.warnings)


def test_picked_place_matching_any_of_its_names_is_quiet(tmp_path: Path, fake: FakeFetcher) -> None:
    two = evolve(place("mi-0001", "Praha"), names=(PlaceName(text="Praha"), PlaceName(text="Lhóta")))
    root = folder(tmp_path, two)

    assert run_place_geocode(root, "Lhota, Testov", place="mi-0001", fetcher=fake).warnings == ()


def test_another_kind_is_matched_only_through_place_and_with_a_warning(tmp_path: Path, fake: FakeFetcher) -> None:
    root = folder(tmp_path, place("mi-0001", "Lhota", kind=PlaceKind.PARISH))

    by_name = run_place_geocode(root, "Lhota", fetcher=fake)

    assert by_name.draft is not None and by_name.draft.updates == () and by_name.existing == ()
    assert any("mi-0001" in note and "--place" in note for note in by_name.notes)

    picked = run_place_geocode(root, "Lhota", place="mi-0001", fetcher=fake)

    assert picked.draft is not None and [u.id for u in picked.draft.updates] == ["mi-0001"]
    assert any("mi-0001" in w and "není obec" in w for w in picked.warnings)


@pytest.mark.parametrize("kind", [PlaceKind.MUNICIPALITY, PlaceKind.TOWN_PART, PlaceKind.UNKNOWN])
def test_settlement_kinds_are_matched_by_name(tmp_path: Path, fake: FakeFetcher, kind: PlaceKind) -> None:
    root = folder(tmp_path, place("mi-0001", "Lhota", kind=kind))

    assert [p.id for p in run_place_geocode(root, "Lhota", fetcher=fake).existing] == ["mi-0001"]


@pytest.mark.parametrize(
    "kind", [PlaceKind.COUNTRY, PlaceKind.LAND, PlaceKind.REGION, PlaceKind.DISTRICT, PlaceKind.MANOR]
)
def test_wide_areas_are_not_measured_against(tmp_path: Path, fake: FakeFetcher, kind: PlaceKind) -> None:
    root = folder(tmp_path, place("mi-0001", "Celek", kind=kind, coords=coords(52)))

    result = run_place_geocode(root, "Lhota", fetcher=fake)

    assert result.warnings == () and result.candidates[0].km is None
    assert any("nešlo zkontrolovat" in note for note in result.notes)


def test_no_note_when_the_distance_was_checked(tmp_path: Path, fake: FakeFetcher) -> None:
    root = folder(tmp_path, place("mi-0001", "Testov", coords=coords(49)))

    assert not any("nešlo" in note for note in run_place_geocode(root, "Lhota", fetcher=fake).notes)


def test_several_places_of_the_name_get_no_draft_until_one_is_picked(tmp_path: Path, fake: FakeFetcher) -> None:
    root = folder(tmp_path, place("mi-0001", "Lhota"), place("mi-0002", "Lhota", kind=PlaceKind.MUNICIPALITY))

    result = run_place_geocode(root, "Lhota", fetcher=fake)

    assert result.draft is None
    assert any("mi-0001" in w and "mi-0002" in w and "--place" in w for w in result.warnings)

    picked = run_place_geocode(root, "Lhota", place="mi-0002", fetcher=fake)

    assert picked.draft is not None
    assert [u.id for u in picked.draft.updates] == ["mi-0002"]


def test_several_villages_get_no_draft_and_the_neighbour_warning(tmp_path: Path) -> None:
    fake = FakeFetcher()
    fake.on(lambda sent: True, hits((49, "Lhota, okres Jedna"), (50, "Lhota, okres Dva")))
    root = folder(tmp_path, place("mi-0001", "Testov", coords=coords(49)))

    result = run_place_geocode(root, "Lhota", fetcher=fake)

    assert result.draft is None
    assert len(result.candidates) == 2
    assert "SOUSEDNÍ OBEC" in result.warnings[0]
    text = result.as_text()
    assert text.startswith("!!! ")
    for wanted in ("Lhota, okres Jedna", "Lhota, okres Dva", "49.0, 15.0", "111 km od Testov", "Koncept: žádný"):
        assert wanted in text


def test_far_village_keeps_the_draft_under_a_warning(tmp_path: Path, fake: FakeFetcher) -> None:
    root = folder(tmp_path, place("mi-0001", "Testov", coords=coords(51)))

    result = run_place_geocode(root, "Lhota", fetcher=fake)

    assert result.draft is not None
    assert "222 km od nejbližšího místa (Testov)" in result.warnings[0]
    assert "SOUSEDNÍ OBEC" in result.warnings[1]
    assert result.as_text().startswith("!!! ")


@pytest.mark.parametrize(
    ("spots", "advice"), [([49.0, 50.0], "vyber ručně ze seznamu"), ([51.0], "souřadnice zadej ručně")]
)
def test_with_a_neighbour_already_given_the_advice_is_to_choose_by_hand(
    tmp_path: Path, spots: list[float], advice: str
) -> None:
    fake = FakeFetcher()
    fake.on(lambda sent: True, hits(*((lat, f"Lhota {lat}") for lat in spots)))
    root = folder(tmp_path, place("mi-0001", "Testov", coords=coords(49)))

    text = " ".join(run_place_geocode(root, "Lhota, Testov", fetcher=fake).warnings)

    assert advice in text
    assert "<sousední obec>" not in text


@pytest.mark.parametrize("spots", [[49.0, 50.0], [51.0]])
def test_pubs_are_not_called_villages(tmp_path: Path, spots: list[float]) -> None:
    pubs = [{"lat": str(n), "lon": "15", "display_name": f"Lípa {n}", "class": "amenity", "type": "pub"} for n in spots]
    fake = FakeFetcher()
    fake.on(lambda sent: True, json.dumps(pubs))
    root = folder(tmp_path, place("mi-0001", "Testov", coords=coords(49)))

    text = " ".join(run_place_geocode(root, "Lípa", fetcher=fake).warnings)

    assert "obcí „" not in text and "jiná obec" not in text and "SOUSEDNÍ OBEC" not in text
    assert "míst" in text


def test_a_full_answer_merged_into_one_is_still_mentioned(tmp_path: Path) -> None:
    fake = FakeFetcher()
    fake.on(lambda sent: True, hits(*((49 + n / 1000, "Lhota") for n in range(5))))

    result = run_place_geocode(folder(tmp_path), "Lhota", fetcher=fake)

    assert len(result.candidates) == 1 and result.draft is not None
    assert any("nejvýš 5" in note for note in result.notes)


def test_near_measures_from_that_place(tmp_path: Path, fake: FakeFetcher) -> None:
    root = folder(
        tmp_path, place("mi-0001", "Testov", coords=coords(49)), place("mi-0002", "Vzdálov", coords=coords(51))
    )

    result = run_place_geocode(root, "Lhota", near="mi-0002", fetcher=fake)

    assert "od místa Vzdálov" in result.warnings[0]


@pytest.mark.parametrize(
    ("option", "value", "code"),
    [
        ("near", "mi-0009", "not_found"),
        ("near", "mi-0001", "no_coords"),
        ("near", "os-0001", "bad_id"),
        ("place", "mi-0009", "not_found"),
        ("place", "Testov", "bad_id"),
    ],
)
def test_bad_place_ids_ask_nothing(tmp_path: Path, fake: FakeFetcher, option: str, value: str, code: str) -> None:
    root = folder(tmp_path, place("mi-0001", "Testov"))

    with pytest.raises(RodokmenError) as error:
        if option == "near":
            run_place_geocode(root, "Lhota", near=value, fetcher=fake)
        else:
            run_place_geocode(root, "Lhota", place=value, fetcher=fake)

    assert error.value.code == code
    assert value in error.value.message
    assert fake.sent == []


def test_outside_a_project_there_are_only_candidates(tmp_path: Path, fake: FakeFetcher) -> None:
    result = run_place_geocode(tmp_path, "Lhota", fetcher=fake)

    assert result.draft is None and result.existing == ()
    assert result.candidates[0].display_name == "Lhota, okres Jedna"
    assert any("Mimo projekt" in note for note in result.notes)


@pytest.mark.parametrize(("option", "value"), [("near", "mi-0001"), ("place", "mi-0001")])
def test_ids_need_a_project(tmp_path: Path, fake: FakeFetcher, option: str, value: str) -> None:
    with pytest.raises(RodokmenError) as error:
        if option == "near":
            run_place_geocode(tmp_path, "Lhota", near=value, fetcher=fake)
        else:
            run_place_geocode(tmp_path, "Lhota", place=value, fetcher=fake)

    assert error.value.code == "project_not_found"


@pytest.mark.parametrize("name", ["", " , Testov"])
def test_empty_name(tmp_path: Path, fake: FakeFetcher, name: str) -> None:
    with pytest.raises(RodokmenError) as error:
        run_place_geocode(tmp_path, name, fetcher=fake)

    assert error.value.code == "usage"
    assert fake.sent == []


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> list[Request]:
    """The real client over a transport that answers itself."""
    sent: list[Request] = []

    def send(self: UrllibTransport, req: Request) -> Response:
        sent.append(req)
        return Response(status=200, url=req.url, body=hits((49, "Lhota, okres Jedna")).encode())

    monkeypatch.setattr(UrllibTransport, "send", send)
    return sent


def test_command_prints_json_and_logs_the_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline: list[Request], cli: Callable[[list[str]], Result]
) -> None:
    root = folder(tmp_path)
    monkeypatch.chdir(root)

    result = cli(["place", "geocode", "Lhota"])

    assert result.exit_code == 0, result.output
    output = json.loads(result.output)
    assert output["draft"]["drafts"][0]["data"]["names"] == [{"text": "Lhota"}]
    PlaceGeocodeOutput.model_validate(output)
    assert len(offline) == 1
    assert "nominatim.openstreetmap.org" in "".join(p.read_text() for p in (root / "log").rglob("*.jsonl"))


def test_a_stop_of_the_brake_ends_with_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline: list[Request], cli: Callable[[list[str]], Result]
) -> None:
    monkeypatch.chdir(tmp_path)
    cli(["brake", "stop", "nominatim.openstreetmap.org"])

    result = cli(["place", "geocode", "Lhota"])

    assert result.exit_code == 3, result.output
    assert '"error":"stopped"' in result.output
    assert offline == []


@pytest.mark.parametrize("kind", [PlaceKind.PARISH, PlaceKind.STREET, PlaceKind.CHURCH])
def test_another_kind_of_the_name_is_no_neighbouring_village(
    tmp_path: Path, fake: FakeFetcher, kind: PlaceKind
) -> None:
    root = folder(tmp_path, place("mi-0001", "Lhota", kind=kind, coords=coords(52)))

    result = run_place_geocode(root, "Lhota", fetcher=fake)

    assert result.warnings == () and result.candidates[0].km is None
