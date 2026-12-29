"""rodokmen import skill: a whole project of the original skill into an empty project, and what became of it."""

import hashlib
import shutil
import tempfile
from pathlib import Path

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.exchange.importer import ImportOptions, import_tree
from rodokmen.exchange.old_files import HOME, CopiedFiles, copy_files
from rodokmen.exchange.old_project import OldProject, export_gedcom, read_old_project
from rodokmen.exchange.old_transfer import OldTransfer
from rodokmen.exchange.own_tree import check_empty, found_people
from rodokmen.gedcom.lines import parse
from rodokmen.gedcom.read_tree import read_tree
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import Identification, Person
from rodokmen.model.enums import Certainty, FactKind, NoteKind, RecordKind, SourceKind
from rodokmen.model.family import Note
from rodokmen.model.ids import Agent, PersonId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Persona, Record, Source
from rodokmen.output import Output
from rodokmen.project import Project, load_project, set_site_title
from rodokmen.queries.facts import candidate_facts
from rodokmen.rules.privacy import limits_of
from rodokmen.storage.store import Store
from rodokmen.write.apply import apply_finding

_SHOWN = 20  # of what was lost, in the text output
_TREE = (RecordKind.FAMILY_TREE_PERSON, RecordKind.FAMILY_TREE_FAMILY)
_NO_VOLUME = (SourceKind.FAMILY_TREE, SourceKind.FAMILY_STORY)


class Moved(Output):
    what: str
    old: int
    new: int


class ImportSkillOutput(Output):
    root: PersonId
    name: str
    folder: str  # copies of the old files
    moved: tuple[Moved, ...]  # counted in the old files and in the database after the write
    documented: int  # facts with a record that proves them
    without_picture: int  # records the old project has no picture of either
    lost: tuple[str, ...]  # Czech: what is not as it was
    left: tuple[str, ...]  # Czech: what was not taken over on purpose

    @property
    def is_whole(self) -> bool:
        return not self.lost and all(m.old == m.new for m in self.moved)

    def as_text(self) -> str:
        width = max(len(m.what) for m in self.moved)
        lines = [f"Starý projekt je přenesený, hlavní osoba: {self.name} ({self.root}).", ""]
        lines += [f"  {m.what:<{width}}  {m.old:>5} → {m.new:>5}{'' if m.old == m.new else '  !'}" for m in self.moved]
        lines += ["", f"Údajů doložených zápisem: {self.documented}. Soubory jsou v {self.folder}/."]
        if self.without_picture:
            lines.append(f"Zápisů, ke kterým výřez neměl ani starý projekt: {self.without_picture}.")
        if self.is_whole:
            lines.append("Kontrola: všechno sedí.")
        if self.lost:
            lines += ["", f"Není tak, jak to bylo ({len(self.lost)}):", *(f"- {t}" for t in self.lost[:_SHOWN])]
            if len(self.lost) > _SHOWN:
                lines.append(f"- a dalších {len(self.lost) - _SHOWN}, celý seznam dá příkaz bez --text")
        return "\n".join([*lines, "", "Záměrně zůstalo jen ve starém projektu:", *(f"- {t}" for t in self.left)])


def run_import_skill(start: Path, folder: Path) -> ImportSkillOutput:
    """The old project is only read. Nothing is written before all of it could be."""
    project = load_project(start)
    with Store.open(project) as store:
        check_empty(store)
    old = read_old_project(start / folder)
    if project.root.resolve() == old.folder or project.root.resolve().is_relative_to(old.folder):
        raise RodokmenError(
            "usage", "Nový rodokmen nesmí být uvnitř starého projektu.", hint="založ ho vedle: rodokmen init SLOŽKA"
        )
    with tempfile.TemporaryDirectory() as temp:
        exported = Path(temp) / "rodokmen.ged"
        export_gedcom(old, exported)
        data = exported.read_bytes()
    try:
        files = copy_files(old, project.root, project.config.media_limit_gb)
        gedcom = project.root / HOME / "rodokmen.ged"
        gedcom.write_bytes(data)
        files = evolve(files, others=(*files.others, gedcom))
        return _transfer(project, old, files, gedcom, data)
    except RodokmenError as err:
        if err.code == "old_project_copied":
            raise
        with Store.open(project) as store:
            is_untouched = next(iter(store.iter(EntityKind.RECORD)), None) is None
        if is_untouched:
            shutil.rmtree(project.root / HOME, ignore_errors=True)
            raise
        raise RodokmenError(
            err.code,
            f"Přenos se nedokončil: {err.message}",
            hint="starý projekt je beze změny; založ nový prázdný rodokmen a přenos zopakuj, tenhle nech být",
        ) from err


