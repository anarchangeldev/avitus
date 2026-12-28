"""The search for secrets: one is slipped into every kind of place of a good release and has to be found there."""

import json
from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import AttributeValue, EventValue
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import FactKind, Restriction
from rodokmen.model.family import Note
from rodokmen.model.ids import NoteId
from rodokmen.model.kinds import Entity
from rodokmen.model.values import PlaceRef
from rodokmen.project import Project
from rodokmen.rules.living_names import NameWatch
from rodokmen.site.leaks import Secrets, find_leaks, secrets_of, words
from rodokmen.site.media import picture_stems
from rodokmen.site.release import ReleaseDir
from tests.factories import fact, write_entity
from tests.project import open_store
from tests.site.project import TODAY, sampled, site_project
from tests.site.tiny_release import DEAD_PAGE, LIVING_PAGE, fragment, page, put, tiny_release

LIVING, DEAD, EVA = "os-0001", "os-0004", "os-0020"
SENTENCE = "Od podzimu se léčí v sanatoriu na kraji lesa."
STORY = f"Krátce. {SENTENCE} Víc se neví."
CAPTION = "Zahrada za plotem"
HIDDEN = sampled(MediaFile, "so-000005", restriction=Restriction.CONFIDENTIAL, caption=CAPTION)
CUT = sampled(MediaFile, "so-000001", derived_from="so-000005")


def secretive(folder: Path, *entities: Entity) -> Project:
    """The sample family and `entities`, written past the rules of the database."""
    project = site_project(folder)
    for entity in entities:
        write_entity(project.root, entity)
    return project


def event(id: str, person: str, day: str, *, kind: FactKind = FactKind.BIRTH, **changes: object) -> Entity:
    return evolve(fact(kind, id, person, value=EventValue(date=parse_cs(day))), **changes)


def note(*about: str, text: str = STORY, **changes: object) -> Note:
    return evolve(sampled(Note, NoteId("po-0001"), text=text, about=about), id=NoteId("po-0900"), **changes)


BEEKEEPER = AttributeValue(text="včelař", place=PlaceRef(original="Testov", house_number="712"))


SECRET: tuple[Entity, ...] = (
    HIDDEN,
    CUT,
    event("tv-000901", LIVING, "6. 10. 1985"),
    event("tv-000902", EVA, "1987"),
    event("tv-000903", DEAD, "7. 3. 1941", kind=FactKind.EMIGRATION, restriction=Restriction.PRIVACY),
    fact(FactKind.OCCUPATION, "tv-000904", LIVING, value=BEEKEEPER),
    note(DEAD, restriction=Restriction.CONFIDENTIAL),
)  # fmt: skip


@pytest.fixture(scope="module")
def secrets(tmp_path_factory: pytest.TempPathFactory) -> Secrets:
    return secrets_of(secretive(tmp_path_factory.mktemp("secret") / "p", *SECRET), TODAY)


@pytest.fixture
def release(tmp_path: Path) -> ReleaseDir:
    return tiny_release(tmp_path)


def found(release: ReleaseDir, secrets: Secrets) -> set[tuple[str, str]]:
    return {(p.entity, p.field) for p in find_leaks(release, secrets)}


def test_good_release_has_no_leak(release: ReleaseDir, secrets: Secrets) -> None:
    assert find_leaks(release, secrets) == ()


