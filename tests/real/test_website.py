"""What the website computes, on the real converted data: only numbers, never a name in an output."""

import time
from collections import Counter
from datetime import date

import pytest

from rodokmen.model.ids import PersonId
from rodokmen.project import Project
from rodokmen.queries.facts import NO_NAME, display_name
from rodokmen.queries.kinship import KinGraph
from rodokmen.rules.living_names import NameWatch
from rodokmen.site.build import build_site
from rodokmen.site.gate_people import people_of
from rodokmen.site.model import Edition
from tests.project import open_store


def test_kinship_of_all_living(real_project: Project) -> None:
    root = real_project.config.root_person
    assert root is not None
    with open_store(real_project) as store:
        living = NameWatch.of(store, real_project.config).private
        start = time.process_time()
        graph = KinGraph.of(store)
        related = {who: len(graph.relations(who, address=True, name_of=lambda _: "X")) for who in living}
        spent = time.process_time() - start
    assert spent < 5
    assert related[root] > 100


def test_every_living_person_is_watched(real_project: Project) -> None:
    """By the name the website shows; the dead by theirs stop nothing."""
    missed = stopped = 0
    with open_store(real_project) as store:
        watch = NameWatch.of(store, real_project.config)
        for id in (PersonId(str(row[0])) for row in store.conn.execute("select id from person").fetchall()):
            name = display_name(store, id)
            hits = watch.find(name)
            if id in watch.private:
                missed += name != NO_NAME and len(name.split()) > 1 and all(h.person != id for h in hits)
            else:
                stopped += any(not h.namesake for h in hits)
    assert (missed, stopped) == (0, 0)
    assert people_of(real_project).private == watch.private  # the check of the release counts them itself


@pytest.mark.parametrize("edition", list(Edition))
def test_whole_website(real_project: Project, edition: Edition) -> None:
    """Both editions pass the validator. What stops the release is for a person to mend in the data, so it is only
    counted: `pytest -s` shows how many findings of which rule there are in which field."""
    start = time.process_time()
    build = build_site(real_project, edition, "20261222T181800Z", date(2026, 12, 22))
    spent = time.process_time() - start
    found = Counter((p.rule, p.entity[:2], p.field) for p in build.problems)
    print(f"\n{edition.value}: nálezy {dict(found)}, k přečtení {len(build.review)}, {spent:.1f} s")
    assert not [rule for rule, _, _ in found if rule == "edition"]
    if build.data is not None:
        assert any(p.living for p in build.data.persons) == (edition is Edition.VSE)
    assert len(build.personal) == len(build.accounts) + 1
