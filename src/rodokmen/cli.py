"""Command line entry point. Commands return Output; run_command turns errors into JSON.

A command imports what it runs inside its function, so that no command pays for the others (test_cli_imports)."""

import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Literal

import typer
from typer._click.exceptions import NoArgsIsHelpError, UsageError  # typer 0.29 vendors click

import rodokmen
from rodokmen.commands.place_cli import register as register_place
from rodokmen.commands.record_cli import register as register_record
from rodokmen.commands.report_cli import register as register_report
from rodokmen.commands.surname_cli import register as register_surname
from rodokmen.commands.web import register as register_web
from rodokmen.defaults import DEFAULT_MARGIN
from rodokmen.errors import ErrorPayload, RodokmenError
from rodokmen.model.enums import Certainty, IdentificationState, MediaKind, RecordKind, SearchResult, Thoroughness
from rodokmen.output import Output, emit
from rodokmen.snippets import snippet_names
from rodokmen.storage.busy import busy_as_locked

app = typer.Typer(no_args_is_help=True, add_completion=False)
hooks_app = typer.Typer(no_args_is_help=True, help="Git hooky projektu.")
app.add_typer(hooks_app, name="hooks")
skill_app = typer.Typer(no_args_is_help=True, help="Skill pro Clauda, který je součástí aplikace.")
app.add_typer(skill_app, name="skill")
import_app = typer.Typer(no_args_is_help=True, help="Import cizího rodokmenu jako pramene (vodítko, ne doklad).")
app.add_typer(import_app, name="import")
export_app = typer.Typer(no_args_is_help=True, help="Export pro jiné programy a služby.")
app.add_typer(export_app, name="export")
persona_app = typer.Typer(no_args_is_help=True, help="Persony: lidé, jak je jmenují zápisy.")
app.add_typer(persona_app, name="persona")
fact_app = typer.Typer(no_args_is_help=True, help="Tvrzení o osobách.")
app.add_typer(fact_app, name="fact")
person_app = typer.Typer(no_args_is_help=True, help="Osoby rodokmenu.")
app.add_typer(person_app, name="person")
brake_app = typer.Typer(
    no_args_is_help=True,
    help="Brzda proti zablokování archivem: limity a stopky společné pro celý počítač. "
    "MZA (mza.cz) pouští skripty jen na hledání knih (/actapublica/matrika/hledani), zbytek jen v prohlížeči.",
)
app.add_typer(brake_app, name="brake")
cache_app = typer.Typer(no_args_is_help=True, help="Mezipaměť stažených snímků.")
app.add_typer(cache_app, name="cache")
archive_app = typer.Typer(
    no_args_is_help=True,
    help="Portály archivů: hledání svazků, popis, snímky a odkazy. Weby jen pro prohlížeč odmítne s postupem.",
)
app.add_typer(archive_app, name="archive")
reading_app = typer.Typer(no_args_is_help=True, help="Přepisy snímků: co už je přečtené, se nečte znovu.")
app.add_typer(reading_app, name="reading")
watch_app = typer.Typer(no_args_is_help=True, help="Hlídač nově zveřejněných knih: opakuje uložená hledání.")
app.add_typer(watch_app, name="watch")
search_app = typer.Typer(no_args_is_help=True, help="Hledání: začátek, pokrytí, konec a co už se prošlo.")
app.add_typer(search_app, name="search")
Author = Literal["claude", "user"]  # for `--by`
image_app = typer.Typer(no_args_is_help=True, help="Výřezy a pomůcky pro čtení stažených snímků (bez sítě).")
app.add_typer(image_app, name="image")
media_app = typer.Typer(no_args_is_help=True, help="Soubory projektu (snímky, výřezy, dokumenty).")
app.add_typer(media_app, name="media")
_state = {"text": False}


def run_command(fn: Callable[[], Output], *, text: bool) -> int:
    try:
        with busy_as_locked():  # for the queries that read the index outside `Store.read`
            payload = fn()
        emit(payload, text=text)
        return payload.status_code()
    except SystemExit as stopped:
        from rodokmen.net.brake import Stopped  # loaded only once something has stopped

        if not isinstance(stopped, Stopped):  # an archive refuses or is closed to scripts
            raise
        emit(ErrorPayload(error="stopped", message=stopped.message, hint=stopped.hint), text=text)
        return 3
    except RodokmenError as err:
        emit(ErrorPayload.from_error(err), text=text)
        return 2
    except Exception as exc:  # last resort: JSON instead of a traceback on stdout
        traceback.print_exc(file=sys.stderr)
        emit(ErrorPayload(error="internal", message=f"Neočekávaná chyba: {type(exc).__name__}: {exc}"), text=text)
        return 1


def run(fn: Callable[[], Output]) -> None:
    code = run_command(fn, text=_state["text"])
    if code:
        raise typer.Exit(code)


@app.callback()
def _options(text: Annotated[bool, typer.Option("--text", help="Výstup pro člověka místo JSON.")] = False) -> None:
    _state["text"] = text


class VersionOutput(Output):
    name: str
    version: str


@app.command()
def version() -> None:
    """Verze aplikace."""
    run(lambda: VersionOutput(name="rodokmen", version=rodokmen.__version__))


@app.command()
def init(
    name: Annotated[str, typer.Option("--name", help="Název rodokmenu.")],
    path: Annotated[Path, typer.Argument(help="Složka projektu.")] = Path("."),
) -> None:
    """Založí nový projekt rodokmenu."""
    from rodokmen.commands.init import run_init

    run(lambda: run_init(path, name))


@app.command()
def setup(
    root: Annotated[str | None, typer.Option("--root", metavar="OS", help="Od koho se počítají předci.")] = None,
    title: Annotated[str | None, typer.Option("--title", help="Název webu.")] = None,
) -> None:
    """Nastaví hlavní osobu a název webu v rodokmen.toml."""
    from rodokmen.commands.setup import run_setup

    run(lambda: run_setup(Path.cwd(), root, title))


@app.command()
def doctor() -> None:
    """Co chybí, aby aplikace fungovala."""
    from rodokmen.commands.doctor import run_doctor

    run(lambda: run_doctor(Path.cwd()))


@app.command()
def costs(
    paths: Annotated[list[Path] | None, typer.Argument(help="Přepisy sessions (.jsonl).")] = None,
    project_dir: Annotated[Path, typer.Option("--project-dir", help="Projekt, jehož přepisy číst.")] = Path("."),
    session: Annotated[str | None, typer.Option("--session", help="Jen session s tímto ID (začátek).")] = None,
) -> None:
    """Vážená cena sessions z jejich přepisů."""
    from rodokmen.commands.costs import run_costs

    run(lambda: run_costs(paths or [], project_dir, session))


@app.command()
def check(
    integrity: Annotated[bool, typer.Option("--integrity", help="Jen pravidla integrity.")] = False,
    rule: Annotated[
        str | None, typer.Option("--rule", metavar="PRAVIDLO", help="Z upozornění jen jedno pravidlo.")
    ] = None,
    detail: Annotated[
        bool, typer.Option("--detail", help="Celé seznamy; platí bez --integrity, ta vypisuje vždy vše.")
    ] = False,
) -> None:
    """Kontrola databáze: integrita (porušení = kód 3) a upozornění k výzkumu."""
    run(lambda: _check(integrity, rule, detail))


