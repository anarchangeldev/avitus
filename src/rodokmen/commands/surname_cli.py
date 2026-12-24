"""The `surname` group of the CLI: apart from `surname`, which is loaded only when a command of the group runs."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from rodokmen.output import Output


def register(app: typer.Typer, run: Callable[[Callable[[], Output]], None]) -> None:
    """Add the `surname` group; `run` is the command runner of the CLI."""
    group = typer.Typer(no_args_is_help=True, help="Registr příjmení.")
    app.add_typer(group, name="surname")

    @group.callback()
    def surname() -> None:  # pyright: ignore[reportUnusedFunction] — one command stays a command of the group
        """Registr příjmení."""

    @group.command("similar")
    def similar_command(  # pyright: ignore[reportUnusedFunction]
        surname: Annotated[str | None, typer.Argument(metavar="[PŘÍJMENÍ]", help="Jen k tomuhle (pj-…).")] = None,
        detail: Annotated[bool, typer.Option("--detail", help="Celý seznam.")] = False,
    ) -> None:
        """Příjmení, která mohou být jeden rod psaný dvěma způsoby: podobná, ze stejné obce a doby."""
        from rodokmen.commands.surname import run_similar

        run(lambda: run_similar(Path.cwd(), surname, detail))
