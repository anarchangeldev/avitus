import pytest

from rodokmen.text_norm import normalize


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Dvořáčková ", "dvorackova"),
        ("  Jan \t Nepomuk\n", "jan nepomuk"),
        ("Jan\u00a0Křtitel", "jan krtitel"),
        ("ŽOFIE", "zofie"),
        ("Zofie\u0301", "zofie"),
        ("", ""),
    ],
)
def test_normalize(text: str, expected: str) -> None:
    assert normalize(text) == expected
