import io
from pathlib import Path

import pytest
from PIL import Image

from rodokmen.archives.base import ArchiveContext, ImageRequest
from rodokmen.archives.matricula import BatchResult, MatriculaAdapter, download_batch
from rodokmen.errors import RodokmenError
from rodokmen.net.http import Response
from rodokmen.net.rules import load_rules
from tests.archives.fakes import FakeFetcher

TOKEN = "SECRETtoken123"
HOST = "https://img.data.matricula-online.eu"


def address(picture: str = "abc", token: str = TOKEN, ctrl: str = "xyz") -> str:
    return f"{HOST}/image/{picture}/?csrf={token}&ctrl={ctrl}&size=2"


def jpeg(width: int = 2400, height: int = 1200) -> bytes:
    file = io.BytesIO()
    Image.new("L", (width, height), 128).save(file, "JPEG")
    return file.getvalue()


@pytest.fixture
def fake() -> FakeFetcher:
    return FakeFetcher()


def context(fake: FakeFetcher, root: Path | None = None) -> ArchiveContext:
    return ArchiveContext(fetcher=fake, rules=load_rules(None), root=root)


def files(folder: Path) -> list[str]:
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())


def test_image_sends_cookie_and_referer_and_stores_the_jpeg(fake: FakeFetcher, tmp_path: Path) -> None:
    data = jpeg()
    fake.on(address(), data)
    out = tmp_path / "x.jpg"

    result = MatriculaAdapter().image(context(fake), ImageRequest(volume=address(), frame=3, level=0, out=out))

    assert out.read_bytes() == data
    assert (result.width, result.height, result.link) == (2400, 1200, None)
    [sent] = fake.sent
    assert sent.url == address()
    assert sent.image is True
    assert dict(sent.headers) == {
        "Cookie": f"shared_csrftoken={TOKEN}",
        "Referer": "https://data.matricula-online.eu/",
    }


def test_default_file_name_does_not_depend_on_the_token(fake: FakeFetcher, tmp_path: Path) -> None:
    fake.on(lambda sent: True, jpeg())
    ctx = context(fake, tmp_path)

    first = MatriculaAdapter().image(ctx, ImageRequest(volume=address(), frame=1))
    second = MatriculaAdapter().image(ctx, ImageRequest(volume=address(token="other456", ctrl="abc789"), frame=1))

    assert first.path == second.path
    assert TOKEN.lower() not in first.path.name.lower()
    assert "csrf" not in first.path.name


def test_names_in_messages_keep_only_the_other_parameters(fake: FakeFetcher, tmp_path: Path) -> None:
    fake.on(address(), jpeg()[:-100])

    with pytest.raises(RodokmenError) as error:
        MatriculaAdapter().image(context(fake, tmp_path), ImageRequest(volume=address(), frame=7))

    assert f"{HOST}/image/abc/?size=2 " in error.value.message


@pytest.mark.parametrize(
    "reply",
    [403, 404, b"<html>Forbidden</html>", b"\x89PNG\r\n\x1a\n....IEND"],
    ids=["403", "404", "error page", "not jpeg"],
)
def test_expired_address_leaves_nothing_on_disk(fake: FakeFetcher, tmp_path: Path, reply: int | bytes) -> None:
    fake.on(address(), reply)

    with pytest.raises(RodokmenError) as error:
        MatriculaAdapter().image(context(fake, tmp_path), ImageRequest(volume=address(), frame=7))

    assert error.value.code == "link_expired"
    assert "prošlý odkaz" in error.value.message
    assert "vytáhni nové adresy z prohlížeče" in error.value.message
    assert TOKEN not in f"{error.value.message}{error.value.hint}"
    assert files(tmp_path) == []


def test_truncated_jpeg_does_not_name_the_token(fake: FakeFetcher, tmp_path: Path) -> None:
    fake.on(address(), jpeg()[:-100])

    with pytest.raises(RodokmenError) as error:
        MatriculaAdapter().image(context(fake, tmp_path), ImageRequest(volume=address(), frame=7))

    assert error.value.code == "image_incomplete"
    assert TOKEN not in error.value.message
    assert files(tmp_path) == []


@pytest.mark.parametrize(
    "raised",
    [
        RodokmenError("network", f"Přesměrování na {address()}.", f"cookie {TOKEN}"),
        RodokmenError("network", "img.data.matricula-online.eu neodpovídá (TimeoutError)."),
        RodokmenError("certificate", "certifikát neprošel ověřením"),
    ],
    ids=["address in message", "outage", "certificate"],
)
def test_errors_of_the_client_keep_their_code_without_the_token(fake: FakeFetcher, raised: RodokmenError) -> None:
    fake.on(address(), raised)

    with pytest.raises(RodokmenError) as error:
        MatriculaAdapter().image(context(fake), ImageRequest(volume=address(), frame=1))

    assert error.value.code == raised.code
    assert TOKEN not in f"{error.value.message}{error.value.hint}"
    assert error.value.__cause__ is None and error.value.__suppress_context__


