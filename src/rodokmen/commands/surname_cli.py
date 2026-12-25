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

    @group.command("similar")
    def similar_command(  # pyright: ignore[reportUnusedFunction]
        surname: Annotated[str | None, typer.Argument(metavar="[PŘÍJMENÍ]", help="Jen k tomuhle (pj-…).")] = None,
        detail: Annotated[bool, typer.Option("--detail", help="Celý seznam.")] = False,
    ) -> None:
        """Příjmení, která mohou být jeden rod psaný dvěma způsoby: podobná, ze stejné obce a doby."""
        from rodokmen.commands.surname import run_similar

        run(lambda: run_similar(Path.cwd(), surname, detail))

    @group.command("merge")
    def merge_command(  # pyright: ignore[reportUnusedFunction]
        keep: Annotated[str, typer.Argument(metavar="PONECHAT", help="Správné příjmení (pj-…).")],
        drop: Annotated[str, typer.Argument(metavar="ODSTRANIT", help="Příjmení, které zanikne (pj-…).")],
    ) -> None:
        """Totéž příjmení dvakrát, nebo založené omylem: zbude jedno a staré ID na něj vede."""
        from rodokmen.commands.merge_two import run_merge
        from rodokmen.write.merge_two import SURNAMES

        run(lambda: run_merge(Path.cwd(), SURNAMES, keep, drop))