def _check(integrity: bool, rule: str | None, detail: bool) -> Output:
    from rodokmen.commands.check import run_check, run_check_integrity

    if not integrity:
        return run_check(Path.cwd(), rule, detail=detail)
    if rule is not None:
        raise RodokmenError("usage", "--integrity a --rule nejdou dohromady.", hint=f"rodokmen check --rule {rule}")
    return run_check_integrity(Path.cwd())


@app.command()
def renumber(
    id: Annotated[str, typer.Argument(metavar="ID", help="ID k přečíslování (os-0001, tv-000001, …).")],
) -> None:
    """Dá entitě nové ID, když dva klony založily stejné: pusť na své větvi před sloučením (po git fetch)."""
    from rodokmen.commands.renumber import run_renumber

    run(lambda: run_renumber(Path.cwd(), id))


@app.command()
def status(detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False) -> None:
    """Začátek session: aktuální a otevřená hledání, stopy, kde dál a co čeká."""
    from rodokmen.commands.status import run_status

    run(lambda: run_status(Path.cwd(), detail))


@app.command("next")
def next_command(
    family: Annotated[str | None, typer.Option("--family", help="Jen stopy rodu této osoby (os-…).")] = None,
    detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False,
) -> None:
    """Kde dál: otevřené cesty stop, na řadě a čekající."""
    from rodokmen.commands.next import run_next

    run(lambda: run_next(Path.cwd(), family, detail))


@app.command("gaps")
def gaps_command(
    person: Annotated[str | None, typer.Argument(metavar="[OSOBA]", help="Jinak hlavní osoba projektu.")] = None,
    detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False,
) -> None:
    """Co na linii předků chybí: slabé články, zápisy bez přepisu a nedoložené události od nejsnazší."""
    from rodokmen.commands.show import run_gaps

    run(lambda: run_gaps(Path.cwd(), person, detail))


@app.command("godparents")
def godparents_command(detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False) -> None:
    """Kmotři a svědci, kteří se vracejí nebo nesou příjmení rodiny: stopa k příbuzným, ne důkaz."""
    from rodokmen.commands.ideas import run_godparents

    run(lambda: run_godparents(Path.cwd(), detail))


@app.command("rereads")
def rereads_command(detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False) -> None:
    """Zápisy, které stojí za druhé čtení ze snímku na disku: různá čtení příjmení a nejistá místa."""
    from rodokmen.commands.ideas import run_rereads

    run(lambda: run_rereads(Path.cwd(), detail))


@app.command("coverage")
def coverage_command(
    place: Annotated[str | None, typer.Argument(metavar="[OBEC]", help="Název nebo mi-…; jinak všechny obce.")] = None,
    surname: Annotated[str | None, typer.Option("--surname", help="Přečtené jen pro tenhle rod.")] = None,
    detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False,
) -> None:
    """Mapa knih obce: které roky známé matriky kryjí, co je přečtené a co ještě ne."""
    from rodokmen.commands.ideas import run_book_map

    run(lambda: run_book_map(Path.cwd(), place, surname, detail))


@app.command("families")
def families_command(
    source: Annotated[str, typer.Argument(metavar="[SOUBOR|-]", help="Děti v JSON; bez souboru stdin.")] = "-",
) -> None:
    """Rozdělí děti z rejstříku křtů do pravděpodobných rodin. Návrh, nic nezapisuje."""
    from rodokmen.commands.edit import read_input
    from rodokmen.queries.families import propose, read_children

    run(lambda: propose(read_children(read_input(source))))


@app.command("ideas")
def ideas_command(detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False) -> None:
    """Náměty na zajímavosti z dat (svatby, dožité roky, domy, řemesla, …); jen čte, každý je k ověření."""
    from rodokmen.commands.ideas import run_ideas

    run(lambda: run_ideas(Path.cwd(), detail))


@hooks_app.command("install")
def hooks_install() -> None:
    """Nainstaluje git hooky post-merge a post-rewrite (kontrola integrity po sloučení)."""
    from rodokmen.commands.hooks import run_hooks_install

    run(lambda: run_hooks_install(Path.cwd()))


@skill_app.command("install")
def skill_install(
    replace: Annotated[
        bool, typer.Option("--replace", help="Nahradit i složku, kterou tenhle příkaz nezaložil; smaže ji celou.")
    ] = False,
) -> None:
    """Zkopíruje skill do .claude/skills/rodokmen/ projektu; po aktualizaci aplikace ho pusť znovu."""
    from rodokmen.commands.skill import run_skill_install

    run(lambda: run_skill_install(Path.cwd(), replace=replace))


@persona_app.command("candidates")
def persona_candidates_command(
    persona: Annotated[str, typer.Argument(metavar="VY", help="ID persony.")],
    detail: Annotated[bool, typer.Option("--detail", help="Všechny kandidáty, ne jen prvních deset.")] = False,
    propose: Annotated[bool, typer.Option("--propose", help="Silné kandidáty zapsat jako navržené.")] = False,
    by: Annotated[Author, typer.Option("--by", help="Kdo zapisuje.")] = "claude",
) -> None:
    """Kdo by persona mohla být: osoby se stejným příjmením, obodované."""
    from rodokmen.commands.persona import run_persona_candidates

    run(lambda: run_persona_candidates(Path.cwd(), persona, detail=detail, propose=propose, by=by))


@app.command()
def identify(
    first: Annotated[str, typer.Argument(metavar="VY|ZT", help="Persona, nebo existující ztotožnění.")],
    person: Annotated[str | None, typer.Argument(metavar="[OS]", help="Osoba, kterou persona je.")] = None,
    accept: Annotated[bool, typer.Option("--accept", help="Přijmout (u VY OS výchozí).")] = False,
    propose: Annotated[bool, typer.Option("--propose", help="Jen navrhnout.")] = False,
    reject: Annotated[bool, typer.Option("--reject", help="Zamítnout; záznam zůstane.")] = False,
    certainty: Annotated[
        Certainty | None,
        typer.Option("--certainty", help="Jistota u VY OS; bez volby zůstane uložená, u nového probable."),
    ] = None,
    reason: Annotated[str | None, typer.Option("--reason", help="Proč; u nového ztotožnění povinné.")] = None,
    by: Annotated[
        Author, typer.Option("--by", help="Kdo zapisuje; jen u nového ztotožnění, u existujícího autor zůstává.")
    ] = "claude",
) -> None:
    """Řekne, kdo je persona: VY OS [--propose|--reject], nebo ZT --accept|--reject."""
    from rodokmen.commands.identify import run_identify

    flags = {
        IdentificationState.ACCEPTED: accept,
        IdentificationState.PROPOSED: propose,
        IdentificationState.REJECTED: reject,
    }
    states = [state for state, chosen in flags.items() if chosen]
    run(lambda: run_identify(Path.cwd(), first, person, states, certainty, reason, by))


