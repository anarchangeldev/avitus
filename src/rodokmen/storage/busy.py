"""A locked index as an expected error: apart from `index`, so that every command can use it without the models."""

import contextlib
import sqlite3
from collections.abc import Generator

from rodokmen.errors import RodokmenError


@contextlib.contextmanager
def busy_as_locked() -> Generator[None]:
    """A lock on the index that outlasted the busy timeout is `write_locked`, not an unexpected error."""
    try:
        yield
    except sqlite3.OperationalError as exc:
        if is_busy(exc):
            raise locked("Index projektu je zamčený, jiný proces s ním právě pracuje.") from exc
        raise


def is_busy(exc: BaseException) -> bool:
    code: int = getattr(exc, "sqlite_errorcode", 0)  # an error not raised by SQLite itself has none
    return isinstance(exc, sqlite3.OperationalError) and code & 0xFF == sqlite3.SQLITE_BUSY  # extended codes too


def locked(message: str) -> RodokmenError:
    return RodokmenError("write_locked", message, hint="jiná session právě pracuje s databází; zkus to za chvíli")
