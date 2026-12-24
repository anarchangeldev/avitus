"""The `letter` group of the CLI: apart from `letters`, which is loaded only when a command of the group runs."""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer

from rodokmen.output import Output


def register(app: typer.Typer, run: Callable[[Callable[[], Output]], None]) -> None:
    """Add the `letter` group; `run` is the command runner of the CLI."""
    group = typer.Typer(no_args_is_help=True, help="Korespondence: jen v soukrome/, nikdy v gitu ani na webu.")
    app.add_typer(group, name="letter")

    @group.command("add")
    def add_command(
        who: Annotated[str, typer.Argument(metavar="KDO", help="S kým, stačí jméno nebo příbuzenství.")],
        about: Annotated[str, typer.Argument(metavar="O ČEM", help="O čem zpráva je.")],
        day: Annotated[datetime | None, typer.Option("--day", formats=["%Y-%m-%d"], help="Kdy; jinak dnes.")] = None,
        received: Annotated[bool, typer.Option("--received", help="Zpráva přišla nám; jinak odešla.")] = False,
        waiting: Annotated[str | None, typer.Option("--waiting", help="Na co se čeká.")] = None,
        related: Annotated[
            list[str] | None, typer.Option("--for", help="Čeho se týká (os-…, st-…, ot-…, zr-…); i víckrát.")
        ] = None,
    ) -> None:
        """Zapíše zprávu, která odešla nebo přišla. Nic neposílá."""
        from rodokmen.commands.letters import run_letter_add

        on = day.date() if day else None
        run(
            lambda: run_letter_add(
                Path.cwd(), who, about, day=on, received=received, waiting=waiting, related=related or []
            )
        )

    @group.command("done")
    def done_command(
        number: Annotated[int, typer.Argument(metavar="ČÍSLO", help="Číslo zprávy z `letter list`.")],
        result: Annotated[str, typer.Argument(metavar="VÝSLEDEK", help="Jak to dopadlo.")],
    ) -> None:
        """Na odpověď se už nečeká."""
        from rodokmen.commands.letters import run_letter_done

        run(lambda: run_letter_done(Path.cwd(), number, result))

    @group.command("list")
    def list_command(
        everything: Annotated[bool, typer.Option("--all", help="I vyřízené a ty, u kterých se nečeká.")] = False,
    ) -> None:
        """Na co se čeká, nejdéle čekající první."""
        from rodokmen.commands.letters import run_letter_list

        run(lambda: run_letter_list(Path.cwd(), everything=everything))