@fact_app.command("merge")
def fact_merge(
    keep: Annotated[str, typer.Argument(metavar="PONECHAT", help="Tvrzení, které zůstane (tv-…).")],
    drop: Annotated[str, typer.Argument(metavar="ODSTRANIT", help="Totéž tvrzení, které do něj splyne (tv-…).")],
) -> None:
    """Spojí dvě tvrzení, která říkají totéž, i s doklady; co se liší, vypíše."""
    from rodokmen.commands.fact import run_fact_merge

    run(lambda: run_fact_merge(Path.cwd(), keep, drop))


@app.command()
def prefer(
    id: Annotated[str, typer.Argument(metavar="ID", help="Fakt (tv-…) nebo vztah rodič–dítě (vz-…).")],
    by: Annotated[Author, typer.Option("--by", help="Nemá vliv: autor zůstává, změní se jen čas úpravy.")] = "claude",
) -> None:
    """Nastaví preferovaný fakt nebo rodiče a ostatním ve skupině ho sundá."""
    from rodokmen.commands.identify import run_prefer

    run(lambda: run_prefer(Path.cwd(), id, by))


@app.command()
def compare(
    source: Annotated[str, typer.Argument(metavar="ZD", help="Importovaný strom.")],
    margin: Annotated[
        int, typer.Option("--margin", min=1, help="O kolik bodů musí nejlepší kandidát předčit druhého.")
    ] = DEFAULT_MARGIN,
    detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False,
) -> None:
    """Porovná strom s rodokmenem a navrhne, kdo je kdo; po přijetí návrhů ho pusť znovu, najde další."""
    from rodokmen.commands.compare import run_compare

    run(lambda: run_compare(Path.cwd(), source, margin, detail))


@app.command()
def adopt(
    ident: Annotated[str | None, typer.Argument(metavar="[ZT]", help="Přijaté ztotožnění persony stromu.")] = None,
    source: Annotated[str | None, typer.Option("--source", help="Strom (zd-…), spolu s --all.")] = None,
    whole: Annotated[bool, typer.Option("--all", help="Všechna přijatá ztotožnění stromu.")] = False,
    detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False,
) -> None:
    """Převezme údaje a vztahy ze stromu: ZT, nebo --source ZD --all; doložené fakty nepřebije, jde opakovat."""
    from rodokmen.commands.adopt import run_adopt

    run(lambda: run_adopt(Path.cwd(), ident, source, whole=whole, detail=detail))


@export_app.command("gedcom")
def export_gedcom(
    target: Annotated[
        str,
        typer.Option(
            "--target",
            help="generic: ZIP s rodokmen.ged a obrázky v media/. ftb: složka pro Family Tree Builder "
            "(jediná cesta na MyHeritage i s obrázky).",
        ),
    ] = "generic",
    version: Annotated[str, typer.Option("--version", help="Verze GEDCOM: 5.5.1, nebo 7.")] = "5.5.1",
    living: Annotated[
        bool, typer.Option("--living", help="I údaje žijících a nedávno zemřelých (jen na výslovné přání).")
    ] = False,
    with_restricted: Annotated[
        bool,
        typer.Option("--with-restricted", help="I fakty označené jako důvěrné nebo soukromé (jen na výslovné přání)."),
    ] = False,
    root: Annotated[str | None, typer.Option("--root", help="Jen tato osoba (os-…) a její předci.")] = None,
    house_in_place: Annotated[
        bool, typer.Option("--house-in-place", help="Číslo popisné i do místa události (pro MyHeritage).")
    ] = False,
    no_media: Annotated[bool, typer.Option("--no-media", help="Bez obrázků, jen soubor .ged.")] = False,
    with_scans: Annotated[
        bool,
        typer.Option("--with-scans", help="I snímky celých stránek; jinak jen výřezy zápisů, fotky a dokumenty."),
    ] = False,
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            help="Soubor .zip (s obrázky) nebo .ged (jen text s odkazy na obrázky), u --target ftb složka. "
            "Jinak pracovni/rodokmen.zip, s --no-media pracovni/rodokmen.ged, pro ftb pracovni/rodokmen/; "
            "s --diff se místo rodokmen jmenuje rozdil.",
        ),
    ] = None,
    diff: Annotated[
        str | None,
        typer.Option(
            "--diff",
            help="Jen to, co importovaný strom (zd-…) nemá: nové osoby a kotvy, ke kterým se připojí. Dvojice ke "
            "spojení a postup jsou vedle v rozdil_zmeny.md (podle jména souboru).",
        ),
    ] = None,
    with_changed: Annotated[
        bool,
        typer.Option("--with-changed", help="S --diff i osoby ze stromu, u kterých máme něco nového."),
    ] = False,
    changed_since: Annotated[
        str | None,
        typer.Option(
            "--changed-since",
            metavar="RRRR-MM-DD",
            help="S --diff počítá za nové, co je od tohoto dne. Jinak u stromu s jedinou importovanou verzí všechno "
            "doložené mimo něj, pak co je novější než import poslední verze.",
        ),
    ] = None,
    overwrite: Annotated[
        bool,
        typer.Option(
            "--overwrite",
            help="Přepíše předchozí export; ve složce jen rodokmen.ged a media/, složku s jinými soubory nikdy.",
        ),
    ] = False,
) -> None:
    """Vyveze rodokmen do GEDCOM i s obrázky; o žijících a nedávno zemřelých jen „Žijící osoba“ / „Chráněná osoba“."""
    from rodokmen import clock
    from rodokmen.commands.export_gedcom import run_export_gedcom

    run(
        lambda: run_export_gedcom(
            Path.cwd(),
            target=target,
            today=clock.now().date(),
            version=version,
            living=living,
            restricted=with_restricted,
            root=root,
            house_in_place=house_in_place,
            with_media=not no_media,
            with_scans=with_scans,
            out=out,
            overwrite=overwrite,
            diff=diff,
            with_changed=with_changed,
            changed_since=changed_since,
        )
    )


@person_app.command("show")
def person_show(
    id: Annotated[str, typer.Argument(metavar="ID", help="ID osoby (os-0001).")],
    detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False,
) -> None:
    """Karta osoby: jména, fakta, rozpory, rodina, persony, stopy, poznámky a úvahy."""
    from rodokmen.commands.person import run_person_show

    run(lambda: run_person_show(Path.cwd(), id, detail))


@person_app.command("era")
def person_era(id: Annotated[str, typer.Argument(metavar="ID", help="ID osoby (os-0001).")]) -> None:
    """Doba, ve které osoba žila: války, epidemie, hladomory a reformy podle let života, i s věkem."""
    from rodokmen.commands.person import run_person_era

    run(lambda: run_person_era(Path.cwd(), id))


