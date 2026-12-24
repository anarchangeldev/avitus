"""What is still to be found, on the website: nothing of the living and nothing restricted."""

from pathlib import Path

from rodokmen.model.conclusions import EventFact
from rodokmen.model.enums import Restriction
from rodokmen.model.kinds import Entity
from rodokmen.site.gaps import to_find
from rodokmen.site.model import Edition, GapView, ToFind
from tests.site.family import PEOPLE, pid
from tests.site.project import sampled, site_context


def _made(tmp_path: Path, *changed: Entity) -> ToFind:
    with site_context(tmp_path, Edition.VSE, *changed) as ctx:
        found = to_find(ctx)
        assert ctx.problems == []
    return found


def _gaps(found: ToFind) -> list[GapView]:
    return [gap for group in found.groups for gap in group.gaps]


def test_what_is_missing_is_grouped_by_what_to_do(tmp_path: Path) -> None:
    found = _made(tmp_path)
    assert _gaps(found) and all(group.gaps and not group.title.endswith(":") for group in found.groups)
    assert len({group.title for group in found.groups}) == len(found.groups)
    assert any(gap.years for gap in _gaps(found))
    assert (pid(12), pid(17)) in {(x.child.id, x.parent.id) for x in found.links}


def test_nobody_living_and_no_year_counted_from_them(tmp_path: Path) -> None:
    living = {pid(n) for n, who in PEOPLE.items() if who.private}
    parents = {pid(p) for who in PEOPLE.values() if who.private for p in (who.father, who.mother) if p is not None}
    gaps = _gaps(_made(tmp_path))
    assert not [g for g in gaps if g.person.id in living]
    of_the_living = [g for g in gaps if g.person.id in parents]
    assert of_the_living and all((g.years, g.place, g.books) == ("", "", ()) for g in of_the_living)


def test_restricted_event_is_not_said_to_be_missing(tmp_path: Path) -> None:
    who = pid(8)
    found = _made(tmp_path, sampled(EventFact, "tv-000108", restriction=Restriction.PRIVACY))
    assert not [g for g in _gaps(found) if who in (g.person.id, g.partner and g.partner.id)]
