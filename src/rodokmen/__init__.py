"""rodokmen – genealogy research API for Claude."""


def __getattr__(name: str) -> str:
    """`__version__`, looked up when asked for: `brake guard` runs before every command of Claude and must not pay
    for importlib.metadata (other commands load it anyway, with pydantic)."""
    if name != "__version__":
        raise AttributeError(name)
    from importlib.metadata import version

    return version("rodokmen")
