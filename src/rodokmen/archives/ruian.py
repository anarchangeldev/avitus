"""Where today's house of a number stands, from the public map service of ČÚZK over the RÚIAN register.

The service is free, only an unreasonable load is refused (Zásady užívání dat a služeb ZÚ, 7.3). So one village costs
two requests whatever the number of houses, the answers are kept in `.rodokmen/` and only the name of the village and
the numbers are sent. OpenStreetMap is not asked: its Czech addresses come from the same register, and its search
gives a house of another part of the town when it does not have the right one.
"""

import re
from collections import defaultdict
from collections.abc import Collection, Iterable
from typing import Final
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict, ValidationError

from rodokmen.archives.base import ArchiveContext, Descriptions
from rodokmen.errors import RodokmenError
from rodokmen.geo import distance_km
from rodokmen.model.base import Frozen
from rodokmen.model.enums import CoordsSource
from rodokmen.model.values import Coords
from rodokmen.net.http import Headers

SITE: Final = "ags.cuzk.gov.cz"
_SERVICE: Final = f"https://{SITE}/arcgis/rest/services/RUIAN/MapServer"
_HEADERS: Final[Headers] = (("User-Agent", "rodokmen/1.0 (family genealogy map, occasional geocoding)"),)
_POINTS, _PARTS = 2, 11  # layers: the point of a building, a part of a municipality
_CONSCRIPTION: Final = 1  # the kind of a building with a „číslo popisné“; 2 has a „číslo evidenční“ (a cottage)
NEAR_KM: Final = 3  # farther it is a village of the same name, or a new house that got a freed number


class RuianHouse(Frozen):
    number: str
    part: str  # the part of the municipality that numbers its houses: „Testov II“
    coords: Coords


class _Attributes(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    kod: int
    nazev: str | None = None
    cisladomovni: str | None = None
    castobce: int | None = None


class _Point(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    x: float
    y: float


class _Feature(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    attributes: _Attributes
    geometry: _Point | None = None


class _Answer(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    features: tuple[_Feature, ...]  # an error comes with the status 200 and without them
    exceededTransferLimit: bool = False


def find_houses(
    ctx: ArchiveContext, names: Iterable[str], centre: Coords, numbers: Collection[str]
) -> dict[str, tuple[RuianHouse, ...]]:
    """The houses of the numbers (digits only) in the parts of a municipality of exactly these names, near `centre`.

    A town may be divided into „Testov I“, „Testov II“, each with its own numbers: then a number has more houses."""
    wanted = sorted({n for n in numbers if n.isascii() and n.isdigit()}, key=int)
    spelled = sorted({n.strip() for n in names if n.strip()})
    if not wanted or not spelled:
        return {}
    divided = [f"nazev LIKE {_quoted(f'{name} %')}" for name in spelled]
    where = " OR ".join([f"nazev IN ({','.join(map(_quoted, spelled))})", *divided])
    known = re.compile(rf"(?:{'|'.join(map(re.escape, spelled))})(?: [IVX]+)?")
    parts = {
        f.attributes.kod: name
        for f in _ask(ctx, _PARTS, where, "kod,nazev", points=False)
        if (name := f.attributes.nazev) and known.fullmatch(name)
    }
    if not parts:
        return {}
    where = (
        f"castobce IN ({','.join(map(str, sorted(parts)))}) AND cisladomovni IN ({','.join(map(_quoted, wanted))})"
        f" AND typstavebnihoobjektukod={_CONSCRIPTION}"
    )
    found: dict[str, list[RuianHouse]] = defaultdict(list)
    for feature in _ask(ctx, _POINTS, where, "kod,cisladomovni,castobce", points=True):
        number, part, at = feature.attributes.cisladomovni, feature.attributes.castobce, feature.geometry
        if number not in wanted or part not in parts or at is None:
            continue
        coords = Coords(lat=at.y, lon=at.x, source=CoordsSource.RUIAN, label=f"{parts[part]} č. p. {number}")
        if distance_km(coords, centre) <= NEAR_KM:
            found[number].append(RuianHouse(number=number, part=parts[part], coords=coords))
    return {number: tuple(houses) for number, houses in found.items()}


def _quoted(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _ask(ctx: ArchiveContext, layer: int, where: str, fields: str, *, points: bool) -> tuple[_Feature, ...]:
    query = {"f": "json", "where": where, "outFields": fields, "returnGeometry": str(points).lower(), "outSR": "4326"}
    url = f"{_SERVICE}/{layer}/query?{urlencode(query)}"
    kept, name = Descriptions(ctx.root, "ruian"), f"{layer}?{where}.json"
    stored = kept.read(name)
    if stored is not None and (answer := _parsed(stored)) is not None:
        return answer.features
    response = ctx.fetcher.get(url, headers=_HEADERS, image=False, retries=1)
    if response.status != 200:
        raise RodokmenError("geocoder_unavailable", f"RÚIAN teď neodpovídá (HTTP {response.status}).", _LATER)
    if (answer := _parsed(response.body)) is None:
        raise RodokmenError("unexpected_answer", "RÚIAN odpověděl něco nečekaného.", _LATER)
    kept.write(name, response.body)
    return answer.features


_LATER: Final = "Zkus to za chvíli znovu; co už odpověděl, se podruhé neposílá."


def _parsed(body: bytes) -> _Answer | None:
    """None also for a list that was cut short: a house missing in it would pass for one that is not there."""
    try:
        answer = _Answer.model_validate_json(body)
    except ValidationError:
        return None
    return None if answer.exceededTransferLimit else answer
