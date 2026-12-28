"""The `brake` group of the CLI; what a command runs is imported only when it runs."""

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from rodokmen.cli_run import cwd_if_any, run
from rodokmen.errors import ErrorPayload, RodokmenError

brake_app = typer.Typer(
    no_args_is_help=True,
    help="Brzda proti zablokování archivem: limity a stopky společné pro celý počítač. "
    "MZA (mza.cz) pouští skripty jen na hledání knih (/actapublica/matrika/hledani), zbytek jen v prohlížeči.",
)


_Site = Annotated[str, typer.Argument(metavar="WEB_NEBO_ADRESA", help="Web nebo adresa stránky na něm.")]


@brake_app.command("status")
def brake_status() -> None:
    """Limity, zastavené weby a kolik stažení ušetřila mezipaměť."""
    from rodokmen.commands.brake import run_brake_status

    run(lambda: run_brake_status(cwd_if_any()))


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

    run(lambda: run_brake_stop(cwd_if_any(), web, reason or []))


@brake_app.command("wait")
def brake_wait(web: _Site) -> None:
    """Před každou stránkou archivu v prohlížeči: počká na volné místo a zapíše dotaz do deníku.

    Archiv čte v prohlížeči jen jedna session: každá stránka jí ho podrží dalších 20 minut, jiná session dostane chybu.
    """
    from rodokmen.commands.brake import run_brake_wait

    run(lambda: run_brake_wait(Path.cwd(), web))


@brake_app.command("release")
def brake_release(web: _Site) -> None:
    """Dočteno v prohlížeči: uvolní archiv jiné session hned, ne až po 20 minutách."""
    from rodokmen.commands.brake import run_brake_release

    run(lambda: run_brake_release(cwd_if_any(), web))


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
def brake_guard(
    browser: Annotated[
        bool, typer.Option("--browser", help="Pro nástroje prohlížeče: před krokem na archivu počká jako brake wait.")
    ] = False,
) -> None:
    """Hook pro Claude Code: zamítne příkaz, který jde na web archivu mimo brzdu, a v prohlížeči před archivem počká."""
    from rodokmen.net import browser_guard, guard

    if browser:
        browser_guard.main()
        return
    guard.main()  # `main` in __main__.py mostly comes here without this module
