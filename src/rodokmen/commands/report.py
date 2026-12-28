"""rodokmen report: a research report about a person, their ancestors, or one search."""

from pathlib import Path
from typing import Final

from rodokmen.commands.export_gedcom import may_reach_git, refuse_forbidden
from rodokmen.errors import RodokmenError
from rodokmen.exchange.export.media import replace_file
from rodokmen.model.base import FilePath
from rodokmen.model.ids import PersonId, SearchId
from rodokmen.output import Output
from rodokmen.project import load_project
from rodokmen.queries.report import Report, report
from rodokmen.queries.resolve import resolve_id
from rodokmen.storage.store import Store

_FORMATS: Final = {".md": Report.as_markdown, ".html": Report.as_html}


class ReportOutput(Output):
    title: str
    out: FilePath | None
    searches: int
    citations: int
    left_out: int  # texts that speak of somebody who may be living
    living_included: bool
    in_git: bool  # it says something of living people and the repository does not leave it out
    text: str | None  # the report itself, when it was not written to a file

    def as_text(self) -> str:
        if self.text is not None:
            return self.text
        lines = [f"{self.title}: {self.out} (hledání {self.searches}, pramenů {self.citations})"]
        if self.left_out:
            lines.append(f"Vynechaných textů, které mluví o možná žijících: {self.left_out}")
        if self.living_included:
            lines.append("Pozor, jsou v ní i údaje o lidech, kteří mohou žít. Bez jejich souhlasu ji nikomu nedávej.")
        if self.in_git:
            lines.append("Git ji nevynechává; dej ji do .gitignore, ať ji nezveřejníš.")
        return "\n".join(lines)


def run_report(
    start: Path, about: str, *, branch: bool, living: bool, out: Path | None, overwrite: bool
) -> ReportOutput:
    render = _FORMATS.get(out.suffix.lower()) if out is not None else Report.as_markdown
    if render is None:
        raise RodokmenError("usage", "Zprávu umím jako .md nebo .html.", "třeba --out zprava.html")
    project = load_project(start)
    with Store.open(project) as store, store.read():
        id = resolve_id(store, about).id
        if not isinstance(id, PersonId | SearchId):
            raise RodokmenError("wrong_kind", f"{id} není osoba ani hledání.", 'rodokmen person find "jméno"')
        made = report(store, project, id, branch=branch, living=living)
    content = render(made)
    if out is not None:
        out = (start / out.expanduser()).resolve()
        refuse_forbidden(project.root, out)
        if not out.parent.is_dir():
            raise RodokmenError("not_a_directory", f"Složka {out.parent} neexistuje.", "založ ji, nebo zvol jinou")
        replace_file(out, lambda file: file.write(content.encode()), overwrite=overwrite)
    return ReportOutput(
        title=made.title,
        out=out,
        searches=made.searches,
        citations=made.citations,
        left_out=made.left_out,
        living_included=living,
        in_git=out is not None and living and may_reach_git(project.root, out),
        text=content if out is None else None,
    )
