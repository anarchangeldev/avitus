"""The report about a diff export (Markdown, Czech): the pairs to merge, what needs a decision, and the steps in Family
Tree Builder. It stays at home; who may be living is there only by the IDs."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Final

from rodokmen import clock
from rodokmen.exchange.export.diff import CandidateParent
from rodokmen.exchange.export.diff_people import DiffExport, import_warnings
from rodokmen.exchange.export.options import GED, ExportOptions, ExportTarget
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.enums import FactKind
from rodokmen.model.ids import PersonaId, PersonId

_LIVING: Final = "žijící osoba"
_WORDS: Final = {FactKind.BIRTH: "narození", FactKind.DEATH: "úmrtí"}
_EVERYBODY: Final = (
    "Je v něm každý z rodokmenu, koho strom nemá, i vzdálené a neověřené větve. Jen jednu osobu a její předky vyveze "
    "`--root os-…`.",
    "",
)


def diff_report(diff: DiffExport, opts: ExportOptions, out: Path) -> str:
    """The whole report; `out` is the exported file or folder."""
    say = _Words(diff)
    today = _day(opts.today)
    imported = f"naposledy importovaný {_day(diff.imported)}" if diff.imported is not None else "bez zapsaného importu"
    warned = [line for w in import_warnings(diff, opts) for line in (f"**POZOR:** {w}", "")]
    undecided, unsure = decisions(diff), _to_check(diff, say)
    text = "\n".join(
        [
            f"# Změny pro MyHeritage – {today}",
            "",
            f"Strom {diff.source}, {imported}. K importu: `{out}`.",
            "",
            *(_EVERYBODY if opts.root is None else ()),
            *warned,
            *_steps(diff, opts, out),
            "",
            *([f"## POZOR – rozhodni před importem ({len(undecided)})", "", *undecided, ""] if undecided else []),
            *([f"## Zkontroluj před sloučením ({count_to_check(diff)})", "", *unsure] if unsure else []),
            f"## 1. Kotvy – spojit s originálem ({len(diff.classes.anchors)})",
            "",
            *(_anchors(diff, say) or ["Žádné, nové osoby se nepřipojují k nikomu ze stromu."]),
            "",
            f"## 2. Nové osoby ({len(diff.classes.new)})",
            "",
            *(_new(diff, say) or ["Žádné."]),
            "",
            f"## 3. Osoby ve stromu s novými údaji ({len(diff.classes.changed)})",
            "",
            _how_counted(diff, opts),
            "",
            *(_changed(diff, say) or ["Žádné."]),
        ]
    )
    return text.rstrip() + "\n"


def decisions(diff: DiffExport) -> tuple[str, ...]:
    """What the user has to decide before the import, an item each."""
    return tuple(_decisions(diff, _Words(diff)))


def count_to_check(diff: DiffExport) -> int:
    """Items of the report to look at before the merge: they are in the file, but nothing proves they belong there."""
    return len(diff.unlinked) + len(diff.candidates)


class _Words:
    """How people are called in the report."""

    def __init__(self, diff: DiffExport) -> None:
        self._diff = diff
        self._number = {p: i for i, p in enumerate(diff.order, 1)}

    def ours(self, person: PersonId) -> str:
        return f"{_one_line(self._diff.names.get(person, _LIVING))}, {person}"

    def tree(self, persona: PersonaId, beside: PersonId) -> str:
        """Without a name also when `beside`, whom it is compared with, may be living: the two may share it."""
        entry = self._diff.tree[persona]
        name = _one_line(entry.name) if entry.name is not None else "osoba, která může žít"
        if beside not in self._diff.names:
            name = "osoba ze stromu"
        return f"{name}, {entry.ref}" + (f", u nás {entry.ours}" if entry.ours is not None else "")

    def number(self, person: PersonId) -> str:
        """The ID the program gives to the imported person."""
        return f"ID {self._number[person]}"

    def pair(self, person: PersonId, persona: PersonaId) -> str:
        """Both IDs in the program; the original has the digits of its number in the tree."""
        ref = self._diff.tree[persona].ref
        digits = "".join(filter(str.isdigit, ref))
        original = f"ID {digits} ({ref})" if digits and ref.startswith("@") else ref
        return f"{self.number(person)} × {original}"


def _steps(diff: DiffExport, opts: ExportOptions, out: Path) -> Iterator[str]:
    packed = out.suffix.lower() == ".zip" and opts.target is not ExportTarget.FTB
    file = out / GED if opts.target is ExportTarget.FTB else out
    unpack = f"Rozbal `{file}`. " if packed else ""
    to_import = f"`{GED}` z něj" if packed else f"`{file}`"
    if opts.version is GedcomVersion.V7:
        yield "Soubor je v GEDCOM 7 a Family Tree Builder ho nepřečte; pro něj export zopakuj bez `--version`, nejlépe"
        yield "s `--target ftb`. V jiném programu, který umí GEDCOM 7:"
        yield ""
        yield f"1. {unpack}Zálohuj svůj strom a přidej do něj {to_import}."
        yield "2. Spoj dvojice z oddílu 1 (a z oddílu 3, když jsou v souboru): první číslo je pořadí osoby v souboru,"
        yield "   druhé její ID ve stromu."
        yield "3. Zkontroluj, že nové osoby visí na správných lidech."
        yield from _import_again(diff, "4. Potom strom znovu vyvez, naimportuj a porovnej")
        return
    yield "Postup ve Family Tree Builderu (projekt synchronizovaný s MyHeritage; předtím Sync a Soubor → Záloha):"
    yield ""
    if opts.target is not ExportTarget.FTB:
        yield "Obrázky program načte jen ze složky, kterou zapíše `--target ftb`."
        yield ""
    yield f"1. {unpack}Soubor → Import GEDCOM → {to_import} → **Merge into project**, pak program restartuj."
    yield "2. Spoj dvojice z oddílu 1 (a z oddílu 3, když jsou v souboru). Importovaná osoba dostane ID podle pořadí"
    yield "   v souboru (1, 2, 3…), originál má ID ze stromu. Nástroje → Kontrola duplicit se sníženou citlivostí"
    yield "   (kolem 40 %) najde většinu; spojuj **jen dvojice odsud**, ostatní nálezy nech. Co nenajde, spoj ručně."
    yield "3. Zkontroluj, že nové osoby visí na správných lidech, a dej Sync."
    yield from _import_again(diff, "4. Po Sync strom znovu vyvez (Soubor → Export GEDCOM), naimportuj a porovnej")


def _import_again(diff: DiffExport, what: str) -> Iterator[str]:
    yield f"{what}, jinak by se nové osoby příště"
    yield f"   tvářily zase jako nové: `rodokmen import gedcom SOUBOR --source {diff.source}`, pak"
    yield f"   `rodokmen compare {diff.source}` a přijmout návrhy."


def _decisions(diff: DiffExport, say: _Words) -> Iterator[str]:
    c = diff.classes
    for sure, places in ((True, c.occupied), (False, c.maybe_occupied)):
        for person, persona in places.items():
            there = "ve stromu na jejím místě už je" if sure else "na jejím místě ve stromu možná už je"
            yield (
                f"- **{say.ours(person)}** (nová): {there} {say.tree(persona, person)}. Jiný člověk: po importu v "
                f"programu rozhodni, koho nechat, jinak bude mít dítě dvoje rodiče. {_same(diff, person, persona)}"
            )
    for person, found in c.similar.items():
        for persona in found:
            yield (
                f"- **{say.ours(person)}** (nová): možná už ve stromu je jinde jako {say.tree(persona, person)}. "
                f"{_same(diff, person, persona)} Jiný člověk: `rodokmen identify {persona} {person} --reject "
                f'--reason "…"` a dvojici {say.pair(person, persona)} v programu nespojuj.'
            )
    for person, lost in c.lost.items():
        yield (
            f"- **{say.ours(person)}** (nová): byla ztotožněná s {', '.join(map(diff.ref, lost))}, ale strom "
            "tuto osobu podle posledního importu už nemá. Je-li tam pod jiným číslem, najdi ji a ztotožni znovu "
            f"(`rodokmen compare {diff.source}`) a export zopakuj, jinak bude ve stromu dvakrát."
        )
    for person, personas in c.in_tree.items():
        if len(personas) > 1:
            refs = [diff.tree[p].ref for p in personas]
            yield (
                f"- **{say.ours(person)}**: ztotožnění s více osobami stromu ({', '.join(refs)}). Je-li tam opravdu "
                f"dvakrát, spoj je nejdřív ve stromu; jinak zruš chybné ztotožnění. Export počítá s {refs[0]}."
            )
    for conflict in c.conflicts:
        named = conflict.person in diff.names
        dates = f": strom {_one_line(conflict.tree)} × doloženo {_one_line(conflict.ours)}" if named else ""
        yield (
            f"- **{say.ours(conflict.person)}** ({diff.tree[conflict.persona].ref}): nesedí "
            f"{_WORDS[conflict.kind]}{dates}. Oprav strom, nebo ověř ztotožnění."
        )


def _to_check(diff: DiffExport, say: _Words) -> list[str]:
    def how(c: CandidateParent) -> str:
        there = "v souboru vazba je" if c.in_file else "v souboru vazba není"
        return f"{'domnělý rodič' if c.putative else 'jeden z kandidátů'}, {there}"

    return [
        *_group(
            "Nové osoby, které v souboru nic nespojuje s nikým ze stromu. Po importu by v něm visely samy: ověř, že "
            "tam patří, a doplň jejich vazbu, nebo je po importu smaž:",
            [f"- **{say.ours(p)}**, v programu {say.number(p)}" for p in diff.unlinked],
        ),
        *_group(
            "Nejistí rodiče. Ověř je, než osoby spojíš, jinak se dohad ve stromu změní v tvrzení:",
            [f"- **{say.ours(c.parent)}**: možný rodič osoby {say.ours(c.child)} ({how(c)})" for c in diff.candidates],
        ),
    ]


def _how_counted(diff: DiffExport, opts: ExportOptions) -> str:
    """Which rule `changed` follows (see `classify_diff`)."""
    since, last = opts.changed_since, diff.classes.counted_since
    if since is not None:
        return f"Počítá se, co přibylo nebo se změnilo od {_day(since)} včetně (`--changed-since`)."
    if last is None:
        return (
            "Strom má nejvýš jednu importovanou verzi, takže se počítá všechno, co je doložené mimo něj, i starší "
            "než import. Jen novější věci ukáže `--changed-since RRRR-MM-DD`."
        )
    return (
        f"Počítá se, co přibylo nebo se změnilo od importu poslední verze stromu ({_day(clock.local(last))}). "
        "Když jsi změny sloučil jindy, zadej den posledního sloučení: `--changed-since RRRR-MM-DD`."
    )


def _day(day: date) -> str:
    return f"{day.day}. {day.month}. {day.year}"


def _same(diff: DiffExport, person: PersonId, persona: PersonaId) -> str:
    known = diff.tree[persona].ours
    if known is not None:
        return f"Tentýž člověk: {person} a {known} jsou u nás dvakrát, vyřeš to dřív, než budeš exportovat."
    return f'Tentýž člověk: `rodokmen identify {persona} {person} --reason "…"` a export zopakuj.'


def _anchors(diff: DiffExport, say: _Words) -> list[str]:
    new = {*diff.classes.new}
    out: list[str] = []
    for person in diff.classes.anchors:
        persona = diff.classes.in_tree[person][0]
        name = diff.tree[persona].name
        there = f", ve stromu {_one_line(name)}" if name is not None else ""
        joining = [m for f in diff.families if person in f.members for m in f.members if m in new]
        who = "; ".join(say.ours(p) for p in dict.fromkeys(joining))
        out.append(f"- **{say.ours(person)}**: spojit **{say.pair(person, persona)}**{there}; připojují se: {who}")
    return out


def _new(diff: DiffExport, say: _Words) -> list[str]:
    out: list[str] = []
    for person in diff.classes.new:
        relatives = "; ".join(dict.fromkeys(_relatives(diff, person, say)))
        out.append(
            f"- **{say.ours(person)}**, v programu {say.number(person)}" + (f": {relatives}" if relatives else "")
        )
    return out


def _relatives(diff: DiffExport, person: PersonId, say: _Words) -> Iterator[str]:
    for f in diff.families:
        children = [child for child, _ in f.children]
        if person in f.partners:
            yield from (f"partner osoby {say.ours(p)}" for p in f.partners if p != person)
            yield from (f"rodič osoby {say.ours(p)}" for p in children)
        if person in children:
            yield from (f"dítě osoby {say.ours(p)}" for p in f.partners)


def _changed(diff: DiffExport, say: _Words) -> list[str]:
    c = diff.classes
    in_file = [p for p in c.changed if p in diff.changed]
    withheld = [p for p in c.changed if p in diff.withheld]
    others = [p for p in c.changed if p not in in_file and p not in withheld]

    def listed(people: list[PersonId], remark: str = "") -> list[str]:
        return [f"- {say.ours(p)} ({diff.tree[c.in_tree[p][0]].ref}){remark}" for p in people]

    return [
        *_group(
            "V souboru, spoj je s originálem:",
            [f"- **{say.ours(p)}**: **{say.pair(p, c.in_tree[p][0])}**" for p in in_file],
        ),
        *_group(
            "Jejich nové údaje v souboru nejsou: doplň je ručně, nebo export zopakuj s `--with-changed`. Co je nového, "
            "ukáže `rodokmen person show ID`.",
            listed(others),
        ),
        *_group(
            "Jejich nové údaje v souboru nejsou, protože jde o žijící nebo nedávno zemřelé:",
            listed(withheld, " – chráněná osoba"),
        ),
    ]


def _group(title: str, items: list[str]) -> list[str]:
    return [title, "", *items, ""] if items else []


def _one_line(text: str) -> str:
    return " ".join(text.split())