@person_app.command("find")
def person_find(
    text: Annotated[str, typer.Argument(help="Jméno: poslední slovo je příjmení, ostatní křestní.")],
    personas: Annotated[bool, typer.Option("--personas", help="I persony ze zápisů (i neztotožněné).")] = False,
    detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False,
) -> None:
    """Najde osoby podle jména, bez diakritiky a i přes varianty příjmení."""
    from rodokmen.commands.person import run_person_find

    run(lambda: run_person_find(Path.cwd(), text, personas=personas, detail=detail))


@app.command()
def migrate() -> None:
    """Převede data na formát dat této aplikace."""
    from rodokmen.commands.migrate import run_migrate

    run(lambda: run_migrate(Path.cwd()))


@app.command()
def write(
    source: Annotated[str, typer.Argument(metavar="[SOUBOR|-]", help="Nález v JSON; bez souboru stdin.")] = "-",
    by: Annotated[Author, typer.Option("--by", help="Kdo zapisuje.")] = "claude",
) -> None:
    """Zapíše celý nález najednou: drafts (nové entity s klíči), updates (úpravy), search (pokrytí a konec hledání)."""
    from rodokmen.commands.edit import read_input
    from rodokmen.commands.write import run_write

    run(lambda: run_write(Path.cwd(), read_input(source), by))


@app.command()
def edit(
    id: Annotated[str, typer.Argument(metavar="ID", help="Upravovaná entita.")],
    source: Annotated[str, typer.Argument(metavar="[SOUBOR|-]", help="Vstup JSON; bez souboru stdin.")] = "-",
    by: Annotated[Author, typer.Option("--by", help="Kdo zapisuje (autor entity zůstává).")] = "claude",
) -> None:
    """Upraví existující entitu podle JSON: set (pole: hodnota), append (pole: hodnoty), unset (seznam polí),
    change_items (jedna položka seznamu) a expect_changed (odmítne, když se entita mezitím změnila)."""
    from rodokmen.commands.edit import read_input, run_edit

    run(lambda: run_edit(Path.cwd(), id, read_input(source), by))


def _cwd_if_any() -> Path | None:
    """None when the working folder is gone: a stop has to be written even so."""
    try:
        return Path.cwd()
    except FileNotFoundError:
        return None


_Site = Annotated[str, typer.Argument(metavar="WEB_NEBO_ADRESA", help="Web nebo adresa stránky na něm.")]


@brake_app.command("status")
def brake_status() -> None:
    """Limity, zastavené weby a kolik stažení ušetřila mezipaměť."""
    from rodokmen.commands.brake import run_brake_status

    run(lambda: run_brake_status(_cwd_if_any()))


@brake_app.command("unblock")
def brake_unblock(
    web: Annotated[str | None, typer.Argument(metavar="[WEB]", help="Bez webu zruší všechny stopky.")] = None,
) -> None:
    """Zruší stopku (jen když víš, proč nastala)."""
    from rodokmen.commands.brake import run_brake_unblock

    run(lambda: run_brake_unblock(Path.cwd(), web))


@brake_app.command("stop")
def brake_stop(
    web: _Site,
    reason: Annotated[list[str] | None, typer.Argument(metavar="[DŮVOD]...")] = None,
) -> None:
    """Zapíše stopku ručně, když archiv odmítl prohlížeč (403/429/503); končí kódem 3."""
    from rodokmen.commands.brake import run_brake_stop

    run(lambda: run_brake_stop(_cwd_if_any(), web, reason or []))


@brake_app.command("wait")
def brake_wait(web: _Site) -> None:
    """Před každou stránkou archivu v prohlížeči: počká na volné místo a zapíše dotaz do deníku."""
    from rodokmen.commands.brake import run_brake_wait

    run(lambda: run_brake_wait(Path.cwd(), web))


def _pass_through(fn: Callable[[], int]) -> None:
    """Like `run`, for commands whose stdout belongs to another program: errors are text on stderr."""
    try:
        code = fn()
    except SystemExit as stopped:
        from rodokmen.net.brake import Stopped

        if not isinstance(stopped, Stopped):
            raise
        code = 3  # the brake has already said why
    except RodokmenError as err:
        print(ErrorPayload.from_error(err).as_text(), file=sys.stderr)
        code = 2
    if code:
        raise typer.Exit(code)


# everything after the command belongs to the program, its switches included
_FOREIGN_ARGUMENTS = {"ignore_unknown_options": True, "allow_interspersed_args": False}


@brake_app.command("curl", context_settings=_FOREIGN_ARGUMENTS)
def brake_curl(args: Annotated[list[str], typer.Argument(metavar="ARGUMENTY...", help="Jako u curl.")]) -> None:
    """Curl s limitem archivu: jedna adresa na příkaz; kód 3 = web je zastavený nebo skripty nepovoluje.

    Ostatní kódy jsou od curl. Kód 2 a 3 může vrátit i sám curl (nejde spustit, špatná adresa); brzda a chyba
    v příkazu se od nich poznají podle hlášky na chybovém výstupu.
    """
    from rodokmen.commands.brake import run_brake_curl

    _pass_through(lambda: run_brake_curl(Path.cwd(), args))


@brake_app.command("bash", context_settings=_FOREIGN_ARGUMENTS)
def brake_bash(
    args: Annotated[list[str], typer.Argument(metavar="SKRIPT [ARGUMENTY]...", help="Skript, nebo -c 'PŘÍKAZ'.")],
) -> None:
    """Shellový skript; curl a python uvnitř jdou přes brzdu, wget se odmítne (použij curl).

    Python je ten, ve kterém běží aplikace, bez knihoven navíc. Mimo brzdu zůstává program spuštěný celou cestou
    (/usr/bin/curl), virtuální prostředí (aktivované, .venv/bin/python, uv run), python3.13 a podobné názvy s verzí
    a jiné programy se sítí (node, perl…) – na archiv je nepoužívej.
    """
    from rodokmen.commands.brake import run_brake_bash

    _pass_through(lambda: run_brake_bash(args))


@brake_app.command("run", context_settings=_FOREIGN_ARGUMENTS)
def brake_run(
    args: Annotated[
        list[str],
        typer.Argument(metavar="SKRIPT [ARGUMENTY]...", help="Skript .py, - (kód ze vstupu), -c 'KÓD', nebo -m MODUL."),
    ],
) -> None:
    """Skript v Pythonu, jehož dotazy (urllib, curl a python v podprocesech) jdou přes brzdu; má rodokmen.net.get."""
    from rodokmen.commands.brake import run_brake_run

    _pass_through(lambda: run_brake_run(Path.cwd(), args))


@brake_app.command("guard")
def brake_guard() -> None:
    """Hook PreToolUse pro Claude Code: zamítne příkaz, který jde na web archivu mimo brzdu."""
    from rodokmen.net import guard

    guard.main()  # `main` in __main__.py mostly comes here without this module


@cache_app.command("status")
def cache_status() -> None:
    """Kolik mezipaměť zabírá a kolik stažení z archivu ušetřila."""
    from rodokmen.commands.cache import run_cache_status

    run(lambda: run_cache_status(_cwd_if_any()))


