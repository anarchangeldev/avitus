"""Pictures and documents as the website gets them (plan 6, task 10), on invented files."""

import hashlib
import re
import struct
import subprocess
import zlib
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, ImageCms

from rodokmen.model.common import MediaFile
from rodokmen.model.enums import MediaKind, MediaSide
from rodokmen.model.ids import MediaId
from rodokmen.project import Project
from rodokmen.site import media as site_media
from rodokmen.site.media import MediaProblems, prepare_media
from rodokmen.site.model import MediaView
from tests.factories import attr
from tests.project import make_project

SECRET = b"TAJNE"


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "p")
    (project.root / "dokumenty").mkdir()
    return project


@pytest.fixture
def out(tmp_path: Path) -> Path:
    return tmp_path / "media"


def media(
    project: Project,
    name: str,
    number: int = 1,
    kind: MediaKind = MediaKind.PHOTO,
    publish: bool = True,
    side: MediaSide | None = None,
    caption: str | None = None,
) -> MediaFile:
    path = project.root / name
    data = path.read_bytes() if path.is_file() else b""
    return MediaFile(
        id=MediaId(f"so-{number:06d}"),
        kind=kind,
        path=name,
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
        mime="image/jpeg",
        publish=publish,
        side=side,
        caption=caption,
        attribution=attr(),
    )


def picture(project: Project, name: str, size: tuple[int, int] = (60, 40), color: str = "#c03020") -> str:
    Image.new("RGB", size, color).save(project.root / name)
    return name


def chunks(data: bytes) -> list[bytes]:
    """The chunk names of a WebP file."""
    assert data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    names: list[bytes] = []
    at = 12
    while at < len(data):
        (size,) = struct.unpack("<I", data[at + 4 : at + 8])
        names.append(data[at : at + 4])
        at += 8 + size + size % 2
    return names


def outputs(view: MediaView, out: Path) -> list[Path]:
    return [out / url.removeprefix("/media/") for url in (view.url, view.thumb) if url]


def with_everything(project: Project, name: str) -> str:
    """A JPEG with EXIF (with GPS and rotation), XMP, IPTC, a comment and a colour profile."""
    image = Image.new("RGB", (40, 20), "#c03020")
    exif = Image.Exif()
    exif[0x010F] = SECRET.decode()  # Make
    exif[0x0112] = 6  # turn right
    exif.get_ifd(0x8825).update({1: "N", 2: (50.0, 5.0, 1.0), 3: "E", 4: (14.0, 25.0, 2.0)})
    path = project.root / name
    srgb = ImageCms.createProfile("sRGB")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    profile = ImageCms.ImageCmsProfile(srgb).tobytes()  # pyright: ignore[reportUnknownArgumentType]
    image.save(path, exif=exif.tobytes(), comment=SECRET, xmp=b"<x:xmpmeta>" + SECRET, icc_profile=profile)
    iptc = b"Photoshop 3.0\x008BIM\x04\x04\x00\x00\x00\x00\x00\x0a\x1c\x02\x78\x00\x05" + SECRET
    data = path.read_bytes()
    path.write_bytes(data[:2] + b"\xff\xed" + struct.pack(">H", len(iptc) + 2) + iptc + data[2:])
    with Image.open(path) as check:
        assert check.getexif().get_ifd(0x8825) and check.info["icc_profile"]
    return name


def test_picture_loses_exif_and_location(project: Project, out: Path) -> None:
    (view,) = prepare_media(project, [media(project, with_everything(project, "dokumenty/a.jpg"))], out)
    for path in outputs(view, out):
        data = path.read_bytes()
        assert chunks(data) == [b"VP8 "] and SECRET not in data
        with Image.open(path) as result:
            assert not result.getexif() and set(result.info) <= {"loop", "background", "timestamp", "duration"}


def test_rotation_from_exif_is_applied(project: Project, out: Path) -> None:
    (view,) = prepare_media(project, [media(project, with_everything(project, "dokumenty/a.jpg"))], out)
    assert (view.width, view.height) == (20, 40)


