"""The `image` and `media` groups of the CLI; what a command runs is imported only when it runs."""

from pathlib import Path
from typing import Annotated

import typer

from rodokmen.cli_run import Author, run
from rodokmen.errors import RodokmenError
from rodokmen.model.enums import MediaKind, RecordKind
from rodokmen.output import Output

image_app = typer.Typer(no_args_is_help=True, help="Výřezy a pomůcky pro čtení stažených snímků (bez sítě).")
media_app = typer.Typer(no_args_is_help=True, help="Soubory projektu (snímky, výřezy, dokumenty).")


_Scan = Annotated[Path, typer.Argument(metavar="SNÍMEK", help="Soubor se snímkem.")]
_AREA = "x0,y0,x1,y1 jako zlomky šířky a výšky (0..1)"
_BOOK_OR_FILES = "Soubor se snímkem, nebo portál, svazek a rozsah (KROK výchozí {step}, nejvýš {most} snímků)."
_From = Annotated[
    str | None, typer.Option("--from", metavar="ID|SOUBOR", help="Originál, ze kterého snímek je (pro derived_from).")
]


@image_app.command("crop")
def image_crop(
    scan: _Scan,
    key: Annotated[str, typer.Argument(metavar="KLÍČ", help="Jméno souboru bez přípony.")],
    box: Annotated[str | None, typer.Option("--box", help=f"Oblast zápisu: {_AREA}; bez ní celá stránka.")] = None,
    contrast: Annotated[
        bool, typer.Option("--contrast", help="Vybledlý zápis: šedá škála, papír vybělit a písmo ztmavit.")
    ] = False,
    original: _From = None,
) -> None:
    """Výřez zápisu: zdroje/KLÍČ.jpg (plné rozlišení) a vyrezy/KLÍČ.jpg (nejvýš 1800 px pro web).

    Vyřezávej velkoryse: celý zápis včetně hlavičky sloupců, okrajových poznámek a podpisů."""
    from rodokmen.commands.image import run_crop

    run(lambda: run_crop(Path.cwd(), scan, key, box, contrast, original))


@image_app.command("frame")
def image_frame(
    scan: _Scan,
    box: Annotated[str, typer.Option("--box", help=f"Čtené místo: {_AREA}.")],
    original: _From = None,
) -> None:
    """Kontrolní obrázek s červeným rámečkem v pracovni/; vždy si ho prohlédni, jestli obepíná celý zápis."""
    from rodokmen.commands.image import run_frame

    run(lambda: run_frame(Path.cwd(), scan, box, original))


@image_app.command("verify")
def image_verify(
    cut: Annotated[Path, typer.Argument(metavar="VÝŘEZ", help="Výřez zápisu.")],
    vertical: Annotated[bool, typer.Option("--vertical", help="Horní a dolní polovina místo levé a pravé.")] = False,
) -> None:
    """Dvě poloviny výřezu do pracovni/overeni/ pro nezávislé ověření čtení."""
    from rodokmen.commands.image import run_verify

    run(lambda: run_verify(Path.cwd(), cut, vertical=vertical))


@image_app.command("book-map")
def image_book_map(
    scans: Annotated[
        list[str],
        typer.Argument(metavar="SNÍMKY... | PORTÁL SVAZEK OD DO [KROK]", help=_BOOK_OR_FILES.format(step=10, most=60)),
    ],
    out: Annotated[Path, typer.Option("--out", help="Výsledný obrázek.")],
    columns: Annotated[
        int, typer.Option("--columns", help="1 = pod sebou (mapa knihy, po 15), víc = vedle sebe (sloupec se jmény).")
    ] = 1,
    box: Annotated[
        str | None, typer.Option("--box", help=f"Část každého snímku: {_AREA}; bez ní horních 15 %.")
    ] = None,
    level: Annotated[
        int, typer.Option("--level", help="Jen u svazku z archivu: zmenšení, menší číslo = drobné písmo.")
    ] = 2,
) -> None:
    """Mapa knihy z několika snímků: v záhlaví ukáže ves a rok, takže je vidět pořadí oddílů.

    Snímky jsou soubory na disku (číslo se bere ze jména), nebo je stáhne ze svazku v archivu, přes brzdu a
    mezipaměť, každý KROK-tý od OD do DO.
    """
    from rodokmen.commands.image import run_book_map
    from rodokmen.commands.image_fetch import map_range, names_a_book, run_book_map_of_book

    if names_a_book(scans):
        run(lambda: run_book_map_of_book(Path.cwd(), map_range(scans), out, columns=columns, box=box, level=level))
    else:
        run(lambda: run_book_map([Path(scan) for scan in scans], out, columns=columns, box=box))


