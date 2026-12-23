"""Doubles of the network layer: recorded answers instead of an archive."""

import threading
from collections.abc import Mapping, Sequence

from rodokmen.net.http import Request, Response

type Answer = Response | Exception


class FakeTransport:
    """Answers by address and records what was sent. A list is used up one by one, its last answer repeats."""

    def __init__(self, answers: Mapping[str, Answer | Sequence[Answer]] | None = None) -> None:
        self.answers: dict[str, Answer | Sequence[Answer]] = dict(answers or {})
        self.sent: list[Request] = []
        self._used: dict[str, int] = {}
        self._lock = threading.Lock()

    def send(self, req: Request) -> Response:
        with self._lock:
            self.sent.append(req)
            answer = self.answers.get(req.url)
            if isinstance(answer, Sequence):
                used = self._used.get(req.url, 0)
                self._used[req.url] = used + 1
                answer = answer[min(used, len(answer) - 1)]
        if answer is None:
            raise AssertionError(f"unexpected request: {req.url}")
        if isinstance(answer, Exception):
            raise answer
        return answer
