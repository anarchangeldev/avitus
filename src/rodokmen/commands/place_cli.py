"""The `place` group of the CLI: apart from `place`, which is loaded only when a command of the group runs."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from rodokmen.output import Output


def register(app: typer.Typer, run: Callable[[Callable[[], Output]], None]) -> None:
    """Add the `place` group; `run` is the command runner of the CLI."""
    group = typer.Typer(no_args_is_help=True, help="Místa rodokmenu.")
    app.add_typer(group, name="place")

    @group.command("geocode")
    def geocode_command(
        name: Annotated[str, typer.Argument(metavar="OBEC", help='Název obce, případně "Obec, sousední obec".')],
        near: Annotated[str | None, typer.Option("--near", help="Měřit vzdálenost od tohoto místa (mi-…).")] = None,
        place: Annotated[str | None, typer.Option("--place", help="Místo projektu, kterému souřadnice patří.")] = None,
    ) -> None:
        """Souřadnice obce z OpenStreetMap jako koncept pro zápis; do dat nic nezapisuje."""
        from rodokmen.commands.place import run_place_geocode

        run(lambda: run_place_geocode(Path.cwd(), name, near=near, place=place))
