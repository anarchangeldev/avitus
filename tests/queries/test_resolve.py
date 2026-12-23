"""`resolve_id`: direct IDs, redirects of merged ones and the errors."""

from collections.abc import Generator
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.enums import Sex
from rodokmen.model.ids import AnyId, EntityId, IdentificationId, LeadId, PersonId, SourceId
from rodokmen.model.lists import IdRedirect
from rodokmen.queries.resolve import Resolved, resolve_id
from rodokmen.storage.layout import ID_REDIRECTS
from rodokmen.storage.lists import encode_redirects
from rodokmen.storage.store import Store, id_hint
from tests.factories import person
from tests.project import make_project, open_store


def redirect(old: str, *new: str) -> IdRedirect:
    targets: tuple[AnyId, ...] = tuple(PersonId(n) for n in new)
    return IdRedirect(old=PersonId(old), new=targets)


@pytest.fixture
def store(tmp_path: Path) -> Generator[Store]:
    project = make_project(tmp_path, person("os-0001"), person("os-0002"), person("os-9999", Sex.F), person("os-10000"))
    # written past the gate: it would reject a loop
    (project.root / ID_REDIRECTS).write_bytes(
        encode_redirects(
            (
                redirect("os-0010", "os-0001"),
                redirect("os-0012", "os-0011"),
                redirect("os-0011", "os-0001"),
                redirect("os-0020", "os-0021"),
                redirect("os-0021", "os-0020"),
                redirect("os-0030", "os-0001", "os-0002"),
                redirect("os-0040"),
                redirect("os-0050", "os-0040"),
                redirect("os-0051", "os-0052"),
                redirect("os-0060", "os-10000", "os-0061", "os-0040"),
                redirect("os-0061", "os-9999"),
                redirect("os-0070", "os-0001"),  # the same line twice, as after a merge of branches
                redirect("os-0070", "os-0001"),
            )
        )
    )
    with open_store(project) as opened:
        yield opened


def test_existing_id(store: Store) -> None:
    resolved = resolve_id(store, "os-0001")
    assert resolved == Resolved(id=PersonId("os-0001"), redirected_from=None)
    assert isinstance(resolved.id, PersonId)


@pytest.mark.parametrize("old", ["os-0010", "os-0012", "os-0070"])  # one step, chain of two, written twice
def test_redirected_id(store: Store, old: str) -> None:
    assert resolve_id(store, old) == Resolved(id=PersonId("os-0001"), redirected_from=PersonId(old))


def test_redirect_loop(store: Store) -> None:
    with pytest.raises(RodokmenError) as caught:
        resolve_id(store, "os-0020")
    assert caught.value.code == "internal"


@pytest.mark.parametrize("text", ["os-9998", "os-0040", "os-0050", "os-0051"])  # never existed, deleted, to such
def test_unknown_id(store: Store, text: str) -> None:
    with pytest.raises(RodokmenError) as caught:
        resolve_id(store, text)
    assert caught.value.code == "not_found"
    with pytest.raises(RodokmenError) as same:
        store.get(PersonId(text))
    assert caught.value.message == same.value.message == f"{text} v databázi není."
    assert caught.value.hint == 'rodokmen person find "jméno"'


def test_split_id_names_the_successors(store: Store) -> None:
    with pytest.raises(RodokmenError) as caught:
        resolve_id(store, "os-0030")
    assert caught.value.code == "not_found"
    assert caught.value.hint == "rozděleno na os-0001, os-0002"


@pytest.mark.parametrize("text", ["os-12", "xx-0001", "Jan", ""])
def test_bad_id(store: Store, text: str) -> None:
    with pytest.raises(RodokmenError) as caught:
        resolve_id(store, text)
    assert caught.value.code == "bad_id"


def test_split_hint_follows_further_redirects_in_id_order(store: Store) -> None:
    with pytest.raises(RodokmenError) as caught:
        resolve_id(store, "os-0060")
    assert caught.value.hint == "rozděleno na os-9999, os-10000"  # os-0061 moved on, os-0040 is deleted


@pytest.mark.parametrize(
    ("text", "cls"),
    [("zd-9999", SourceId), ("zd-1", SourceId), ("st-9999", LeadId), ("zt-12", IdentificationId), ("Jan", PersonId)],
)
def test_hint_fits_the_kind(store: Store, text: str, cls: type[EntityId]) -> None:
    with pytest.raises(RodokmenError) as caught:
        resolve_id(store, text)
    assert caught.value.hint == id_hint(cls)
