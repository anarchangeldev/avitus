"""Network access to archives: rules, brake, cache and the only HTTP client (design § 8).

`get` and `post_json` are for scripts (`rodokmen brake run`). They import the client only when called: this file runs
before every `rodokmen.net.*` module, so it must stay light and must not make a cycle.
"""

import threading
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pydantic import JsonValue

    from rodokmen.net.client import Client
    from rodokmen.net.http import Headers, Response

_lock = threading.Lock()
_clients: dict[Path | None, "Client"] = {}


def get(
    url: str, *, headers: "Headers" = (), image: bool | None = None, retries: int = 0, timeout_s: float | None = None
) -> "Response":
    """`Client.get` of the project in the current folder."""
    return default_client().get(url, headers=headers, image=image, retries=retries, timeout_s=timeout_s)


def post_json(url: str, body: "JsonValue", *, retries: int = 0) -> "Response":
    """`Client.post_json` of the project in the current folder."""
    return default_client().post_json(url, body, retries=retries)


def default_client() -> "Client":
    """One client per project and process: it counts failed connections and may hold the state only in memory."""
    from rodokmen.net.client import Client
    from rodokmen.project import find_config

    config = find_config(Path.cwd())
    root = config.parent if config else None
    with _lock:
        if root not in _clients:
            _clients[root] = Client.default(root)
        return _clients[root]


def reset_process_state() -> None:
    """For tests: forget the default clients."""
    with _lock:
        _clients.clear()
