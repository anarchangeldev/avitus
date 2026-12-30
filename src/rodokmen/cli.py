"""Command line entry point. Commands return Output; run_command turns errors into JSON.

A command imports what it runs inside its function, so that no command pays for the others (test_cli_imports)."""

import sys
from pathlib import Path
from typing import Annotated

import typer
from typer._click.exceptions import NoArgsIsHelpError, UsageError  # typer 0.29 vendors click

import rodokmen
from rodokmen.cli_run import Author, run, state
from rodokmen.commands.archive_cli import archive_app, cache_app, reading_app, watch_app
from rodokmen.commands.brake_cli import brake_app
from rodokmen.commands.image_cli import image_app, media_app
from rodokmen.commands.letters_cli import register as register_letter
from rodokmen.commands.place_cli import register as register_place
from rodokmen.commands.record_cli import register as register_record
from rodokmen.commands.report_cli import register as register_report
from rodokmen.commands.search_cli import search_app
from rodokmen.commands.source_cli import register as register_source
from rodokmen.commands.surname_cli import register as register_surname
from rodokmen.commands.tree_cli import export_app, import_app
from rodokmen.commands.web import register as register_web
from rodokmen.defaults import DEFAULT_MARGIN
from rodokmen.errors import ErrorPayload, RodokmenError
from rodokmen.model.enums import Certainty, IdentificationState
from rodokmen.output import Output, emit

app = typer.Typer(no_args_is_help=True, add_completion=False)
hooks_app = typer.Typer(no_args_is_help=True, help="Git hooky projektu.")
app.add_typer(hooks_app, name="hooks")
skill_app = typer.Typer(no_args_is_help=True, help="Skill pro Clauda, který je součástí aplikace.")
app.add_typer(skill_app, name="skill")
app.add_typer(import_app, name="import")
app.add_typer(export_app, name="export")
persona_app = typer.Typer(no_args_is_help=True, help="Persony: lidé, jak je jmenují zápisy.")
app.add_typer(persona_app, name="persona")
fact_app = typer.Typer(no_args_is_help=True, help="Tvrzení o osobách.")
app.add_typer(fact_app, name="fact")
person_app = typer.Typer(no_args_is_help=True, help="Osoby rodokmenu.")
app.add_typer(person_app, name="person")
app.add_typer(brake_app, name="brake")
app.add_typer(cache_app, name="cache")
app.add_typer(archive_app, name="archive")
app.add_typer(reading_app, name="reading")
app.add_typer(watch_app, name="watch")
app.add_typer(search_app, name="search")
app.add_typer(image_app, name="image")
app.add_typer(media_app, name="media")


def _show_version(asked: bool) -> None:
    if asked:
        print(f"avitus {rodokmen.__version__}")
        raise typer.Exit


@app.callback()
def _options(
    text: Annotated[bool, typer.Option("--text", help="Výstup pro člověka místo JSON.")] = False,
    version: Annotated[
        bool, typer.Option("--version", help="Verze aplikace.", is_eager=True, callback=_show_version)
    ] = False,
) -> None:
    state["text"] = text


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
    take: Annotated[str | None, typer.Option("--take", help="Z nápovědy OSOBA:TIP založí stopu.")] = None,
    detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False,
) -> None:
    """Kde dál: otevřené cesty stop, na řadě a čekající, a co se dá u předků zkusit podle toho, kým byli."""
    from rodokmen.commands.next import run_next, run_take

    if take is not None:
        run(lambda: run_take(Path.cwd(), take))
    else:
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


@app.command("parents")
def parents_command(
    person: Annotated[str, typer.Argument(metavar="OSOBA", help="Dítě, os-….")],
    also: Annotated[list[str] | None, typer.Option("--also", help="Posoudit i osobu bez vazby, os-….")] = None,
) -> None:
    """Možní rodiče vedle sebe: co mluví pro koho, co proti a kde hledat křest. Nic nevybírá ani nezapisuje."""
    from rodokmen.commands.person import run_parents

    run(lambda: run_parents(Path.cwd(), person, also or []))


@app.command("absent")
def absent_command(person: Annotated[str, typer.Argument(metavar="OSOBA", help="os-….")]) -> None:
    """Co se u osoby nenašlo a co to dokazuje: roky přečtené s doklady, jen v rejstříku, orientačně a vůbec."""
    from rodokmen.commands.person import run_absence

    run(lambda: run_absence(Path.cwd(), person))


@app.command("around")
def around_command(
    person: Annotated[str, typer.Argument(metavar="OSOBA", help="os-….")],
    detail: Annotated[bool, typer.Option("--detail", help="I ti, kdo se objevili jen jednou.")] = False,
) -> None:
    """Kdo se kolem osoby vrací: kmotři, svědci a sousedé z jejích domů. Stopa k příbuzným, ne důkaz."""
    from rodokmen.commands.person import run_around

    run(lambda: run_around(Path.cwd(), person, detail))


