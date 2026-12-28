"""Matricula (data.matricula-online.eu): downloads scans from image addresses taken out of the browser.

There is no search. An image address carries a session token (`csrf`) that the server also wants as a cookie; the
token goes into the request only, never into a file name, message, link or result; `ctrl`, which changes with it, is
left out of names too. Addresses expire.
Port of tools/matricula_dl.sh and matricula_batch.sh.
"""

import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import NoReturn
from urllib.parse import quote, urlsplit, urlunsplit

from rodokmen.archives.base import (
    ArchiveContext,
    ImageRequest,
    ImageResult,
    SearchResult,
    VolumeDescription,
    deliver,
    not_supported,
)
from rodokmen.errors import RodokmenError
from rodokmen.images import ops
from rodokmen.model.base import FilePath, Frozen, evolve
from rodokmen.net.cache import is_complete_file

_DOMAIN = "matricula-online.eu"
_REFERER = f"https://data.{_DOMAIN}/"
LINK_NOTE = "Číslo snímku se neověřuje: otevři odkaz v prohlížeči a zkontroluj, že ukazuje správnou stranu."
_SMALL_WIDTH = 1900
_JPEG = b"\xff\xd8\xff"
_LIST_LINE = re.compile(r"\s*([0-9]{1,9})\s+(https://\S+)\s*")


class BatchFrame(Frozen):
    frame: int
    path: FilePath  # full resolution
    small: FilePath  # reduced copy, at most 1900 px wide
    downloaded: bool  # False = the whole file was already there


class BatchFailure(Frozen):
    frame: int | None  # None = a stop of the brake, which does not name the frame
    error: str
    message: str
    hint: str | None = None


class BatchResult(Frozen):
    frames: tuple[BatchFrame, ...]  # finished ones, in the order of the list
    failure: BatchFailure | None = None  # the batch ended here; later lines were not tried


class _Address(Frozen):
    url: str  # as sent, with the token
    token: str
    volume: str  # the address without `csrf` and `ctrl`, for names and messages


class MatriculaAdapter:
    @property
    def name(self) -> str:
        return "matricula"

    @property
    def site(self) -> str:
        return _DOMAIN

    def search(self, ctx: ArchiveContext, query: str, options: Mapping[str, str]) -> SearchResult:
        not_supported(self, "search", f"Knihu najdi v prohlížeči na {_REFERER}.")

    def volume(self, ctx: ArchiveContext, id: str) -> VolumeDescription:
        not_supported(self, "volume", f"Popis knihy čti v prohlížeči na {_REFERER}.")

    def image(self, ctx: ArchiveContext, req: ImageRequest) -> ImageResult:
        """`req.volume` is the whole image address from the browser; `req.frame` only names the result."""
        address = _parse_address(req.volume)
        headers = (("Cookie", f"shared_csrftoken={address.token}"), ("Referer", _REFERER))
        try:
            response = ctx.fetcher.get(address.url, headers=headers, image=True)
        except RodokmenError as exc:  # the client may quote the address
            hint = None if exc.hint is None else _without_token(exc.hint, address.token)
            raise RodokmenError(exc.code, _without_token(exc.message, address.token), hint) from None
        if response.status != 200 or not response.body.startswith(_JPEG):
            raise RodokmenError(
                "link_expired",
                f"Matricula snímek {req.frame} odmítla nebo nevrátila obrázek (prošlý odkaz?) – "
                "vytáhni nové adresy z prohlížeče.",
                "Otevři knihu v prohlížeči znovu a vezmi čerstvou adresu obrázku (reference/archivy/matricula.md).",
            )
        return deliver(
            ctx,
            self,
            evolve(req, volume=address.volume),
            response.cache_path or response.body,
            from_cache=response.from_cache,
        )

    def link(self, ctx: ArchiveContext, id: str, frame: int) -> str:
        """`id` is the path of the book after /de/, e.g. country/diocese/parish/book."""
        path = id.strip("/")
        if any(part in ("", ".", "..") for part in path.split("/")) or any(c in path for c in ":?#\\"):
            raise RodokmenError(
                "usage",  # the id is not echoed: it may be an image address with its token
                "Trvalý odkaz potřebuje cestu knihy, ne adresu obrázku.",
                f"Vezmi část adresy knihy za {_REFERER}de/ (země/diecéze/farnost/kniha).",
            )
        group = ctx.rules.group_for(f"data.{_DOMAIN}")
        template = group.rule.permalink if group and group.rule else None
        if template is None:
            not_supported(self, "link", "V pravidlech archivů chybí permalink Matriculy.")
        return template.format(volume=quote(path), frame=frame)


