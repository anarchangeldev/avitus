# Its packages are not those of the application, so nobody can check their types here.
# pyright: basic, reportMissingImports=false, reportMissingModuleSource=false
"""Makes the landscape of the map from open data. Run by hand, only when a place is new:

    uv run --with rasterio --with shapely python src/rodokmen/webapp/scripts/relief.py SITE.json PROJECT/krajina
    … --base         # the whole region of the template again (`src/relief/base.json`)

SITE.json is what the template gets; its `places` are used. The squares around them tell where the family lived, so
they belong to the project: the build of the website takes them from its folder `krajina/`. Commit them there, the
website then needs neither this script nor any map service. What exists is kept. The files are plain numbers in JSON
on purpose: the check of the release reads them like any other text.

Only squares of landscape are asked for, as any map viewer would; nothing about the family goes out.

Sources (keep the notes in `src/lib/relief.ts` in step): Copernicus DEM GLO-30, ESA WorldCover 2021, OpenStreetMap
through the Overpass API, Natural Earth.
"""

import argparse
import json
import math
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.env import Env
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from shapely.geometry import LineString, Polygon, box

from rodokmen.net import get

TEMPLATE = Path(__file__).resolve().parent.parent / "src" / "relief"  # only the base, which names no place
R = 6378.137  # km, the sphere of web Mercator
LAT0 = 50.0
SCALE = math.cos(math.radians(LAT0))  # so that a kilometre of the plane is a kilometre at 50° N
AGENT = (("User-Agent", "rodokmen-relief/1 (one-off offline build)"), ("Accept", "application/json"))

BASE = {"west": 10.6, "south": 44.9, "size": 850.0, "cells": 768, "step": 8}
MID = {"size": 64.0, "cells": 384, "step": 2, "near": 20.0}  # `near`: another place this close (km) shares the square
NEAR = {"size": 10.0, "cells": 384, "step": 0.5, "near": 1.0}
VILLAGE_KM, MOST_HOUSES = 1.7, 2600

DEM = "/vsicurl/https://copernicus-dem-30m.s3.amazonaws.com/{0}/{0}.tif"
WORLD_COVER = "/vsicurl/https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map"
COVER = WORLD_COVER + "/ESA_WorldCover_10m_2021_v200_{}_Map.tif"
EARTH = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_10m_{}.geojson"
OVERPASS = "https://overpass-api.de/api/interpreter"
# WorldCover class -> ours: 0 meadow, 1 forest, 2 field, 3 town, 4 water, 5 bare
CLASSES = {10: 1, 20: 0, 30: 0, 40: 2, 50: 3, 60: 5, 70: 5, 80: 4, 90: 0, 95: 1, 100: 0}


def plane(lon: float, lat: float) -> tuple[float, float]:
    y = math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    return R * SCALE * math.radians(lon), R * SCALE * y


def globe(x: float, y: float) -> tuple[float, float]:
    return math.degrees(x / R / SCALE), math.degrees(2 * math.atan(math.exp(y / R / SCALE)) - math.pi / 2)


