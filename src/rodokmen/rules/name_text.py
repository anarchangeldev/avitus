"""A text read for names: its words and sentences, with the marks taken out."""

import re
from typing import Final, NamedTuple

from rodokmen.model.ids import EntityId, PersonId
from rodokmen.model.text import replace_marks
from rodokmen.rules.name_forms import fold

# letters and digits with combining marks and invisible characters inside; not `_`, which is markup
WORD: Final = re.compile("(?:[^\\W_][\u0300-\u036f\u00ad\u200b-\u200d\u2060\ufeff]*)+")
_ALONE: Final = frozenset("aikosuvz")  # letters that are words
_LISTED: Final = re.compile(r"\s*[,&/+]\s*")
_BREAK: Final = re.compile(r"[!?;]\s|\n[^\S\n]*\n")
_FULL_STOP: Final = re.compile(r"\.\s")
_ABBREVIATIONS: Final = re.compile(
    "roz|nar|zem|zemr|ml|st|sv|tzv|vd|ov|prov|tel|mob|ing|arch|mgr|bc|dr|mudr|judr|phdr|rndr|mvdr|thdr|doc|prof|csc|phd"
)


class Word(NamedTuple):
    folded: str
    start: int
    end: int
    sentence: int
    capital: bool
    listed: bool  # a comma parts it from the word before
    initial: bool  # „E.“; without the full stop only a letter that is no preposition: „E Nováková“, not „U Nováků“

    @property
    def is_mark(self) -> bool:
        """It stands where a mark was."""
        return len(self.folded) > 3 and not self.folded.strip("x")


class Text(NamedTuple):
    words: list[Word]
    sentences: list[tuple[int, int]]


def without_marks(text: str) -> tuple[str, list[tuple[PersonId, int, int]]]:
    """Every mark replaced by a word of the same length that no name has, and the marks of persons with their places."""
    marks: list[tuple[PersonId, int, int]] = []
    at = 0

    def replace(id: EntityId, own: str | None, form: str | None) -> str:
        nonlocal at
        mark = f"{{{id}{'' if own is None else f'|{own}'}{'' if form is None else f':{form}'}}}"
        start = text.index(mark, at)
        at = start + len(mark)
        if isinstance(id, PersonId):
            marks.append((id, start, at))
        return f" {'X' * (len(mark) - 2)} "

    return replace_marks(text, replace), marks


def read_text(text: str) -> Text:
    words: list[Word] = []
    sentences: list[tuple[int, int]] = []
    begin = 0
    previous: re.Match[str] | None = None
    for match in WORD.finditer(text):
        listed = False
        # one character between two words, mostly a space, ends no sentence
        if previous is not None and text[previous.end() : match.start()] != " ":
            if (end := _sentence_end(text, previous, match)) is not None:
                sentences.append((begin, end))
                begin = end
            listed = _LISTED.fullmatch(text, previous.end(), match.start()) is not None
        word = match[0]
        folded, capital = fold(word), word[0].isupper()
        initial = capital and len(folded) == 1 and (text[match.end() : match.end() + 1] == "." or folded not in _ALONE)
        words.append(Word(folded, match.start(), match.end(), len(sentences), capital, listed, initial))
        previous = match
    sentences.append((begin, len(text)))
    return Text(words, sentences)


def _sentence_end(text: str, before: re.Match[str], after: re.Match[str]) -> int | None:
    """Where a sentence ends between two words. A full stop does not end it after an abbreviation or the number of a
    day, nor before a small letter or a digit („nar. 1987“)."""
    start, stop = before.end(), after.start()
    if stop - start < 2:
        return None
    if (end := _BREAK.search(text, start, stop)) is not None:
        return end.end()
    if (end := _FULL_STOP.search(text, start, stop)) is None:
        return None
    word, following = before[0], after[0][0]
    short = len(fold(word)) == 1 or (word.isdigit() and len(word) < 3) or _ABBREVIATIONS.fullmatch(fold(word))
    return None if short or following.islower() or following.isdigit() else end.end()


def sentence_at(read: Text, place: int) -> int:
    return next(n for n, (_, end) in enumerate(read.sentences) if place < end)
