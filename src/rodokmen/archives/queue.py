"""Frames one after another over a bad connection: what waits, what is tried again, and when to give up.

The brake decides how fast an archive is asked and when not at all; nothing here goes round it. The queue only
waits: for our own connection before each frame, so that its failures do not stop the archive for hours, and for the
end of a stop that a bad connection caused. A stop by the archive itself ends the queue.
"""

import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from rodokmen.errors import ErrorPayload, RodokmenError
from rodokmen.net.brake import Stopped, StoppedSite, is_own_connection
from rodokmen.net.clock import Clock

MAX_FRAMES = 40  # what somebody reads, not a whole book
_PAUSE_S = 60  # between two looks at our own connection, and after a failure
_AFTER_STOP_S = 5
_RANGE = re.compile(r"(\d+)(?:-(\d+))?")


@dataclass(frozen=True)
class Queued:
    done: tuple[int, ...]
    kept: tuple[int, ...] = ()  # their files were there already
    failure: ErrorPayload | None = None
    stopped: bool = False


def parse_frames(text: str) -> tuple[int, ...]:
    """„20-23,30“, in this order and each once."""
    found: dict[int, None] = {}
    for part in text.replace(" ", "").split(","):
        match = _RANGE.fullmatch(part)
        first, last = (int(match[1]), int(match[2] or match[1])) if match else (1, 0)
        if last < first:
            raise RodokmenError("usage", f"SNÍMKY: „{part}“ není číslo ani rozsah.", "např. 20-23,30")
        if last - first < MAX_FRAMES:
            found |= dict.fromkeys(range(first, last + 1))
        if last - first >= MAX_FRAMES or len(found) > MAX_FRAMES:
            raise RodokmenError(
                "usage", f"Najednou jde nejvýš {MAX_FRAMES} snímků.", "stahuj jen to, co budeš číst, po částech"
            )
    return tuple(found)


def run_queue(
    frames: Sequence[int],
    *,
    path: Callable[[int], Path],
    get: Callable[[int], object],
    stop_of: Callable[[str], StoppedSite | None],
    online: Callable[[], bool],
    clock: Clock,
    patience_s: float,
) -> Queued:
    """Download the frames in order; `patience_s` is how long the queue may go on waiting."""
    end = clock.now() + patience_s
    done: list[int] = []
    kept: list[int] = []

    def ended(error: ErrorPayload, *, stopped: bool = False) -> Queued:
        return Queued(tuple(done), tuple(kept), error, stopped)

    for frame in frames:
        if path(frame).exists():
            kept.append(frame)
            continue
        while True:
            said = False
            while not online():
                if clock.now() + _PAUSE_S > end:
                    return ended(ErrorPayload(error="network", message="Naše připojení je pořád špatné."))
                if not said:
                    _say(f"Připojení je špatné, snímek {frame} počká, až se zlepší.")
                    said = True
                clock.sleep(_PAUSE_S)
            try:
                get(frame)
            except RodokmenError as exc:
                if exc.code != "network" or clock.now() + _PAUSE_S > end:
                    return ended(ErrorPayload.from_error(exc))
                clock.sleep(_PAUSE_S)
            except Stopped as stopped:
                stop = stop_of(stopped.site)
                if stop is None or not is_own_connection(stop.reason) or stop.until > end:
                    error = ErrorPayload(error="stopped", message=stopped.message, hint=stopped.hint)
                    return ended(error, stopped=True)
                _say(f"{stop.site} je po výpadcích spojení zastavený, pokračuju po {stop.until_text}.")
                clock.sleep(max(0.0, stop.until - clock.now()) + _AFTER_STOP_S)
            else:
                done.append(frame)
                _say(f"Snímek {frame} je stažený ({len(done) + len(kept)} z {len(frames)}): {path(frame)}")
                break
    return Queued(tuple(done), tuple(kept))


def _say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)  # stdout belongs to the result
