"""A finished release small enough to write by hand, for the tests of its check: a page of a dead person, in the full
edition also one of a living person with a picture. The people are those of `sample_entities`."""

import gzip
import json
from io import BytesIO
from pathlib import Path

from PIL import Image

from rodokmen.site.model import Edition
from rodokmen.site.release import ReleaseDir, edition_paths, manifest_name

RELEASE = "20261222T181800Z"
PICTURE = "a" * 64 + ".webp"
DEAD_PAGE = "osoba/os-0004/index.html"
LIVING_PAGE = "osoba/os-0001/index.html"
LIVING = ("os-0001", "os-0020")  # who can have an account


def page(title: str, main: str, more: str = "") -> str:
    return (
        f'<!doctype html><html lang="cs"><head><title>{title}</title><link rel="stylesheet" href="/_astro/a.css">'
        f'</head><body><nav><a href="/">Úvod</a><a href="/ucet/">Můj účet</a></nav><main><h1>{title}</h1>{main}</main>'
        f'{more}<script type="module" src="/_astro/a.js"></script></body></html>'
    )


def fragment(content: str, url: str = "/") -> bytes:
    return gzip.compress(
        b"pagefind_dcd" + json.dumps({"url": url, "content": content}, ensure_ascii=False).encode(), mtime=0
    )


def tiny_release(folder: Path) -> ReleaseDir:
    root = folder / RELEASE
    media = folder / "media"
    media.mkdir(parents=True)
    picture = BytesIO()
    Image.new("L", (4, 4)).save(picture, "WEBP")
    (media / PICTURE).write_bytes(picture.getvalue())
    for edition in Edition:
        full = edition is Edition.VSE
        son = '<a href="/osoba/os-0001/">Jan Novák</a>' if full else "žijící osoba"
        files: dict[str, str | bytes] = {
            "index.html": page("Rodokmen", '<p>Předek: <a href="/osoba/os-0004/">Jan Novák 1920–1995</a></p>'),
            "404.html": page("Tady nic není", "<p>Zkus hledání.</p>"),
            DEAD_PAGE: page("Jan Novák", f"<p>Narozen 20. 5. 1920 v Testově.</p><p>Vnuk: {son}</p>"),
            "_astro/a.css": "body{color:#111}",
            "_astro/a.js": 'const a="ahoj";fetch("/api/ja");',
            "pagefind/fragment/cs_1.pf_fragment": fragment("Rodokmen. Předek: Jan Novák 1920–1995."),
        }
        if full:
            files[LIVING_PAGE] = page(
                "Jan Novák",
                '<p>Matka: <a href="/osoba/os-0004/">Marie Hájková 1955–2015</a></p>'
                f'<figure><img src="/media/{PICTURE}" alt="Vánoce"><figcaption>Vánoce</figcaption></figure>',
            )
            files["osoba/os-0020/index.html"] = page(
                "Eva Nováková", '<h2>Sourozenci</h2><p><a href="/osoba/os-0001/">Jan Novák</a></p>'
            )
        for name, content in files.items():
            put(root / edition.value / name, content)
        for name in ("vychozi", *LIVING):
            personal: dict[str, object] = {
                "format": 1,
                "release": RELEASE,
                "relations": {"os-0004": "dědeček"},
                "ancestors": [],
            }
            put(root / "osobni" / edition.value / f"{name}.json", json.dumps(personal, ensure_ascii=False))
    accounts = [{"id": id, "name": "Kdosi", "relation": None} for id in LIVING]
    put(root / "osobni" / "osoby.json", json.dumps(accounts))
    release = ReleaseDir(root, media, frozenset({PICTURE}))
    list_files(release)
    return release


def put(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())


def list_files(release: ReleaseDir) -> None:
    for edition in Edition:
        text = "".join(f"{p}\n" for p in edition_paths(release.edition(edition)))
        (release.path / manifest_name(edition)).write_text(text, encoding="utf-8")
