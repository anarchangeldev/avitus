"""Project folder: rodokmen.toml (configuration) and the directory layout (design § 5)."""

import json
import os
import tempfile
import tomllib
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Final, cast
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, ValidationError

from rodokmen.durable import full_sync
from rodokmen.errors import RodokmenError
from rodokmen.model.base import FilePath
from rodokmen.model.config import Pace, ProjectConfig, SiteConfig
from rodokmen.model.ids import PersonId
from rodokmen.output import Output
from rodokmen.system import SYSTEM

CONFIG_FILE = "rodokmen.toml"
LAYOUT = ("data", "log", "soukrome", ".rodokmen")
# the index; exports, which may have data of living people; contacts and backups of accounts; what the family wrote
GITIGNORE_ENTRIES = (".rodokmen/", "pracovni/", "soukrome/", "data/contribution/", "dokumenty/duverne/")
DATA_FORMAT: Final = 1


class Project(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    root: Path
    config: ProjectConfig


class InitOutput(Output):
    root: FilePath
    created: list[str]


def find_config(start: Path) -> Path | None:
    for folder in (start.resolve(), *start.resolve().parents):
        if (folder / CONFIG_FILE).is_file():
            return folder / CONFIG_FILE
    return None


def is_inside(path: Path, folder: Path) -> bool:
    """Also under another spelling: the usual macOS disk does not tell upper and lower case apart."""
    if folder.exists():
        return any(p.exists() and p.samefile(folder) for p in (path, *path.parents))
    return any(str(p).casefold() == str(folder).casefold() for p in (path, *path.parents))


def is_kept_from_git(root: Path, folder: str) -> bool:
    """Whether .gitignore of the project has the line for `folder` („dokumenty/duverne/“); nothing cleverer."""
    try:
        lines = (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return False
    return folder in {line.strip().removeprefix("/") for line in lines}


def reserved_part(root: Path, path: Path) -> str | None:
    """The private, hidden or own part of the project (`LAYOUT`, rodokmen.toml, a name with a dot at the start)
    `path` lies in, as it is written or behind symlinks; None for an ordinary file of the project."""
    base = root.resolve()
    target = (root / path).resolve()
    own = (*LAYOUT, CONFIG_FILE)
    for name in own:
        if is_inside(target, (base / name).resolve()):
            return name
    for folder, file in ((root, Path(os.path.normpath(root / path))), (base, target)):
        parts = file.relative_to(folder).parts if file.is_relative_to(folder) else ()
        if parts and parts[0].casefold() in own:
            return parts[0]
        if hidden := next((part for part in parts if part.startswith(".")), None):
            return hidden
    return None


def load_project(start: Path, *, check_format: bool = True) -> Project:
    """Load the project. The data format is read first, so a foreign version reports a mismatch, not a bad shape.

    With ``check_format=False`` the version is not compared, but the config must still validate strictly
    (migrating the shape of rodokmen.toml itself is out of scope).
    """
    path = find_config(start)
    if path is None:
        raise RodokmenError("project_not_found", f"Ve složce {start} ani výš není {CONFIG_FILE}.", "rodokmen init")
    invalid = f"oprav {path}"
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise RodokmenError("config_invalid", f"{path} není platná konfigurace: {exc}", invalid) from exc
    found = raw.get("data_format")
    if found is None:  # rodokmen.toml from before data_format existed: that is format 1
        raise RodokmenError(
            "config_invalid", f"{path} nemá data_format.", f"přidej `data_format = 1` jako první řádek {path}"
        )
    if not isinstance(found, int) or isinstance(found, bool):
        raise RodokmenError("config_invalid", f"{path} nemá celočíselné data_format.", invalid)
    if check_format and found != DATA_FORMAT:
        raise _format_mismatch(path, found)
    if isinstance(site := raw.get("site"), dict):
        for retired in ("login", "story"):  # an older project may still have them; nothing reads them
            cast(dict[str, object], site).pop(retired, None)
    try:
        config = ProjectConfig.model_validate(raw)
    except ValidationError as exc:
        raise RodokmenError("config_invalid", f"{path} není platná konfigurace: {exc}", invalid) from exc
    return Project(root=path.parent, config=config)


def _format_mismatch(path: Path, found: int) -> RodokmenError:
    older = found < DATA_FORMAT
    return RodokmenError(
        "data_format_mismatch",
        f"{path} má formát dat {found}, tahle aplikace umí {DATA_FORMAT}.",
        "rodokmen migrate" if older else "aktualizuj aplikaci: uv tool upgrade avitus",
    )


def _q(text: str) -> str:
    """A TOML basic string: a JSON string is one, except that TOML also wants U+007F escaped."""
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


def _optional(key: str, value: str | None) -> list[str]:
    return [] if value is None else [f"{key} = {_q(value)}"]


def _uid_namespace_line(namespace: UUID) -> str:
    return f"uid_namespace = {_q(str(namespace))}"


def config_toml(config: ProjectConfig) -> str:
    """The text of rodokmen.toml; `tomllib.loads` of it validates back to `config`."""
    lines = [f"data_format = {config.data_format}", f"name = {_q(config.name)}"]
    if config.uid_namespace is not None:
        lines.append(_uid_namespace_line(config.uid_namespace))
    if config.root_person is not None:
        lines.append(f"root_person = {_q(config.root_person)}")
    lines.append(f"privacy_born_from = {config.privacy_born_from}")
    lines.append(f"media_limit_gb = {config.media_limit_gb}")
    if config.site is not None:
        lines += _site_toml(config.site)
    if config.brake is not None:
        lines += ["", "[brake]", *_fields_toml(config.brake)]
    for suffix, override in config.archives.items():
        lines += ["", f"[archives.{_q(suffix)}]", *_fields_toml(override)]
    return "\n".join(lines) + "\n"


def _fields_toml(table: Pace) -> list[str]:
    lines: list[str] = []
    for key, value in table.model_dump(exclude_none=True).items():
        if isinstance(value, str):
            lines.append(f"{key} = {_q(value)}")
        elif isinstance(value, bool):
            lines.append(f"{key} = {str(value).lower()}")
        elif isinstance(value, tuple):
            lines.append(f"{key} = {list(value)}")  # pyright: ignore[reportUnknownArgumentType]
        else:
            lines.append(f"{key} = {value.isoformat() if isinstance(value, date) else repr(value)}")
    return lines


def _site_toml(site: SiteConfig) -> list[str]:
    lines = ["", "[site]", f"title = {_q(site.title)}", *_optional("description", site.description)]
    if site.confidential:
        lines.append("confidential = true")
    if site.contact is not None:
        lines += ["", "[site.contact]", f"name = {_q(site.contact.name)}", *_optional("email", site.contact.email)]
    if site.deploy is not None:
        deploy = site.deploy
        lines += [
            "",
            "[site.deploy]",
            f"host = {_q(deploy.host)}",
            f"path = {_q(deploy.path)}",
            f"url = {_q(deploy.url)}",
        ]
    return lines


def ensure_uid_namespace(project: Project) -> tuple[Project, bool]:
    """Give a project from before `uid_namespace` one; True when this call created it.

    rodokmen.toml is read anew (`project` may be stale) and is not touched when it already has a namespace.
    """
    current = load_project(project.root)
    if current.config.uid_namespace is not None:
        return current, False
    _add_top_level_line(current.root / CONFIG_FILE, _uid_namespace_line(uuid4()))
    return load_project(current.root), True


def set_root_person(root: Path, person: PersonId) -> None:
    path, line = root / CONFIG_FILE, f"root_person = {_q(person)}"
    if load_project(root).config.root_person is None:
        _add_top_level_line(path, line)
    else:
        _replace_line(path, None, "root_person", line)


def set_site_title(root: Path, title: str) -> None:
    path, line = root / CONFIG_FILE, f"title = {_q(title)}"
    if load_project(root).config.site is not None:
        _replace_line(path, "site", "title", line)
        return
    path = path.resolve()
    old = path.read_bytes().decode("utf-8")
    _write_checked(path, f"{old.rstrip()}\n\n[site]\n{line}\n", tomllib.loads(old) | {"site": {"title": title}}, line)


def _replace_line(path: Path, table: str | None, key: str, line: str) -> None:
    """Change the one line of `key` in the table (None = above all tables), keeping every other byte."""
    path = path.resolve()
    old = path.read_bytes().decode("utf-8")
    lines, current = old.split("\n"), None
    for number, text in enumerate(lines):
        if text.lstrip().startswith("["):
            current = text.split("#")[0].strip().strip("[]").strip()
        elif current == table and text.partition("=")[0].strip() == key:
            lines[number] = line + ("\r" if text.endswith("\r") else "")
            break
    expected = tomllib.loads(old)
    (expected if table is None else expected[table]).update(tomllib.loads(line))
    _write_checked(path, "\n".join(lines), expected, line)


def _write_checked(path: Path, new: str, expected: Mapping[str, object], line: str) -> None:
    try:
        right = tomllib.loads(new) == expected
    except tomllib.TOMLDecodeError:
        right = False
    if not right:
        raise RodokmenError("config_invalid", f"{path} neumím upravit; nic jsem nezměnil.", f"zapiš do něj {line}")
    _replace_file(path, new.encode("utf-8"))


def _add_top_level_line(path: Path, line: str) -> None:
    """Insert `line` above the first key or table of a TOML file, keeping every other byte of it.

    Only blank lines and comments precede that place, so the new key cannot land in a table or in a string.
    """
    path = path.resolve()  # a symlinked config stays a symlink
    old = path.read_bytes().decode("utf-8")
    cr = "\r" if "\r\n" in old else ""
    lines = old.split("\n")
    at = next(i for i, text in enumerate(lines) if text.strip() and not text.lstrip().startswith("#"))
    new = "\n".join([*lines[:at], line + cr, *lines[at:]])
    _write_checked(path, new, tomllib.loads(old) | tomllib.loads(line), line)


def _replace_file(path: Path, data: bytes) -> None:
    """Atomic write: the file holds either the old or the new content; its mode is kept."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), path.stat().st_mode)
            f.write(data)
            f.flush()
            full_sync(f.fileno())
        SYSTEM.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def init_project(path: Path, name: str) -> InitOutput:
    config_path = path / CONFIG_FILE
    anchor = next(folder for folder in (path.absolute(), *path.absolute().parents) if folder.exists())
    if not anchor.is_dir():
        raise RodokmenError("not_a_directory", f"{anchor} je soubor, ne složka; nic jsem nezměnil.", "zadej složku")
    found = find_config(anchor)
    if found is not None:  # also a parent's: a project inside a project would split the data
        raise RodokmenError(
            "project_exists",
            f"{found} už existuje (projekt v projektu nezakládám), nic jsem nezměnil.",
            "rodokmen doctor",
        )
    path.mkdir(parents=True, exist_ok=True)
    created: list[str] = []
    for folder in LAYOUT:
        if not (path / folder).exists():
            (path / folder).mkdir()
            created.append(folder + "/")
    config = ProjectConfig(data_format=DATA_FORMAT, name=name, uid_namespace=uuid4())
    config_path.write_text(config_toml(config), encoding="utf-8", newline="\n")
    created.append(CONFIG_FILE)
    gitignore = path / ".gitignore"
    existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    missing = [entry for entry in GITIGNORE_ENTRIES if entry not in existing.splitlines()]
    if missing:
        prefix = existing if existing == "" or existing.endswith("\n") else existing + "\n"
        gitignore.write_text(prefix + "\n".join(missing) + "\n", encoding="utf-8", newline="\n")
    attributes = path / ".gitattributes"
    if not attributes.exists():  # Git for Windows would write other ends of lines than we do
        attributes.write_text("* text=auto eol=lf\n", encoding="utf-8", newline="\n")
    return InitOutput(root=path.resolve(), created=created)
