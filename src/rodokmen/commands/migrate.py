"""rodokmen migrate: bring the data files and rodokmen.toml to the app's data format (typy.md 9.9).

Runs under the write lock and refuses while side worktrees exist (their branches would still hold the old format
and a merge would mix the two). All files, rodokmen.toml included, are written by one journaled commit, so an
interrupted migration is finished by the next command, never left half done."""

import contextlib
import json
import re
from pathlib import Path, PurePosixPath

from pydantic import JsonValue, ValidationError

from rodokmen.errors import RodokmenError
from rodokmen.git import git_output
from rodokmen.migrations import MIGRATIONS, Migration
from rodokmen.model.kinds import decode_entity, encode_entity
from rodokmen.output import Output
from rodokmen.project import CONFIG_FILE, DATA_FORMAT, load_project
from rodokmen.storage.index import forget_stamps, open_index
from rodokmen.storage.journal import commit_files, recover
from rodokmen.storage.layout import iter_entity_files, parse_entity_path
from rodokmen.storage.lock import write_lock

_FORMAT_LINE = re.compile(r"^data_format\s*=.*$", re.MULTILINE)


class MigrateOutput(Output):
    from_format: int
    to_format: int
    files_changed: int

    def as_text(self) -> str:
        if self.from_format == self.to_format:
            return f"Formát dat {self.to_format} je aktuální, nic jsem neměnil."
        return f"Formát dat {self.from_format} → {self.to_format}, změněno souborů: {self.files_changed}."


def open_worktrees(root: Path) -> tuple[str, ...]:
    """Paths of the side worktrees (`git worktree list --porcelain` minus the first = main one); empty outside git."""
    out = git_output(root, "worktree", "list", "--porcelain")
    if out is None:
        return ()
    paths = [str(Path(line.removeprefix("worktree "))) for line in out.splitlines() if line.startswith("worktree ")]
    return tuple(paths[1:])


def run_migrate(
    start: Path, migrations: tuple[Migration, ...] = MIGRATIONS, target: int = DATA_FORMAT
) -> MigrateOutput:
    root = load_project(start, check_format=False).root
    with write_lock(root), contextlib.closing(open_index(root)) as conn:
        side = open_worktrees(root)
        if side:
            raise RodokmenError(
                "worktrees_open",
                "Migrace nesmí běžet, dokud existují vedlejší worktree (jejich větve by zůstaly ve starém formátu).",
                hint="nejdřív slouč nebo zavři: " + ", ".join(side),
            )
        # may finish an interrupted commit (a migration with rodokmen.toml, or a Store write): like `Store.open`,
        # the index forgets the stamps of its files, so the next refresh hashes them even with an unchanged mtime
        recover(root, before_clear=lambda targets: forget_stamps(conn, targets))
        source = load_project(root, check_format=False).config.data_format  # so read the format only now
        if source > target:
            raise RodokmenError(
                "data_format_mismatch",
                f"{root / CONFIG_FILE} má formát dat {source}, tahle aplikace umí {target}.",
                "aktualizuj aplikaci: uv tool upgrade avitus",
            )
        if source == target:
            return MigrateOutput(from_format=source, to_format=target, files_changed=0)
        chain = _chain(migrations, source, target)
        writes = [(rel, data) for rel in iter_entity_files(root) if (data := _migrate_file(root, rel, chain))]
        config = root / CONFIG_FILE
        toml = _FORMAT_LINE.sub(f"data_format = {target}", config.read_text(encoding="utf-8"), count=1)
        forget_stamps(conn, (rel for rel, _ in writes))  # before the files change; the index is refreshed later
        commit_files(root, (*writes, (PurePosixPath(CONFIG_FILE), toml.encode())), ())
    return MigrateOutput(from_format=source, to_format=target, files_changed=len(writes))


def _chain(migrations: tuple[Migration, ...], source: int, target: int) -> tuple[Migration, ...]:
    by_source = {m.source: m for m in migrations}
    missing = [n for n in range(source, target) if n not in by_source]
    if missing:
        raise RodokmenError(
            "migration_missing",
            f"Chybí migrace z formátu {', '.join(map(str, missing))} (potřeba {source} → {target}).",
            "aktualizuj aplikaci: uv tool upgrade avitus",
        )
    return tuple(by_source[n] for n in range(source, target))


def _migrate_file(root: Path, rel: PurePosixPath, chain: tuple[Migration, ...]) -> bytes | None:
    """New bytes of the file after the chain, in the canonical shape; None when they do not change."""
    parsed = parse_entity_path(rel)
    assert parsed is not None
    kind = parsed[0]
    old = (root / rel).read_bytes()
    try:
        data: JsonValue = json.loads(old)
        for m in chain:
            data = m.apply(kind, data)
        new = encode_entity(decode_entity(kind, json.dumps(data, ensure_ascii=False).encode()))
    except (ValueError, ValidationError) as exc:  # json.JSONDecodeError is a ValueError
        raise RodokmenError(
            "migration_invalid",
            f"Soubor {rel} po migraci neodpovídá modelu: {exc}",
            hint=f"oprav {rel} ručně ve formátu {chain[0].source}, nebo migraci; nic se nezměnilo",
        ) from exc
    return new if new != old else None