_Portal = Annotated[
    str, typer.Argument(metavar="PORTÁL", help="Jméno z rodokmen archive list (např. aron), nebo web (mza.cz).")
]
_Volume = Annotated[str, typer.Argument(metavar="ID", help="ID svazku z hledání; u Matriculy celá adresa obrázku.")]
_Frame = Annotated[int, typer.Argument(metavar="SNÍMEK", help="Číslo snímku.")]


@archive_app.command("list")
def archive_list() -> None:
    """Všechny weby archivů: jak se smějí číst, limity, stopky a postup."""
    from rodokmen.commands.archive import run_archive_list

    run(lambda: run_archive_list(_cwd_if_any()))


@archive_app.command("search")
def archive_search(
    portal: _Portal,
    query: Annotated[list[str], typer.Argument(metavar="DOTAZ...", help="Co hledat, např. obec nebo příjmení.")],
    opt: Annotated[list[str] | None, typer.Option("--opt", metavar="K=V", help="Volba portálu, i víckrát.")] = None,
) -> None:
    """Najde svazky. Když complete = false, je seznam neúplný a notes říkají, co chybí."""
    from rodokmen.commands.archive import run_archive_search

    run(lambda: run_archive_search(Path.cwd(), portal, " ".join(query), opt or []))


@watch_app.command("add")
def watch_add(
    portal: _Portal,
    query: Annotated[list[str], typer.Argument(metavar="DOTAZ...", help="Stejný dotaz jako u archive search.")],
    related: Annotated[
        list[str] | None, typer.Option("--for", metavar="ID", help="Co na knihu čeká (zr-…, st-…, os-…), i víckrát.")
    ] = None,
) -> None:
    """Začne hlídat hledání: uloží, které svazky archiv nabízí teď."""
    from rodokmen.commands.watch import run_watch_add

    run(lambda: run_watch_add(Path.cwd(), portal, " ".join(query), related or []))


@watch_app.command("check")
def watch_check() -> None:
    """Zopakuje hlídaná hledání a ohlásí jen svazky, které od minula přibyly. Každou novinku řekne jednou."""
    from rodokmen.commands.watch import run_watch_check

    run(lambda: run_watch_check(Path.cwd()))


@watch_app.command("remove")
def watch_remove(
    portal: _Portal, query: Annotated[list[str], typer.Argument(metavar="DOTAZ...", help="Hlídaný dotaz.")]
) -> None:
    """Přestane hledání hlídat."""
    from rodokmen.commands.watch import run_watch_remove

    run(lambda: run_watch_remove(Path.cwd(), portal, " ".join(query)))


@archive_app.command("volume")
def archive_volume(portal: _Portal, volume: _Volume) -> None:
    """Popis svazku; v projektu i jeho pramen (existing), nebo koncept nového (draft).

    Possible = co by to mohlo být: prameny se stejnou signaturou, archivy na stejném portálu a bez portálu;
    rozhodni sám.
    Když archiv v projektu není, má každý koncept vlastní @repository: zapiš první, pak popis dalšího svazku
    vyžádej znovu, jinak vzniknou dva stejné archivy.
    """
    from rodokmen.commands.archive import run_archive_volume

    run(lambda: run_archive_volume(Path.cwd(), portal, volume))


@archive_app.command("image")
def archive_image(
    portal: _Portal,
    volume: _Volume,
    frame: _Frame,
    level: Annotated[
        int,
        typer.Option("--level", help="Zmenšení: 0 = plné rozlišení, 1 = poloviční (výchozí), 2 = čtvrtinové …"),
    ] = 1,
    box: Annotated[
        str | None, typer.Option("--box", metavar="X0,Y0,X1,Y1", help="Jen výřez, zlomky 0..1 celého snímku.")
    ] = None,
    overview: Annotated[bool, typer.Option("--overview", help="Malý přehled celého snímku.")] = False,
    out: Annotated[Path | None, typer.Option("--out", help="Kam uložit; jinak pracovni/archiv/ v projektu.")] = None,
    fresh: Annotated[bool, typer.Option("--fresh", help="Obrázek, i když už je celý přečtený.")] = False,
) -> None:
    """Stáhne snímek (podruhé z mezipaměti). Bez --level 0 je zmenšený na polovinu.

    Je-li snímek už celý přečtený, vrátí místo něj uložený přepis.
    """
    from rodokmen.commands.reading import run_archive_look

    run(
        lambda: run_archive_look(
            Path.cwd(), portal, volume, frame, fresh=fresh, level=level, box=box, overview=overview, out=out
        )
    )


@reading_app.command("add")
def reading_add(
    portal: _Portal,
    volume: _Volume,
    frame: _Frame,
    source: Annotated[str, typer.Argument(metavar="[SOUBOR|-]", help="JSON: original, czech, note.")] = "-",
    *,
    year: Annotated[int, typer.Option("--year", help="Rok nejmladšího zápisu na snímku.")],
    part: Annotated[str | None, typer.Option("--part", help="Jen část, např. „s. 12“; jinak celý snímek.")] = None,
    replace: Annotated[bool, typer.Option("--replace", help="Nahradí dřívější přepis téže části.")] = False,
    by: Annotated[Author, typer.Option("--by", help="Kdo četl.")] = "claude",
) -> None:
    """Uloží přepis a překlad snímku do prepisy/."""
    from rodokmen.commands.edit import read_input
    from rodokmen.commands.reading import run_reading_add

    run(
        lambda: run_reading_add(
            Path.cwd(), portal, volume, frame, read_input(source), year=year, part=part, replace=replace, by=by
        )
    )


@reading_app.command("show")
def reading_show(
    portal: _Portal,
    volume: _Volume,
    frame: Annotated[int | None, typer.Argument(metavar="[SNÍMEK]", help="Bez něj celý svazek.")] = None,
) -> None:
    """Co už je ze snímku nebo svazku přečtené, u snímku i přepisy zápisů."""
    from rodokmen.commands.reading import run_reading_show

    run(lambda: run_reading_show(Path.cwd(), portal, volume, frame))


@reading_app.command("export")
def reading_export(
    out: Annotated[Path | None, typer.Option("--out", help="Soubor; jinak pracovni/prepisy.json.")] = None,
) -> None:
    """Všechny přepisy do jednoho JSON, bez zápisů mladších než 110 let a bez roku."""
    from rodokmen.commands.reading import run_reading_export

    run(lambda: run_reading_export(Path.cwd(), out))


@archive_app.command("fetch")
def archive_fetch(
    portal: _Portal,
    volume: _Volume,
    frames: Annotated[str, typer.Argument(metavar="SNÍMKY", help="Např. 20-23,30; nejvýš 40.")],
    out: Annotated[str, typer.Option("--out", metavar="VZOR", help="Kam uložit; {} je číslo snímku.")],
    level: Annotated[int, typer.Option("--level", help="Zmenšení jako u image.")] = 1,
    hours: Annotated[float, typer.Option("--hours", min=0, help="Jak dlouho nejvýš čekat.")] = 8,
) -> None:
    """Fronta snímků na pozadí: počká na lepší připojení i na konec stopky po výpadcích a naváže, kde skončila.

    Když archiv sám odmítne, skončí s kódem 3. Hotové snímky se znovu nestahují.
    """
    from rodokmen.commands.archive import run_archive_fetch

    run(lambda: run_archive_fetch(Path.cwd(), portal, volume, frames, out=out, level=level, hours=hours))