DESCRIBED = page("Rodokmen", "").replace("<head>", f'<head><meta name="description" content="{SENTENCE}">')
SPLIT = "Od podzimu se <b>léčí</b> v&nbsp;sanatoriu\n na <a href='/'>kraji</a> lesa."


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("vse/novinky/index.html", page("Novinky", f"<p>{SENTENCE}</p>")),
        ("prehled/index.html", page("Rodokmen", f"<p>{SPLIT}</p>")),
        ("vse/index.html", page("Rodokmen", f'<img src="/a.svg" alt="{SENTENCE}">')),
        ("vse/index.html", DESCRIBED),
        ("vse/data/strom.json", json.dumps({"kdo": [{"x": SENTENCE}]})),  # with \u escapes
        ("prehled/data/strom.json", json.dumps({"x": SENTENCE.upper()}, ensure_ascii=False)),
        ("vse/_astro/b.js", f"const a={json.dumps(SENTENCE)};"),
        ("vse/mapa.svg", f"<svg><title>{SENTENCE}</title></svg>"),
        ("vse/pagefind/fragment/cs_2.pf_fragment", fragment(f"Něco. {SENTENCE} A dál.")),
        ("osobni/vse/os-0020.json", json.dumps({"format": 1, "pozn": SENTENCE})),
        ("osobni/osoby.json", json.dumps([{"id": LIVING, "name": SENTENCE}])),
        ("soubory-vse.txt", f"/{SENTENCE}\n"),
        (f"vse/{SENTENCE}-/index.html", page("Nic", "")),
    ],
)  # fmt: skip
def test_sentence_is_found_everywhere(release: ReleaseDir, secrets: Secrets, name: str, content: str | bytes) -> None:
    put(release.path / name, content)
    assert found(release, secrets) == {("po-0900", f"/{name}")}


@pytest.mark.parametrize("mark", ["so-000005", "so-000001", HIDDEN.sha256, *picture_stems(HIDDEN), *picture_stems(CUT)])
def test_withheld_file_is_found_by_every_name(release: ReleaseDir, secrets: Secrets, mark: str) -> None:
    put(release.path / "vse/data/a.json", json.dumps({"src": f"/media/{mark}-900.webp"}))
    ((id, name),) = found(release, secrets)
    assert id in ("so-000005", "so-000001") and name == "/vse/data/a.json"


def test_picture_left_from_an_older_release_is_found(release: ReleaseDir, secrets: Secrets) -> None:
    """`media` is common to the releases, so whoever knows the address gets it."""
    left = f"{picture_stems(HIDDEN)[0]}.webp"
    put(release.media / left, b"x")
    assert found(release, secrets) == {("so-000005", f"/media/{left}")}


def test_original_is_found_by_its_content(tmp_path: Path, release: ReleaseDir) -> None:
    project = secretive(tmp_path / "p", *SECRET)
    put(release.path / "vse/_astro/logo.png", (project.root / HIDDEN.path).read_bytes())
    assert found(release, secrets_of(project, TODAY)) == {("so-000005", "/vse/_astro/logo.png")}


def test_short_caption_is_found_alone(release: ReleaseDir, secrets: Secrets) -> None:
    put(release.path / "vse/index.html", page("Rodokmen", f"<p>{CAPTION} rostla réva.</p>"))
    assert found(release, secrets) == set()
    put(release.path / "vse/index.html", page("Rodokmen", f"<figcaption>{CAPTION}</figcaption>"))
    assert found(release, secrets) == {("so-000005", "/vse/index.html")}


@pytest.mark.parametrize("day", ["6. 10. 1985", "06.10.1985", "6. října 1985", "1985-10-06T00:00", "roku 1985"])
def test_date_of_the_living_on_their_card(release: ReleaseDir, secrets: Secrets, day: str) -> None:
    put(release.path / "vse" / LIVING_PAGE, page("Jan Novák", f"<p>Narozen: {day}</p>"))
    assert found(release, secrets) == {("tv-000901", f"/vse/{LIVING_PAGE}")}


@pytest.mark.parametrize(
    ("name", "content"),
    [
        (f"osobni/vse/{LIVING}.json", json.dumps({"format": 1, "born": "6. 10. 1985"})),
        ("vse/data/strom.json", json.dumps([{"id": LIVING, "roky": ["1985"]}])),
        ("vse/clanky/index.html", page("Článek", "<p>Jan Novák se narodil 6. 10. 1985 v Praze.</p>")),
        ("vse/clanky/index.html", page("Článek", "<p>Potom přišel Jan Novák (* 1985).</p>")),
    ],
)
def test_date_of_the_living_elsewhere(release: ReleaseDir, secrets: Secrets, name: str, content: str) -> None:
    put(release.path / name, content)
    assert found(release, secrets) == {("tv-000901", f"/{name}")}


