"""Whether our own connection works, asked without any archive."""

import socket

_PROBES = 5  # all of them have to succeed
_PROBE = ("1.1.1.1", 443)  # no archive; a connection is only opened and closed


def is_online() -> bool:
    """Whether our own connection is good enough; a lossy one fails at some of the probes."""
    for _ in range(_PROBES):
        try:
            with socket.create_connection(_PROBE, timeout=2):
                pass
        except OSError:
            return False
    return True