class Square:
    """`x`, `y` is the south-west corner in the plane, km."""

    def __init__(self, x: float, y: float, size: float, cells: int) -> None:
        self.x, self.y, self.size, self.cells = x, y, size, cells
        self.west, self.south = globe(x, y)
        self.east, self.north = globe(x + size, y + size)

    def _warped(self, url: str, pixel: float, how: Resampling, nodata: float) -> np.ndarray | None:
        """`cells + 1` values a side: they stand at the corners of the cells."""
        step = self.size / self.cells * 1000 / SCALE
        north = (self.y + self.size) * 1000 / SCALE
        origin = from_origin(self.x * 1000 / SCALE - step / 2, north + step / 2, step, step)
        n = self.cells + 1
        smaller = math.floor(math.log2(self.size / self.cells * 1000 / pixel)) - 1  # the ready-made reduced picture
        options = {"OVERVIEW_LEVEL": min(smaller - 1, 2 if pixel > 20 else 5)} if smaller >= 1 else {}
        try:
            with (
                rasterio.open(url, **options) as source,
                WarpedVRT(
                    source, crs="EPSG:3857", transform=origin, width=n, height=n, resampling=how, nodata=nodata
                ) as warped,
            ):
                return warped.read(1)
        except rasterio.errors.RasterioIOError:
            return None  # the sea has no tile

    def _all(self, urls: list[str], pixel: float, how: Resampling, nodata: float) -> list[np.ndarray]:
        with ThreadPoolExecutor(6) as pool:
            parts = pool.map(lambda url: self._warped(url, pixel, how, nodata), urls)
            return [part for part in parts if part is not None]

    def heights(self) -> np.ndarray:
        how = Resampling.bilinear if self.size < 20 else Resampling.average
        urls = [
            DEM.format(f"Copernicus_DSM_COG_10_N{lat:02}_00_E{lon:03}_00_DEM")
            for lat in range(math.floor(self.south), math.floor(self.north) + 1)
            for lon in range(math.floor(self.west), math.floor(self.east) + 1)
        ]
        found = np.full((self.cells + 1,) * 2, np.nan)
        for part in self._all(urls, 30, how, -9999):
            found = np.where(np.isnan(found) & (part > -9000), part, found)
        return np.nan_to_num(without_seams(found), nan=0.0)  # the sea has no tile

    def cover(self) -> np.ndarray:
        urls = [
            COVER.format(f"N{lat:02}E{lon:03}")
            for lat in range(math.floor(self.south / 3) * 3, math.floor(self.north) + 1, 3)
            for lon in range(math.floor(self.west / 3) * 3, math.floor(self.east) + 1, 3)
        ]
        found = np.zeros((self.cells + 1,) * 2)
        for part in self._all(urls, 10, Resampling.mode, 0):
            found = np.where(found == 0, part, found)
        found = without_seams(np.where(found == 0, np.nan, found))
        return np.vectorize(lambda v: CLASSES.get(int(v), 4))(np.nan_to_num(found, nan=80))

    def json(self, step: float) -> dict[str, object]:
        rows = np.round(self.heights() / step).astype(int)
        deltas = np.diff(rows, axis=1, prepend=0)
        deltas[1:, 0] = np.diff(rows[:, 0])
        return {
            "x": round(self.x, 3), "y": round(self.y, 3), "size": self.size, "cells": self.cells, "step": step,
            "heights": [" ".join(map(str, row)) for row in deltas.tolist()],
            "cover": ["".join(map(str, row)) for row in self.cover().tolist()],
        }  # fmt: skip

    def lines(self, parts: list[list[tuple[float, float]]], tolerance: float) -> list[list[int]]:
        """Cut to the square and thinned; `[x, y, x, y…]` in hundredths of a cell from the north-west corner."""
        made: list[list[int]] = []
        area = box(self.x, self.y, self.x + self.size, self.y + self.size)
        for part in parts:
            if len(part) < 2:
                continue
            cut = LineString([plane(*point) for point in part]).intersection(area).simplify(tolerance)
            for line in getattr(cut, "geoms", [cut]):
                if line.geom_type == "LineString" and len(line.coords) > 1:
                    made.append([v for p in line.coords for v in self.cell(*p)])
        return made

    def cell(self, x: float, y: float) -> tuple[int, int]:
        k = self.cells / self.size * 100
        return round((x - self.x) * k), round((self.y + self.size - y) * k)

    def bounds(self) -> str:
        return f"{self.south:.4f},{self.west:.4f},{self.north:.4f},{self.east:.4f}"


def without_seams(values: np.ndarray) -> np.ndarray:
    """Where two tiles meet, a point may belong to neither: it takes the value of a neighbour."""
    for shift, axis in ((1, 0), (-1, 0), (1, 1), (-1, 1)):
        values = np.where(np.isnan(values), np.roll(values, shift, axis), values)
    return values


def fetch(url: str) -> dict:
    """No second try: whoever refuses is left alone, and the finished squares stay for the next run."""
    answer = get(url, headers=AGENT, timeout_s=180)
    if answer.status != 200:
        raise SystemExit(f"{answer.status}: {url[:60]}")
    return json.loads(answer.body)


def overpass(query: str) -> list[dict]:
    found = fetch(f"{OVERPASS}?data=" + quote(f"[out:json][timeout:120];({query};);out geom;"))["elements"]
    time.sleep(20)  # a shared free service
    return found


def path_of(way: dict) -> list[tuple[float, float]]:
    return [(p["lon"], p["lat"]) for p in way.get("geometry", [])]


def earth_lines(name: str, keep: Callable[[dict], bool]) -> list[list[tuple[float, float]]]:
    found: list[list[tuple[float, float]]] = []
    for feature in fetch(EARTH.format(name))["features"]:
        shape = feature["geometry"]
        if shape is None or not keep(feature["properties"]):
            continue
        parts = shape["coordinates"] if shape["type"] == "MultiLineString" else [shape["coordinates"]]
        found += [[(p[0], p[1]) for p in part] for part in parts]
    return found


def towns(places: list[dict], out: Path) -> list[tuple[float, float]]:
    """Where the houses stand. The coordinates of a municipality are the middle of its land, often a forest. The names
    are compared here; the question is only what lies around."""
    file = out / "towns.json"
    known: dict[str, list[float]] = json.loads(file.read_text()) if file.exists() else {}
    for place in places:
        lat, lon = place["lat"], place["lon"]
        key = f"{lat:.4f},{lon:.4f}"
        if key in known:
            continue
        kinds = "city|town|village|hamlet|suburb|neighbourhood"
        near = overpass(f'node["place"~"^({kinds})$"](around:4000,{lat:.4f},{lon:.4f})')
        named = [n for n in near if n.get("tags", {}).get("name", "").casefold() == place["name"].casefold()]
        home = plane(lon, lat)
        best = min(named, key=lambda n: math.dist(home, plane(n["lon"], n["lat"])), default={"lat": lat, "lon": lon})
        known[key] = [round(best["lat"], 5), round(best["lon"], 5)]
        print(key, known[key], "" if named else "not found")
    file.write_text(json.dumps(known, indent=1) + "\n")
    return [plane(*known[f"{p['lat']:.4f},{p['lon']:.4f}"][::-1]) for p in places]


