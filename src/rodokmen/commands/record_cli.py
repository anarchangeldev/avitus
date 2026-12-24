"""The `record` group of the CLI: apart from `record`, which is loaded only when a command of the group runs."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from rodokmen.output import Output


def register(app: typer.Typer, run: Callable[[Callable[[], Output]], None]) -> None:
    """Add the `record` group; `run` is the command runner of the CLI."""
    group = typer.Typer(no_args_is_help=True, help="Zápisy v matrikách a jiných pramenech.")
    app.add_typer(group, name="record")

    @group.callback()
    def record() -> None:  # pyright: ignore[reportUnusedFunction]
        """Zápisy v matrikách a jiných pramenech."""

    @group.command("merge")
    def merge_command(  # pyright: ignore[reportUnusedFunction]
        keep: Annotated[str, typer.Argument(metavar="PONECHAT", help="Zápis, který zůstane (ci-…).")],
        drop: Annotated[str, typer.Argument(metavar="ODSTRANIT", help="Týž zápis, který do něj splyne (ci-…).")],
    ) -> None:
        """Spojí dva záznamy téhož zápisu i s personami, doklady a snímky; co se liší, vypíše."""
        from rodokmen.commands.record import run_record_merge

        run(lambda: run_record_merge(Path.cwd(), keep, drop))

    @group.command("ask")
    def ask_command(  # pyright: ignore[reportUnusedFunction]
        record: Annotated[str, typer.Argument(metavar="ZÁPIS", help="Zápis, který nejde přečíst (ci-…).")],
        language: Annotated[str | None, typer.Option("--language", help="Jazyk zápisu, třeba němčina.")] = None,
    ) -> None:
        """Připraví text žádosti o přečtení na genealogické fórum. Nic neposílá."""
        from rodokmen.commands.record import run_record_ask

        run(lambda: run_record_ask(Path.cwd(), record, language))
