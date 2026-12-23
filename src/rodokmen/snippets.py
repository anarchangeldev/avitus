"""The JS snippets of the portals: apart from `archives`, so that the help can name them without loading it."""

from importlib.resources import files

SNIPPETS = files("rodokmen") / "archives" / "snippets"  # not `files("rodokmen.archives")`: that imports it


def snippet_names() -> tuple[str, ...]:
    return tuple(sorted(f.name.removesuffix(".js") for f in SNIPPETS.iterdir() if f.name.endswith(".js")))
