"""The transaction of a command that decides something and answers with one `note`."""

import contextlib
from collections.abc import Generator

from rodokmen.model.family import Article, Note
from rodokmen.rules.warnings.stale_texts import texts_to_recheck
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.problems import note_unfinished


@contextlib.contextmanager
def noted_transaction(store: Store, done: str, notes: list[str] | None) -> Generator[Transaction]:
    """`Store.transaction` that leaves in `notes` that it did not finish (`note_unfinished`), else which texts of the
    website may not hold any more. Without a list it only writes."""
    with note_unfinished(done, notes):
        with store.transaction() as tx:
            yield tx
        if notes is not None:
            # a text among them has only got another ID into its marks, nobody has read it over
            notes += texts_to_recheck(store, [e for e in tx.entities() if not isinstance(e, Article | Note)])
