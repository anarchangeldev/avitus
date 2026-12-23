import json
from collections.abc import Callable
from urllib.parse import parse_qs, urlsplit

import pytest

from rodokmen.archives.base import ArchiveContext
from rodokmen.archives.nominatim import NamedCoords, geocode
from rodokmen.errors import RodokmenError
from rodokmen.model.enums import CoordsSource
from rodokmen.model.values import Coords
from rodokmen.net.rules import load_rules
from tests.archives.fakes import FakeFetcher, Sent


def hit(lat: str, lon: str, name: str, cls: str = "place", kind: str = "village", **more: object) -> dict[str, object]:
    return {"lat": lat, "lon": lon, "display_name": name, "class": cls, "type": kind, "extra": 1, **more}


def answer(*hits: dict[str, object]) -> str:
    return json.dumps(list(hits))


def params(sent: Sent) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlsplit(sent.url).query).items()}


def asks(**wanted: str | None) -> Callable[[Sent], bool]:
    return lambda sent: all(params(sent).get(key) == value for key, value in wanted.items())


def at(name: str, lat: float, lon: float) -> NamedCoords:
    return NamedCoords(name=name, coords=Coords(lat=lat, lon=lon, source=CoordsSource.OSM))


@pytest.fixture
def fake() -> FakeFetcher:
    return FakeFetcher()


def context(fake: FakeFetcher) -> ArchiveContext:
    return ArchiveContext(fetcher=fake, rules=load_rules(None), root=None)


def test_asks_for_a_settlement_and_returns_coordinates(fake: FakeFetcher) -> None:
    fake.on(lambda sent: True, answer(hit("49.123456", "15.654321", "Lhotka, okres Vymyšlený")))

    result = geocode(context(fake), "Lhotka & spol", ())

    assert result.display_name == "Lhotka, okres Vymyšlený"
    assert result.coords == Coords(lat=49.1235, lon=15.6543, source=CoordsSource.OSM, label=result.display_name)
    assert result.settlement and result.warnings == ()
    [sent] = fake.sent
    assert sent.url.startswith("https://nominatim.openstreetmap.org/search?")
    assert params(sent) == {
        "q": "Lhotka & spol, Česko",
        "format": "json",
        "limit": "5",
        "featuretype": "settlement",
    }
    assert sent.image is False
    assert dict(sent.headers)["User-Agent"].startswith("rodokmen")


def test_first_settlement_wins_over_earlier_results(fake: FakeFetcher) -> None:
    fake.on(
        lambda sent: True,
        answer(
            hit("1", "1", "bar", "amenity", "bar"),
            hit("2", "2", "pole", "place", "locality"),
            hit("3", "3", "okres", "boundary", "administrative", addresstype="county"),
            hit("4", "4", "obec", "boundary", "administrative", place_rank=16),
            hit("5", "5", "ves"),
        ),
    )

    assert geocode(context(fake), "X", ()).display_name == "obec"


def test_falls_back_to_anything_and_says_it_is_not_a_village(fake: FakeFetcher) -> None:
    fake.on(asks(featuretype="settlement"), answer())
    fake.on(asks(featuretype=None), answer(hit("49", "15", "Hospoda U lípy", "amenity", "pub")))

    result = geocode(context(fake), "Lípa", ())

    assert not result.settlement
    assert result.warnings == ("POZOR: není obec – zkontrolujte: Lípa → Hospoda U lípy",)
    assert len(fake.sent) == 2


def test_later_settlement_wins_over_an_earlier_other_thing(fake: FakeFetcher) -> None:
    fake.on(asks(featuretype="settlement"), answer(hit("1", "1", "bar", "amenity", "bar")))
    fake.on(asks(featuretype=None), answer(hit("2", "2", "ves")))

    assert geocode(context(fake), "X", ()).display_name == "ves"


def test_looks_in_the_neighbouring_countries_when_nothing_is_found(fake: FakeFetcher) -> None:
    fake.on(asks(q="Horná Ves, Česko"), answer())
    fake.on(asks(q="Horná Ves", countrycodes="sk,pl,at,de,hu"), answer(hit("48.7", "18.5", "Horná Ves, Slovensko")))

    result = geocode(context(fake), "Horná Ves", ())

    assert result.warnings == ("MIMO ČESKO: Horná Ves → Horná Ves, Slovensko – zkontroluj, že je to ono",)
    assert len(fake.sent) == 3


def test_nothing_found(fake: FakeFetcher) -> None:
    fake.on(lambda sent: True, answer())

    with pytest.raises(RodokmenError) as error:
        geocode(context(fake), "Nikde", ())

    assert error.value.code == "not_found"
    assert "NENALEZENO: Nikde" in error.value.message
    assert len(fake.sent) == 4


