"""A project of the original skill (rodokmen-skill by Jindřich Šaršon, github.com/sarsonj/rodokmen-skill) as it is on
the disk: read whole before anything is written, and never changed.

`data/osoby.py` is a Python file the old tools execute, so it is executed here too, in a process of its own.
"""

import json
import re
import subprocess
import sys
import unicodedata
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, Final, cast

from pydantic import ConfigDict, Field, ValidationError, model_validator

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen, evolve

_TIMEOUT: Final = 120
_PEOPLE: Final = """
import json, sys
names = {}
exec(open(sys.argv[1], encoding="utf-8-sig").read(), names)
wanted = {k: names.get(k) or d for k, d in dict(P={}, SAME={}, LINES={}, SIDE=[], ISSUES=[], HYPOTEZY=[]).items()}
sys.stdout.buffer.write(json.dumps(wanted, ensure_ascii=False, default=str).encode("utf-8"))
"""
_COMMENT: Final = re.compile(r"<!--.*?-->", re.DOTALL)
_HEADING: Final = re.compile(r"^#{2,}[ \t]+(.+?)[ \t]*$", re.MULTILINE)
_UNKNOWN_PARENT: Final = ("otec neuveden", "matka neuvedena")


class _Old(Frozen):
    """Fields nobody knows are left alone: every project may have its own."""

    model_config = ConfigDict(extra="ignore", coerce_numbers_to_str=True, populate_by_name=True)

    @model_validator(mode="before")
    @classmethod
    def _null_is_missing(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        return {k: v for k, v in cast(dict[str, object], value).items() if v is not None}


class OldPerson(_Old):
    name: str = Field("", alias="n")
    years: str = Field("", alias="y")
    status: str = Field("unk", alias="st")  # doc, prob, fam, mh, unk
    facts: tuple[str, ...] = Field((), alias="f")
    records: tuple[str, ...] = Field((), alias="r")
    note: str = ""
    tree_number: str = Field("", alias="ged")
    tree_uid: str = Field("", alias="uid")

    @property
    def is_placeholder(self) -> bool:
        """An unknown parent, whom the old export leaves out."""
        return self.name.startswith(_UNKNOWN_PARENT) or self.name in ("", "?")


class OldRelative(_Old):
    """Somebody outside the direct line; the old project has no more than a sentence about them."""

    of: int = Field(alias="k")
    name: str = Field("", alias="n")
    text: str = Field("", alias="t")
    records: tuple[str, ...] = Field((), alias="r")


class OldHypothesis(_Old):
    line: int = Field(0, alias="rod")
    title: str = Field("", alias="nadpis")
    text: str = ""
    items: tuple[tuple[str, str], ...] = Field((), alias="polozky")
    records: tuple[str, ...] = Field((), alias="zaznamy")


class OldRecord(_Old):
    key: str = Field(alias="klic")
    volume: str = Field("", alias="svazek")
    frame: str = Field("", alias="snimek")
    kind: str = Field("", alias="druh")  # N, O, Z, I, S, J
    date: str = Field("", alias="datum")
    title: str = Field("", alias="nazev")
    summary: str = Field("", alias="shrnuti")
    url: str = Field("", alias="odkaz")


class OldVolume(_Old):
    archive: str = Field("", alias="archiv")
    portal: str = ""
    title: str = Field("", alias="svazek")
    description: str = Field("", alias="popis")
    url: str = ""


class OldTranscript(_Old):
    original: str = Field("", alias="orig")
    czech: str = Field("", alias="cs")


class OldFrame(_Old):
    boxes: tuple[tuple[float, float, float, float], ...] = ()


class OldDocument(_Old):
    picture: str = Field(alias="img")
    caption: str = Field("", alias="popis")
    people: tuple[int, ...] = Field((), alias="osoby")


class OldPlace(_Old):
    osm: str = ""
    lat: float | None = None
    lon: float | None = None

    def written(self, name: str) -> str:
        """How the old export writes the place: the name of OpenStreetMap without the postcode."""
        parts = [p.strip() for p in self.osm.split(",") if p.strip()]
        parts = [p for p in parts if not re.fullmatch(r"\d{3} ?\d{2}", p)]
        return ", ".join(parts) if parts and parts[0] == name else name


class Section(Frozen):
    title: str
    text: str


class DiaryRow(Frozen):
    """A row of the research diary; a column that is missing is empty."""

    number: str
    date: str
    source: str
    scope: str
    goal: str
    result: str
    citation: str


class OldProject(Frozen):
    folder: Path
    people: Mapping[int, OldPerson]
    same: Mapping[int, int]  # a second number of an ancestor -> the main one
    lines: Mapping[int, tuple[str, str]]  # name of the family and a sentence about it
    relatives: tuple[OldRelative, ...]
    questions: tuple[tuple[str, str], ...]
    hypotheses: tuple[OldHypothesis, ...]
    records: tuple[OldRecord, ...]
    volumes: Mapping[str, OldVolume]
    transcripts: Mapping[str, OldTranscript]
    frames: Mapping[str, OldFrame]
    documents: tuple[OldDocument, ...]
    places: Mapping[str, OldPlace]
    diary: tuple[DiaryRow, ...]
    diary_odd: tuple[str, ...]  # lines of the table that are no row of it
    stories: tuple[Section, ...]
    story: Section | None
    story_lead: str
    requests: tuple[Section, ...]
    from_family: tuple[Section, ...]
    site: Mapping[str, object]  # web.json without the login

    def main_number(self, number: int) -> int:
        return self.same.get(number, number)

    def persons(self) -> dict[int, OldPerson]:
        """The people who are persons, each under the main number with the records of all their numbers."""
        found = {k: p for k, p in sorted(self.people.items()) if self.main_number(k) == k and not p.is_placeholder}
        for other, main in self.same.items():
            if main in found and other in self.people:
                records = dict.fromkeys((*found[main].records, *self.people[other].records))
                found[main] = evolve(found[main], records=tuple(records))
        return found

    def picture(self, key: str) -> Path | None:
        """The picture in the full resolution, else the smaller one made for the website."""
        files = (self.folder / top / f"{key}.jpg" for top in ("zdroje", "vyrezy"))
        return next((f for f in files if f.is_file()), None)

    def slugs(self) -> dict[str, int]:
        """The addresses of people on the old website, which its stories link to."""
        found: dict[str, int] = {}
        for number, person in self.persons().items():
            years = [] if person.years.strip().startswith(("?", "†")) else re.findall(r"\d{4}", person.years)
            slug = _slug(" ".join((person.name, *years[:1])))
            found[slug if slug not in found else f"{slug}-{number}"] = number
        return found


def read_old_project(folder: Path) -> OldProject:
    folder = folder.resolve()
    if not (folder / "data" / "osoby.py").is_file():
        raise RodokmenError(
            "old_project_missing",
            f"{folder} není projekt původního skillu: chybí v něm data/osoby.py.",
            hint="zadej složku starého projektu, tu se složkami data/ a vyrezy/",
        )
    try:
        return _read(folder)
    except (ValidationError, ValueError, TypeError, AttributeError) as exc:
        raise _unreadable(str(exc)) from exc


def export_gedcom(old: OldProject, out: Path) -> None:
    """The people as GEDCOM by the tool of the old project itself: nobody else reads its facts better."""
    tool = old.folder / "tools" / "ged_export.py"
    if not tool.is_file():
        raise RodokmenError(
            "old_project_outdated",
            "Starý projekt ještě neumí export do GEDCOM (chybí tools/ged_export.py).",
            hint="aktualizuj ho původním skillem (řekni Claudovi: aktualizuj projekt rodokmenu) a zkus to znovu",
        )
    done = _python(str(tool), "--bez-obrazku", "--zijici", "--vystup", str(out), cwd=old.folder)
    if done.returncode or not out.is_file():
        said = done.stderr.decode("utf-8", "replace").strip() or done.stdout.decode("utf-8", "replace").strip()
        raise RodokmenError(
            "old_export_failed",
            f"Export starého projektu selhal: {said[-600:]}",
            hint="pusť ve starém projektu python3 -I tools/kontrola.py a oprav, co hlásí",
        )


def _read(folder: Path) -> OldProject:
    data = folder / "data"
    people = _people(data / "osoby.py")
    story, lead = _story(_text(data / "pribeh.md"))
    diary, odd = _diary(_text(data / "research_log.md"))
    records = (OldRecord.model_validate(r) for r in _list(data / "zaznamy.json"))
    return OldProject(
        folder=folder,
        people={int(k): OldPerson.model_validate(p) for k, p in _object(people["P"]).items()},
        same={int(a): int(str(b)) for a, b in _object(people["SAME"]).items()},
        lines={int(k): _pair(v) for k, v in _object(people["LINES"]).items()},
        relatives=tuple(map(OldRelative.model_validate, _array(people["SIDE"]))),
        questions=tuple(map(_pair, _array(people["ISSUES"]))),
        hypotheses=tuple(map(OldHypothesis.model_validate, _array(people["HYPOTEZY"]))),
        records=tuple({r.key: r for r in records}.values()),
        volumes=_models(OldVolume, data / "svazky.json"),
        transcripts=_models(OldTranscript, data / "prepisy.json"),
        frames=_models(OldFrame, data / "zvyrazneni.json"),
        documents=tuple(map(OldDocument.model_validate, _list(data / "dokumenty.json"))),
        places=_models(OldPlace, data / "mista.json"),
        diary=diary,
        diary_odd=odd,
        stories=tuple(sections(_text(data / "zajimavosti.md"))),
        story=story,
        story_lead=lead,
        requests=tuple(sections(_text(data / "archivni_dotazy.md"))),
        from_family=tuple(sections(_text(data / "udaje_od_rodiny.md"), intro="Údaje od rodiny")),
        site={k: v for k, v in _object(_json(data / "web.json") or {}).items() if k != "prihlaseni"},
    )


def sections(text: str, *, intro: str | None = None) -> Iterator[Section]:
    """The text under each heading but the first-level one; `intro` = the title of what stands before the headings."""
    headings = list(_HEADING.finditer(text))
    before = re.sub(r"\A\s*#[ \t].*\n?", "", text[: headings[0].start() if headings else None]).strip()
    if intro is not None and before:
        yield Section(title=intro, text=before)
    ends = [*(h.start() for h in headings[1:]), len(text)]
    for heading, end in zip(headings, ends[: len(headings)], strict=True):
        body = text[heading.end() : end].strip().removesuffix("---").strip()
        if body:
            yield Section(title=heading[1], text=body)


def _story(text: str) -> tuple[Section | None, str]:
    """`pribeh.md`: a title and a lead between two `---`, then chapters."""
    parts = re.match(r"\A\s*---\n(.*?)\n---\n?(.*)\Z", text, re.DOTALL)
    head, body = (parts[1], parts[2].strip()) if parts else ("", text.strip())
    fields = {k.strip(): v.strip().strip("'\"") for k, _, v in (line.partition(":") for line in head.splitlines())}
    return (Section(title=fields.get("title") or "Příběh rodu", text=body) if body else None), fields.get("lead", "")


def _diary(text: str) -> tuple[tuple[DiaryRow, ...], tuple[str, ...]]:
    rows: list[DiaryRow] = []
    odd: list[str] = []
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = [c.replace("\\|", "|").strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        if cells[0] == "#" or all(re.fullmatch(r":?-+:?", c) for c in cells):
            continue
        if len(cells) < 5:
            odd.append(line.strip())
            continue
        cells += [""] * (7 - len(cells))
        cells[5:] = [cells[5], " | ".join(c for c in cells[6:] if c)]  # an unescaped | in the last columns
        fields = ("number", "date", "source", "scope", "goal", "result", "citation")
        rows.append(DiaryRow(**dict(zip(fields, cells, strict=True))))
    return tuple(rows), tuple(odd)


def _people(file: Path) -> dict[str, object]:
    done = _python("-c", _PEOPLE, str(file), cwd=file.parent)
    if done.returncode:
        raise _unreadable(f"osoby.py: {done.stderr.decode('utf-8', 'replace').strip()[-400:]}")
    return _object(json.loads(done.stdout))


def _python(*args: str, cwd: Path) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            [sys.executable, "-I", "-X", "utf8", *args], cwd=cwd, capture_output=True, check=False, timeout=_TIMEOUT
        )
    except subprocess.TimeoutExpired as exc:
        raise _unreadable(f"nástroj neskončil do {_TIMEOUT} s") from exc


def _text(file: Path) -> str:
    text = file.read_text(encoding="utf-8-sig") if file.is_file() else ""
    return _COMMENT.sub("", text)


def _models[M: _Old](cls: type[M], file: Path) -> dict[str, M]:
    return {key: cls.model_validate(value) for key, value in _object(_json(file) or {}).items()}


def _list(file: Path) -> list[object]:
    return _array(_json(file) or [])


def _json(file: Path) -> object:
    if not file.is_file():
        return None
    try:
        return json.loads(file.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise _unreadable(f"{file.name}: {exc}") from exc


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise _unreadable(f"čekal jsem slovník, je tu {str(value)[:80]}")
    return cast(dict[str, object], value)


def _array(value: object) -> list[object]:
    if not isinstance(value, list):
        raise _unreadable(f"čekal jsem seznam, je tu {str(value)[:80]}")
    return cast(list[object], value)


def _pair(value: object) -> tuple[str, str]:
    first, second = [*map(str, _array(value)), "", ""][:2]
    return first, second


def _slug(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")


def _unreadable(problem: str) -> RodokmenError:
    return RodokmenError(
        "old_project_unreadable",
        f"Starý projekt nejde přečíst: {problem}",
        hint="oprav uvedené místo ve starém projektu (python3 -I tools/kontrola.py); nic se nezapsalo",
    )