def download_batch(
    ctx: ArchiveContext, list_file: Path, prefix: Path, finished: Callable[[BatchFrame], object] | None = None
) -> BatchResult:
    """Download the lines "<frame> <image address>" to PREFIX_<frame>.jpg and PREFIX_<frame>_s.jpg.

    A stored whole picture is not downloaded again. The first error ends the batch and is returned with what was done;
    a stop of the brake passes through, so `finished` gets each frame as soon as it is done.
    """
    adapter = MatriculaAdapter()
    frames: list[BatchFrame] = []
    for number, url in _read_list(list_file):
        out = Path(f"{prefix}_{number}.jpg")
        small = Path(f"{prefix}_{number}_s.jpg")
        try:
            downloaded = not is_complete_file(out)
            if downloaded:
                adapter.image(ctx, ImageRequest(volume=url, frame=int(number), level=0, out=out))
            _reduce(out, small)
        except RodokmenError as exc:
            failure = BatchFailure(
                frame=int(number),
                error=exc.code,
                message=f"{exc.message} Dávku končím u snímku {number}.",
                hint=exc.hint,
            )
            return BatchResult(frames=tuple(frames), failure=failure)
        frame = BatchFrame(frame=int(number), path=out, small=small, downloaded=downloaded)
        frames.append(frame)
        if finished is not None:
            finished(frame)
    return BatchResult(frames=tuple(frames))


def _read_list(path: Path) -> list[tuple[str, str]]:
    """The pairs of the list as the browser hands it over: maybe quoted, maybe with literal "\\n"."""
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        raise RodokmenError("usage", f"Seznam {path} nejde přečíst ({exc.strerror}).", "Zkontroluj cestu.") from exc
    lines = text.replace('"', "").replace("\\n", "\n").splitlines()
    pairs: dict[int, tuple[str, str]] = {}
    seen: dict[int, int] = {}  # frame -> its line
    unread: list[str] = []
    for position, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        match = _LIST_LINE.fullmatch(line)
        if match is None:
            unread.append(str(position))
            continue
        number, url = match[1], match[2]
        frame = int(number)
        if frame in pairs and pairs[frame][1] != url:
            raise RodokmenError(
                "usage",
                f"V seznamu {path} má snímek {frame} dvě různé adresy (řádky {seen[frame]} a {position}).",
                "Nech jen tu správnou.",
            )
        pairs.setdefault(frame, (number, url))
        seen.setdefault(frame, position)
    shape = "Řádek: číslo, mezera, adresa obrázku (https://…)."
    if unread:  # only the numbers of the lines: their content may hold a token
        raise RodokmenError("usage", f"V seznamu {path} nejde přečíst řádky: {', '.join(unread)}.", shape)
    if not pairs:
        raise RodokmenError("usage", f"V seznamu {path} není žádný řádek „snímek adresa“.", shape)
    return list(pairs.values())


def _reduce(src: Path, out: Path) -> None:
    picture = ops.load(src)
    image = ops.shrunk(picture.image, (_SMALL_WIDTH, picture.image.height))
    ops.save(image, out, quality=90, icc=picture.icc, orientation=picture.orientation)


def _parse_address(url: str) -> _Address:
    """Only an https address on a host of Matricula with a token; the error never quotes the address."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        valid = (
            all("!" <= char <= "~" for char in url)
            and "\\" not in url
            and parts.scheme == "https"
            and parts.netloc.lower() in (host, f"{host}:443")
            and re.fullmatch(rf"([a-z0-9-]+\.)*{re.escape(_DOMAIN)}", host) is not None
        )
    except ValueError:  # e.g. an unclosed "[" in the host
        _bad_address()
    query = parts.query.split("&")
    tokens = [item.removeprefix("csrf=") for item in query if item.startswith("csrf=")]
    token = tokens[-1] if tokens else ""
    if not valid or not re.fullmatch(r'[^;,"]+', token):
        _bad_address()
    kept = "&".join(item for item in query if not item.startswith(("csrf=", "ctrl=")))
    return _Address(
        url=urlunsplit(parts._replace(fragment="")),
        token=token,
        volume=urlunsplit(parts._replace(query=kept, fragment="")),
    )


def _bad_address() -> NoReturn:
    raise RodokmenError(
        "usage",
        "To není adresa obrázku z Matriculy (https://img.data.matricula-online.eu/… s parametrem csrf).",
        "Vytáhni adresu obrázku z prohlížeče (reference/archivy/matricula.md).",
    )


def _without_token(text: str, token: str) -> str:
    return re.sub(r"""csrf=[^&\s'"]+""", "csrf=…", text).replace(token, "…")
