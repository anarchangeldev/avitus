import os
import threading
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.net.cache import (
    CacheUsage,
    ImageCache,
    cache_key,
    cache_limit,
    cache_root,
    image_suffix,
    is_complete,
    is_complete_file,
    reset_store_count,
)
from tests.rights import deny

JPG = b"\xff\xd8\xff" + b"x" * 10 + b"\xff\xd9"
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 100 + b"IEND\xaeB`\x82"
GIF = b"GIF89a" + b"x" * 10 + b";"
URL = "https://img.example.cz/a.jpg"


@pytest.fixture(autouse=True)
def fresh_counter() -> None:
    reset_store_count()


@pytest.fixture
def images(tmp_path: Path) -> ImageCache:
    return ImageCache(tmp_path / "root", 10**9)


def put(images: ImageCache, key: str, data: bytes, mtime: int) -> Path:
    path = images.path_for_key(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (mtime, mtime))
    return path


@pytest.mark.parametrize(
    "url,key",
    [
        (
            "https://aron.vychodoceskearchivy.cz/api/aron/referencedfiles/abc?_=1793000000",
            "web/aron.vychodoceskearchivy.cz/e0/e05d4204c5b7f220c0038aec558ff4d4da26451b",
        ),
        (
            "http://imgx.example.cz/a/b.jpg;jsessionid=XYZ?b=2&a=1&utm_source=x",
            "web/imgx.example.cz/8c/8c55733be23f6f9110da64119cf575c80aca93c3",
        ),
        (
            "https://Img.Example.cz:8443/t/0_0.jpg?1793123456&q=",
            "web/img.example.cz/52/52574584453d042aa72e29546bad3d00ac997225",
        ),
    ],
)
def test_key_same_as_old_cache(url: str, key: str) -> None:
    assert cache_key(url) == key


def test_key_normalisation() -> None:
    base = cache_key("https://img.example.cz/a.jpg?x=1")
    assert cache_key("http://img.example.cz:80/a.jpg?x=1&PHPSESSID=q&_=5&1793123456") == base
    assert cache_key("https://img.example.cz/a.jpg?x=1&y=2") != base
    assert cache_key("https://img.example.cz/a.jpg?x=1&_=abc") != base
    assert cache_key("https://img.example.cz/a.jpg?x=1&123456789") != base


def test_complete() -> None:
    assert is_complete(JPG)
    assert is_complete(JPG, len(JPG))
    assert is_complete(JPG + b"\0" * 20)
    assert not is_complete(JPG[:-2])
    assert not is_complete(JPG, 99)


def test_complete_png_gif_webp_tiff() -> None:
    assert is_complete(PNG) and not is_complete(PNG[:-8])
    assert not is_complete(PNG + b"x" * 80)
    assert is_complete(GIF) and is_complete(GIF + b"\0\0") and not is_complete(GIF[:-1])
    webp = b"RIFF" + (20).to_bytes(4, "little") + b"WEBP" + b"x" * 16
    assert is_complete(webp) and not is_complete(webp[:-1])
    for tiff in (b"II*\x00abc", b"MM\x00*abc"):
        assert is_complete(tiff) and not is_complete(tiff, 99)


@pytest.mark.parametrize(
    "head,suffix",
    [
        (b"\xff\xd8\xff", ".jpg"),
        (b"\x89PNG\r\n\x1a\n", ".png"),
        (b"GIF8", ".gif"),
        (b"II*\x00", ".tif"),
        (b"MM\x00*", ".tif"),
        (b"\x00\x00\x00\x0cjP  ", ".jp2"),
        (b"\xffO\xffQ", ".j2k"),
        (b"RIFF0000WEBP", ".webp"),
    ],
)
def test_image_suffix(head: bytes, suffix: str) -> None:
    assert image_suffix(head) == suffix


def test_not_image() -> None:
    assert image_suffix(b"<html>zablokovano") is None
    assert not is_complete(b"<html>zablokovano")


def test_complete_file(tmp_path: Path) -> None:
    good = tmp_path / "a.jpg"
    good.write_bytes(b"\xff\xd8\xff" + b"x" * 5000 + b"\xff\xd9")
    assert is_complete_file(good)
    good.write_bytes(b"\xff\xd8\xff" + b"x" * 5000)
    assert not is_complete_file(good)
    assert not is_complete_file(tmp_path / "missing.jpg")