def test_same_numbers_of_others_are_no_leak(release: ReleaseDir, secrets: Secrets) -> None:
    lines = "<p>Matka: Marie Hájková 1955–1985</p><svg><path d='M10 1985.0 L3 4'/></svg>"
    put(release.path / "vse" / LIVING_PAGE, page("Jan Novák", lines))
    put(release.path / "vse/clanky/index.html", page("Článek", "<p>Dne 6. 10. 1985 pršelo.</p>"))
    assert found(release, secrets) == set()


def test_living_known_only_by_a_year(release: ReleaseDir, secrets: Secrets) -> None:
    put(release.path / "vse/osoba/os-0020/index.html", page("Eva Nováková", "<p>* 1987</p>"))
    assert found(release, secrets) == {("tv-000902", "/vse/osoba/os-0020/index.html")}


@pytest.mark.parametrize("said", ["Povolání: včelař", "bydliště Testov č. 712"])
def test_attribute_and_house_on_the_card(release: ReleaseDir, secrets: Secrets, said: str) -> None:
    put(release.path / "vse" / LIVING_PAGE, page("Jan Novák", f"<p>{said}</p>"))
    assert found(release, secrets) == {("tv-000904", f"/vse/{LIVING_PAGE}")}


def test_withheld_fact_of_the_dead(release: ReleaseDir, secrets: Secrets) -> None:
    put(release.path / "prehled" / DEAD_PAGE, page("Jan Novák", "<p>Vystěhoval se 7. března 1941.</p>"))
    assert found(release, secrets) == {("tv-000903", f"/prehled/{DEAD_PAGE}")}


def test_what_is_open_elsewhere_is_no_secret(tmp_path: Path) -> None:
    open_note = evolve(note(DEAD), id=NoteId("po-0901"), public=True)
    project = secretive(tmp_path / "p", note(DEAD, restriction=Restriction.PRIVACY), open_note)
    assert not [s for s in secrets_of(project, TODAY).texts if s.id == "po-0900"]


def test_note_only_about_the_living_is_secret(tmp_path: Path) -> None:
    project = secretive(tmp_path / "p", note(LIVING, public=True))
    assert [s.id for s in secrets_of(project, TODAY).texts if s.id == "po-0900"]
    both = secretive(tmp_path / "q", note(LIVING, DEAD, public=True))
    assert not [s for s in secrets_of(both, TODAY).texts if s.id == "po-0900"]


def test_confidential_folder_is_not_searched(release: ReleaseDir, secrets: Secrets) -> None:
    put(release.path / "duverne/os-0001.json", json.dumps({"text": SENTENCE}))
    assert found(release, secrets) == set()


def test_unreadable_file_is_a_finding(release: ReleaseDir, secrets: Secrets) -> None:
    put(release.path / "vse/pagefind/fragment/cs_9.pf_fragment", b"\x1f\x8bnic")
    (problem,) = find_leaks(release, secrets)
    assert problem.rule == "leak_unreadable"


def test_finding_does_not_repeat_the_secret(release: ReleaseDir, secrets: Secrets) -> None:
    for name in ("vse/a/index.html", "vse/b/index.html"):
        put(release.path / name, page("Nic", f"<p>{SENTENCE}</p>"))
    (problem,) = find_leaks(release, secrets)
    assert "sanatori" not in problem.message + problem.hint and "v dalších 1" in problem.message


def test_words() -> None:
    assert words("06.10.1985 Léčí-li") == ("6", "10", "1985", "léčí", "li")


def test_declined_name_next_to_the_year(tmp_path: Path, release: ReleaseDir) -> None:
    """Jan Novák is also the name of the dead os-0004, so the first check lets a date next to it through."""
    project = secretive(tmp_path / "p", *SECRET)
    with open_store(project) as store:
        watch = NameWatch.of(store, project.config)
    put(release.path / "vse/x.html", page("Nic", "<p>Dopis Janu Novákovi (* 1985)</p>"))
    assert [p.entity for p in find_leaks(release, secrets_of(project, TODAY), watch)] == ["tv-000901"]
    put(release.path / "vse/x.html", page("Nic", "<p>Dopis Janu Novákovi (* 1920)</p>"))
    assert find_leaks(release, secrets_of(project, TODAY), watch) == ()
