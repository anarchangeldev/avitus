"""Family contributions that the daily download brings from the website's service (plan 6, task 19; interface 3).

Every row and every file comes from strangers. A row cannot name a file outside `soubory/`, the extension comes from
the mime type, its texts stay plain texts (no marks of the database), and a row that is not a record of the interface
is a problem of the result, never a failure.

Each new row is one transaction of its own, so a bad one does not hold the others back. It goes past
`apply_finding` to the write gate itself: a finding would read "@…" in the text of a stranger as its local key, and
one author for the whole finding cannot name the new contribution.
"""

import hashlib
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Annotated, Final

from pydantic import AwareDatetime, Field, ValidationError

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import Person
from rodokmen.model.enums import ContributionKind, MediaKind, Restriction
from rodokmen.model.family import Contribution
from rodokmen.model.ids import Agent, ContributionId, EntityId, MediaId, PersonId, QuestionId
from rodokmen.model.kinds import EntityKind, entity_key
from rodokmen.model.text import replace_marks
from rodokmen.model.values import Attribution
from rodokmen.output import Output
from rodokmen.project import Project, is_kept_from_git
from rodokmen.rules.privacy import LivingLimits, is_private_in, limits_of
from rodokmen.storage.journal import JOURNAL
from rodokmen.storage.store import WRITE_UNFINISHED, Store, Transaction
from rodokmen.write.edit import Update, apply_update
from rodokmen.write.media import check_new_media
from rodokmen.write.media_file import check_media_path
from rodokmen.write.redirects import follow

_MAX_LINE: Final = 256 * 1024  # the service takes 20 000 characters of text; escaped they still fit
_MAX_FILE: Final = 64 * 1024 * 1024  # the service takes 30 MB
_TARGET: Final = "dokumenty/prispevky"
_CONFIDENTIAL: Final = "dokumenty/duverne"  # not in git
_TYPES: Final[Mapping[str, tuple[str, MediaKind]]] = {
    "image/jpeg": ("jpg", MediaKind.PHOTO),
    "image/png": ("png", MediaKind.PHOTO),
    "image/webp": ("webp", MediaKind.PHOTO),
    "image/heic": ("heic", MediaKind.PHOTO),
    "image/heif": ("heif", MediaKind.PHOTO),
    "application/pdf": ("pdf", MediaKind.DOCUMENT),
}
_ROW_PROBLEMS: Final = frozenset({"bad_path", "integrity", "media_limit"})  # errors that are about one row


class ContributionProblem(Frozen):
    line: int  # of prispevky.jsonl, from 1
    message: str


class ContributionsOutput(Output):
    created: tuple[str, ...] = ()
    updated: tuple[str, ...] = ()
    skipped: int = 0
    problems: tuple[ContributionProblem, ...] = ()

    def status_code(self) -> int:
        return 3 if self.problems else 0

    def as_text(self) -> str:
        lines = [f"Nové: {len(self.created)}, opravené: {len(self.updated)}, beze změny: {self.skipped}"]
        lines += [f"řádek {p.line}: {p.message}" for p in self.problems]
        return "\n".join(lines)


class _File(Frozen):
    path: str
    sha256: str
    mime: str


class _Row(Frozen):
    id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
    at: AwareDatetime
    kind: ContributionKind
    account: int | None
    author: str
    person: str | None
    question: str | None
    text: str
    caption: str
    name: str  # of the file, as the person named it; never a part of a path
    not_relevant: bool
    file: _File | None
    about: str | None = None  # at whose card it was sent
    confidential: bool = False


class _Refused(Exception):
    """Why one row cannot be imported, in Czech."""


def import_contributions(project: Project, folder: Path | None = None) -> ContributionsOutput:
    """Store what `folder` (default `soukrome/prispevky`) holds and the database does not; a row stored before only
    gets its person corrected."""
    folder = folder or project.root / "soukrome" / "prispevky"
    source = folder / "prispevky.jsonl"
    if not source.is_file():
        return ContributionsOutput()
    with Store.open(project) as store:
        return _Import(store, folder, limits_of(project.config)).run(source)


