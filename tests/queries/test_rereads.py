from pathlib import Path

from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import MediaKind, Sex
from rodokmen.model.ids import MediaId
from rodokmen.model.sources import Record
from rodokmen.model.values import Transcript
from rodokmen.queries.rereads import rereads
from rodokmen.stem import surname_stem
from rodokmen.storage.store import Store
from tests.factories import attr, couple, identification, person, persona, record, source, surname
from tests.project import make_project

PATH = "vyzkum/a.jpg"


def media(id: str, path: str) -> MediaFile:
    return MediaFile(
        id=MediaId(id), kind=MediaKind.CROP, path=path, sha256="0" * 64, size=1, mime="image/jpeg",
        attribution=attr(),
    )  # fmt: skip


def read(id: str, transcript: str | None, image: str | None = "so-000001") -> Record:
    return evolve(
        record(id, "zd-0001"),
        transcript=Transcript(original=transcript) if transcript else None,
        media=(MediaId(image),) if image else (),
    )


def test_doubtful_readings_with_a_stored_picture(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        source("zd-0001"),
        media("so-000001", PATH),
        media("so-000002", "vyzkum/pryc.jpg"),
        read("ci-000001", "Jan Hrnčíř"),
        read("ci-000002", "Jan Hrnek"),
        read("ci-000003", "Jan (?) […], Häusler (?)"),
        read("ci-000004", "vše jasné"),
        read("ci-000005", "Jan (?)", image=None),
        read("ci-000006", "Jan (?)", image="so-000002"),
        *(surname(f"pj-000{n}", name, (surname_stem(name),)) for n, name in enumerate(("Hrnčíř", "Hrnek"), 1)),
        person("os-0001"),
        persona("vy-000001", "ci-000001", "Hrnčíř", "pj-0001"),
        persona("vy-000002", "ci-000002", "Hrnek", "pj-0002"),
        identification("zt-0001", "vy-000001", "os-0001"),
        identification("zt-0002", "vy-000002", "os-0001"),
    )
    (tmp_path / "vyzkum").mkdir(exist_ok=True)
    (tmp_path / PATH).write_bytes(b"x")
    with Store.open(project) as store, store.read():
        output = rereads(store, project, None)
    found = [(r.record, r.doubts, len(r.disputed)) for r in output.records.items]
    assert found == [("ci-000001", 0, 1), ("ci-000002", 0, 1), ("ci-000003", 3, 0)]
    text = output.as_text()
    assert "čteno různě: Hrnčíř / Hrnek" in text
    assert PATH in text


def test_a_wife_under_her_husbands_name_is_no_dispute(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        source("zd-0001"),
        media("so-000001", PATH),
        *(read(f"ci-00000{n}", "vše jasné") for n in (1, 2, 3)),
        *(surname(f"pj-000{n}", name, (surname_stem(name),)) for n, name in enumerate(("Hrnčíř", "Pekař"), 1)),
        person("os-0001"),
        person("os-0002", Sex.F),
        couple("vz-000001", "os-0001", "os-0002"),
        persona("vy-000001", "ci-000001", "Hrnčíř", "pj-0001"),
        persona("vy-000002", "ci-000002", "Pekař", "pj-0002"),
        persona("vy-000003", "ci-000003", "Hrnčíř", "pj-0001"),
        identification("zt-0001", "vy-000001", "os-0001"),
        identification("zt-0002", "vy-000002", "os-0002"),
        identification("zt-0003", "vy-000003", "os-0002"),
    )
    (tmp_path / "vyzkum").mkdir(exist_ok=True)
    (tmp_path / PATH).write_bytes(b"x")
    with Store.open(project) as store, store.read():
        assert rereads(store, project, None).records.items == ()
