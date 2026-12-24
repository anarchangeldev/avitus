"""rodokmen check: the integrity rules over the whole database (typy.md 9.1), e.g. after a merge, and the research
warnings (typy.md ch. 6). Only a broken integrity changes the exit code."""

import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Final

from rodokmen.errors import RodokmenError
from rodokmen.output import Output
from rodokmen.project import load_project
from rodokmen.queries.views import DEFAULT_LIMIT, Clipped, clip
from rodokmen.rules.integrity import Violation
from rodokmen.rules.warnings import RULES, ResearchWarning, check_warnings
from rodokmen.storage.store import Store

VIOLATIONS_EXIT = 3  # plan 2 decision 8
BUDGET: Final = 4000  # characters printed as JSON without `--detail`
_FIRST: Final = ("privacy_mark", "media_changed", "media_missing")  # what guards privacy and the data
_NAMED: Final = 5  # of the subjects of one line
_ID: Final = re.compile(r"\b[a-z]{2}-\d+\b")


class IntegrityOutput(Output):
    ok: bool
    files: int
    violations: tuple[Violation, ...]

    def status_code(self) -> int:
        return 0 if self.ok else VIOLATIONS_EXIT

    def as_text(self) -> str:
        if self.ok:
            return f"Integrita v pořádku ({_files(self.files)})."
        lines = [f"Integrita porušena ({len(self.violations)}× v {self.files} {_in_files(self.files)}):"]
        return "\n".join([*lines, *map(_line, self.violations)])


class CheckOutput(Output):
    integrity: Clipped[Violation]
    warnings: dict[str, int]  # by rule; a rule without a warning is left out
    items: Clipped[ResearchWarning]  # those of one kind on one line, unless all or one rule are asked for

    def status_code(self) -> int:
        return VIOLATIONS_EXIT if self._violations() else 0

    def as_text(self) -> str:
        n = self._violations()
        lines = [f"Integrita porušena ({n}×):" if n else "Integrita v pořádku.", *map(_line, self.integrity.items)]
        if self.integrity.more:
            lines.append(f"… a další porušení: {self.integrity.more} (--detail)")
        if not self.warnings:
            return "\n".join([*lines, "Žádná upozornění."])
        counts = ", ".join(f"{rule} {n}×" for rule, n in self.warnings.items())
        lines += [f"Upozornění: {counts}", *map(_line, self.items.items)]
        if self.items.more:
            lines.append(f"… a další: {self.items.more} (--detail, --rule PRAVIDLO)")
        elif len(self.items.items) < sum(self.warnings.values()):
            lines.append("Jednotlivě: rodokmen check --rule PRAVIDLO, úplně všechna --detail.")
        return "\n".join(lines)

    def _violations(self) -> int:
        return len(self.integrity.items) + self.integrity.more


def _line(found: Violation | ResearchWarning) -> str:
    return f"- {found.rule}: {found.message}" + (f" → {found.hint}" if found.hint else "")


def _files(n: int) -> str:
    """`n` soubor / soubory / souborů (Czech plural: 1, 2–4, else; teens and 0 take the genitive)."""
    if n == 1:
        return "1 soubor"
    return f"{n} soubory" if 2 <= n <= 4 else f"{n} souborů"


def _in_files(n: int) -> str:
    """The locative after `v n`: 1 souboru, else souborech."""
    return "souboru" if n == 1 else "souborech"


def run_check_integrity(start: Path) -> IntegrityOutput:
    """Open the store (finishes an interrupted commit, refreshes the index) and run every integrity rule."""
    with Store.open(load_project(start)) as store, store.read():
        violations = store.integrity()
        (files,) = store.conn.execute("select count(*) from file").fetchone()
    return IntegrityOutput(ok=not violations, files=files, violations=violations)


def run_check(start: Path, rule: str | None = None, *, detail: bool = False) -> CheckOutput:
    """The integrity rules and the research warnings (of one rule when given) over one state of the database."""
    names = [name for name, _ in RULES]
    if rule is not None and rule not in names:
        raise RodokmenError("usage", f"Pravidlo {rule} neznám.", hint=f"--rule: {', '.join(names)}")
    project = load_project(start)
    with Store.open(project) as store, store.read():
        violations = store.integrity()
        warnings = check_warnings(store, project, rule)
    return check_output(violations, warnings, detail=detail, together=rule is None)


def check_output(
    violations: Sequence[Violation],
    warnings: Sequence[ResearchWarning],
    *,
    detail: bool = False,
    together: bool = True,
) -> CheckOutput:
    """With the longest lists that keep `BUDGET`; everything with `detail`."""
    if detail:
        return _output(violations, warnings, clip(warnings, None), None)
    kinds = _kinds(warnings) if together else [[w] for w in warnings]
    longest = max(DEFAULT_LIMIT, len(kinds)) if together else DEFAULT_LIMIT
    outputs = (
        _output(violations, warnings, _lines(kinds, limit), min(limit, DEFAULT_LIMIT))
        for limit in range(longest, -1, -1)
    )
    # + 1: the newline `emit` prints after it
    shortest = _output(violations, warnings, _lines(kinds, 0), 0)
    return next((o for o in outputs if len(o.model_dump_json()) + 1 <= BUDGET), shortest)


def _output(
    violations: Sequence[Violation],
    warnings: Sequence[ResearchWarning],
    items: Clipped[ResearchWarning],
    limit: int | None,
) -> CheckOutput:
    counts = dict(Counter(w.rule for w in warnings))  # in the order of the rules
    return CheckOutput(integrity=clip(violations, limit), warnings=counts, items=items)


def _kinds(warnings: Sequence[ResearchWarning]) -> list[list[ResearchWarning]]:
    """Those that differ only in whom they are about; what guards privacy and the data comes first."""
    kinds: dict[tuple[str, str], list[ResearchWarning]] = {}
    for warning in warnings:
        text = warning.message
        for id in warning.ids:
            text = text.replace(id, "…")
        kinds.setdefault((warning.rule, _ID.sub("…", text)), []).append(warning)
    return sorted(kinds.values(), key=lambda kind: kind[0].rule not in _FIRST)


def _lines(kinds: Sequence[Sequence[ResearchWarning]], limit: int) -> Clipped[ResearchWarning]:
    """`more` counts the warnings, not the lines."""
    return Clipped(items=tuple(map(_together, kinds[:limit])), more=sum(map(len, kinds[limit:])))


def _together(kind: Sequence[ResearchWarning]) -> ResearchWarning:
    first, *others = kind
    if not others:
        return first
    subjects = Counter(_subject(w) for w in kind if w.ids)
    named = [subject + (f" ({n}×)" if n > 1 else "") for subject, n in subjects.items()]
    more = f" a další ({len(named) - _NAMED})" if len(named) > _NAMED else ""
    return ResearchWarning(
        rule=first.rule,
        ids=tuple(list(subjects)[:_NAMED]),
        message=f"{len(kind)}× jako: {first.message}. Týká se: {', '.join(named[:_NAMED])}{more}",
        hint=first.hint,
    )


def _subject(warning: ResearchWarning) -> str:
    """Of a file its folder: there it is dealt with at once."""
    id = warning.ids[0]
    return f"{PurePosixPath(id).parent}/" if "/" in id else id
