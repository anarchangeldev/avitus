"""The `archive`, `watch`, `reading` and `cache` groups of the CLI; what a command runs is imported only then."""

from pathlib import Path
from typing import Annotated

import typer

from rodokmen.cli_run import Author, cwd_if_any, run
from rodokmen.snippets import snippet_names

cache_app = typer.Typer(no_args_is_help=True, help="Mezipaměť stažených snímků.")
archive_app = typer.Typer(
    no_args_is_help=True,
    help="Portály archivů: hledání svazků, popis, snímky a odkazy. Weby jen pro prohlížeč odmítne s postupem.",
)
reading_app = typer.Typer(no_args_is_help=True, help="Přepisy snímků: co už je přečtené, se nečte znovu.")
watch_app = typer.Typer(no_args_is_help=True, help="Hlídač nově zveřejněných knih: opakuje uložená hledání.")


@cache_app.command("status")
def cache_status() -> None:
    """Kolik mezipaměť zabírá a kolik stažení z archivu ušetřila."""
    from rodokmen.commands.cache import run_cache_status

    run(lambda: run_cache_status(cwd_if_any()))


_Portal = Annotated[
    str, typer.Argument(metavar="PORTÁL", help="Jméno z rodokmen archive list (např. aron), nebo web (mza.cz).")
]
_Volume = Annotated[str, typer.Argument(metavar="ID", help="ID svazku z hledání; u Matriculy celá adresa obrázku.")]
_Search = Annotated[
    str | None,
    typer.Option("--search", help="Ke kterému hledání (hl-…); jinak k RODOKMEN_SEARCH nebo běžícímu této session."),
]
_Found = Annotated[str | None, typer.Option("--found", help="Co na snímku je. Jen se --out do vyzkum/.")]
_Frame = Annotated[int, typer.Argument(metavar="SNÍMEK", help="Číslo snímku.")]


@archive_app.command("list")
def archive_list() -> None:
    """Všechny weby archivů: jak se smějí číst, limity, stopky a postup."""
    from rodokmen.commands.archive import run_archive_list

    run(lambda: run_archive_list(cwd_if_any()))


@archive_app.command("search")
def archive_search(
    portal: _Portal,
    query: Annotated[list[str], typer.Argument(metavar="DOTAZ...", help="Co hledat, např. obec nebo příjmení.")],
    opt: Annotated[list[str] | None, typer.Option("--opt", metavar="K=V", help="Volba portálu, i víckrát.")] = None,
) -> None:
    """Najde svazky. Když complete = false, je seznam neúplný a notes říkají, co chybí."""
    from rodokmen.commands.archive import run_archive_search

    run(lambda: run_archive_search(Path.cwd(), portal, " ".join(query), opt or []))


@watch_app.command("add")
def watch_add(
    portal: _Portal,
    query: Annotated[list[str], typer.Argument(metavar="DOTAZ...", help="Stejný dotaz jako u archive search.")],
    related: Annotated[
        list[str] | None, typer.Option("--for", metavar="ID", help="Co na knihu čeká (zr-…, st-…, os-…), i víckrát.")
    ] = None,
) -> None:
    """Začne hlídat hledání: uloží, které svazky archiv nabízí teď."""
    from rodokmen.commands.watch import run_watch_add

    run(lambda: run_watch_add(Path.cwd(), portal, " ".join(query), related or []))


@watch_app.command("check")
def watch_check() -> None:
    """Zopakuje hlídaná hledání a ohlásí jen svazky, které od minula přibyly. Každou novinku řekne jednou."""
    from rodokmen.commands.watch import run_watch_check

    run(lambda: run_watch_check(Path.cwd()))


@watch_app.command("remove")
def watch_remove(
    portal: _Portal, query: Annotated[list[str], typer.Argument(metavar="DOTAZ...", help="Hlídaný dotaz.")]
) -> None:
    """Přestane hledání hlídat."""
    from rodokmen.commands.watch import run_watch_remove

    run(lambda: run_watch_remove(Path.cwd(), portal, " ".join(query)))


@archive_app.command("volume")
def archive_volume(portal: _Portal, volume: _Volume) -> None:
    """Popis svazku; v projektu i jeho pramen (existing), nebo koncept nového (draft).

    Possible = co by to mohlo být: prameny se stejnou signaturou, archivy na stejném portálu a bez portálu;
    rozhodni sám.
    Když archiv v projektu není, má každý koncept vlastní @repository: zapiš první, pak popis dalšího svazku
    vyžádej znovu, jinak vzniknou dva stejné archivy.
    """
    from rodokmen.commands.archive import run_archive_volume

    run(lambda: run_archive_volume(Path.cwd(), portal, volume))


