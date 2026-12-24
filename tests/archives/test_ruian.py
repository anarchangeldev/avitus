"""Houses from RÚIAN: the right part of the municipality, near enough, and nothing but the village and numbers sent."""

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from rodokmen.archives.base import ArchiveContext
from rodokmen.archives.ruian import find_houses
from rodokmen.errors import RodokmenError
from rodokmen.model.enums import CoordsSource
from rodokmen.model.values import Coords
from rodokmen.net.rules import load_rules
from tests.archives.fakes import FakeFetcher, Sent

CENTRE = Coords(lat=49, lon=15, source=CoordsSource.OSM)


def parts(*named: tuple[int, str]) -> str:
    return json.dumps({"features": [{"attributes": {"kod": kod, "nazev": name}} for kod, name in named]})


def points(*houses: tuple[str, int, float]) -> str:
    return json.dumps(
        {
            "features": [
                {"attributes": {"kod": 1, "cisladomovni": n, "castobce": part}, "geometry": {"x": 15, "y": lat}}
                for n, part, lat in houses
            ]
        }
    )


def service(named: str, houses: str) -> FakeFetcher:
    fake = FakeFetcher()
    fake.on(lambda sent: "/11/query" in sent.url, named)
    fake.on(lambda sent: "/2/query" in sent.url, houses)
    return fake


def ctx(fake: FakeFetcher, root: Path | None = None) -> ArchiveContext:
    return ArchiveContext(fetcher=fake, rules=load_rules(None), root=root)


def where(sent: Sent) -> str:
    return parse_qs(urlsplit(sent.url).query)["where"][0]


def test_two_requests_for_any_number_of_houses() -> None:
    fake = service(parts((10, "Lhota")), points(("7", 10, 49.001), ("12", 10, 49.002)))
    found = find_houses(ctx(fake), ["Lhota"], CENTRE, ["12", "7", "162b"])
    assert {n: (h.part, h.coords.lat, h.coords.source) for n, [h] in found.items()} == {
        "7": ("Lhota", 49.001, "ruian"),
        "12": ("Lhota", 49.002, "ruian"),
    }
    assert [where(sent) for sent in fake.sent] == [
        "nazev IN ('Lhota') OR nazev LIKE 'Lhota %'",
        "castobce IN (10) AND cisladomovni IN ('7','12') AND typstavebnihoobjektukod=1",
    ]


def test_only_the_very_name_and_only_near() -> None:
    fake = service(parts((10, "Lhota"), (11, "Lhota u Testova"), (12, "Lhota")), points(("7", 10, 49.5), ("7", 11, 49)))
    assert find_houses(ctx(fake), ["Lhota"], CENTRE, ["7"]) == {}
    assert "castobce IN (10,12)" in where(fake.sent[1])


def test_a_divided_town_gives_all_its_houses_of_the_number() -> None:
    fake = service(parts((10, "Testov I"), (11, "Testov IV")), points(("7", 10, 49), ("7", 11, 49.01)))
    [houses] = find_houses(ctx(fake), ["Testov"], CENTRE, ["7"]).values()
    assert [h.part for h in houses] == ["Testov I", "Testov IV"]


def test_an_apostrophe_stays_in_the_name() -> None:
    fake = service(parts(), points())
    assert find_houses(ctx(fake), ["L'hota"], CENTRE, ["7"]) == {}
    assert "'L''hota'" in where(fake.sent[0]) and len(fake.sent) == 1


def test_an_answer_is_asked_for_once(tmp_path: Path) -> None:
    fake = service(parts((10, "Lhota")), points(("7", 10, 49)))
    first = find_houses(ctx(fake, tmp_path), ["Lhota"], CENTRE, ["7"])
    assert find_houses(ctx(fake, tmp_path), ["Lhota"], CENTRE, ["7"]) == first and len(fake.sent) == 2


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (json.dumps({"error": {"code": 400}}), "unexpected_answer"),
        (json.dumps({"features": [], "exceededTransferLimit": True}), "unexpected_answer"),
        (503, "geocoder_unavailable"),
    ],
)
def test_a_bad_answer_is_an_error_and_is_not_kept(tmp_path: Path, answer: str | int, code: str) -> None:
    fake = FakeFetcher()
    fake.on(lambda sent: True, answer)
    for _ in range(2):
        with pytest.raises(RodokmenError) as e:
            find_houses(ctx(fake, tmp_path), ["Lhota"], CENTRE, ["7"])
        assert e.value.code == code
    assert len(fake.sent) == 2