def _transfer(project: Project, old: OldProject, files: CopiedFiles, gedcom: Path, data: bytes) -> ImportSkillOutput:
    now = clock.now()
    opts = ImportOptions(
        file=gedcom.relative_to(project.root).as_posix(),
        format="gedcom-5.5.1",
        title="Rodokmen ze starého projektu",
        now=now,
    )
    with Store.open(project) as store:
        tree = import_tree(store, read_tree(parse(data)), opts, hashlib.sha256(data).hexdigest()).source
        people = found_people(store, tree, "@I1@", now)
        transfer = OldTransfer(store, old, tree, files, limits_of(project.config), now.date())
        # What the project says of its own tree is no news for that tree.
        apply_finding(store, transfer.finding(), Agent("claude"), now, updates_are_news=False)
        moved = _compared(store, old, files)
        documented = sum(
            1
            for p in store.iter(EntityKind.PERSON)
            if isinstance(p, Person)
            for kind in FactKind
            for fact in candidate_facts(store, p.id, kind)
            if fact.certainty is Certainty.DOCUMENTED
        )
    title = old.site.get("nazev")
    if isinstance(title, str) and title.strip():
        set_site_title(project.root, title.strip())
    lost = [*transfer.lost, *(f"rámeček zápisu {key} nejde nakreslit" for key in files.broken)]
    lost += people.not_taken
    return ImportSkillOutput(
        root=people.root,
        name=people.name,
        folder=HOME,
        moved=moved,
        documented=documented,
        without_picture=sum(r.key not in files.pictures for r in old.records),
        lost=tuple(dict.fromkeys(lost)),
        left=_left(old),
    )


def _compared(store: Store, old: OldProject, files: CopiedFiles) -> tuple[Moved, ...]:
    def count(kind: EntityKind) -> int:
        return sum(1 for _ in store.iter(kind))

    records = [r for r in store.iter(EntityKind.RECORD) if isinstance(r, Record)]
    keys = {r.key for r in old.records}
    ours = {r.id: r for r in records if r.locator.external_ref in keys and r.kind not in _TREE}
    personas = {p.id for p in store.iter(EntityKind.PERSONA) if isinstance(p, Persona) and p.record in ours}
    links = [
        i for i in store.iter(EntityKind.IDENTIFICATION) if isinstance(i, Identification) and i.persona in personas
    ]
    volumes = [s for s in store.iter(EntityKind.SOURCE) if isinstance(s, Source) and s.kind not in _NO_VOLUME]
    notes = [n for n in store.iter(EntityKind.NOTE) if isinstance(n, Note)]
    proofs = sum(len(keys.intersection(p.records)) for p in old.persons().values())
    texts = sum(bool(t.original or t.czech) for k, t in old.transcripts.items() if k in keys)
    pairs = (
        ("osoby", len(old.persons()), count(EntityKind.PERSON)),
        ("zápisy", len(keys), len(ours)),
        ("přepisy", texts, sum(r.transcript is not None for r in ours.values())),
        ("výřezy", sum(k in files.pictures for k in keys), sum(bool(r.media) for r in ours.values())),
        ("vazby osoba–zápis", proofs, len(links)),
        ("svazky", len({*old.volumes, *(r.volume for r in old.records)}), len(volumes)),
        ("místa", len(old.places), count(EntityKind.PLACE)),
        ("původní znění údajů", len(old.persons()), sum(n.kind is NoteKind.WORKING for n in notes)),
        ("příbuzní a poznámky", _notes(old), sum(n.kind is not NoteKind.WORKING for n in notes)),
        ("otázky a hypotézy", len(old.questions) + len(old.hypotheses), count(EntityKind.LEAD)),
        ("řádky deníku", len(old.diary) + len(old.diary_odd), count(EntityKind.SEARCH)),
        ("dotazy na archivy", len(old.requests), count(EntityKind.ARCHIVE_REQUEST)),
        ("příběhy", len(old.stories) + (old.story is not None), count(EntityKind.ARTICLE)),
        ("údaje od rodiny", len(old.from_family), sum(r.kind is RecordKind.FAMILY_STORY for r in records)),
    )
    return tuple(Moved(what=what, old=before, new=after) for what, before, after in pairs)


def _notes(old: OldProject) -> int:
    return len(old.relatives) + sum(bool(p.note) for p in old.persons().values())


def _left(old: OldProject) -> tuple[str, ...]:
    work = sum(1 for f in (old.folder / "pracovni").rglob("*") if f.is_file())
    return (
        *((f"pracovni/ (souborů: {work}): stažené stránky, které chceš mít dál, si zkopíruj sám",) if work else ()),
        "web/ a přihlášení na web: web Avitu se skládá znovu z databáze",
        "tools/: práci nástrojů dělá příkaz",
    )
