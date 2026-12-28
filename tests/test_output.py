import importlib
import pkgutil
from collections.abc import Iterator
from pathlib import Path, PureWindowsPath
from typing import Annotated, Any, get_args, get_origin

from pydantic import BaseModel, TypeAdapter

import rodokmen.commands
from rodokmen.model.base import FilePath, with_slashes
from rodokmen.output import Output


def _outputs(of: type[Output]) -> Iterator[type[Output]]:
    for each in of.__subclasses__():
        yield each
        yield from _outputs(each)


def _bare_paths(model: type[BaseModel], seen: set[type[BaseModel]]) -> Iterator[str]:
    """The fields of the model, and of the models in it, that print a path as the system writes it."""
    if model in seen:
        return
    seen.add(model)
    for name, field in model.model_fields.items():
        if field.annotation is Path and not field.metadata:
            yield f"{model.__name__}.{name}"
        for part in _parts(field.annotation):
            if part is Path:
                yield f"{model.__name__}.{name}"
            elif isinstance(part, type) and issubclass(part, BaseModel):
                yield from _bare_paths(part, seen)


def _parts(annotation: Any) -> Iterator[Any]:
    """What the annotation is made of; a path with its own way to print stays whole."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        yield annotation
    elif get_origin(annotation) is not Annotated:
        for part in get_args(annotation):
            yield part
            yield from _parts(part)


def test_path_has_slashes_on_every_system() -> None:
    """One spelling of a path everywhere: in the output, in the data and in the commands Claude types."""
    assert with_slashes(PureWindowsPath("vyzkum\\krty\\sn1.jpg")) == "vyzkum/krty/sn1.jpg"
    assert TypeAdapter(tuple[FilePath, ...]).dump_json((Path("a/b"),)) == b'["a/b"]'


def test_no_command_prints_a_bare_path() -> None:
    for module in pkgutil.iter_modules(rodokmen.commands.__path__):
        importlib.import_module(f"rodokmen.commands.{module.name}")
    seen: set[type[BaseModel]] = set()
    ours = [output for output in _outputs(Output) if output.__module__.startswith("rodokmen.")]
    assert [name for output in ours for name in _bare_paths(output, seen)] == []
    assert len(seen) > 50
