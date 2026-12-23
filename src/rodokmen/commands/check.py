"""rodokmen check: the integrity rules over the whole database (typy.md 9.1), e.g. after a merge, and the research
warnings (typy.md ch. 6). Only a broken integrity changes the exit code."""

from collections import Counter
from collections.abc import Sequence
from pathlib import Path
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
    items: Clipped[ResearchWarning]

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
    return check_output(violations, warnings, detail=detail)


def check_output(
    violations: Sequence[Violation], warnings: Sequence[ResearchWarning], *, detail: bool = False
) -> CheckOutput:
    """With the longest lists that keep `BUDGET`; everything with `detail`."""
    if detail:
        return _output(violations, warnings, None)
    outputs = [_output(violations, warnings, limit) for limit in range(DEFAULT_LIMIT, -1, -1)]
    # + 1: the newline `emit` prints after it
    return next((o for o in outputs if len(o.model_dump_json()) + 1 <= BUDGET), outputs[-1])


def _output(violations: Sequence[Violation], warnings: Sequence[ResearchWarning], limit: int | None) -> CheckOutput:
    counts = dict(Counter(w.rule for w in warnings))  # in the order of the rules
    return CheckOutput(integrity=clip(violations, limit), warnings=counts, items=clip(warnings, limit))