@archive_app.command("link")
def archive_link(portal: _Portal, volume: _Volume, frame: _Frame) -> None:
    """Trvalý odkaz na snímek; archivu se na nic neptá."""
    from rodokmen.commands.archive import run_archive_link

    run(lambda: run_archive_link(Path.cwd(), portal, volume, frame))


@archive_app.command("batch")
def archive_batch(
    portal: Annotated[str, typer.Argument(metavar="PORTÁL", help="Jen matricula.")],
    list_file: Annotated[Path, typer.Argument(metavar="SOUBOR", help="Řádky „snímek adresa“ vytažené z prohlížeče.")],
    prefix: Annotated[
        Path | None,
        typer.Option("--prefix", help="Začátek jmen: P_<snímek>.jpg; jinak pracovni/archiv/matricula-<SOUBOR>."),
    ] = None,
) -> None:
    """Stáhne snímky ze seznamu v plném rozlišení a vedle nich zmenšeniny _s.jpg; u první chyby skončí.

    Chyba uprostřed dávky je ve výstupu pod failure, vedle hotových snímků (frames) a rady, jak pokračovat (resume).
    """
    from rodokmen.commands.archive import run_archive_batch

    run(lambda: run_archive_batch(Path.cwd(), portal, list_file, prefix))


@archive_app.command("snippet")
def archive_snippet(
    name: Annotated[str, typer.Argument(metavar="NÁZEV", help=f"Úryvek: {', '.join(snippet_names())}.")],
    chrome: Annotated[
        bool, typer.Option("--chrome", help="Podoba pro Claude in Chrome (jinak pro Playwright).")
    ] = False,
) -> None:
    """JavaScript do stránky portálu v prohlížeči; samotný kód vypíše rodokmen --text archive snippet NÁZEV."""
    from rodokmen.commands.archive import run_archive_snippet

    run(lambda: run_archive_snippet(name, chrome=chrome))


_CopyTo = Annotated[Path | None, typer.Option("--out", help="Kam celý snímek ještě zkopírovat.")]
_Overview = Annotated[
    bool, typer.Option("--overview", help="Navíc přehled ke čtení stránky (vedle --out, jinak pracovni/archiv/).")
]
_ImageAddress = Annotated[str, typer.Argument(metavar="ADRESA", help="Adresa snímku v prohlížeči.")]


@cache_app.command("store")
def cache_store(
    result: Annotated[Path, typer.Argument(metavar="SOUBOR.json", help="Výsledek úryvku z prohlížeče.")],
    out: _CopyTo = None,
    overview: _Overview = False,
) -> None:
    """Uloží snímek z prohlížeče (eBadatelna, FamilySearch, ZA Opava, AHMP); soubor .json pak smaže."""
    from rodokmen.commands.cache import run_cache_store

    run(lambda: run_cache_store(_cwd_if_any(), result, out=out, overview=overview))


@cache_app.command("find")
def cache_find(address: _ImageAddress, overview: _Overview = False) -> None:
    """Najde snímek uložený z prohlížeče, než ho znovu otevřeš; když není, končí kódem 1."""
    from rodokmen.commands.cache import run_cache_find

    run(lambda: run_cache_find(_cwd_if_any(), address, overview=overview))


@cache_app.command("from-chrome")
def cache_from_chrome(
    address: _ImageAddress,
    image_path: Annotated[str, typer.Argument(metavar="IMAGE_PATH", help="Z.imagePath z prohlížeče snímků.")],
    dimensions: Annotated[str, typer.Argument(metavar="ŠxV", help="Z.imageW x Z.imageH, např. 5000x3600.")],
    out: _CopyTo = None,
    overview: _Overview = False,
    full: Annotated[bool, typer.Option("--full", help="Plné rozlišení místo polovičního.")] = False,
) -> None:
    """Složí snímek ZA Opava nebo AHMP z dlaždic v mezipaměti Chromu (Edge, Brave), bez dotazu na archiv."""
    from rodokmen.commands.cache import run_cache_from_chrome

    run(
        lambda: run_cache_from_chrome(
            _cwd_if_any(), address, image_path, dimensions, out=out, overview=overview, full=full
        )
    )


@search_app.command("start")
def search_start(
    goal: Annotated[str, typer.Argument(metavar="CÍL", help="Co se má zjistit.")],
    person: Annotated[list[str] | None, typer.Option("--person", help="Osoba (os-…), jde opakovat.")] = None,
    source: Annotated[list[str] | None, typer.Option("--source", help="Pramen (zd-…), jde opakovat.")] = None,
    lead: Annotated[list[str] | None, typer.Option("--lead", help="Stopa (st-…), jde opakovat.")] = None,
    replace: Annotated[bool, typer.Option("--replace", help="Začít, i když jiné hledání běží.")] = False,
    beside: Annotated[
        bool, typer.Option("--beside", help="Vedle hledání jiné session: jen založit, aktuální zůstane její.")
    ] = False,
    by: Annotated[Author, typer.Option("--by", help="Kdo zapisuje.")] = "claude",
) -> None:
    """Začne hledání a nastaví ho jako aktuální."""
    from rodokmen.commands.search import run_search_start

    if replace and beside:
        raise typer.BadParameter("--replace a --beside se vylučují")
    run(
        lambda: run_search_start(
            Path.cwd(), goal, person or [], source or [], lead or [], replace=replace, beside=beside, by=by
        )
    )


@search_app.command("cover")
def search_cover(
    source: Annotated[str, typer.Option("--source", help="Prohledaný pramen (zd-…).")],
    thoroughness: Annotated[Thoroughness, typer.Option("--thoroughness", help="Jak důkladně.")],
    frames: Annotated[str | None, typer.Option("--frames", help="Snímky, třeba 15-19.")] = None,
    years: Annotated[tuple[int, int] | None, typer.Option("--years", help="Roky od do.")] = None,
    surname: Annotated[list[str] | None, typer.Option("--surname", help="Hledané příjmení, jde opakovat.")] = None,
    kind: Annotated[list[RecordKind] | None, typer.Option("--kind", help="Druh zápisu, jde opakovat.")] = None,
    first: Annotated[str | None, typer.Option("--first", help="První prošlý zápis.")] = None,
    last: Annotated[str | None, typer.Option("--last", help="Poslední prošlý zápis.")] = None,
) -> None:
    """Připíše k aktuálnímu hledání, co se prošlo."""
    from rodokmen.commands.search import run_search_cover

    run(
        lambda: run_search_cover(
            Path.cwd(),
            source,
            thoroughness,
            frames=frames,
            years=years,
            surnames=surname or [],
            kinds=kind or [],
            first=first,
            last=last,
        )
    )