@image_app.command("columns")
def image_columns(
    scans: Annotated[
        list[str],
        typer.Argument(metavar="SNÍMEK | PORTÁL SVAZEK OD DO [KROK]", help=_BOOK_OR_FILES.format(step=1, most=4)),
    ],
    columns: Annotated[
        str, typer.Option("--columns", help="Počet stejných svislých pruhů 2–12, nebo hranice „0.3,0.55,0.8“.")
    ],
    box: Annotated[str | None, typer.Option("--box", help=f"Nejdřív vyříznout, např. jednu stranu: {_AREA}.")] = None,
) -> None:
    """Rejstřík po sloupcích v plném rozlišení do pracovni/sloupce/; dlouhé pruhy rozdělí na díly s překryvem.

    Snímek je soubor na disku, nebo je stáhne ze svazku v archivu přes brzdu a mezipaměť (nejvýš 4).
    """
    from rodokmen.commands.image import run_columns
    from rodokmen.commands.image_fetch import column_range, names_a_book, run_columns_of_book

    def cut() -> Output:
        if names_a_book(scans):
            return run_columns_of_book(Path.cwd(), column_range(scans), columns, box)
        if len(scans) > 1:
            raise RodokmenError(
                "usage", "Sloupce berou jeden snímek, nebo PORTÁL SVAZEK OD DO.", "rodokmen image columns --help"
            )
        return run_columns(Path.cwd(), Path(scans[0]), columns, box)

    run(cut)


@image_app.command("folio")
def image_folio(
    items: Annotated[list[str], typer.Argument(metavar="PÁRY... CÍLE...", help="snímek=folio a hledaná folia.")],
    pagina: Annotated[bool, typer.Option("--pagina", help="Čísla jsou stránky (paginace), ne folia.")] = False,
    source: Annotated[
        str | None, typer.Option("--source", metavar="ZD", help="Dvojice vezmi ze zápisů, které z knihy už máme.")
    ] = None,
    kind: Annotated[RecordKind | None, typer.Option("--kind", help="Se --source: jen tenhle oddíl knihy.")] = None,
) -> None:
    """Odhad čísla snímku pro folio nebo stranu z dvojic, které jsi už v knize viděl.

    Folio: 12 nebo 12r = líc listu 12, 12v = rub. Příklad: rodokmen image folio 14=5r 31=13v 52=24r 9v 20r.
    Otevři 2–3 snímky v různých částech knihy; dvojice z oddílů s vlastním číslováním nemíchej.
    Z knihy, kterou už známe: rodokmen image folio 200 --source zd-0042 --kind marriage."""
    from rodokmen.commands.image import run_folio

    run(lambda: run_folio(items, pagina, source=source, kind=kind))


@image_app.command("overview")
def image_overview(
    scan: _Scan,
    out: Annotated[Path | None, typer.Option("--out", help="Kam uložit; bez něj do pracovni/.")] = None,
) -> None:
    """Zmenšený náhled celé stránky (asi 1,5 tisíce tokenů) pro orientaci před výřezem."""
    from rodokmen.commands.image import run_overview

    run(lambda: run_overview(Path.cwd(), scan, out))


@media_app.command("add")
def media_add(
    path: Annotated[Path, typer.Argument(metavar="CESTA", help="Soubor uvnitř projektu.")],
    kind: Annotated[MediaKind, typer.Option("--kind", help="Druh souboru.")],
    found: Annotated[str | None, typer.Option("--found", help="Co se v souboru našlo.")] = None,
    derived_from: Annotated[str | None, typer.Option("--derived-from", help="Z čeho vznikl (so-…).")] = None,
    search: Annotated[
        str | None, typer.Option("--search", help="Ke kterému hledání (hl-…), i skončenému; jinak k běžícímu.")
    ] = None,
    publish: Annotated[bool, typer.Option("--publish", help="Smí na web.")] = False,
    origin: Annotated[str | None, typer.Option("--origin", help="Odkaz na snímek v archivu (https://…).")] = None,
    disk_only: Annotated[
        bool,
        typer.Option("--disk-only", help="Celý snímek, který nepůjde do gitu: nepočítá se do limitu, chce --origin."),
    ] = False,
    by: Annotated[Author, typer.Option("--by", help="Kdo zapisuje.")] = "claude",
) -> None:
    """Zapíše soubor a přidá ho k hledání."""
    from rodokmen.commands.media import run_media_add

    run(
        lambda: run_media_add(
            Path.cwd(),
            path,
            kind,
            found=found,
            derived_from=derived_from,
            publish=publish,
            search=search,
            origin=origin,
            disk_only=disk_only,
            by=by,
        )
    )


@media_app.command("add-listed")
def media_add_listed(
    readmes: Annotated[list[Path], typer.Argument(metavar="README…", help="README s oddílem „Čeká na registraci“.")],
    write: Annotated[
        bool, typer.Option("--write", help="Opravdu zapsat; bez něj jen ukáže, co by se zapsalo.")
    ] = False,
    by: Annotated[Author, typer.Option("--by", help="Kdo zapisuje.")] = "claude",
) -> None:
    """Zapíše naráz snímky ze seznamů „Čeká na registraci“ jako soubory, které jsou jen na disku.

    Řádek seznamu: `- Kniha, odkaz: vzory jmen v obrácených apostrofech`, nebo `- **Kniha** (ID): čísla snímků`
    pod adresou s ID a SNÍMEK. K hledání je nepřidává."""
    from rodokmen.commands.media import run_media_add_listed

    run(lambda: run_media_add_listed(Path.cwd(), readmes, write=write, by=by))
