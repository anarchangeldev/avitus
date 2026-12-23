import pytest
from pydantic import TypeAdapter, ValidationError

from rodokmen.model.base import Frozen, evolve
from rodokmen.model.ids import PersonId, PlaceId
from rodokmen.model.text import MarkedText, ProjectPath, Url, mark_targets


def test_marked_text():
    ta = TypeAdapter(MarkedText)
    ta.validate_python("syn {os-0001}, {os-0002|Jana} a {os-0003:roky}")
    for bad in ("{os-0001:spatne}", "{xx-0001}", "{volný text}", "{vz-0001}"):
        with pytest.raises(ValidationError):
            ta.validate_python(bad)
    assert mark_targets("{os-0001} a {mi-0002|Ves}") == (PersonId("os-0001"), PlaceId("mi-0002"))


def test_project_path_rejects_escape():
    ta = TypeAdapter(ProjectPath)
    ta.validate_python("media/a.jpg")
    for bad in ("/etc/passwd", "../x", "a/../../b", ""):
        with pytest.raises(ValidationError):
            ta.validate_python(bad)


def test_url():
    ta = TypeAdapter(Url)
    ta.validate_python("https://example.org/a")
    with pytest.raises(ValidationError):
        ta.validate_python("ftp://example.org")


class _M(Frozen):
    a: int
    b: str | None = None


def test_evolve_validates():
    m = _M(a=1)
    assert evolve(m, a=2) == _M(a=2)
    assert m.a == 1
    with pytest.raises(ValidationError):
        evolve(m, c=1)
    with pytest.raises(ValidationError):
        evolve(m, a="x")


def test_mark_targets_skips_unknown_prefix() -> None:
    assert mark_targets("viz {xx-0001} a {os-0001}") == (PersonId("os-0001"),)
