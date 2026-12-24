"""rodokmen web: the family website – its data and findings, the build, a preview here, the deployment and what the
family wrote back (plan 6, tasks 18–20). Slow to load, so what they do is imported only when one of them is run."""

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Literal

import typer

from rodokmen.output import Output

_Detail = Annotated[bool, typer.Option("--detail", help="Všechny nálezy, ne jen první.")]


def register(app: typer.Typer, run: Callable[[Callable[[], Output]], None]) -> None:
    """Add the `web` group; `run` is the command runner of the CLI."""
    group = typer.Typer(no_args_is_help=True, help="Rodinný web: kontrola, sestavení, náhled, nasazení a příspěvky.")
    app.add_typer(group, name="web")

    @group.command("data")
    def data_command(detail: _Detail = False) -> None:
        """Složí data webu a vypíše, co brání vydání (kód 3). Nepotřebuje Node."""
        from rodokmen.commands.web_run import run_web_data

        run(lambda: run_web_data(Path.cwd(), detail=detail))

    @group.command("build")
    def build_command(detail: _Detail = False) -> None:
        """Sestaví obě vydání a zkontroluje je; s nálezem (kód 3) žádné vydání nevznikne."""
        from rodokmen.commands.web_run import run_web_build

        run(lambda: run_web_build(Path.cwd(), detail=detail))

    @group.command("preview")
    def preview_command(
        level: Annotated[Literal["prehled", "vse"], typer.Option("--level", help="Co vidí účet.")],
        release: Annotated[
            Path | None, typer.Argument(metavar="[VYDÁNÍ]", help="Složka hotového vydání; jinak poslední sestavené.")
        ] = None,
        person: Annotated[str | None, typer.Option("--as", metavar="OS", help="Žijící osoba, která se dívá.")] = None,
        port: Annotated[
            int | None, typer.Option("--port", min=0, max=65535, help="Port na tomhle počítači, jinak 4322.")
        ] = None,
        admin: Annotated[bool, typer.Option("--admin", help="Dívá se správce.")] = False,
        confidential: Annotated[
            bool, typer.Option("--confidential", help="Dívá se někdo s právem „Důvěrné“ (jen s --level vse).")
        ] = False,
        service: Annotated[
            bool, typer.Option("--service/--no-service", help="Napodobit přihlašovací službu, nebo ať neodpovídá.")
        ] = True,
    ) -> None:
        """Ukáže sestavený web jen na tomhle počítači, dokud ho neukončíš Ctrl+C."""
        from rodokmen.commands.web_run import open_preview
        from rodokmen.site.model import Edition

        waiting: list[Callable[[], None]] = []

        def start() -> Output:
            shown, wait = open_preview(
                Path.cwd(), Edition(level), person, port, folder=release, admin=admin, service=service,
                confidential=confidential,
            )  # fmt: skip
            waiting.append(wait)
            return shown

        run(start)
        sys.stdout.flush()
        for wait in waiting:
            wait()

    @group.command("deploy")
    def deploy_command(
        dry_run: Annotated[bool, typer.Option("--dry-run", help="Jen sestavit a říct, co by se nahrálo.")] = False,
        detail: _Detail = False,
    ) -> None:
        """Sestaví web, nahraje ho na server, přepne a ověří, že je bez přihlášení zavřený."""
        from rodokmen.commands.web_run import run_web_deploy
        from rodokmen.site.server import Commands

        run(lambda: run_web_deploy(Path.cwd(), Commands(), dry_run=dry_run, detail=detail))

    @group.command("allow")
    def allow_command(
        items: Annotated[list[str], typer.Argument(metavar="ID…", help="Věci, které vypsal web data.")],
    ) -> None:
        """Uvolní na web údaje člověka, který od posledního vydání zemřel. Rozhoduje uživatel, u každého zvlášť."""
        from rodokmen.commands.web_run import run_web_allow

        run(lambda: run_web_allow(Path.cwd(), items))

    @group.command("contributions")
    def contributions_command(
        folder: Annotated[
            Path | None, typer.Option("--folder", help="Stažené příspěvky; jinak soukrome/prispevky.")
        ] = None,
    ) -> None:
        """Zapíše do databáze stažené příspěvky rodiny; co v ní už je, přeskočí."""
        from rodokmen.commands.web_run import run_web_contributions

        run(lambda: run_web_contributions(Path.cwd(), folder))
