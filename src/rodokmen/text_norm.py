"""Text folded for searching: lower case, no diacritics, single spaces."""

import unicodedata


def normalize(text: str) -> str:
    """Dvořáčková -> dvorackova: decomposes by NFKD and drops the combining marks."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(plain.lower().split())