class _Import:
    def __init__(self, store: Store, folder: Path, limits: LivingLimits) -> None:
        self._store = store
        self._folder = folder
        self._limits = limits
        self._known = self._stored()
        self._created: list[str] = []
        self._updated: list[str] = []
        self._skipped = 0

    def run(self, source: Path) -> ContributionsOutput:
        problems: list[ContributionProblem] = []
        for number, line in _lines(source):
            try:
                self._row(_parse(line))
            except (_Refused, OSError) as err:
                problems.append(ContributionProblem(line=number, message=str(err)))
            except RodokmenError as err:
                if err.code not in _ROW_PROBLEMS:
                    raise
                problems.append(ContributionProblem(line=number, message=err.message))
        return ContributionsOutput(
            created=tuple(self._created),
            updated=tuple(self._updated),
            skipped=self._skipped,
            problems=tuple(problems),
        )

    def _stored(self) -> dict[str, Contribution]:
        """Contributions by the ID of the service."""
        stored: dict[str, Contribution] = {}
        for c in self._store.iter(EntityKind.CONTRIBUTION):
            assert isinstance(c, Contribution)
            if c.external_id is not None:
                stored.setdefault(c.external_id, c)
        return stored

    def _row(self, row: _Row) -> None:
        known = self._known.get(row.id)
        if known is None:
            self._create(row)
        elif self._correct_person(known, row):
            self._updated.append(known.id)
        else:
            self._skipped += 1

    def _correct_person(self, known: Contribution, row: _Row) -> bool:
        """„To nejsem já“ changes the person of the older rows; an old contribution without an account and a person
        the database does not know change nothing."""
        if row.account is None or row.person == known.author_person:
            return False
        with self._store.transaction() as tx:
            current = tx.get(known.id)
            assert isinstance(current, Contribution)
            person = _find(tx, PersonId, row.person)
            if (row.person is not None and person is None) or person == current.author_person:
                return False
            update = Update(id=current.id, set={"author_person": person})
            changed = apply_update(tx, update, Agent(f"family:{current.id}"), clock.now())
        assert isinstance(changed, Contribution)
        self._known[row.id] = changed
        return True

    def _create(self, row: _Row) -> None:
        data = None if row.file is None else self._read_file(row.file)
        if data is None and row.kind is ContributionKind.FILE:
            raise _Refused("Příspěvek se souborem žádný soubor nemá.")
        copied: Path | None = None
        try:
            with self._store.transaction() as tx:
                if stored := self._stored().get(row.id):  # another import, meanwhile
                    self._known[row.id] = stored
                    self._skipped += 1
                    return
                id = tx.new_id(ContributionId)
                attribution = Attribution(by=Agent(f"family:{id}"), at=clock.now())
                media: tuple[MediaId, ...] = ()
                if row.file is not None and data is not None:
                    file, copied = self._media(tx, id, row, row.file, data, attribution)
                    media = (file,)
                contribution = _contribution(tx, id, row, media, attribution)
                tx.put(contribution)
        except BaseException as err:  # also Ctrl+C
            if copied is not None and not self._stored_anyway(err, row):
                copied.unlink(missing_ok=True)
            raise
        self._known[row.id] = contribution
        self._created.append(id)

    def _stored_anyway(self, err: BaseException, row: _Row) -> bool:
        """The write got past its point of no return: the next command finishes it, and the record needs the file."""
        if isinstance(err, RodokmenError):
            return err.code == WRITE_UNFINISHED
        return (self._store.root / JOURNAL).exists() or row.id in self._stored()

    def _read_file(self, file: _File) -> bytes:
        if file.mime not in _TYPES:
            raise _Refused("Soubor je typu, který web nepřijímá.")
        allowed = self._folder.resolve() / "soubory"  # not resolved itself: a symlinked folder leads elsewhere
        try:
            source = (self._folder / file.path).resolve(strict=True)
        except (OSError, ValueError, RuntimeError):
            raise _Refused("Soubor příspěvku ve složce soubory/ není.") from None
        if not source.is_relative_to(allowed) or not source.is_file():
            raise _Refused("Cesta k souboru nevede na soubor ve složce soubory/.")
        if source.stat().st_size > _MAX_FILE:
            raise _Refused("Soubor je moc velký.")
        data = source.read_bytes()
        if hashlib.sha256(data).hexdigest() != file.sha256:
            raise _Refused("Soubor má jiný obsah, než říká řádek (nesedí otisk).")
        return data

    def _media(
        self,
        tx: Transaction,
        owner: ContributionId,
        row: _Row,
        file: _File,
        data: bytes,
        attribution: Attribution,
    ) -> tuple[MediaId, Path | None]:
        """The `MediaFile` with this content and the copy made for it; None when it was stored before."""
        for stored in self._store.iter(EntityKind.MEDIA):
            assert isinstance(stored, MediaFile)
            if stored.sha256 == file.sha256:
                return stored.id, None
        suffix, kind = _TYPES[file.mime]
        confidential = _is_confidential(tx, self._store, row, self._limits)
        if confidential and not is_kept_from_git(tx.root, f"{_CONFIDENTIAL}/"):
            raise _Refused(
                f"Soubor je důvěrný a složka pro něj by šla do gitu. Přidej do .gitignore: /{_CONFIDENTIAL}/"
            )
        rel = f"{_CONFIDENTIAL if confidential else _TARGET}/{owner}.{suffix}"
        check_media_path(tx.root, Path(rel))
        name = f", soubor „{_plain(row.name)}“" if row.name else ""
        media = MediaFile(
            id=tx.new_id(MediaId),
            kind=kind,
            path=rel,
            sha256=file.sha256,
            size=len(data),
            mime=file.mime,
            caption=_plain(row.caption) or None,
            found=f"příspěvek {owner}{name}",
            publish=False,
            restriction=Restriction.CONFIDENTIAL if confidential else None,
            attribution=attribution,
        )
        check_new_media(self._store, (media,))
        tx.put(media)
        target = tx.root / rel
        _write_new(target, data)
        return media.id, target


