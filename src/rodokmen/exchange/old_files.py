"""The files of a project of the original skill, copied into ours; the old folder is only read."""

import json
import shutil
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Final

from rodokmen.errors import RodokmenError
from rodokmen.exchange.old_project import OldFrame, OldProject
from rodokmen.images.ops import Box, draw_frame
from rodokmen.model.base import Frozen

HOME: Final = "dokumenty/stary-projekt"
_GB: Final = 1024**3


class CopiedFiles(Frozen):
    pictures: Mapping[str, Path]  # by the key of a record or a document
    framed: Mapping[str, Path]  # the same with the red frame of what was read
    others: tuple[Path, ...]  # texts, data and the family's documents
    broken: tuple[str, ...]  # keys of pictures whose frame could not be drawn


def copy_files(old: OldProject, root: Path, limit_gb: int) -> CopiedFiles:
    """Everything but the work files (`pracovni/`), the old website and its login. Nothing is copied when it would
    not fit into the limit of the project."""
    home = root / HOME
    if home.exists():
        raise RodokmenError(
            "old_project_copied",
            f"Složka {HOME} už tu je, starý projekt se sem už přenášel.",
            hint="začni v novém rodokmenu (rodokmen init); starý projekt zůstal beze změny",
        )
    keys = dict.fromkeys((*(r.key for r in old.records), *(d.picture for d in old.documents)))
    sources = {key: file for key in keys if (file := old.picture(key)) is not None}
    used = set(sources.values()) | {f.parents[1] / "vyrezy" / f.name for f in sources.values()}
    others = {f: f.relative_to(old.folder) for f in _others(old.folder) if f not in used}
    size = sum(f.stat().st_size for f in (*sources.values(), *others))
    if size > limit_gb * _GB:
        raise RodokmenError(
            "media_limit",
            f"Soubory starého projektu mají {size / _GB:.1f} GB, limit rodokmenu je {limit_gb} GB. Nic se nezapsalo.",
            hint="zvyš media_limit_gb v rodokmen.toml, nebo velké soubory z dokumenty/ starého projektu dej jinam",
        )
    pictures = {key: _copied(file, home / "zapisy" / f"{key}.jpg") for key, file in sources.items()}
    framed: dict[str, Path] = {}
    broken: list[str] = []
    for key, frame in old.frames.items():
        if key in pictures and frame.boxes:
            try:
                framed[key] = _framed(pictures[key], frame)
            except (RodokmenError, ValueError, OSError):  # a box outside the picture, or no picture at all
                broken.append(key)
    copied = [_copied(file, home / where) for file, where in others.items()]
    settings = home / "data" / "web.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps(old.site, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return CopiedFiles(pictures=pictures, framed=framed, others=(*copied, settings), broken=tuple(broken))


def _others(folder: Path) -> Iterator[Path]:
    for top in ("data", "dokumenty", "vyrezy", "zdroje"):
        for file in sorted((folder / top).rglob("*")):
            inside = file.relative_to(folder)
            hidden = any(part.startswith(".") or part == "__pycache__" for part in inside.parts)
            if file.is_file() and not file.is_symlink() and not hidden and inside.as_posix() != "data/web.json":
                yield file


def _copied(source: Path, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    return Path(shutil.copyfile(source, target))


def _framed(picture: Path, frame: OldFrame) -> Path:
    out = picture.with_name(f"{picture.stem}_ramecek.jpg")
    source = picture
    for x0, y0, x1, y1 in frame.boxes:
        draw_frame(source, out, Box(x0=max(x0, 0), y0=max(y0, 0), x1=min(x1, 1), y1=min(y1, 1)))
        source = out
    return out
