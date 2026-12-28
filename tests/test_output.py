import json
from pathlib import Path, PureWindowsPath

from rodokmen.output import Output


class Made(Output):
    file: PureWindowsPath
    folder: Path | None = None


def test_paths_have_slashes_on_every_system() -> None:
    """One spelling of a path everywhere: in the output, in the data and in the commands Claude types."""
    made = Made(file=PureWindowsPath("vyzkum\\krty\\sn1.jpg"), folder=Path("vyzkum/krty"))
    assert json.loads(made.model_dump_json()) == {"file": "vyzkum/krty/sn1.jpg", "folder": "vyzkum/krty"}
