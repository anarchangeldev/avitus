"""The `search` group of the CLI; what a command runs is imported only when it runs."""

from pathlib import Path
from typing import Annotated

import typer

from rodokmen.cli_run import Author, run
from rodokmen.model.enums import RecordKind, SearchResult, Thoroughness

search_app = typer.Typer(no_args_is_help=True, help="Hledání: začátek, pokrytí, konec a co už se prošlo.")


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
