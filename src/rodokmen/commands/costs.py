"""rodokmen costs: weighted token cost of sessions from their transcripts."""

from pathlib import Path

from rodokmen.costs import Call, CostReport, find_transcripts, parse_transcript, summarize
from rodokmen.errors import RodokmenError


def run_costs(paths: list[Path], project_dir: Path, session: str | None) -> CostReport:
    files = paths or find_transcripts(project_dir)
    if not files:
        raise RodokmenError(
            "no_transcripts",
            f"Pro {project_dir} nejsou žádné přepisy sessions.",
            "zadej cesty k přepisům (.jsonl) nebo --project-dir",
        )
    for path in files:
        if not path.is_file():
            raise RodokmenError(
                "transcript_not_found", f"Přepis {path} neexistuje nebo to není soubor.", "zkontroluj cestu k .jsonl"
            )
    calls: list[Call] = []
    skipped = 0
    for path in files:
        result = parse_transcript(path)
        calls += [c for c in result.calls if session is None or c.session.startswith(session)]
        skipped += result.skipped_lines
    return summarize(calls, skipped_lines=skipped)