def test_view_describes_the_picture(project: Project, out: Path) -> None:
    file = media(project, picture(project, "dokumenty/a.png"), caption="Svatba", side=MediaSide.FRONT)
    (view,) = prepare_media(project, [file], out)
    assert view == MediaView(
        id=file.id,
        kind=MediaKind.PHOTO,
        url=f"/media/{site_media.picture_stem(file)}.webp",
        thumb=f"/media/{site_media.picture_stem(file)}-900.webp",
        width=60,
        height=40,
        caption="Svatba",
        side=MediaSide.FRONT,
    )


def test_large_scan_is_reduced_and_grey(project: Project, out: Path) -> None:
    file = media(project, picture(project, "dokumenty/a.jpg", (3000, 1500)), kind=MediaKind.SCAN)
    (view,) = prepare_media(project, [file], out)
    assert (view.width, view.height) == (2400, 1200)
    sizes: list[tuple[int, int]] = []
    for path in outputs(view, out):
        with Image.open(path) as result:
            sizes.append(result.size)
            red, green, blue = result.convert("RGB").split()
            assert red.tobytes() == green.tobytes() == blue.tobytes()
    assert sizes == [(2400, 1200), (900, 450)]


def test_photo_keeps_its_colour(project: Project, out: Path) -> None:
    (view,) = prepare_media(project, [media(project, picture(project, "dokumenty/a.jpg"))], out)
    with Image.open(outputs(view, out)[0]) as result:
        pixel = result.convert("RGB").getpixel((10, 10))
    assert isinstance(pixel, tuple) and pixel[0] > 150 > pixel[1]


def test_small_picture_is_not_enlarged(project: Project, out: Path) -> None:
    (view,) = prepare_media(project, [media(project, picture(project, "dokumenty/a.jpg"))], out)
    for path in outputs(view, out):
        with Image.open(path) as result:
            assert result.size == (60, 40)


def test_only_the_first_frame_goes_out(project: Project, out: Path) -> None:
    frames = [Image.new("RGB", (30, 30), color) for color in ("white", "black")]
    frames[0].save(project.root / "dokumenty/a.gif", save_all=True, append_images=frames[1:])
    (view,) = prepare_media(project, [media(project, "dokumenty/a.gif")], out)
    with Image.open(outputs(view, out)[0]) as result:
        assert getattr(result, "n_frames", 1) == 1 and min(result.convert("L").tobytes()) > 250


def test_two_conversions_give_the_same_bytes(project: Project, tmp_path: Path) -> None:
    file = media(project, with_everything(project, "dokumenty/a.jpg"))
    first, second = tmp_path / "1", tmp_path / "2"
    views = [prepare_media(project, [file], folder)[0] for folder in (first, second)]
    assert [p.read_bytes() for p in outputs(views[0], first)] == [p.read_bytes() for p in outputs(views[1], second)]


def test_second_run_converts_nothing(project: Project, out: Path) -> None:
    file = media(project, picture(project, "dokumenty/a.jpg"))
    first = prepare_media(project, [file], out)
    before = {p.name: (p.stat().st_ino, p.stat().st_mtime_ns) for p in out.iterdir()}
    assert prepare_media(project, [file], out) == first
    assert {p.name: (p.stat().st_ino, p.stat().st_mtime_ns) for p in out.iterdir()} == before and len(before) == 2


def refused(project: Project, out: Path, *files: MediaFile) -> list[tuple[str, str]]:
    with pytest.raises(MediaProblems) as e:
        prepare_media(project, files, out)
    return [(p.rule, p.entity) for p in e.value.problems]


def test_changed_file_stops_the_release(project: Project, out: Path) -> None:
    file = media(project, picture(project, "dokumenty/a.jpg"))
    prepare_media(project, [file], out)
    picture(project, "dokumenty/a.jpg", color="blue")
    assert refused(project, out, file) == [("media_mismatch", file.id)]


