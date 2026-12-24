"""The preview: files of one edition and an imitation of the login service, only for this computer."""

import http.client
import json
import threading
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.site.model import Edition
from rodokmen.site.preview import Reply, Site, Viewer, serve
from rodokmen.site.release import ReleaseDir
from tests.site.tiny_release import PICTURE, put, tiny_release

POST = {"X-Rodokmen": "1"}


@pytest.fixture
def release(tmp_path: Path) -> ReleaseDir:
    return tiny_release(tmp_path)


def get(site: Site, path: str) -> Reply:
    return site.answer("GET", path, {}, b"")


def data(site: Site, path: str) -> Any:
    return json.loads(get(site, path).body)


def post(site: Site, path: str, fields: object) -> int:
    return site.answer("POST", path, POST, json.dumps(fields).encode()).status


def test_each_level_sees_its_edition(release: ReleaseDir) -> None:
    overview, full = Site(release, Viewer(Edition.PREHLED)), Site(release, Viewer(Edition.VSE))
    assert get(full, "/osoba/os-0001/").status == 200
    missing = get(overview, "/osoba/os-0001/")
    assert missing.status == 404 and "Tady nic není" in missing.body.decode()
    assert get(full, f"/media/{PICTURE}").kind == "image/webp"
    assert get(overview, f"/media/{PICTURE}").status == 404
    assert get(overview, "/?q=x").status == 200


@pytest.mark.parametrize(
    "path",
    ["/../osobni/osoby.json", "/%2e%2e/osobni/osoby.json", "/..%2fosobni/osoby.json", "/media/../x", "//etc/hosts"],
)
def test_nothing_outside_the_edition_is_served(path: str, release: ReleaseDir) -> None:
    assert get(Site(release, Viewer(Edition.VSE)), path).status == 404


def test_confidential_part_is_only_for_who_may_see_it(release: ReleaseDir) -> None:
    name = "b" * 64 + ".webp"
    put(release.confidential / "index.html", "seznam")
    put(release.confidential / "osoba/os-0001/index.html", "podrobnosti")
    put(release.confidential / "soubory" / name, b"x")
    pages = ("/duverne/", "/duverne/osoba/os-0001/", f"/duverne/soubory/{name}")
    allowed = (Viewer(Edition.VSE, confidential=True), Viewer(Edition.VSE, admin=True))
    for viewer in allowed:
        site = Site(release, viewer)
        assert [get(site, p).status for p in pages] == [200] * 3 and data(site, "/api/ja")["confidential"] is True
        for odd in ("/duverne/osoba/os-0002/", "/duverne/../osobni/osoby.json", "/duverne/osoba/", "/duverne/x"):
            assert get(site, odd).status == 404
    for viewer in (Viewer(Edition.VSE), Viewer(Edition.PREHLED), Viewer(Edition.PREHLED, confidential=True)):
        site = Site(release, viewer)
        assert [get(site, p).status for p in (*pages, "/duverne/nic/")] == [403] * 4
        assert data(site, "/api/ja")["confidential"] is False


def test_overview_never_gets_a_person(release: ReleaseDir) -> None:
    site = Site(release, Viewer(Edition.PREHLED, "os-0001"))
    me = data(site, "/api/ja")
    assert me["person"] is None and me["has_person"] is True
    assert get(site, "/api/osoby").status == 403
    assert post(site, "/api/ja/osoba", {"person": "os-0020"}) == 403


def test_this_is_me(release: ReleaseDir) -> None:
    site = Site(release, Viewer(Edition.VSE))
    assert post(site, "/api/ja/kdo-jsem", {"text": " vnučka "}) == 204
    assert data(site, "/api/ja")["claim"] == "vnučka"
    assert post(site, "/api/ja/osoba", {"person": "os-0004"}) == 400
    assert post(site, "/api/ja/osoba", {"person": "os-0020"}) == 200
    assert post(site, "/api/ja/osoba", {"person": "os-0020"}) == 200
    assert post(site, "/api/ja/osoba", {"person": "os-0001"}) == 409
    assert post(site, "/api/ja/kdo-jsem", {"text": "x"}) == 409
    assert data(site, "/api/ja")["person"] == "os-0020"
    assert [a["id"] for a in data(site, "/api/osoby")] == ["os-0001"]
    assert data(site, "/api/ja/osobni")["format"] == 1
    assert post(site, "/api/ja/osoba", {"person": None}) == 200
    assert data(site, "/api/ja")["has_person"] is False


