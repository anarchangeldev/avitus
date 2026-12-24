"""The `report` command of the CLI: apart from `report`, which is loaded only when it runs."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from rodokmen.output import Output


def register(app: typer.Typer, run: Callable[[Callable[[], Output]], None]) -> None:
    """Add the `report` command; `run` is the command runner of the CLI."""

    @app.command("report")
    def report_command(  # pyright: ignore[reportUnusedFunction]
        about: Annotated[str, typer.Argument(metavar="OSOBA|HLEDÁNÍ", help="os-… nebo hl-…")],
        branch: Annotated[bool, typer.Option("--branch", help="I všichni známí předci té osoby.")] = False,
        out: Annotated[Path | None, typer.Option("--out", help="Soubor .md nebo .html; jinak na výstup.")] = None,
        living: Annotated[bool, typer.Option("--living", help="I údaje lidí, kteří mohou žít.")] = False,
        overwrite: Annotated[bool, typer.Option("--overwrite", help="Přepsat existující soubor.")] = False,
    ) -> None:
        """Zpráva o výzkumu: zadání, co je zjištěné a z čeho, proč, co se prošlo i bez výsledku a co zbývá."""
        from rodokmen.commands.report import run_report

        run(lambda: run_report(Path.cwd(), about, branch=branch, living=living, out=out, overwrite=overwrite))