@archive_app.command("image")
def archive_image(
    portal: _Portal,
    volume: _Volume,
    frame: _Frame,
    level: Annotated[
        int,
        typer.Option("--level", help="Zmenšení: 0 = plné rozlišení, 1 = poloviční (výchozí), 2 = čtvrtinové …"),
    ] = 1,
    box: Annotated[
        str | None, typer.Option("--box", metavar="X0,Y0,X1,Y1", help="Jen výřez, zlomky 0..1 celého snímku.")
    ] = None,
    overview: Annotated[bool, typer.Option("--overview", help="Malý přehled celého snímku.")] = False,
    out: Annotated[Path | None, typer.Option("--out", help="Kam uložit; jinak pracovni/archiv/ v projektu.")] = None,
    fresh: Annotated[bool, typer.Option("--fresh", help="Obrázek, i když už je celý přečtený.")] = False,
    search: _Search = None,
    found: _Found = None,
) -> None:
    """Stáhne snímek (podruhé z mezipaměti). Bez --level 0 je zmenšený na polovinu.

    Snímek uložený přes --out do vyzkum/ rovnou zapíše: celý jen na disk (necommituj ho), výřez --box do gitu.

    Je-li snímek už celý přečtený, vrátí místo něj uložený přepis.
    """
    from rodokmen.commands.reading import run_archive_look

    run(
        lambda: run_archive_look(
            Path.cwd(),
            portal,
            volume,
            frame,
            fresh=fresh,
            level=level,
            box=box,
            overview=overview,
            out=out,
            search=search,
            found=found,
        )
    )


@reading_app.command("add")
def reading_add(
    portal: _Portal,
    volume: _Volume,
    frame: _Frame,
    source: Annotated[str, typer.Argument(metavar="[SOUBOR|-]", help="JSON: original, czech, note.")] = "-",
    *,
    year: Annotated[int, typer.Option("--year", help="Rok nejmladšího zápisu na snímku.")],
    part: Annotated[str | None, typer.Option("--part", help="Jen část, např. „s. 12“; jinak celý snímek.")] = None,
    replace: Annotated[bool, typer.Option("--replace", help="Nahradí dřívější přepis téže části.")] = False,
    by: Annotated[Author, typer.Option("--by", help="Kdo četl.")] = "claude",
) -> None:
    """Uloží přepis a překlad snímku do prepisy/."""
    from rodokmen.commands.edit import read_input
    from rodokmen.commands.reading import run_reading_add

    run(
        lambda: run_reading_add(
            Path.cwd(), portal, volume, frame, read_input(source), year=year, part=part, replace=replace, by=by
        )
    )


@reading_app.command("show")
def reading_show(
    portal: _Portal,
    volume: _Volume,
    frame: Annotated[int | None, typer.Argument(metavar="[SNÍMEK]", help="Bez něj celý svazek.")] = None,
) -> None:
    """Co už je ze snímku nebo svazku přečtené, u snímku i přepisy zápisů."""
    from rodokmen.commands.reading import run_reading_show

    run(lambda: run_reading_show(Path.cwd(), portal, volume, frame))


@reading_app.command("export")
def reading_export(
    out: Annotated[Path | None, typer.Option("--out", help="Soubor; jinak pracovni/prepisy.json.")] = None,
) -> None:
    """Všechny přepisy do jednoho JSON, bez zápisů mladších než 110 let a bez roku."""
    from rodokmen.commands.reading import run_reading_export

    run(lambda: run_reading_export(Path.cwd(), out))


@archive_app.command("fetch")
def archive_fetch(
    portal: _Portal,
    volume: _Volume,
    frames: Annotated[str, typer.Argument(metavar="SNÍMKY", help="Např. 20-23,30; nejvýš 40.")],
    out: Annotated[str, typer.Option("--out", metavar="VZOR", help="Kam uložit; {} je číslo snímku.")],
    level: Annotated[int, typer.Option("--level", help="Zmenšení jako u image.")] = 1,
    hours: Annotated[float, typer.Option("--hours", min=0, help="Jak dlouho nejvýš čekat.")] = 8,
    search: _Search = None,
    found: _Found = None,
) -> None:
    """Fronta snímků na pozadí: počká na lepší připojení i na konec stopky po výpadcích a naváže, kde skončila.

    Když archiv sám odmítne, skončí s kódem 3. Hotové snímky se znovu nestahují.
    Snímky ukládané do vyzkum/ rovnou zapisuje (jen na disk, necommituj je); hledání určí při spuštění.
    """
    from rodokmen.commands.archive import run_archive_fetch

    run(
        lambda: run_archive_fetch(
            Path.cwd(), portal, volume, frames, out=out, level=level, hours=hours, search=search, found=found
        )
    )