def houses(square: Square, x: float, y: float) -> list[list[int]]:
    """`[x, y, width, depth, angle, kind]`: metres from the south-west corner, degrees; kind 1 is a church. The outline
    is a rectangle around the real one; heights and roofs are not in the data."""
    reach = VILLAGE_KM / SCALE * math.cos(math.radians(globe(x, y)[1])) * 1000
    lon, lat = globe(x, y)
    found: list[tuple[float, list[int]]] = []
    for way in overpass(f'way["building"](around:{reach:.0f},{lat:.5f},{lon:.5f})'):
        points = [plane(*p) for p in path_of(way)]
        if len(points) < 4:
            continue
        rect = Polygon(points).minimum_rotated_rectangle
        if not isinstance(rect, Polygon) or rect.area < 25e-6:
            continue
        a, b, c = list(rect.exterior.coords)[:3]
        wide, deep = math.dist(a, b), math.dist(b, c)
        angle = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        if wide < deep:
            wide, deep, angle = deep, wide, angle + 90
        tags = way.get("tags", {})
        church = tags.get("building") in ("church", "cathedral", "chapel") or tags.get("amenity") == "place_of_worship"
        middle = rect.centroid
        row = [
            (middle.x - square.x) * 1000,
            (middle.y - square.y) * 1000,
            wide * 1000,
            deep * 1000,
            angle % 180,
            church,
        ]
        found.append((math.dist((x, y), (middle.x, middle.y)), [round(v) for v in row]))
    return [row for _, row in sorted(found)[:MOST_HOUSES]]


def base() -> None:
    x, y = plane(BASE["west"], BASE["south"])
    square = Square(x, y, BASE["size"], BASE["cells"])
    rivers = earth_lines("rivers_lake_centerlines", lambda p: p["scalerank"] <= 7)
    borders = earth_lines("admin_0_boundary_lines_land", lambda p: True)
    save(TEMPLATE, "base", square.json(BASE["step"]) | {
        "rivers": square.lines(rivers, 0.4), "borders": square.lines(borders, 0.4),
    })  # fmt: skip


def detail(level: str, spec: dict, places: list[tuple[float, float]], out: Path) -> None:
    centres = [tuple(json.loads(p.read_text())["centre"]) for p in sorted(out.glob(f"{level}-*.json"))]
    for x, y in places:
        if any(math.dist((x, y), centre) < spec["near"] for centre in centres):
            continue
        centres.append((x, y))
        lon, lat = globe(x, y)
        square = Square(x - spec["size"] / 2, y - spec["size"] / 2, spec["size"], spec["cells"])
        made = square.json(spec["step"]) | {"centre": [round(x, 3), round(y, 3)]}
        area = square.bounds()
        if level == "mid":
            ways = overpass(f'way["waterway"="river"]({area});way["highway"~"^(motorway|trunk|primary)$"]({area})')
            made |= sorted_lines(square, ways, 0.08)
        else:
            roads = "motorway|trunk|primary|secondary|tertiary|unclassified|residential|living_street|track"
            ways = overpass(
                f'way["waterway"~"^(river|stream)$"]({area});way["highway"~"^({roads})$"]({area});'
                f'way["railway"="rail"]["service"!~"."]({area})'
            )
            made |= sorted_lines(square, ways, 0.006)
            made["houses"] = houses(square, x, y)
        save(out, f"{level}-{lat:.2f}-{lon:.2f}", made)


def sorted_lines(square: Square, ways: list[dict], tolerance: float) -> dict[str, list[list[int]]]:
    def of(test: Callable[[dict], bool]) -> list[list[int]]:
        return square.lines([path_of(w) for w in ways if test(w.get("tags", {}))], tolerance)

    return {
        "rivers": of(lambda t: t.get("waterway") == "river"),
        "streams": of(lambda t: t.get("waterway") == "stream"),
        "roads": of(lambda t: t.get("highway") not in (None, "track")),
        "tracks": of(lambda t: t.get("highway") == "track"),
        "rails": of(lambda t: "railway" in t),
    }


def save(folder: Path, name: str, made: dict[str, object]) -> None:
    text = json.dumps(made, separators=(",", ":"))
    (folder / f"{name}.json").write_text(text + "\n")
    print(name, f"{len(text) // 1024} kB")


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("site", nargs="?", type=Path)
    args.add_argument("out", nargs="?", type=Path, help="the folder krajina/ of the project")
    args.add_argument("--base", action="store_true")
    asked = args.parse_args()
    if asked.site and not asked.out:
        args.error("the folder krajina/ of the project is missing")
    with Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY=4, GDAL_HTTP_RETRY_DELAY=3):
        if asked.base:
            base()
        if asked.site:
            asked.out.mkdir(exist_ok=True)
            places = towns(json.loads(asked.site.read_text())["places"], asked.out)
            detail("mid", MID, places, asked.out)
            detail("near", NEAR, places, asked.out)


if __name__ == "__main__":
    main()