@pytest.mark.parametrize(
    "url",
    [
        f"https://example.org/image/?csrf={TOKEN}",
        f"https://matricula-online.eu.example.org/?csrf={TOKEN}",
        f"https://evilmatricula-online.eu/?csrf={TOKEN}",
        f"https://img.data.matricula-online.eu@example.org/?csrf={TOKEN}",
        f"https://user@img.data.matricula-online.eu/?csrf={TOKEN}",
        f"https://example.org\\@img.data.matricula-online.eu/?csrf={TOKEN}",
        f"https://img.data.matricula-online.eu:8443/?csrf={TOKEN}",
        f"https://img.data.matricula-online.eu:x/?csrf={TOKEN}",
        f"http://img.data.matricula-online.eu/?csrf={TOKEN}",
        f"https://[img.data.matricula-online.eu/?csrf={TOKEN}",
        f"{HOST}/a b?csrf={TOKEN}",
        f"{HOST}/image/?ctrl=xyz",
        f"{HOST}/image/?csrf=a;b=c",
        "oesterreich/wien/x",
    ],
)
def test_only_image_addresses_of_matricula_are_asked(fake: FakeFetcher, url: str) -> None:
    with pytest.raises(RodokmenError) as error:
        MatriculaAdapter().image(context(fake), ImageRequest(volume=url, frame=1))

    assert error.value.code == "usage"
    assert TOKEN not in f"{error.value.message}{error.value.hint}"
    assert fake.sent == []


def test_permanent_link(fake: FakeFetcher) -> None:
    link = MatriculaAdapter().link(context(fake), "oesterreich/wien/st x/01-01", 12)

    assert link == "https://data.matricula-online.eu/de/oesterreich/wien/st%20x/01-01/?pg=12"
    assert fake.sent == []


@pytest.mark.parametrize("id", [address(), "../x", "a/../b", "a?csrf=1", "", "/"])
def test_permanent_link_needs_a_book_path(fake: FakeFetcher, id: str) -> None:
    with pytest.raises(RodokmenError) as error:
        MatriculaAdapter().link(context(fake), id, 1)

    assert error.value.code == "usage"
    assert TOKEN not in error.value.message


def test_search_and_volume_are_not_supported(fake: FakeFetcher) -> None:
    for call in (
        lambda: MatriculaAdapter().search(context(fake), "x", {}),
        lambda: MatriculaAdapter().volume(context(fake), "x"),
    ):
        with pytest.raises(RodokmenError) as error:
            call()
        assert error.value.code == "not_supported"