@archive_app.command("link")
def archive_link(portal: _Portal, volume: _Volume, frame: _Frame) -> None:
    """Trvalý odkaz na snímek; archivu se na nic neptá."""
    from rodokmen.commands.archive import run_archive_link

    run(lambda: run_archive_link(Path.cwd(), portal, volume, frame))


@archive_app.command("batch")
def archive_batch(
    portal: Annotated[str, typer.Argument(metavar="PORTÁL", help="Jen matricula.")],
    list_file: Annotated[Path, typer.Argument(metavar="SOUBOR", help="Řádky „snímek adresa“ vytažené z prohlížeče.")],
    prefix: Annotated[
        Path | None,
        typer.Option("--prefix", help="Začátek jmen: P_<snímek>.jpg; jinak pracovni/archiv/matricula-<SOUBOR>."),
    ] = None,
) -> None:
    """Stáhne snímky ze seznamu v plném rozlišení a vedle nich zmenšeniny _s.jpg; u první chyby skončí.

    Chyba uprostřed dávky je ve výstupu pod failure, vedle hotových snímků (frames) a rady, jak pokračovat (resume).
    """
    from rodokmen.commands.archive import run_archive_batch

    run(lambda: run_archive_batch(Path.cwd(), portal, list_file, prefix))


@archive_app.command("snippet")
def archive_snippet(
    name: Annotated[str, typer.Argument(metavar="NÁZEV", help=f"Úryvek: {', '.join(snippet_names())}.")],
    chrome: Annotated[
        bool, typer.Option("--chrome", help="Podoba pro Claude in Chrome (jinak pro Playwright).")
    ] = False,
) -> None:
    """JavaScript do stránky portálu v prohlížeči; samotný kód vypíše rodokmen --text archive snippet NÁZEV."""
    from rodokmen.commands.archive import run_archive_snippet

    run(lambda: run_archive_snippet(name, chrome=chrome))


_CopyTo = Annotated[Path | None, typer.Option("--out", help="Kam celý snímek ještě zkopírovat.")]
_Overview = Annotated[
    bool, typer.Option("--overview", help="Navíc přehled ke čtení stránky (vedle --out, jinak pracovni/archiv/).")
]
_ImageAddress = Annotated[str, typer.Argument(metavar="ADRESA", help="Adresa snímku v prohlížeči.")]


@cache_app.command("store")
def cache_store(
    result: Annotated[Path, typer.Argument(metavar="SOUBOR.json", help="Výsledek úryvku z prohlížeče.")],
    out: _CopyTo = None,
    overview: _Overview = False,
    search: _Search = None,
    found: _Found = None,
) -> None:
    """Uloží snímek z prohlížeče (eBadatelna, FamilySearch, ZA Opava, AHMP); soubor .json pak smaže.

    Kopii ve vyzkum/ (--out) rovnou zapíše, jen na disk; necommituj ji."""
    from rodokmen.commands.cache import run_cache_store

    run(lambda: run_cache_store(cwd_if_any(), result, out=out, overview=overview, search=search, found=found))


@cache_app.command("find")
def cache_find(address: _ImageAddress, overview: _Overview = False) -> None:
    """Najde snímek uložený z prohlížeče, než ho znovu otevřeš; když není, končí kódem 1."""
    from rodokmen.commands.cache import run_cache_find

    run(lambda: run_cache_find(cwd_if_any(), address, overview=overview))


@cache_app.command("from-chrome")
def cache_from_chrome(
    address: _ImageAddress,
    image_path: Annotated[str, typer.Argument(metavar="IMAGE_PATH", help="Z.imagePath z prohlížeče snímků.")],
    dimensions: Annotated[str, typer.Argument(metavar="ŠxV", help="Z.imageW x Z.imageH, např. 5000x3600.")],
    out: _CopyTo = None,
    overview: _Overview = False,
    full: Annotated[bool, typer.Option("--full", help="Plné rozlišení místo polovičního.")] = False,
    search: _Search = None,
    found: _Found = None,
) -> None:
    """Složí snímek ZA Opava nebo AHMP z dlaždic v mezipaměti Chromu (Edge, Brave), bez dotazu na archiv.

    Kopii ve vyzkum/ (--out) rovnou zapíše jako cache store."""
    from rodokmen.commands.cache import run_cache_from_chrome

    run(
        lambda: run_cache_from_chrome(
            cwd_if_any(),
            address,
            image_path,
            dimensions,
            out=out,
            overview=overview,
            full=full,
            search=search,
            found=found,
        )
    )
