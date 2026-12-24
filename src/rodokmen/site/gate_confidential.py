"""The check of the confidential part of a finished release (docs of the confidential part, chapter 7).

It may say everything of the living, so the check asks something else than that of the editions: only the files that
belong there, no script, nothing that leads out of the website, and nothing marked `privacy`, which goes nowhere.
Like the other check it reads the files as they would go to the server and the files of the database."""

import re
from collections.abc import Collection, Iterator
from html.parser import HTMLParser
from pathlib import Path
from typing import Final, override

from rodokmen.model.base import evolve
from rodokmen.model.ids import PersonId
from rodokmen.project import Project
from rodokmen.rules.living_names import NameWatch
from rodokmen.site.gate_text import picture_problem
from rodokmen.site.leaks import find_leaks, secrets_of
from rodokmen.site.model import Edition, SiteProblem
from rodokmen.site.release import CONFIDENTIAL, CONFIDENTIAL_FILES, MEDIA_NAME, ReleaseDir, edition_paths

_PAGE: Final = re.compile(r"/index\.html|/osoba/(?P<person>os-\d{4,})/index\.html")
_FILE: Final = re.compile(rf"/{CONFIDENTIAL_FILES}/{MEDIA_NAME.pattern}")
_OWN: Final = f"/{CONFIDENTIAL}/"
_STYLE: Final = "/ucet-web/styl.css"
_TAGS: Final = frozenset({
    "html", "head", "meta", "title", "link", "body", "header", "main", "h1", "h2", "p", "a", "ul", "li", "dl", "dt",
    "dd", "div", "span", "strong", "em", "br", "figure", "figcaption", "img",
})  # fmt: skip
_ATTRIBUTES: Final = frozenset({"lang", "charset", "name", "content", "rel", "class", "alt", "width", "href", "src"})
_HINT: Final = "chyba ve skládání důvěrné části (rodokmen.site.confidential)"


def check_confidential(
    release: ReleaseDir, project: Project, living: Collection[PersonId], watch: NameWatch
) -> tuple[SiteProblem, ...]:
    wanted = project.config.site is not None and project.config.site.confidential
    if release.confidential.is_dir() is not wanted:
        what = "chybí" if wanted else "nemá co dělat"
        return (_problem("layout", CONFIDENTIAL, f"Složka {CONFIDENTIAL} ve vydání {what}."),)
    if not wanted:
        return ()
    nowhere = secrets_of(project, only_nowhere=True)
    return (*_folder(release, living), *find_leaks(release, nowhere, watch, confidential=True))


def _problem(rule: str, file: str, message: str) -> SiteProblem:
    return SiteProblem(rule=rule, entity=file, field="", message=message, hint=_HINT)


def _folder(release: ReleaseDir, living: Collection[PersonId]) -> Iterator[SiteProblem]:
    folder = release.confidential
    there = frozenset(edition_paths(folder))
    full = frozenset(edition_paths(release.edition(Edition.VSE)))
    people: set[str] = set()
    shown: set[str] = set()
    for address in sorted(there):
        path, file = folder / address[1:], f"{CONFIDENTIAL}{address}"
        if path.is_symlink():
            yield _problem("layout", file, f"{file} není obyčejný soubor.")
        elif page := _PAGE.fullmatch(address):
            people.add(page["person"] or "")
            for said in _said_by(path):
                if isinstance(said, SiteProblem):
                    yield evolve(said, entity=file, message=f"{file}: {said.message}")
                elif said.startswith(f"{_OWN}{CONFIDENTIAL_FILES}/"):
                    shown.add(said.removeprefix(f"/{CONFIDENTIAL}"))
                elif not _leads_somewhere(said, there, full):
                    yield _problem("confidential_link", file, f"{file} odkazuje na {said}, tam se odtud nesmí.")
        elif _FILE.fullmatch(address):
            if problem := picture_problem(path):
                yield _problem("unreadable", file, f"{file}: {problem}.")
        else:
            yield _problem("unknown_file", file, f"{file}: takový soubor v důvěrné části nemá co dělat.")
    for missing in sorted({"", *living} - people):
        yield _problem("layout", CONFIDENTIAL, f"V důvěrné části chybí stránka {missing or 'se seznamem lidí'}.")
    files = {address for address in there if _FILE.fullmatch(address)}
    for name in sorted(files ^ shown):
        what = "tam není" if name in shown else "žádná stránka neukazuje"
        yield _problem("missing_media", f"{CONFIDENTIAL}{name}", f"Soubor {name} důvěrné části {what}.")


def _leads_somewhere(link: str, there: Collection[str], full: Collection[str]) -> bool:
    if link == _STYLE:
        return True
    path = link.partition("#")[0]
    if not re.fullmatch(r"/(?:[\w-]+/)*", path, re.ASCII):
        return False
    if path.startswith(_OWN):
        return f"/{path.removeprefix(_OWN)}index.html" in there
    return f"{path}index.html" in full


def _said_by(path: Path) -> list[str | SiteProblem]:
    """Its links and what may not stand in the page."""
    page = _Page()
    try:
        page.feed(path.read_text(encoding="utf-8"))
        page.close()
    except (OSError, UnicodeDecodeError):
        return [_problem("unreadable", "", "nejde přečíst")]
    return page.found


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[str | SiteProblem] = []

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _TAGS:
            self.found.append(_problem("confidential_page", "", f"značka <{tag}> tu nesmí být"))
        for name, value in attrs:
            if name in ("href", "src"):
                self.found.append((value or "").strip())
            elif name not in _ATTRIBUTES:
                self.found.append(_problem("confidential_page", "", f"atribut {name} tu nesmí být"))
