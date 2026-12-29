"""The `import` and `export` groups of the CLI; what a command runs is imported only when it runs."""

from pathlib import Path
from typing import Annotated

import typer

from rodokmen.cli_run import run

import_app = typer.Typer(
    no_args_is_help=True, help="Import rodokmenu z jiného programu jako pramene (vodítko, ne doklad)."
)
export_app = typer.Typer(no_args_is_help=True, help="Export pro jiné programy a služby.")


@export_app.command("gedcom")
def export_gedcom(
    target: Annotated[
        str,
        typer.Option(
            "--target",
            help="generic: ZIP s rodokmen.ged a obrázky v media/. ftb: složka pro Family Tree Builder "
            "(jediná cesta na MyHeritage i s obrázky).",
        ),
    ] = "generic",
    version: Annotated[str, typer.Option("--version", help="Verze GEDCOM: 5.5.1, nebo 7.")] = "5.5.1",
    living: Annotated[
        bool, typer.Option("--living", help="I údaje žijících a nedávno zemřelých (jen na výslovné přání).")
    ] = False,
    with_restricted: Annotated[
        bool,
        typer.Option("--with-restricted", help="I fakty označené jako důvěrné nebo soukromé (jen na výslovné přání)."),
    ] = False,
    root: Annotated[str | None, typer.Option("--root", help="Jen tato osoba (os-…) a její předci.")] = None,
    house_in_place: Annotated[
        bool, typer.Option("--house-in-place", help="Číslo popisné i do místa události (pro MyHeritage).")
    ] = False,
    no_media: Annotated[bool, typer.Option("--no-media", help="Bez obrázků, jen soubor .ged.")] = False,
    with_scans: Annotated[
        bool,
        typer.Option("--with-scans", help="I snímky celých stránek; jinak jen výřezy zápisů, fotky a dokumenty."),
    ] = False,
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            help="Soubor .zip (s obrázky) nebo .ged (jen text s odkazy na obrázky), u --target ftb složka. "
            "Jinak pracovni/rodokmen.zip, s --no-media pracovni/rodokmen.ged, pro ftb pracovni/rodokmen/; "
            "s --diff se místo rodokmen jmenuje rozdil.",
        ),
    ] = None,
    diff: Annotated[
        str | None,
        typer.Option(
            "--diff",
            help="Jen to, co importovaný strom (zd-…) nemá: nové osoby a kotvy, ke kterým se připojí. Dvojice ke "
            "spojení a postup jsou vedle v rozdil_zmeny.md (podle jména souboru).",
        ),
    ] = None,
    with_changed: Annotated[
        bool,
        typer.Option("--with-changed", help="S --diff i osoby ze stromu, u kterých máme něco nového."),
    ] = False,
    changed_since: Annotated[
        str | None,
        typer.Option(
            "--changed-since",
            metavar="RRRR-MM-DD",
            help="S --diff počítá za nové, co je od tohoto dne. Jinak u stromu s jedinou importovanou verzí všechno "
            "doložené mimo něj, pak co je novější než import poslední verze.",
        ),
    ] = None,
    overwrite: Annotated[
        bool,
        typer.Option(
            "--overwrite",
            help="Přepíše předchozí export; ve složce jen rodokmen.ged a media/, složku s jinými soubory nikdy.",
        ),
    ] = False,
) -> None:
    """Vyveze rodokmen do GEDCOM i s obrázky; o žijících a nedávno zemřelých jen „Žijící osoba“ / „Chráněná osoba“."""
    from rodokmen import clock
    from rodokmen.commands.export_gedcom import run_export_gedcom

    run(
        lambda: run_export_gedcom(
            Path.cwd(),
            target=target,
            today=clock.now().date(),
            version=version,
            living=living,
            restricted=with_restricted,
            root=root,
            house_in_place=house_in_place,
            with_media=not no_media,
            with_scans=with_scans,
            out=out,
            overwrite=overwrite,
            diff=diff,
            with_changed=with_changed,
            changed_since=changed_since,
        )
    )


_TreeSource = Annotated[
    str | None, typer.Option("--source", help="Pramen stromu (zd-…), když už tu je; bez něj vznikne nový.")
]
_TreeTitle = Annotated[str | None, typer.Option("--title", help="Název nového pramene.")]
_TreeAuthor = Annotated[str | None, typer.Option("--author", help="Kdo strom sestavil.")]
_TreeHolder = Annotated[str | None, typer.Option("--held-by", help="Kdo z rodiny strom vede (os-…).")]
_TreeOwn = Annotated[
    str | None,
    typer.Option(
        "--own",
        metavar="JMÉNO",
        help="Vlastní strom do prázdného rodokmenu: založí všechny jeho osoby. Napiš, kdo jsi ve stromu, "
        'třeba "Petr Vrána 1980"; budeš hlavní osoba.',
    ),
]
_TreeForce = Annotated[
    bool,
    typer.Option(
        "--force", help="Importovat i neúplný nebo jiný soubor; jen když si jsi jistý, že je to tentýž strom."
    ),
]


@import_app.command("gedcom")
def import_gedcom(
    file: Annotated[Path, typer.Argument(metavar="SOUBOR", help="Soubor .ged uvnitř projektu.")],
    source: _TreeSource = None,
    title: _TreeTitle = None,
    author: _TreeAuthor = None,
    held_by: _TreeHolder = None,
    own: _TreeOwn = None,
    media: Annotated[Path | None, typer.Option("--media", help="Složka se soubory stromu uvnitř projektu.")] = None,
    force: _TreeForce = False,
) -> None:
    """Importuje strom GEDCOM (5.5.1 i 7): zápisy a persony, o žijících jen jméno a rok. Osoby založí jen --own."""
    from rodokmen.commands.import_tree import run_import_gedcom

    run(
        lambda: run_import_gedcom(
            Path.cwd(),
            file,
            source=source,
            title=title,
            author=author,
            held_by=held_by,
            own=own,
            media=media,
            force=force,
        )
    )


@import_app.command("ftb")
def import_ftb(
    file: Annotated[Path, typer.Argument(metavar="ZÁLOHA.ftb", help="Záloha z rozbaleného ZIPu, uvnitř projektu.")],
    source: _TreeSource = None,
    title: _TreeTitle = None,
    author: _TreeAuthor = None,
    held_by: _TreeHolder = None,
    own: _TreeOwn = None,
    photos: Annotated[Path | None, typer.Option("--photos", help="Složka Photos/ zálohy uvnitř projektu.")] = None,
    force: _TreeForce = False,
) -> None:
    """Importuje zálohu Family Tree Builderu stejně jako GEDCOM; do téhož pramene jde i GEDCOM z FTB."""
    from rodokmen.commands.import_tree import run_import_ftb

    run(
        lambda: run_import_ftb(
            Path.cwd(),
            file,
            source=source,
            title=title,
            author=author,
            held_by=held_by,
            own=own,
            photos=photos,
            force=force,
        )
    )


@import_app.command("skill")
def import_skill(
    folder: Annotated[Path, typer.Argument(metavar="SLOŽKA", help="Složka starého projektu (ta s data/osoby.py).")],
) -> None:
    """Přenese celý projekt původního skillu rodokmen do prázdného rodokmenu; starý jen čte."""
    from rodokmen.commands.import_skill import run_import_skill

    run(lambda: run_import_skill(Path.cwd(), folder))
