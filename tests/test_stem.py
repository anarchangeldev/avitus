import pytest

from rodokmen.stem import surname_stem


@pytest.mark.parametrize(
    ("text", "stem"),
    [
        ("Procházka", "prochazk"),
        ("Procházková", "prochazk"),
        ("Novotný", "novotn"),
        ("Novotná", "novotn"),
        ("Němec", "nemc"),
        ("Němcová", "nemc"),
        ("Havel", "havl"),
        ("Testovský", "testovsk"),
        ("Nowaczek", "nowack"),
        ("Łukasz", "lukasz"),
        # literal copy of `zjednodus`: ß -> ss and no rule shortens a double consonant
        ("Groß", "gross"),
        # no Latin letter: the lower-cased text, so that such surnames do not share one empty stem
        (" Иванов ", "иванов"),
        ("\u0419\u043e\u0432", "\u0439\u043e\u0432"),
        ("\u0418\u0306\u043e\u0432", "\u0439\u043e\u0432"),  # the same name with a combining breve
        ("?", ""),
        ("  ", ""),
        ("", ""),
    ],
)
def test_surname_stem(text: str, stem: str) -> None:
    assert surname_stem(text) == stem
