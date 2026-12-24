"""Research warnings (typy.md ch. 6): what is allowed in the database, but somebody should look at it.

A rule is a function over the store registered in `RULES` under its name; the rules live in the modules of this
package by what they are about. A warning never blocks a write (that is `rules.integrity`).
"""

from rodokmen.project import Project
from rodokmen.rules.integrity import id_key
from rodokmen.rules.warnings.base import ReadOnce, ResearchWarning, WarningRule
from rodokmen.rules.warnings.conclusions import CONCLUSION_RULES
from rodokmen.rules.warnings.events import EVENT_RULES
from rodokmen.rules.warnings.forgotten import FORGOTTEN_RULES
from rodokmen.rules.warnings.media import MEDIA_RULES
from rodokmen.rules.warnings.research import RESEARCH_RULES
from rodokmen.rules.warnings.same_source import SAME_SOURCE_RULES
from rodokmen.storage.store import Store

__all__ = ["RULES", "ResearchWarning", "check_warnings"]

RULES: tuple[tuple[str, WarningRule], ...] = (
    *CONCLUSION_RULES,
    *EVENT_RULES,
    *RESEARCH_RULES,
    *SAME_SOURCE_RULES,
    *MEDIA_RULES,
    *FORGOTTEN_RULES,
)


def check_warnings(store: Store, project: Project, only: str | None = None) -> tuple[ResearchWarning, ...]:
    """The warnings of all rules (or of the rule `only`), in the order of `RULES`, within a rule by IDs,
    none twice."""
    reads = ReadOnce(project, store.conn)
    found: list[ResearchWarning] = []
    with reads.read():
        for name, rule in RULES:
            if only is not None and name != only:
                continue
            found += sorted(dict.fromkeys(rule(reads, project)), key=lambda w: [id_key(i) for i in w.ids])
    return tuple(found)
