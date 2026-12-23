from rodokmen.model.ids import PersonId, ReasoningId
from rodokmen.model.lists import IdRedirect, OldUrl
from rodokmen.storage.lists import decode_old_urls, decode_redirects, encode_old_urls, encode_redirects


def test_old_urls_round_trip() -> None:
    items = (OldUrl(path="/osoby/jan-novak", person=PersonId("os-0001")),)
    b = encode_old_urls(items)
    assert b.endswith(b"\n")
    assert b.startswith(b"[\n {\n")
    assert decode_old_urls(b) == items


def test_redirects_round_trip_and_defaults_omitted() -> None:
    items = (
        IdRedirect(old=PersonId("os-0002"), new=(PersonId("os-0001"),)),
        IdRedirect(
            old=PersonId("os-0004"),
            new=(PersonId("os-0005"), PersonId("os-0006")),
            reasoning=ReasoningId("uv-0001"),
            note="rozdělení",
        ),
    )
    b = encode_redirects(items)
    assert b"reasoning" in b and b.count(b"note") == 1
    assert decode_redirects(b) == items


def test_empty_lists() -> None:
    assert decode_old_urls(encode_old_urls(())) == ()
    assert decode_redirects(encode_redirects(())) == ()