def test_store_and_find(images: ImageCache) -> None:
    stored = images.store(URL, JPG, len(JPG))
    assert stored is not None
    assert stored == images.path_for_key(cache_key(URL) + ".jpg")
    assert stored.read_bytes() == JPG
    os.utime(stored, (1, 1))
    assert images.find("http://img.example.cz/a.jpg?_=1793000000") == stored
    assert stored.stat().st_mtime > 1
    assert images.find("https://img.example.cz/other.jpg") is None
    assert [p.name for p in stored.parent.iterdir()] == [stored.name]


def test_store_only_complete_image(images: ImageCache) -> None:
    assert images.store(URL, JPG[:-2], None) is None
    assert images.store(URL, JPG, len(JPG) + 1) is None
    assert images.store(URL, b"<html>", None) is None
    assert images.usage().files == 0


def test_find_removes_truncated(images: ImageCache) -> None:
    path = put(images, cache_key(URL) + ".jpg", JPG[:-2], 1)
    assert images.find(URL) is None
    assert not path.exists()


def test_find_probes_suffixes_in_order(images: ImageCache) -> None:
    key = cache_key(URL)
    webp = put(images, key + ".webp", b"RIFF" + (4).to_bytes(4, "little") + b"WEBP", 1)
    assert images.find(URL) == webp
    png = put(images, key + ".png", PNG, 1)
    assert images.find(URL) == png
    truncated = put(images, key + ".jpg", JPG[:-2], 1)
    assert images.find(URL) is None  # like the old cache: drop the broken one, do not look further
    assert not truncated.exists() and png.exists()


@pytest.mark.parametrize("key", ["", ".", "/etc/passwd", "../x", "web/../../x", "web/\0"])
def test_key_escaping_root_refused(images: ImageCache, key: str) -> None:
    assert images.store_key(key, JPG) is None
    with pytest.raises(ValueError):
        images.path_for_key(key)


def test_hostile_host_does_not_escape(images: ImageCache) -> None:
    url = "http://../a.jpg"
    assert images.store(url, JPG, None) is None
    assert images.find(url) is None


