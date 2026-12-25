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
        name: Annotated[
            str | None, typer.Argument(metavar="[OBEC]", help='Název obce, případně "Obec, sousední obec".')
        ] = None,
        near: Annotated[str | None, typer.Option("--near", help="Měřit vzdálenost od tohoto místa (mi-…).")] = None,
        place: Annotated[str | None, typer.Option("--place", help="Místo projektu, kterému souřadnice patří.")] = None,
        house: Annotated[str | None, typer.Option("--house", help="Číslo popisné domu v obci projektu.")] = None,
        houses: Annotated[bool, typer.Option("--houses", help="Všechny staré domy v datech bez polohy.")] = False,
    ) -> None:
        """Souřadnice obce (OpenStreetMap) nebo domu (RÚIAN) jako koncept pro zápis; do dat nic nezapisuje."""
        from rodokmen.commands.place import run_place_geocode
        from rodokmen.commands.place_houses import run_house_geocode

        if houses or house is not None:
            if houses == (name is not None) or (houses and house is not None) or near or place:
                raise typer.BadParameter("--house patří k obci, --houses stojí samo")
            run(lambda: run_house_geocode(Path.cwd(), name, house))
        elif name is None:
            raise typer.BadParameter("chybí OBEC, nebo --houses")
        else:
            run(lambda: run_place_geocode(Path.cwd(), name, near=near, place=place))

    @group.command("merge")
    def merge_command(  # pyright: ignore[reportUnusedFunction]
        keep: Annotated[str, typer.Argument(metavar="PONECHAT", help="Místo, které zůstane (mi-…).")],
        drop: Annotated[str, typer.Argument(metavar="ODSTRANIT", help="Totéž místo, které do něj splyne (mi-…).")],
    ) -> None:
        """Totéž místo dvakrát: zbude jedno se jmény a odkazy obou; co se liší, vypíše."""
        from rodokmen.commands.merge_two import run_merge
        from rodokmen.write.merge_two import PLACES

        run(lambda: run_merge(Path.cwd(), PLACES, keep, drop))