def write_list(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "list.txt"
    path.write_text(text, encoding="utf-8")
    return path


def batch(fake: FakeFetcher, tmp_path: Path, text: str) -> BatchResult:
    return download_batch(context(fake), write_list(tmp_path, text), tmp_path / "out" / "book")


def test_batch_downloads_full_pictures_and_reduced_copies(fake: FakeFetcher, tmp_path: Path) -> None:
    wide, narrow = jpeg(), jpeg(800, 600)
    fake.on(address("a"), wide)
    fake.on(address("b"), narrow)
    # what the browser hands over: quoted, with literal "\n", with empty lines
    text = f'"001 {address("a")}\\n2 {address("b")}"\r\n\n  \n'

    result = batch(fake, tmp_path, text)

    assert result.failure is None
    assert [(f.frame, f.path.name, f.small.name, f.downloaded) for f in result.frames] == [
        (1, "book_001.jpg", "book_001_s.jpg", True),
        (2, "book_2.jpg", "book_2_s.jpg", True),
    ]
    assert result.frames[0].path.read_bytes() == wide
    assert fake.urls == [address("a"), address("b")]
    with Image.open(result.frames[0].small) as small:
        assert small.size == (1900, 950)
    with Image.open(result.frames[1].small) as small:
        assert small.size == (800, 600)  # never enlarged


def test_batch_takes_any_whitespace_around_the_number(fake: FakeFetcher, tmp_path: Path) -> None:
    for name in "abc":
        fake.on(address(name), jpeg())
    text = f"  1 {address('a')}\n2   {address('b')}  \n\t3\t{address('c')}\n"

    result = batch(fake, tmp_path, text)

    assert result.failure is None
    assert [f.path.name for f in result.frames] == ["book_1.jpg", "book_2.jpg", "book_3.jpg"]


@pytest.mark.parametrize(
    "line",
    [
        address("b"),
        f"x {address('b')}",
        f"2{address('b')}",
        f"2 {address('b')} {address('c')}",
        f"2 http://img.data.matricula-online.eu/?csrf={TOKEN}",
        f"note {TOKEN}",
        "2",
    ],
)
def test_batch_refuses_a_line_it_cannot_read(fake: FakeFetcher, tmp_path: Path, line: str) -> None:
    with pytest.raises(RodokmenError) as error:
        batch(fake, tmp_path, f"1 {address('a')}\n\n{line}\n4 {address('d')}\n{line}\n")

    assert error.value.code == "usage"
    assert "3, 5" in error.value.message
    assert TOKEN not in f"{error.value.message}{error.value.hint}" and "http" not in error.value.message
    assert fake.sent == []


@pytest.mark.parametrize("again", ["1", "001"])
def test_batch_refuses_two_addresses_of_one_frame(fake: FakeFetcher, tmp_path: Path, again: str) -> None:
    with pytest.raises(RodokmenError) as error:
        batch(fake, tmp_path, f"1 {address('a')}\n2 {address('b')}\n{again} {address('c')}\n")

    assert error.value.code == "usage"
    assert "1 a 3" in error.value.message
    assert TOKEN not in f"{error.value.message}{error.value.hint}"
    assert fake.sent == []


def test_batch_downloads_a_repeated_line_once(fake: FakeFetcher, tmp_path: Path) -> None:
    fake.on(address("a"), jpeg())

    result = batch(fake, tmp_path, f"1 {address('a')}\n1 {address('a')}\n")

    assert (len(result.frames), len(fake.sent), result.failure) == (1, 1, None)


def test_batch_does_not_download_a_stored_frame_again(fake: FakeFetcher, tmp_path: Path) -> None:
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "book_1.jpg").write_bytes(jpeg())

    result = batch(fake, tmp_path, f"1 {address()}\n")

    assert fake.sent == []
    assert [f.downloaded for f in result.frames] == [False]
    assert result.frames[0].small.exists()


def test_batch_stops_at_the_first_error(fake: FakeFetcher, tmp_path: Path) -> None:
    fake.on(address("a"), jpeg())
    fake.on(address("b"), 403)

    result = batch(fake, tmp_path, f"1 {address('a')}\n2 {address('b')}\n3 {address('c')}\n")

    assert [f.frame for f in result.frames] == [1]
    assert result.failure is not None
    assert (result.failure.frame, result.failure.error) == (2, "link_expired")
    assert result.failure.message.endswith("Dávku končím u snímku 2.")
    assert TOKEN not in result.model_dump_json()
    assert fake.urls == [address("a"), address("b")]
    assert files(tmp_path / "out") == ["book_1.jpg", "book_1_s.jpg"]


@pytest.mark.parametrize("stored", [b"", b"<html>", jpeg()[:-100]], ids=["empty", "error page", "truncated"])
def test_batch_downloads_an_incomplete_stored_file_again(fake: FakeFetcher, tmp_path: Path, stored: bytes) -> None:
    data = jpeg()
    fake.on(address(), data)
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "book_1.jpg").write_bytes(stored)

    result = batch(fake, tmp_path, f"1 {address()}\n")

    assert result.failure is None
    assert [f.downloaded for f in result.frames] == [True]
    assert result.frames[0].path.read_bytes() == data


def test_batch_lets_a_stop_of_the_brake_through(fake: FakeFetcher, tmp_path: Path) -> None:
    fake.on(address(), SystemExit(3))

    with pytest.raises(SystemExit):
        batch(fake, tmp_path, f"1 {address()}\n")


@pytest.mark.parametrize("text", [None, "nothing here\n"])
def test_batch_without_a_usable_list(fake: FakeFetcher, tmp_path: Path, text: str | None) -> None:
    path = tmp_path / "missing.txt" if text is None else write_list(tmp_path, text)

    with pytest.raises(RodokmenError) as error:
        download_batch(context(fake), path, tmp_path / "book")

    assert error.value.code == "usage"


def test_response_from_the_image_cache_is_delivered(fake: FakeFetcher, tmp_path: Path) -> None:
    cached = tmp_path / "cached.jpg"
    cached.write_bytes(jpeg())
    fake.on(address(), Response(status=200, url=address(), body=jpeg(), from_cache=True, cache_path=cached))

    result = MatriculaAdapter().image(context(fake), ImageRequest(volume=address(), frame=1, level=0))

    assert (result.path, result.from_cache) == (cached, True)