def test_disk_errors_do_not_raise(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_bytes(b"")
    images = ImageCache(blocker / "root", 1)
    assert images.store_key("a/b.jpg", JPG) is None
    assert images.find(URL) is None
    images.cleanup()
    assert images.usage() == CacheUsage(files=0, bytes=0, limit=1)


def test_failed_replace_leaves_no_temp(images: ImageCache) -> None:
    images.path_for_key("a/b.jpg").mkdir(parents=True)
    assert images.store_key("a/b.jpg", JPG) is None
    assert [p.name for p in images.path_for_key("a").iterdir()] == ["b.jpg"]


def test_cleanup_lru(tmp_path: Path) -> None:
    images = ImageCache(tmp_path, 1000)
    old = put(images, "a/old", b"x" * 400, 1)
    mid = put(images, "b/mid", b"x" * 400, 2)
    new = put(images, "new", b"x" * 400, 3)
    temp = put(images, "a/old.1.2.tmp", b"x" * 5000, 0)
    images.cleanup()
    assert not old.exists()
    assert mid.exists() and new.exists() and temp.exists()


def test_cleanup_goes_down_to_90_percent(tmp_path: Path) -> None:
    images = ImageCache(tmp_path, 1000)
    paths = [put(images, f"f{i:02}", b"x" * 50, i) for i in range(21)]  # 1050 B
    images.cleanup()
    assert [p.exists() for p in paths] == [False] * 3 + [True] * 18


def test_cleanup_keeps_all_under_limit(tmp_path: Path) -> None:
    images = ImageCache(tmp_path, 1000)
    paths = [put(images, f"f{i}", b"x" * 500, i) for i in range(2)]
    images.cleanup()
    assert all(p.exists() for p in paths)


def test_usage(images: ImageCache) -> None:
    put(images, "a/b", b"x" * 7, 1)
    put(images, "c", b"x" * 5, 1)
    put(images, "c.1.2.tmp", b"x" * 100, 1)
    assert images.usage() == CacheUsage(files=2, bytes=12, limit=10**9)


def test_cleanup_on_first_and_every_200th_store(images: ImageCache, monkeypatch: pytest.MonkeyPatch) -> None:
    done = 0
    cleaned: list[int] = []

    def record(_: ImageCache) -> None:
        cleaned.append(done)

    monkeypatch.setattr(ImageCache, "cleanup", record)
    other = ImageCache(images.path_for_key("other"), 1)
    for done in range(1, 402):
        assert (images if done % 2 else other).store_key(f"k{done}", JPG)
    assert cleaned == [1, 201, 401]


def test_concurrent_stores_of_one_key(images: ImageCache, monkeypatch: pytest.MonkeyPatch) -> None:
    cleaned: list[None] = []

    def record(_: ImageCache) -> None:
        cleaned.append(None)

    monkeypatch.setattr(ImageCache, "cleanup", record)
    results: list[Path | None] = []

    def work() -> None:
        for _ in range(100):
            results.append(images.store_key("a/same.jpg", JPG))

    threads = [threading.Thread(target=work) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == [images.path_for_key("a/same.jpg")] * 400
    assert len(cleaned) == 2
    assert [p.name for p in images.path_for_key("a").iterdir()] == ["same.jpg"]


def test_root_and_limit_from_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RODOKMEN_SNIMKY", str(tmp_path / "s"))
    monkeypatch.setenv("RODOKMEN_SNIMKY_GB", "0.5")
    assert cache_root() == tmp_path / "s"
    assert cache_limit() == 512 * 1024**2
    monkeypatch.setenv("RODOKMEN_SNIMKY", "")
    monkeypatch.delenv("RODOKMEN_SNIMKY_GB")
    for home in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(home, str(tmp_path))
    assert cache_root() == tmp_path / ".cache" / "rodokmen_snimky"
    assert cache_limit() == 5 * 1024**3


@pytest.mark.parametrize("value", ["mnoho", "nan", "inf", "-1", "1e300"])
def test_invalid_limit(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("RODOKMEN_SNIMKY_GB", value)
    with pytest.raises(RodokmenError) as error:
        cache_limit()
    assert error.value.code == "config_invalid"


def test_find_key(tmp_path: Path) -> None:
    images = ImageCache(tmp_path, 10**6)
    whole = b"\xff\xd8\xff" + b"x" * 10 + b"\xff\xd9"
    path = images.store_key("ahmp/a.jpg", whole)
    assert path is not None
    os.utime(path, (1, 1))
    assert images.find_key("ahmp/a.jpg") == path and path.stat().st_mtime > 1
    path.write_bytes(whole[:-2])
    assert images.find_key("ahmp/a.jpg") is None and not path.exists()
    assert images.find_key("ahmp/b.jpg") is None and images.find_key("../x.jpg") is None


def test_find_keeps_a_file_it_cannot_read(tmp_path: Path) -> None:
    images = ImageCache(tmp_path, 10**6)
    path = images.store_key("ahmp/a.jpg", JPG)
    assert path is not None
    deny(path)
    assert images.find_key("ahmp/a.jpg") is None
    path.chmod(0o600)
    assert path.read_bytes() == JPG


@pytest.mark.parametrize("host", ["img.data.matricula-online.eu", "Data.Matricula-Online.eu", "matricula-online.eu"])
def test_key_leaves_out_the_one_time_token_of_matricula(host: str) -> None:
    address = f"https://{host}/image/abc/?ctrl=xyz&size=2"
    assert cache_key(f"{address}&csrf=first") == cache_key(f"{address}&csrf=second") == cache_key(address)


@pytest.mark.parametrize(
    "parameter", ["CSRF=1", "csrftoken=1", "xcsrf=1", "ctrl=1"], ids=["capitals", "longer", "prefixed", "ctrl"]
)
def test_key_of_matricula_keeps_other_parameters(parameter: str) -> None:
    address = "https://img.data.matricula-online.eu/image/abc/?size=2"
    assert cache_key(f"{address}&{parameter}") != cache_key(address)


@pytest.mark.parametrize("host", ["img.example.cz", "evilmatricula-online.eu", "matricula-online.eu.example.org"])
def test_key_keeps_the_token_elsewhere(host: str) -> None:
    assert cache_key(f"https://{host}/a.jpg?csrf=first") != cache_key(f"https://{host}/a.jpg?csrf=second")