# one degree of latitude is 111.19 km
@pytest.mark.parametrize(("lat", "warned"), [(49.44, False), (49.46, True)])
def test_warns_when_far_from_every_other_place(fake: FakeFetcher, lat: float, warned: bool) -> None:
    fake.on(lambda sent: True, answer(hit(str(lat), "15", "Lhota, okres Daleký")))

    result = geocode(context(fake), "Lhota", [at("Daleko", 40, 15), at("Blízko", 49, 15)])

    expected = "POZOR: Lhota je 51 km od nejbližšího místa (Blízko) – je to ono? Lhota, okres Daleký"
    assert result.warnings == ((expected,) if warned else ())


def test_near_replaces_the_other_places(fake: FakeFetcher) -> None:
    fake.on(lambda sent: True, answer(hit("49", "15", "Lhota")))

    result = geocode(context(fake), "Lhota", [at("Vedle", 49, 15)], near=at("Daleko", 50, 15))

    assert result.warnings == ("POZOR: Lhota je 111 km od místa Daleko – je to ono? Lhota",)


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (500, "geocoder_unavailable"),
        ("<html>", "unexpected_answer"),
        ("{}", "unexpected_answer"),
        (answer({"lat": "x", "lon": "1", "display_name": "a"}), "unexpected_answer"),
        (answer(hit("91", "1", "a")), "unexpected_answer"),
    ],
    ids=["500", "not json", "not a list", "bad number", "out of range"],
)
def test_broken_answer_is_reported_at_once(fake: FakeFetcher, reply: int | str, code: str) -> None:
    fake.on(lambda sent: True, reply)

    with pytest.raises(RodokmenError) as error:
        geocode(context(fake), "Lhota", ())

    assert error.value.code == code
    assert "Geokodér OpenStreetMap teď neodpovídá" in error.value.message
    assert [sent.retries for sent in fake.sent] == [1]  # the client's retry of the connection is the only one


@pytest.mark.parametrize("name", ["", "  "])
def test_empty_name_asks_nothing(fake: FakeFetcher, name: str) -> None:
    with pytest.raises(RodokmenError) as error:
        geocode(context(fake), name, ())

    assert error.value.code == "usage"
    assert fake.sent == []


@pytest.mark.parametrize("status", [403, 429])
def test_refusal_is_not_asked_again(fake: FakeFetcher, status: int) -> None:
    fake.on(lambda sent: True, status)

    with pytest.raises(RodokmenError):
        geocode(context(fake), "Lhota", ())

    assert len(fake.sent) == 1


def test_outage_is_reported_as_an_unavailable_geocoder(fake: FakeFetcher) -> None:
    fake.on(lambda sent: True, RodokmenError("network", "nominatim.openstreetmap.org neodpovídá (TimeoutError)."))

    with pytest.raises(RodokmenError) as error:
        geocode(context(fake), "Lhota", ())

    assert error.value.code == "geocoder_unavailable"
    assert "TimeoutError" in error.value.message
    assert len(fake.sent) == 1  # the client has already retried the connection


def test_certificate_error_passes_through(fake: FakeFetcher) -> None:
    fake.on(lambda sent: True, RodokmenError("certificate", "certifikát"))

    with pytest.raises(RodokmenError) as error:
        geocode(context(fake), "Lhota", ())

    assert error.value.code == "certificate"


def test_offers_every_distinct_village_of_the_name(fake: FakeFetcher) -> None:
    fake.on(
        lambda sent: True,
        answer(
            hit("49", "15", "Lhota, okres Jedna"),
            hit("49.01", "15", "Lhota, obecní hranice", "boundary", "administrative", addresstype="village"),
            hit("50", "15", "Lhota, okres Dva"),
            hit("48", "15", "hospoda Lhota", "amenity", "pub"),
        ),
    )

    result = geocode(context(fake), "Lhota", [at("Blízko", 50, 15)])

    assert [(c.display_name, c.km, c.from_place) for c in result.candidates] == [
        ("Lhota, okres Jedna", 111.2, "Blízko"),
        ("Lhota, okres Dva", 0.0, "Blízko"),
    ]
    assert result.display_name == result.candidates[0].display_name
    assert not result.truncated


def test_candidates_without_other_places_and_a_full_answer(fake: FakeFetcher) -> None:
    fake.on(lambda sent: True, answer(*(hit(str(45 + n), "15", f"Lhota {n}") for n in range(5))))

    result = geocode(context(fake), "Lhota", ())

    assert len(result.candidates) == 5 and result.truncated
    assert {(c.km, c.from_place) for c in result.candidates} == {(None, None)}


def test_close_hits_of_different_names_stay_apart(fake: FakeFetcher) -> None:
    fake.on(
        lambda sent: True,
        answer(hit("49", "15", "Lhota, okres A"), hit("49.01", "15", "Malá Lhota"), hit("49.02", "15", "LHOTA, kraj")),
    )

    result = geocode(context(fake), "Lhota", ())

    assert [c.display_name for c in result.candidates] == ["Lhota, okres A", "Malá Lhota"]
