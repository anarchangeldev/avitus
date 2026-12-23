"""The one source of the current time; tests replace `now`."""

from datetime import datetime
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime

_ZONE = ZoneInfo("Europe/Prague")


def now() -> AwareDatetime:
    return datetime.now(_ZONE)


def local(at: AwareDatetime) -> AwareDatetime:
    """The same moment by our clock: its day is the one people here remember."""
    return at.astimezone(_ZONE)