@app.command("house")
def house_command(
    place: Annotated[str | None, typer.Argument(metavar="[OBEC]", help="Název nebo mi-…; jinak všechny obce.")] = None,
    number: Annotated[str | None, typer.Argument(metavar="[ČÍSLO]", help="Vypíše, kdo v domě byl a kdy.")] = None,
    surname: Annotated[str | None, typer.Option("--surname", help="Jen domy, kde se objevil tenhle rod.")] = None,
    unsure: Annotated[bool, typer.Option("--unsure", help="Jen lidé, u kterých zápis obec neuvádí.")] = False,
    detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False,
) -> None:
    """Domy v zápisech: kdo se pod stejným číslem objevil a kdy. Stopa k příbuzným, ne důkaz."""
    from rodokmen.commands.ideas import run_houses

    run(lambda: run_houses(Path.cwd(), place, number, surname=surname, unsure=unsure, detail=detail))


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


@person_app.command("show")
def person_show(
    id: Annotated[str, typer.Argument(metavar="ID", help="ID osoby (os-0001).")],
    detail: Annotated[bool, typer.Option("--detail", help="Celé seznamy.")] = False,
) -> None:
    """Karta osoby: jména, fakta, rozpory, rodina, persony, stopy, poznámky a úvahy."""
    from rodokmen.commands.person import run_person_show

    run(lambda: run_person_show(Path.cwd(), id, detail))


@person_app.command("merge")
def person_merge(
    keep: Annotated[str, typer.Argument(metavar="PONECHAT", help="Osoba, která zůstane (os-…).")],
    drop: Annotated[str, typer.Argument(metavar="ODSTRANIT", help="Týž člověk, který do ní splyne (os-…).")],
) -> None:
    """Spojí dvě osoby, když jde o jednoho člověka; co jeden člověk být nemůže, odmítne."""
    from rodokmen.commands.person_merge import run_person_merge

    run(lambda: run_person_merge(Path.cwd(), keep, drop))


@person_app.command("split")
def person_split(
    person: Annotated[str, typer.Argument(metavar="OSOBA", help="Osoba, ve které jsou dva lidé (os-…).")],
    entries: Annotated[
        list[str], typer.Argument(metavar="ZÁPISY...", help="Co patří tomu druhému: persony vy-… nebo zápisy ci-….")
    ],
    reason: Annotated[str, typer.Option("--reason", help="Proč to jsou dva lidé.")],
    by: Annotated[Author, typer.Option("--by", help="Kdo zapisuje.")] = "claude",
) -> None:
    """Rozdělí osobu na dvě; tvrzení a příbuzní jdou za svými doklady."""
    from rodokmen.commands.person_split import run_person_split

    run(lambda: run_person_split(Path.cwd(), person, entries, reason, by))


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
    id: Annotated[str, typer.Argument(metavar="ID", help="Upravovaná entita, nebo text webu: intro, footer.")],
    source: Annotated[str, typer.Argument(metavar="[SOUBOR|-]", help="Vstup JSON; bez souboru stdin.")] = "-",
    by: Annotated[Author, typer.Option("--by", help="Kdo zapisuje (autor entity zůstává).")] = "claude",
) -> None:
    """Upraví existující entitu podle JSON: set (pole: hodnota), append (pole: hodnoty), unset (seznam polí),
    replace (kus textu: old a new), change_items (jedna položka seznamu) a expect_changed (odmítne, když se entita
    mezitím změnila)."""
    from rodokmen.commands.edit import read_input, run_edit

    run(lambda: run_edit(Path.cwd(), id, read_input(source), by))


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


register_letter(app, run)
register_place(app, run)
register_record(app, run)
register_source(app, run)
register_report(app, run)
register_surname(app, run)
register_web(app, run)


USAGE_HINT = "rodokmen <příkaz> --help; přepínač --text patří před příkaz (rodokmen --text <příkaz>)"


def main(argv: list[str] | None = None) -> None:
    """Entry point: usage errors are JSON on stdout too (exit 2), like every other expected error."""
    try:
        result = app(args=argv, standalone_mode=False)
    except NoArgsIsHelpError as err:
        print(err.ctx.get_help() if err.ctx else USAGE_HINT)
        sys.exit(0)
    except UsageError as err:
        emit(ErrorPayload(error="usage", message=err.format_message(), hint=USAGE_HINT), text=state["text"])
        sys.exit(2)
    except typer.Exit as err:
        sys.exit(err.exit_code)
    sys.exit(result if isinstance(result, int) else 0)
