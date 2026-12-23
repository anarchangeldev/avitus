"""Only rodokmen.net talks to the network: a request sent from anywhere else would go around the brake."""

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).parent.parent / "src" / "rodokmen"
FORBIDDEN = {"urllib.request", "http.client", "socket", "UrllibTransport"}


def imported(code: str) -> set[str]:
    """Modules and names the code imports, also inside functions."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found |= {node.module, *(alias.name for alias in node.names)}
            found |= {f"{node.module}.{alias.name}" for alias in node.names}
    return found


def test_only_net_reaches_the_network() -> None:
    files = [path for path in SRC.rglob("*.py") if not path.is_relative_to(SRC / "net")]
    offenders = {str(path): bad for path in files if (bad := imported(path.read_text(encoding="utf-8")) & FORBIDDEN)}
    assert files and offenders == {}, f"use rodokmen.net.client.Client: {offenders}"


@pytest.mark.parametrize(
    ("code", "name"),
    [
        ("def f():\n    import urllib.request as r", "urllib.request"),
        ("from urllib import request", "urllib.request"),
        ("from http.client import HTTPConnection", "http.client"),
        ("import socket", "socket"),
        ("from rodokmen.net.client import Client, UrllibTransport", "UrllibTransport"),
    ],
)
def test_every_form_of_an_import_is_found(code: str, name: str) -> None:
    assert name in imported(code)
