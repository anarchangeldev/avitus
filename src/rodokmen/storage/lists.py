"""Files of non-entity records beside the entities (typy.md 5.6, 9.8): JSON arrays, and the ledger of releases."""

import json
from pathlib import Path

from pydantic import TypeAdapter

from rodokmen.durable import full_sync
from rodokmen.errors import RodokmenError
from rodokmen.model.lists import IdRedirect, Ledger, OldUrl
from rodokmen.storage.layout import SITE_RELEASES, id_key
from rodokmen.system import SYSTEM

_OLD_URLS = TypeAdapter(tuple[OldUrl, ...])
_REDIRECTS = TypeAdapter(tuple[IdRedirect, ...])


def encode_old_urls(items: tuple[OldUrl, ...]) -> bytes:
    return _OLD_URLS.dump_json(items, indent=1, exclude_defaults=True) + b"\n"


def decode_old_urls(b: bytes) -> tuple[OldUrl, ...]:
    return _OLD_URLS.validate_json(b)


def encode_redirects(items: tuple[IdRedirect, ...]) -> bytes:
    return _REDIRECTS.dump_json(items, indent=1, exclude_defaults=True) + b"\n"


def decode_redirects(b: bytes) -> tuple[IdRedirect, ...]:
    return _REDIRECTS.validate_json(b)


def encode_ledger(ledger: Ledger) -> bytes:
    """One key a line in a fixed order, so that a release shows in git as the lines it added."""
    later = {name for name in ("since", "living", "allowed") if not getattr(ledger, name)}
    data = ledger.model_dump(mode="json", exclude=later)
    data["seen"] = {key: data["seen"][key] for key in sorted(data["seen"], key=_ledger_key)}
    return json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8") + b"\n"


def _ledger_key(key: str) -> tuple[tuple[str, int, str], str]:
    id, _, part = key.partition("#")
    return id_key(id), part


def read_ledger(root: Path) -> Ledger:
    """Of the project; an empty one before the first release."""
    path = root / SITE_RELEASES
    try:
        return Ledger.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return Ledger()
    except (OSError, ValueError) as exc:
        hint = "vrať ho z gitu, nebo oprav"
        raise RodokmenError("ledger_invalid", f"Knihu vydání {SITE_RELEASES} nejde přečíst: {exc}", hint) from exc


def write_ledger(root: Path, ledger: Ledger) -> None:
    """The file holds either the old or the new content."""
    path = root / SITE_RELEASES
    tmp = path.with_name(f".{path.name}.tmp")
    path.parent.mkdir(exist_ok=True)
    try:
        with tmp.open("wb") as f:
            f.write(encode_ledger(ledger))
            f.flush()
            full_sync(f.fileno())
        SYSTEM.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