def test_contributions_are_kept_until_the_end(release: ReleaseDir) -> None:
    site = Site(release, Viewer(Edition.VSE))
    assert post(site, "/api/odpoved", {"question": "ot-0001", "text": "Ano", "not_relevant": False}) == 201
    assert post(site, "/api/odpoved", {"question": "ot-0002", "text": "", "not_relevant": True}) == 201
    headers = {**POST, "X-Rodokmen-Question": "ot-0003", "X-Rodokmen-Name": "f%C3%B3.jpg"}
    assert site.answer("POST", "/api/soubor", headers, b"\xff").status == 201
    assert data(site, "/api/otazky") == {"answered": ["ot-0001", "ot-0003"]}
    sent = data(site, "/api/prispevky")
    assert [(s["kind"], s["name"]) for s in sent] == [("file", "fó.jpg"), ("answer", ""), ("answer", "")]
    assert set(sent[0]) == {"id", "at", "kind", "question", "text", "caption", "name", "confidential"}


def test_sender_does_not_get_back_what_they_sent_about_the_living(release: ReleaseDir) -> None:
    site = Site(release, Viewer(Edition.VSE))
    assert data(site, "/api/ja")["contribute_about"] is True
    assert post(site, "/api/zprava", {"text": "tajný vzkaz", "about": "os-0020"}) == 201
    headers = {**POST, "X-Rodokmen-About": "os-0020", "X-Rodokmen-Name": "tajne.jpg", "X-Rodokmen-Caption": "tajne"}
    assert site.answer("POST", "/api/soubor", headers, b"x").status == 201
    assert "tajn" not in get(site, "/api/prispevky").body.decode()
    assert [(s["kind"], s["confidential"]) for s in data(site, "/api/prispevky")] == [("file", True), ("message", True)]
    assert post(site, "/api/zprava", {"text": "x", "about": "os-0004"}) == 400  # nobody living


def test_post_needs_the_header(release: ReleaseDir) -> None:
    assert Site(release, Viewer(Edition.VSE)).answer("POST", "/api/zprava", {}, b'{"text": "x"}').status == 400


def test_website_without_the_service(release: ReleaseDir) -> None:
    site = Site(release, Viewer(Edition.VSE), service=False)
    assert get(site, "/api/ja").status == 502
    assert get(site, "/").status == 200


def test_viewer_has_to_be_somebody_living(release: ReleaseDir) -> None:
    with pytest.raises(RodokmenError, match="os-0004"):
        Site(release, Viewer(Edition.VSE, "os-0004"))


@pytest.fixture
def port(release: ReleaseDir) -> Generator[int]:
    server = serve(Site(release, Viewer(Edition.VSE)), 0)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    yield server.server_port
    server.shutdown()
    thread.join()
    server.server_close()


def ask(port: int, host: str) -> http.client.HTTPResponse:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request("GET", "/", headers={"Host": host})
    response = connection.getresponse()
    response.read()
    connection.close()
    return response


def test_preview_listens_on_localhost_only(port: int, release: ReleaseDir) -> None:
    server = serve(Site(release, Viewer(Edition.VSE)), 0)
    assert server.server_address[0] == "127.0.0.1"
    server.server_close()
    good = ask(port, f"localhost:{port}")
    assert good.status == 200
    assert "script-src 'self'" in str(good.getheader("Content-Security-Policy"))
    assert "connect-src 'self' https://tiles.openfreemap.org " in str(good.getheader("Content-Security-Policy"))
    assert ask(port, f"evil.example:{port}").status == 421  # another website under a name that leads here


def test_taken_port_is_explained(port: int, release: ReleaseDir) -> None:
    with pytest.raises(RodokmenError, match=str(port)):
        serve(Site(release, Viewer(Edition.VSE)), port)
