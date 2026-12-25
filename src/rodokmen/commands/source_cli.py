"""The `source` group of the CLI: apart from `source`, which is loaded only when a command of the group runs."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from rodokmen.output import Output


def register(app: typer.Typer, run: Callable[[Callable[[], Output]], None]) -> None:
    """Add the `source` group; `run` is the command runner of the CLI."""
    group = typer.Typer(no_args_is_help=True, help="Prameny: matriky, knihy a jiné.")
    app.add_typer(group, name="source")

    @group.callback()
    def source() -> None:  # pyright: ignore[reportUnusedFunction]
        """Prameny: matriky, knihy a jiné."""

    @group.command("merge")
    def merge_command(  # pyright: ignore[reportUnusedFunction]
        keep: Annotated[str, typer.Argument(metavar="PONECHAT", help="Pramen, který zůstane (zd-…).")],
        drop: Annotated[str, typer.Argument(metavar="ODSTRANIT", help="Tatáž kniha, která do něj splyne (zd-…).")],
    ) -> None:
        """Tatáž kniha dvakrát: zbude jeden pramen se zápisy a pokrytím obou; co se liší, vypíše."""
        from rodokmen.commands.merge_two import run_merge
        from rodokmen.write.merge_two import SOURCES

        run(lambda: run_merge(Path.cwd(), SOURCES, keep, drop))