@search_app.command("end")
def search_end(
    result: Annotated[SearchResult, typer.Argument(metavar="VÝSLEDEK", help="Jak hledání dopadlo.")],
    finding: Annotated[str, typer.Option("--finding", help="Co se zjistilo.")],
    next_step: Annotated[str | None, typer.Option("--next", help="Kde pokračovat.")] = None,
) -> None:
    """Ukončí aktuální hledání."""
    from rodokmen.commands.search import run_search_end

    run(lambda: run_search_end(Path.cwd(), result, finding, next_step))


@search_app.command("show")
def search_show(
    id: Annotated[str | None, typer.Argument(metavar="[ID]", help="Hledání (hl-…); bez něj aktuální.")] = None,
    detail: Annotated[bool, typer.Option("--detail", help="Celé texty a seznamy.")] = False,
) -> None:
    """Ukáže hledání."""
    from rodokmen.commands.search import run_search_show

    run(lambda: run_search_show(Path.cwd(), id, detail=detail))


@search_app.command("covered")
def search_covered(
    source: Annotated[str, typer.Option("--source", help="Pramen (zd-…).")],
    years: Annotated[tuple[int, int] | None, typer.Option("--years", help="Roky od do.")] = None,
    surname: Annotated[str | None, typer.Option("--surname", help="Hledané příjmení.")] = None,
    kind: Annotated[RecordKind | None, typer.Option("--kind", help="Druh zápisu.")] = None,
    detail: Annotated[bool, typer.Option("--detail", help="Všechna pokrytí.")] = False,
) -> None:
    """Už to někdo prošel?"""
    from rodokmen.commands.search import run_search_covered

    run(lambda: run_search_covered(Path.cwd(), source, years=years, surname=surname, kind=kind, detail=detail))


@app.command("show")
def show_entity(
    id: Annotated[str, typer.Argument(help="ID libovolné entity.")],
    detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False,
) -> None:
    """Entita, kdo na ni odkazuje, a co k jejímu druhu patří."""
    from rodokmen.commands.show import run_show

    run(lambda: run_show(Path.cwd(), id, detail))


@app.command()
def lineage(
    person: Annotated[str | None, typer.Argument(help="Osoba (jinak root_person z rodokmen.toml).")] = None,
    generations: Annotated[int | None, typer.Option("--generations", min=1, help="Nejvýš tolik generací.")] = None,
    detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False,
) -> None:
    """Předci osoby s Kekulého čísly."""
    from rodokmen.commands.show import run_lineage

    run(lambda: run_lineage(Path.cwd(), person, generations, detail))


_Scan = Annotated[Path, typer.Argument(metavar="SNÍMEK", help="Soubor se snímkem.")]
_AREA = "x0,y0,x1,y1 jako zlomky šířky a výšky (0..1)"
_BOOK_OR_FILES = "Soubor se snímkem, nebo portál, svazek a rozsah (KROK výchozí {step}, nejvýš {most} snímků)."
_From = Annotated[
    str | None, typer.Option("--from", metavar="ID|SOUBOR", help="Originál, ze kterého snímek je (pro derived_from).")
]


@image_app.command("crop")
def image_crop(
    scan: _Scan,
    key: Annotated[str, typer.Argument(metavar="KLÍČ", help="Jméno souboru bez přípony.")],
    box: Annotated[str | None, typer.Option("--box", help=f"Oblast zápisu: {_AREA}; bez ní celá stránka.")] = None,
    contrast: Annotated[
        bool, typer.Option("--contrast", help="Vybledlý zápis: šedá škála, papír vybělit a písmo ztmavit.")
    ] = False,
    original: _From = None,
) -> None:
    """Výřez zápisu: zdroje/KLÍČ.jpg (plné rozlišení) a vyrezy/KLÍČ.jpg (nejvýš 1800 px pro web).

    Vyřezávej velkoryse: celý zápis včetně hlavičky sloupců, okrajových poznámek a podpisů."""
    from rodokmen.commands.image import run_crop

    run(lambda: run_crop(Path.cwd(), scan, key, box, contrast, original))


@image_app.command("frame")
def image_frame(
    scan: _Scan,
    box: Annotated[str, typer.Option("--box", help=f"Čtené místo: {_AREA}.")],
    original: _From = None,
) -> None:
    """Kontrolní obrázek s červeným rámečkem v pracovni/; vždy si ho prohlédni, jestli obepíná celý zápis."""
    from rodokmen.commands.image import run_frame

    run(lambda: run_frame(Path.cwd(), scan, box, original))


@image_app.command("verify")
def image_verify(
    cut: Annotated[Path, typer.Argument(metavar="VÝŘEZ", help="Výřez zápisu.")],
    vertical: Annotated[bool, typer.Option("--vertical", help="Horní a dolní polovina místo levé a pravé.")] = False,
) -> None:
    """Dvě poloviny výřezu do pracovni/overeni/ pro nezávislé ověření čtení."""
    from rodokmen.commands.image import run_verify

    run(lambda: run_verify(Path.cwd(), cut, vertical=vertical))


@image_app.command("book-map")
def image_book_map(
    scans: Annotated[
        list[str],
        typer.Argument(metavar="SNÍMKY... | PORTÁL SVAZEK OD DO [KROK]", help=_BOOK_OR_FILES.format(step=10, most=60)),
    ],
    out: Annotated[Path, typer.Option("--out", help="Výsledný obrázek.")],
    columns: Annotated[
        int, typer.Option("--columns", help="1 = pod sebou (mapa knihy, po 15), víc = vedle sebe (sloupec se jmény).")
    ] = 1,
    box: Annotated[
        str | None, typer.Option("--box", help=f"Část každého snímku: {_AREA}; bez ní horních 15 %.")
    ] = None,
    level: Annotated[
        int, typer.Option("--level", help="Jen u svazku z archivu: zmenšení, menší číslo = drobné písmo.")
    ] = 2,
) -> None:
    """Mapa knihy z několika snímků: v záhlaví ukáže ves a rok, takže je vidět pořadí oddílů.

    Snímky jsou soubory na disku (číslo se bere ze jména), nebo je stáhne ze svazku v archivu, přes brzdu a
    mezipaměť, každý KROK-tý od OD do DO.
    """
    from rodokmen.commands.image import run_book_map
    from rodokmen.commands.image_fetch import map_range, names_a_book, run_book_map_of_book

    if names_a_book(scans):
        run(lambda: run_book_map_of_book(Path.cwd(), map_range(scans), out, columns=columns, box=box, level=level))
    else:
        run(lambda: run_book_map([Path(scan) for scan in scans], out, columns=columns, box=box))


