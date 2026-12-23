"""Texts of a CBOR value (RFC 8949): what the search index of pagefind is written in."""

import struct
from typing import Final

_DEEPEST: Final = 100
_BREAK: Final = 0xFF


def cbor_texts(data: bytes) -> list[str]:
    """Every text in the one value `data` holds; ValueError when it is not whole and valid."""
    texts: list[str] = []
    end = _item(data, 0, texts, 0)
    if end != len(data):
        raise ValueError("za koncem něco zbývá")
    return texts


def _item(data: bytes, at: int, texts: list[str], depth: int) -> int:
    if at >= len(data) or depth > _DEEPEST:
        raise ValueError("neúplný soubor")
    major, info = data[at] >> 5, data[at] & 31
    endless = info == 31 and major in (2, 3, 4, 5)
    size, at = (0, at + 1) if endless else _argument(data, at + 1, info)
    match major:
        case 2 | 3 if endless:  # pieces until the break
            pieces: list[str] = []
            while data[at : at + 1] != bytes([_BREAK]):
                at = _item(data, at, pieces, depth + 1)
            texts.append("".join(pieces))
            return at + 1
        case 2 | 3:
            piece = data[at : at + size]
            if len(piece) != size:
                raise ValueError("neúplný text")
            # bytes may be a text too; UnicodeDecodeError is a ValueError
            texts.append(piece.decode("utf-8", "strict" if major == 3 else "replace"))
            return at + size
        case 4 | 5 if endless:
            while data[at : at + 1] != bytes([_BREAK]):
                at = _item(data, at, texts, depth + 1)
            return at + 1
        case 4 | 5:
            for _ in range(size * (major - 3)):
                at = _item(data, at, texts, depth + 1)
            return at
        case 6:
            return _item(data, at, texts, depth + 1)
        case _:  # a number or a simple value
            return at


def _argument(data: bytes, at: int, info: int) -> tuple[int, int]:
    if info < 24:
        return info, at
    if info > 27:
        raise ValueError("neznámý zápis")
    size = 1 << (info - 24)
    piece = data[at : at + size]
    if len(piece) != size:
        raise ValueError("neúplné číslo")
    return int(struct.unpack({1: ">B", 2: ">H", 4: ">I", 8: ">Q"}[size], piece)[0]), at + size
