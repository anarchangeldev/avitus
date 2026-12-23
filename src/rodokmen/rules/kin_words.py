"""Czech words of kinship in all their forms („babička“, „s prababičkou“): the given name after one is of a relative."""

import re
from typing import Final

_ENDING: Final = "(?:|a|e|i|o|u|y|em|ou|ovi|ove|um|am|ech|ach|ich|im|imi|ami|mi|uv|ova|ovo|in|ina|ino)"
_STEMS: Final = (
    # parents and grandparents
    *("matk", "matc", "matek", "mamk", "mamc", "maminc", "mamink", "maminek", "otec", "otc", "tatink", "tatinc"),
    *("tatinek", "tatk", "rodic", "prarodic", "babick", "babicc", "babicek", "bab", "ded", "dedeck", "dedecc"),
    *("dedecek", "dedk"),
    # children
    *("syn", "synk", "synek", "synack", "synacek", "dcer", "dcerusk", "dcerusc", "dcerk", "dit", "ditet", "det"),
    *("dvojcat", "vnuk", "vnuc", "vnuck", "vnucc", "vnucek", "vnoucat", "potomk", "potomek"),
    # brothers, sisters and theirs
    *("bratr", "bratrick", "bratricek", "sestr", "sester", "sestrick", "sestricc", "segr", "sourozenc", "sourozenec"),
    *("bratranc", "bratranec", "sestrenic", "stryc", "stryck", "strycek", "strejd", "tet", "tetick", "teticc", "tetk"),
    *("neter", "synovc", "synovec", "ujc", "ujec"),
    # by marriage
    *("manzel", "manzelk", "manzelc", "manzelek", "chot", "zen", "partner", "partnerk", "partnerc", "druzk", "druzc"),
    *("snoubenc", "snoubenec", "snoubenk", "tchan", "tchyn", "zet", "snach", "snas", "svagr", "svagrov", "nevest"),
    *("pribuzn", "kmotr", "kmotrick"),
)
# some forms only: without diacritics the others are common words („mám Evu“, „může Eva“, „tato Eva“)
_WORDS: Final = "mama|mamy|mamu|mamou|mami|tata|taty|tatu|tatou|tatovi|muz|muzi|muzem|muzum|vnouce|dvojce|detmi"
_KIN: Final = re.compile(rf"(?:pra)*(?:(?:{'|'.join(_STEMS)}){_ENDING}|{_WORDS})")


def is_kin_word(folded: str) -> bool:
    """Of a folded word (`name_forms.fold`)."""
    return _KIN.fullmatch(folded) is not None
