"""The sample itself: a sound project, and the website written by hand says the same as its database."""

import hashlib
import io
from pathlib import Path

import pytest
from PIL import Image

from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import Person
from rodokmen.model.kinds import EntityKind
from rodokmen.queries.facts import conflicts, display_name, life_years
from rodokmen.queries.lineage import kekule
from rodokmen.rules.privacy import is_private_in, limits_of
from rodokmen.site.model import Edition
from tests.project import make_project, open_store
from tests.site.family import PEOPLE, numbers, pid
from tests.site.sample import sample_config, sample_entities, sample_files, sample_json, sample_site


def test_sample_is_a_sound_project_that_agrees_with_the_site(tmp_path: Path) -> None:
    project = make_project(tmp_path, *sample_entities(), config=sample_config())
    pages = {p.id: p for p in sample_site(Edition.VSE).persons}
    with open_store(project) as store:
        assert store.integrity() == ()
        assert len(list(store.iter(EntityKind.PERSON))) == len(PEOPLE) == len(pages)
        for n in PEOPLE:
            page = pages[pid(n)]
            person = store.get_as(Person, pid(n))
            assert page.name == display_name(store, person.id)
            assert page.living == is_private_in(store, person, limits_of(project.config))
            assert page.years == ("" if page.living else life_years(store, person.id))
        assert kekule(store, pid(1)) == {pid(n): numbers(n) for n in PEOPLE if numbers(n)}
        assert conflicts(store, pid(8))


def test_sample_has_what_the_other_tests_rely_on() -> None:
    dead = {w.name for w in PEOPLE.values() if not w.private}
    assert PEOPLE[1].private and PEOPLE[1].name in dead  # a dead namesake
    assert numbers(9) == (9, 13) and numbers(19) == (18, 26)
    full = sample_site(Edition.VSE)
    assert full.research is not None
    assert all(getattr(full.research, name) for name in type(full.research).model_fields)
    assert {m.side for m in full.media} >= {"front", "back"} and full.questions and full.news


def test_files_of_the_sample_are_real() -> None:
    files = sample_files()
    media = [e for e in sample_entities() if isinstance(e, MediaFile)]
    assert {m.path: m.sha256 for m in media} == {p: hashlib.sha256(b).hexdigest() for p, b in files.items()}
    for path, data in files.items():
        if path.endswith(".png"):
            with Image.open(io.BytesIO(data)) as picture:
                picture.load()
                assert picture.size == (300, 200)


@pytest.mark.parametrize("n", [n for n, who in PEOPLE.items() if who.private])
def test_overview_of_the_sample_names_no_living_person(n: int) -> None:
    text = sample_json(Edition.PREHLED)
    who = PEOPLE[n]
    assert pid(n) not in text
    if who.name not in {w.name for w in PEOPLE.values() if not w.private}:
        assert who.name not in text
