"""Text measures shared by the compiler's validator and the harnesses.

Deterministic and model-free, so a lesson is rejected for the same reason in production
that a harness reports it. ``similarity`` is content-word overlap with light stemming and
number normalisation ("thirty to forty" equals "30-40"); ``copy_share`` is the share of a
text's six-word runs found verbatim in another.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tutor_agent.lesson.source import Paragraph

COPY_NGRAM = 6

_STOP = frozenset(
    """a an and are as at be but by can do does for from has have how i if in into is it
    its just me my not of on or so that the their them then there these this those to up
    us was we were what when where which while who why will with you your you're it's
    let's let lets okay ok right now here also very really""".split()
)
_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_NUMBER_WORDS = (
    {
        word: str(value)
        for value, word in enumerate(
            "zero one two three four five six seven eight nine ten eleven twelve thirteen "
            "fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
        )
    }
    | {
        word: str(value)
        for value, word in zip(
            range(30, 100, 10), "thirty forty fifty sixty seventy eighty ninety".split()
        )
    }
    | {"hundred": "100", "thousand": "1000", "once": "1", "twice": "2"}
)
#: The number words ``words`` reads as figures ("forty" is "40"), for the fidelity block.
NUMBER_WORDS = _NUMBER_WORDS
_SUFFIXES = ("ations", "ation", "ings", "ing", "ers", "ed", "es", "er", "ly", "s", "e")


def words(text: str) -> list[str]:
    return [_NUMBER_WORDS.get(word, word) for word in _WORD.findall(text.casefold())]


def _stem(word: str) -> str:
    for suffix in _SUFFIXES:
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def content_terms(text: str) -> set[str]:
    return {_stem(word) for word in words(text) if word not in _STOP}


def similarity(a: str, b: str) -> float:
    left, right = content_terms(a), content_terms(b)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE.split(text.strip()) if part.strip()]


def _ngrams(tokens: Sequence[str], n: int) -> set[tuple[str, ...]]:
    return {tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


def copy_share(text: str, source: str, n: int = COPY_NGRAM) -> float:
    grams = _ngrams(words(text), n)
    if not grams:
        return 0.0
    return round(len(grams & _ngrams(words(source), n)) / len(grams), 3)


def word_count(text: str) -> int:
    return len(re.findall(r"[\w'’-]+", text))


def uncovered_skips(
    skipped: Iterable[Paragraph], taught_text: str, *, min_words: int, covered_share: float
) -> list[str]:
    """Ids of skipped paragraphs that the lesson would silently lose.

    Practice (what the learner does) is never skippable. A heading, a short line, or a
    paragraph whose content words mostly appear in the taught text (a summary or reference
    box) may be skipped. Anything else carries teaching no segment covers.
    """
    taught = content_terms(taught_text)
    dropped = []
    for paragraph in skipped:
        if paragraph.practice:
            dropped.append(paragraph.id)
            continue
        terms = content_terms(paragraph.text)
        if paragraph.kind == "heading" or len(terms) < min_words:
            continue
        if len(terms & taught) / len(terms) < covered_share:
            dropped.append(paragraph.id)
    return dropped


def content_sequence(text: str) -> list[str]:
    """The content words of ``text`` in the order they are said, stemmed, stop words set
    aside: what an in-order match against a passage or a script compares."""
    return [_stem(word) for word in words(text) if word not in _STOP]


def content_words(text: str) -> list[str]:
    """The content words of ``text`` as said, in order, stop words set aside: the words
    ``content_sequence`` stems, for naming what was missed in the document's own words."""
    return [word for word in words(text) if word not in _STOP]


_RUN_WORDS = re.compile(r"[\w'’-]+", re.UNICODE)


def reveals(text: str, secrets: Iterable[str], *, run: int, whole: bool = False) -> bool:
    """Whether ``text`` gives a secret away: it carries ``run`` consecutive words of one,
    or (``whole``) is one of them word for word. The task guard and the lesson's open
    question guard share it."""
    found = [w.casefold() for w in _RUN_WORDS.findall(text)]
    if not found:
        return False
    for secret in secrets:
        hidden = [w.casefold() for w in _RUN_WORDS.findall(secret)]
        if not hidden:
            continue
        if whole and found == hidden:
            return True
        if len(hidden) < run:
            continue
        runs = {tuple(hidden[i : i + run]) for i in range(len(hidden) - run + 1)}
        if any(tuple(found[i : i + run]) in runs for i in range(len(found) - run + 1)):
            return True
    return False