@image_app.command("columns")
def image_columns(
    scans: Annotated[
        list[str],
        typer.Argument(metavar="SNÍMEK | PORTÁL SVAZEK OD DO [KROK]", help=_BOOK_OR_FILES.format(step=1, most=4)),
    ],
    columns: Annotated[
        str, typer.Option("--columns", help="Počet stejných svislých pruhů 2–12, nebo hranice „0.3,0.55,0.8“.")
    ],
    box: Annotated[str | None, typer.Option("--box", help=f"Nejdřív vyříznout, např. jednu stranu: {_AREA}.")] = None,
) -> None:
    """Rejstřík po sloupcích v plném rozlišení do pracovni/sloupce/; dlouhé pruhy rozdělí na díly s překryvem.

    Snímek je soubor na disku, nebo je stáhne ze svazku v archivu přes brzdu a mezipaměť (nejvýš 4).
    """
    from rodokmen.commands.image import run_columns
    from rodokmen.commands.image_fetch import column_range, names_a_book, run_columns_of_book

    def cut() -> Output:
        if names_a_book(scans):
            return run_columns_of_book(Path.cwd(), column_range(scans), columns, box)
        if len(scans) > 1:
            raise RodokmenError(
                "usage", "Sloupce berou jeden snímek, nebo PORTÁL SVAZEK OD DO.", "rodokmen image columns --help"
            )
        return run_columns(Path.cwd(), Path(scans[0]), columns, box)

    run(cut)


@image_app.command("folio")
def image_folio(
    items: Annotated[list[str], typer.Argument(metavar="PÁRY... CÍLE...", help="snímek=folio a hledaná folia.")],
    pagina: Annotated[bool, typer.Option("--pagina", help="Čísla jsou stránky (paginace), ne folia.")] = False,
    source: Annotated[
        str | None, typer.Option("--source", metavar="ZD", help="Dvojice vezmi ze zápisů, které z knihy už máme.")
    ] = None,
    kind: Annotated[RecordKind | None, typer.Option("--kind", help="Se --source: jen tenhle oddíl knihy.")] = None,
) -> None:
    """Odhad čísla snímku pro folio nebo stranu z dvojic, které jsi už v knize viděl.

    Folio: 12 nebo 12r = líc listu 12, 12v = rub. Příklad: rodokmen image folio 14=5r 31=13v 52=24r 9v 20r.
    Otevři 2–3 snímky v různých částech knihy; dvojice z oddílů s vlastním číslováním nemíchej.
    Z knihy, kterou už známe: rodokmen image folio 200 --source zd-0042 --kind marriage."""
    from rodokmen.commands.image import run_folio

    run(lambda: run_folio(items, pagina, source=source, kind=kind))


@image_app.command("overview")
def image_overview(
    scan: _Scan,
    out: Annotated[Path | None, typer.Option("--out", help="Kam uložit; bez něj do pracovni/.")] = None,
) -> None:
    """Zmenšený náhled celé stránky (asi 1,5 tisíce tokenů) pro orientaci před výřezem."""
    from rodokmen.commands.image import run_overview

    run(lambda: run_overview(Path.cwd(), scan, out))


register_place(app, run)
register_record(app, run)
register_report(app, run)
register_surname(app, run)
register_web(app, run)


@media_app.command("add")
def media_add(
    path: Annotated[Path, typer.Argument(metavar="CESTA", help="Soubor uvnitř projektu.")],
    kind: Annotated[MediaKind, typer.Option("--kind", help="Druh souboru.")],
    found: Annotated[str | None, typer.Option("--found", help="Co se v souboru našlo.")] = None,
    derived_from: Annotated[str | None, typer.Option("--derived-from", help="Z čeho vznikl (so-…).")] = None,
    search: Annotated[
        str | None, typer.Option("--search", help="Ke kterému hledání (hl-…), i skončenému; jinak k běžícímu.")
    ] = None,
    publish: Annotated[bool, typer.Option("--publish", help="Smí na web.")] = False,
    by: Annotated[Author, typer.Option("--by", help="Kdo zapisuje.")] = "claude",
) -> None:
    """Zapíše soubor a přidá ho k hledání."""
    from rodokmen.commands.media import run_media_add

    run(
        lambda: run_media_add(
            Path.cwd(), path, kind, found=found, derived_from=derived_from, publish=publish, search=search, by=by
        )
    )


_TreeSource = Annotated[
    str | None, typer.Option("--source", help="Pramen stromu (zd-…), když už tu je; bez něj vznikne nový.")
]
_TreeTitle = Annotated[str | None, typer.Option("--title", help="Název nového pramene.")]
_TreeAuthor = Annotated[str | None, typer.Option("--author", help="Kdo strom sestavil.")]
_TreeHolder = Annotated[str | None, typer.Option("--held-by", help="Kdo z rodiny strom vede (os-…).")]
_TreeForce = Annotated[
    bool,
    typer.Option(
        "--force", help="Importovat i neúplný nebo jiný soubor; jen když si jsi jistý, že je to tentýž strom."
    ),
]


@import_app.command("gedcom")
def import_gedcom(
    file: Annotated[Path, typer.Argument(metavar="SOUBOR", help="Soubor .ged uvnitř projektu.")],
    source: _TreeSource = None,
    title: _TreeTitle = None,
    author: _TreeAuthor = None,
    held_by: _TreeHolder = None,
    media: Annotated[Path | None, typer.Option("--media", help="Složka se soubory stromu uvnitř projektu.")] = None,
    force: _TreeForce = False,
) -> None:
    """Importuje strom GEDCOM (5.5.1 i 7): zápisy a persony, žádné osoby ani fakta; o žijících jen jméno a rok."""
    from rodokmen.commands.import_tree import run_import_gedcom

    run(
        lambda: run_import_gedcom(
            Path.cwd(), file, source=source, title=title, author=author, held_by=held_by, media=media, force=force
        )
    )


@import_app.command("ftb")
def import_ftb(
    file: Annotated[Path, typer.Argument(metavar="ZÁLOHA.ftb", help="Záloha z rozbaleného ZIPu, uvnitř projektu.")],
    source: _TreeSource = None,
    title: _TreeTitle = None,
    author: _TreeAuthor = None,
    held_by: _TreeHolder = None,
    photos: Annotated[Path | None, typer.Option("--photos", help="Složka Photos/ zálohy uvnitř projektu.")] = None,
    force: _TreeForce = False,
) -> None:
    """Importuje zálohu Family Tree Builderu stejně jako GEDCOM; do téhož pramene jde i GEDCOM z FTB."""
    from rodokmen.commands.import_tree import run_import_ftb

    run(
        lambda: run_import_ftb(
            Path.cwd(), file, source=source, title=title, author=author, held_by=held_by, photos=photos, force=force
        )
    )


USAGE_HINT = "rodokmen <příkaz> --help; přepínač --text patří před příkaz (rodokmen --text <příkaz>)"


def main(argv: list[str] | None = None) -> None:
    """Entry point: usage errors are JSON on stdout too (exit 2), like every other expected error."""
    try:
        result = app(args=argv, standalone_mode=False)
    except NoArgsIsHelpError as err:
        print(err.ctx.get_help() if err.ctx else USAGE_HINT)
        sys.exit(0)
    except UsageError as err:
        emit(ErrorPayload(error="usage", message=err.format_message(), hint=USAGE_HINT), text=_state["text"])
        sys.exit(2)
    except typer.Exit as err:
        sys.exit(err.exit_code)
    sys.exit(result if isinstance(result, int) else 0)