def _is_confidential(tx: Transaction, store: Store, row: _Row, limits: LivingLimits) -> bool:
    """What the server says, or the database: about somebody living, or about somebody it does not know."""
    if row.confidential:
        return True
    if row.about is None:
        return False
    about = _find(tx, PersonId, row.about)
    person = None if about is None else tx.get(about)
    return not isinstance(person, Person) or is_private_in(store, person, limits)


def _contribution(
    tx: Transaction, id: ContributionId, row: _Row, media: tuple[MediaId, ...], attribution: Attribution
) -> Contribution:
    person = _find(tx, PersonId, row.person)
    about = _find(tx, PersonId, row.about)
    question = _find(tx, QuestionId, row.question)
    notes: list[str] = []
    if row.person is not None and person is None:
        notes.append(_unknown("Neznámá osoba", PersonId, row.person))
    if row.about is not None and about is None:
        notes.append(_unknown("K neznámé osobě", PersonId, row.about))
    if row.question is not None and question is None:
        notes.append(_unknown("Neznámá otázka", QuestionId, row.question))
    return Contribution(
        id=id,
        kind=row.kind,
        at=row.at,
        author=_plain(row.author),
        author_person=person,
        about=about,
        text=_plain(row.text or row.caption) or None,  # a caption would be lost with a file stored before
        question=question,
        media=media,
        not_relevant=row.not_relevant,
        external_id=row.id,
        note=" ".join(notes) or None,
        attribution=attribution,
    )


def _find[I: EntityId](tx: Transaction, cls: type[I], text: str | None) -> I | None:
    """The entity the service means, under the ID it has now."""
    if text is None:
        return None
    try:
        id = cls(text)
    except ValueError:
        return None
    entity = follow(tx, id)
    return None if entity is None else cls(entity_key(entity))


def _unknown(what: str, cls: type[EntityId], text: str) -> str:
    """The note about a reference that leads nowhere; only a well-formed ID is repeated."""
    try:
        return f"{what} {cls(text)}, zapsáno bez ní."
    except ValueError:
        return f"{what}, zapsáno bez ní."


def _plain(text: str) -> str:
    """The text of a stranger, with what would be read as a mark of the database in round brackets."""
    return replace_marks(text, lambda id, own, form: f"({id}{f'|{own}' if own else ''}{f':{form}' if form else ''})")


def _parse(line: bytes | None) -> _Row:
    if line is None:
        raise _Refused("Řádek je příliš dlouhý.")
    try:
        row = _Row.model_validate_json(line, strict=True)
        clock.local(row.at)  # a moment at the edge of the calendar cannot be shown
        return row
    except ValidationError as exc:
        fields = sorted({str(e["loc"][0]) for e in exc.errors() if e["loc"] and e["loc"][0] in _Row.model_fields})
        where = f" (pole {', '.join(fields)})" if fields else ""
        raise _Refused(f"Řádek není záznam příspěvku{where}.") from None
    except OverflowError:
        raise _Refused("Řádek má čas mimo rozsah.") from None


def _lines(path: Path) -> Iterator[tuple[int, bytes | None]]:
    """Number and bytes of every finished line that is not empty; None instead of a too long one. A last line
    without its end is left for the next time."""
    with path.open("rb") as f:
        number = 0
        while line := f.readline(_MAX_LINE + 1):
            number += 1
            if line.endswith(b"\n"):
                if line.strip():
                    yield number, line
            elif len(line) > _MAX_LINE:
                while (rest := f.readline(_MAX_LINE)) and not rest.endswith(b"\n"):
                    pass
                yield number, None


def _write_new(target: Path, data: bytes) -> None:
    """Create the file; one that is there already (or a symlink) is left alone."""
    target.parent.mkdir(parents=True, exist_ok=True)
    f = target.open("xb")
    try:
        with f:
            f.write(data)
    except BaseException:
        target.unlink()  # closed by now: Windows deletes no open file
        raise
