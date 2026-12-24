"""What `write` and `edit` refuse to store although the model and the integrity rules allow it."""

from pydantic import JsonValue

from rodokmen.errors import RodokmenError
from rodokmen.labels import label
from rodokmen.model.conclusions import AttributeFact, Couple, EventFact, Identification, NameFact, ParentChild
from rodokmen.model.enums import Certainty, IdentificationState
from rodokmen.model.kinds import Entity

type Preferable = NameFact | EventFact | AttributeFact | ParentChild


def is_reasoning_only(value: JsonValue) -> bool:
    """The one part of `attribution` a writer may say; the author and the times are filled in by the application."""
    return isinstance(value, dict) and list(value) == ["reasoning"]


def why_not_preferable(e: Preferable) -> str | None:
    """Why the fact or parent cannot be the one to show; None when it can."""
    if e.certainty is Certainty.DISPROVED:
        return "vyvrácený"
    if not isinstance(e, ParentChild) and e.negated:
        return "negativní (říká, co neplatí)"
    return None


def check_reason(before: Entity | None, after: Entity) -> None:
    """A blank reason of an identification is none, and a rejection never loses its reason."""
    if not isinstance(after, Identification) or (isinstance(before, Identification) and before.reason == after.reason):
        return
    missing = after.reason is None and after.state is IdentificationState.REJECTED
    if missing or (after.reason is not None and not after.reason.strip()):
        raise RodokmenError(
            "missing_reason",
            f"{after.id} ({label(after.state)}) potřebuje důvod, prázdný nestačí.",
            hint="vyplň reason (u zamítnutého ho nejde zrušit)",
        )


def check_preference(before: Entity | None, after: Entity) -> None:
    """Nothing becomes preferred and not holding at once. One that was both already (older data) may be edited."""
    if isinstance(after, Couple):
        if _shows_disproved(after) and not (isinstance(before, Couple) and _shows_disproved(before)):
            raise RodokmenError(
                "not_preferable",
                f"{after.id}: událost páru je vyvrácená, nemůže být preferovaná.",
                hint='v "events" jí zruš preferred, nebo oprav certainty',
            )
        return
    if not isinstance(after, NameFact | EventFact | AttributeFact | ParentChild) or not after.preferred:
        return
    why = why_not_preferable(after)
    if why is None:
        return
    if (
        isinstance(before, NameFact | EventFact | AttributeFact | ParentChild)
        and before.preferred
        and why_not_preferable(before)
    ):
        return
    raise RodokmenError(
        "not_preferable",
        f"{after.id} je {why}, nemůže být preferovaný.",
        hint='zruš preferred ("set": {"preferred": false}); má-li platit jiný, nejdřív ho vyber: rodokmen prefer TV|VZ',
    )


def _shows_disproved(couple: Couple) -> bool:
    return any(e.preferred and e.certainty is Certainty.DISPROVED for e in couple.events)
