"""rodokmen letter: who was written to, when, and what is being waited for.

Names and messages of living people are personal data, so all of it is in one file under `soukrome/` and nowhere else:
not in `data/`, the index, `log/`, an export or the website. A project whose git would take the file is refused.
"""

import json
from datetime import date
from pathlib import Path
from typing import Final

from pydantic import TypeAdapter, ValidationError

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.exchange.export.media import replace_file
from rodokmen.git import git_output
from rodokmen.model.base import Frozen, evolve
from rodokmen.output import Output
from rodokmen.project import load_project
from rodokmen.queries.resolve import resolve_id
from rodokmen.storage.lock import write_lock
from rodokmen.storage.store import Store

FILE: Final = "soukrome/korespondence.json"


class Letter(Frozen):
    number: int
    who: str
    day: date
    about: str
    received: bool = False  # else we wrote it
    waiting: str | None = None  # what for; None = nothing, or it has come
    related: tuple[str, ...] = ()  # the persons, leads, questions and requests it is about
    closed: date | None = None  # when the waiting ended
    result: str | None = None


_LETTERS: Final = TypeAdapter(tuple[Letter, ...])


class LetterOutput(Output):
    letter: Letter

    def as_text(self) -> str:
        return f"Zapsáno: {_line(self.letter)}"


class LettersOutput(Output):
    letters: tuple[Letter, ...]
    waiting: int

    def as_text(self) -> str:
        return "\n".join([*map(_line, self.letters), f"Čeká se na odpověď: {self.waiting}"])


def run_letter_add(
    start: Path, who: str, about: str, *, day: date | None, received: bool, waiting: str | None, related: list[str]
) -> LetterOutput:
    project = load_project(start)
    if not who.strip() or not about.strip():
        raise RodokmenError("usage", "Chybí, s kým nebo o čem.", 'rodokmen letter add "KDO" "O ČEM"')
    today = clock.now().date()
    if (day or today) > today:
        raise RodokmenError("usage", f"{day} je v budoucnosti.", "zadej den, kdy zpráva odešla nebo přišla")
    _check_private(project.root)
    with Store.open(project) as store, store.read():
        ids = tuple(dict.fromkeys(str(resolve_id(store, text).id) for text in related))
    with write_lock(project.root):
        stored = _load(project.root)
        letter = Letter(
            number=max((x.number for x in stored), default=0) + 1,
            who=who.strip(),
            day=day or today,
            about=about.strip(),
            received=received,
            waiting=waiting,
            related=ids,
        )
        _save(project.root, (*stored, letter))
    return LetterOutput(letter=letter)


def run_letter_done(start: Path, number: int, result: str) -> LetterOutput:
    root = load_project(start).root
    _check_private(root)
    with write_lock(root):
        stored = _load(root)
        found = next((x for x in stored if x.number == number), None)
        if found is None:
            raise RodokmenError("not_found", f"Zpráva {number} v evidenci není.", "rodokmen letter list --all")
        if not _is_open(found):
            raise RodokmenError("not_waiting", f"U zprávy {number} se na nic nečeká.", "rodokmen letter list")
        done = evolve(found, closed=clock.now().date(), result=result)
        _save(root, tuple(done if x.number == number else x for x in stored))
    return LetterOutput(letter=done)


def run_letter_list(start: Path, *, everything: bool) -> LettersOutput:
    """The longest waiting first; everything goes by the day."""
    stored = sorted(_load(load_project(start).root), key=lambda x: (x.day, x.number))
    waiting = tuple(x for x in stored if _is_open(x))
    return LettersOutput(letters=tuple(stored) if everything else waiting, waiting=len(waiting))


def _is_open(letter: Letter) -> bool:
    return letter.waiting is not None and letter.closed is None


def _line(x: Letter) -> str:
    text = f"{x.number}. {x.day.isoformat()} {'od' if x.received else 'komu'}: {x.who} – {x.about}"
    if x.related:
        text += f" ({', '.join(x.related)})"
    if x.closed is not None:
        return f"{text}; vyřízeno {x.closed.isoformat()}: {x.result}"
    return f"{text}; čeká se na: {x.waiting}" if x.waiting else text


def _check_private(root: Path) -> None:
    """Git must neither have the file nor want it. Outside a repository there is nothing to leak into."""
    if git_output(root, "rev-parse", "--git-dir") is None:
        return
    if git_output(root, "check-ignore", "-q", "--no-index", FILE) is None or git_output(root, "ls-files", "--", FILE):
        raise RodokmenError(
            "not_private",
            f"{FILE} by se dostal do gitu, a jsou v něm údaje živých lidí.",
            "přidej do .gitignore řádek soukrome/; je-li soubor v gitu, vyndej ho: git rm --cached " + FILE,
        )


def _load(root: Path) -> tuple[Letter, ...]:
    try:
        return _LETTERS.validate_json((root / FILE).read_bytes())
    except FileNotFoundError:
        return ()
    except (OSError, ValidationError) as exc:
        # the message of pydantic would repeat what is in the file
        raise RodokmenError("letters_invalid", f"{FILE} nejde přečíst.", "oprav ho, nebo vrať ze zálohy") from exc


def _save(root: Path, letters: tuple[Letter, ...]) -> None:
    data = json.dumps(_LETTERS.dump_python(letters, mode="json"), ensure_ascii=False, indent=1) + "\n"
    (root / FILE).parent.mkdir(exist_ok=True)
    replace_file(root / FILE, lambda file: file.write(data.encode()), overwrite=True)