def test_all_problems_are_reported_at_once(project: Project, out: Path) -> None:
    (project.root / "dokumenty/a.txt").write_text("text")
    (project.root / "dokumenty/b.jpg").write_bytes(b"\xff\xd8\xff broken")
    (project.root / "dokumenty/c.eps").write_bytes(b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 10 10\n")
    files = [media(project, f"dokumenty/{n}", i) for i, n in enumerate(("a.txt", "b.jpg", "c.eps", "no.jpg"), 1)]
    assert refused(project, out, *files) == [
        ("media_unsupported", "so-000001"),
        ("media_unsupported", "so-000002"),
        ("media_unsupported", "so-000003"),
        ("media_missing", "so-000004"),
    ]


def test_private_file_never_goes_out(project: Project, out: Path) -> None:
    file = media(project, picture(project, "soukrome/a.jpg"))
    assert refused(project, out, file) == [("media_private", file.id)]
    assert not out.exists() or not list(out.iterdir())


def test_unpublished_file_is_never_prepared(project: Project, out: Path) -> None:
    hidden = media(project, picture(project, "dokumenty/a.jpg"), publish=False)
    server = hidden.model_copy(update={"publish_to_server": True, "id": MediaId("so-000002")})
    gone = media(project, "dokumenty/neni.jpg", 3, publish=False)
    assert prepare_media(project, [hidden, server, gone], out) == ()
    assert not out.exists() or not list(out.iterdir())


def test_the_same_file_twice_is_one_view(project: Project, out: Path) -> None:
    file = media(project, picture(project, "dokumenty/a.jpg"))
    assert len(prepare_media(project, [file, file], out)) == 1


def test_back_stays_next_to_its_front(project: Project, out: Path) -> None:
    files = [
        media(project, picture(project, f"dokumenty/{n}.jpg", color=c), n, side=side)
        for n, c, side in ((2, "red", MediaSide.FRONT), (1, "green", MediaSide.BACK), (3, "blue", None))
    ]
    views = prepare_media(project, files, out)
    assert [(v.id, v.side) for v in views] == [(f.id, f.side) for f in files]


def test_back_of_a_hidden_front_is_no_back_of_another_picture(project: Project, out: Path) -> None:
    files = [
        media(project, picture(project, f"dokumenty/{n}.jpg", color=c), n, publish=publish, side=side)
        for n, c, publish, side in (
            (1, "red", True, MediaSide.FRONT),
            (2, "green", False, MediaSide.FRONT),
            (3, "blue", True, MediaSide.BACK),
        )
    ]
    assert [v.side for v in prepare_media(project, files, out)] == [MediaSide.FRONT, None]


def pdf(project: Project, objects: bytes, name: str = "dokumenty/a.pdf") -> MediaFile:
    (project.root / name).write_bytes(b"%PDF-1.7\n" + objects + b"\n%%EOF\n")
    return media(project, name, kind=MediaKind.DOCUMENT)


def stream(dictionary: bytes, body: bytes) -> bytes:
    return b"2 0 obj\n<< " + dictionary + b" >>\nstream\n" + body + b"\nendstream\nendobj"


def test_pdf_goes_out_unchanged(project: Project, out: Path) -> None:
    objects = b"1 0 obj << /Author () /Title <FEFF> /Subject () /Keywords () /Producer (Skener) >> endobj\n" + stream(
        b"/Filter /FlateDecode", zlib.compress(b"BT (text stranky) Tj ET")
    )
    file = pdf(project, objects)
    (view,) = prepare_media(project, [file], out)
    assert (view.url, view.thumb, view.width, view.height) == (f"/media/{file.sha256}.pdf", None, 0, 0)
    assert (out / f"{file.sha256}.pdf").read_bytes() == (project.root / file.path).read_bytes()


@pytest.mark.parametrize(
    "objects",
    [
        b"1 0 obj << /Author (Jan) >> endobj",
        b"1 0 obj << /Title <FEFF004A> >> endobj",
        b"1 0 obj << /Auth#6Fr (Jan) >> endobj",
        b"1 0 obj << /Subject (Jan) >> endobj",
        b"1 0 obj << /Keywords <FEFF004A> >> endobj",
        b"1 0 obj << /Author 7 0 R >> endobj",
        stream(b"/Type /ObjStm /Filter /FlateDecode", zlib.compress(b"3 0 << /Author (Jan) >>")),
        stream(b"/Type /ObjStm /Filter [/ASCII85Decode /FlateDecode]", b"xxxx"),
        stream(b"/Type /ObjStm /Filter /FlateDecode", b"broken"),
        stream(b"/Type /Metadata /Subtype /XML", b"<dc:creator><rdf:Seq><rdf:li>Jan</rdf:li></rdf:Seq></dc:creator>"),
        stream(b"/Type /Metadata /Subtype /XML", b'<rdf:Description pdf:Author="Jan"/>'),
        stream(b"/Type /Metadata /Subtype /XML", b'<rdf:Description pdf:Keywords="Jan"/>'),
        stream(b"/Type /Metadata /Subtype /XML", b"<dc:description><rdf:li>Jan</rdf:li></dc:description>"),
        stream(b"/Type /Metadata /Subtype /XML", b"<dc:subject><rdf:Bag><rdf:li>Jan</rdf:li></rdf:Bag></dc:subject>"),
        stream(b"/Type /Metadata /Subtype /XML", "<dc:title>Jan</dc:title>".encode("utf-16")),
        b"trailer << /Encrypt 5 0 R >>",
    ],
)
def test_pdf_with_author_or_title_stops_the_release(project: Project, out: Path, objects: bytes) -> None:
    file = pdf(project, objects)
    assert refused(project, out, file) == [("media_metadata", file.id)]
    assert not out.exists() or not list(out.iterdir())


def test_new_kind_or_conversion_gives_the_picture_a_new_name(
    project: Project, out: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Browsers keep a picture for good under its name."""
    name = picture(project, "dokumenty/a.jpg")

    def made(kind: MediaKind) -> str:
        (view,) = prepare_media(project, [media(project, name, kind=kind)], out)
        assert re.fullmatch(r"/media/[0-9a-f]{64}\.webp", view.url)
        assert view.thumb == view.url.replace(".webp", "-900.webp")
        return view.url

    photo, scan = made(MediaKind.PHOTO), made(MediaKind.SCAN)
    assert photo != scan and made(MediaKind.DOCUMENT) == photo
    with Image.open(out / scan.removeprefix("/media/")) as grey:
        pixel = grey.convert("RGB").getpixel((1, 1))
    assert isinstance(pixel, tuple) and pixel[0] == pixel[1] == pixel[2]
    monkeypatch.setattr(site_media, "_QUALITY", 70)
    assert made(MediaKind.PHOTO) != photo


def heic(project: Project, name: str, orientation: int) -> str:
    """As a phone does it: stored on the side, with the place where it was taken."""
    image = Image.new("RGB", (64, 32), "#0000ff")
    image.paste((255, 0, 0), (0, 0, 32, 32))
    exif = Image.Exif()
    exif[0x0112] = orientation
    exif.get_ifd(0x8825).update({1: "N", 2: (50.0, 5.0, 1.0)})
    jpeg = project.root / "dokumenty" / "zdroj.jpg"
    image.save(jpeg, exif=exif, quality=95)
    args = ["/usr/bin/sips", "-s", "format", "heic", str(jpeg), "--out", str(project.root / name)]
    subprocess.run(args, check=True, capture_output=True)
    return name


@pytest.mark.skipif(not Path("/usr/bin/sips").is_file(), reason="HEIC umí otevřít jen macOS")
def test_heic_goes_out_upright_and_without_metadata(project: Project, out: Path) -> None:
    file = media(project, heic(project, "dokumenty/f.heic", 6))
    (view,) = prepare_media(project, [file], out)
    assert (view.width, view.height) == (32, 64)
    with Image.open(outputs(view, out)[0]) as made:
        top, bottom = made.convert("RGB").getpixel((5, 5)), made.convert("RGB").getpixel((5, 59))
        assert not made.getexif()
    assert isinstance(top, tuple) and isinstance(bottom, tuple) and top[0] > 200 and bottom[2] > 200
    assert not {b"EXIF", b"XMP "} & set(chunks(outputs(view, out)[0].read_bytes()))


@pytest.mark.parametrize("tool", ["/nikde/sips", "/usr/bin/false"])
def test_heic_nobody_can_open_says_what_to_convert(
    project: Project, out: Path, tool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project.root / "dokumenty" / "f.heic").write_bytes(b"\0\0\0$ftypheic\0\0\0\0mif1 nothing more")
    monkeypatch.setattr(site_media, "_SIPS", Path(tool))
    with pytest.raises(MediaProblems) as caught:
        prepare_media(project, [media(project, "dokumenty/f.heic")], out)
    (problem,) = caught.value.problems
    assert problem.rule == "media_heic" and "dokumenty/f.heic" in problem.message
    assert "JPEG" in (problem.hint or "")


def jpeg(exif: Image.Exif | None = None, xmp: bytes | None = None) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (8, 8)).save(buffer, "JPEG", exif=exif or b"", xmp=xmp or b"")
    return buffer.getvalue()


def located(**ifd: object) -> Image.Exif:
    exif = Image.Exif()
    exif[0x010F] = "Telefon"
    exif.get_ifd(0x8825).update(ifd or {1: "N", 2: (50.0, 5.0, 1.0), 3: "E", 4: (14.0, 25.0, 2.0)})  # pyright: ignore[reportCallIssue, reportArgumentType]
    return exif


def tagged(tag: int) -> Image.Exif:
    exif = Image.Exif()
    exif[tag] = "Jan"
    return exif


def iptc(dataset: int, text: bytes) -> bytes:
    """A JPEG with one text of IPTC."""
    said = b"\x1c\x02" + bytes([dataset]) + len(text).to_bytes(2) + text
    block = b"Photoshop 3.0\0" + b"8BIM\x04\x04\0\0" + len(said).to_bytes(4) + said
    return b"\xff\xd8\xff\xed" + (len(block) + 2).to_bytes(2) + block + b"\xff\xd9"


_DCT = b"/Type /XObject /Subtype /Image /Filter /DCTDecode"


@pytest.mark.parametrize(
    "objects",
    [
        stream(_DCT, jpeg(located())),
        stream(b"/Subtype /Image /Filter [/FlateDecode /DCTDecode]", zlib.compress(jpeg(located()))),
        stream(_DCT, jpeg(tagged(0x013B))),
        stream(_DCT, jpeg(xmp=b'<x><rdf:Description exif:GPSLatitude="50,5N"/></x>')),
        stream(_DCT, iptc(120, b"Jan u domu")),
        stream(_DCT, iptc(25, b"Jan")),
        stream(_DCT, b"\xff\xd8\xff\xe1\x00\x10Exif\0\0II*\0\xff\xff\xff\x7f"),
        stream(b"/Subtype /Image /Filter [/ASCII85Decode /DCTDecode]", b"s4IA0"),
    ],
)
def test_pdf_with_a_picture_that_says_where_or_who_stops_the_release(
    project: Project, out: Path, objects: bytes
) -> None:
    file = pdf(project, objects)
    assert refused(project, out, file) == [("media_metadata", file.id)]
    assert not out.exists() or not list(out.iterdir())


def test_pdf_with_empty_iptc_goes_out(project: Project, out: Path) -> None:
    file = pdf(project, stream(_DCT, iptc(120, b"")) + stream(_DCT, iptc(0, b"\0\2")))  # its version is no text
    assert len(prepare_media(project, [file], out)) == 1


def test_pdf_with_a_plain_picture_goes_out(project: Project, out: Path) -> None:
    plain_exif = Image.Exif()
    plain_exif[0x010F] = "Skener"
    plain_exif.get_ifd(0x8825).update({0: b"\x02\x03\x00\x00"})  # a version of GPS and no place
    file = pdf(project, stream(_DCT, jpeg(plain_exif)))
    (view,) = prepare_media(project, [file], out)
    assert view.url == f"/media/{file.sha256}.pdf"
