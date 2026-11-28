"""Hindi the voice can read: Devanagari written out in Latin letters.

The voice reads nothing but Latin letters: a Devanagari word is heard as silence. A lesson
taught in Hindi or Hinglish asks for Latin letters on its LANGUAGE line; nothing else in the
prompt does, because code writes out every Devanagari run a turn carries, for the voice and
the board alike, instead of losing the words. Each letter becomes its
Latin reading, and the inherent vowel is dropped where speech drops it ("पकड़ा" is "pakda",
"समझ" is "samajh"). It is a guard for the voice, not a transliteration standard.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_RUN = re.compile(r"[ऀ-ॿ]+")
_TRAILING_RUN = re.compile(r"[ऀ-ॿ]+$")

_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v", "ळ": "l",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
}  # fmt: skip
#: A consonant with a dot under it: the sounds Hindi took from Persian and English.
_DOTTED = {"क": "q", "ख": "kh", "ग": "g", "ज": "z", "ड": "d", "ढ": "dh", "फ": "f"}
_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "i", "उ": "u", "ऊ": "oo", "ऋ": "ri",
    "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o", "ऍ": "e",
}  # fmt: skip
_SIGNS = {
    "ा": "aa", "ि": "i", "ी": "i", "ु": "u", "ू": "oo", "ृ": "ri",
    "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॉ": "o", "ॅ": "e",
}  # fmt: skip
_NASAL = ("ं", "ँ")
_VISARGA, _HALANT, _DOT = "ः", "्", "़"
_STOPS = {"।": ".", "॥": "."}
_DIGITS = {chr(0x0966 + value): str(value) for value in range(10)}
_LABIALS = ("p", "ph", "b", "bh", "m")
#: Words whose spelling and speech differ, as they are typed on a phone.
_AS_SPOKEN = {"यह": "yeh", "वह": "woh", "ये": "ye", "वो": "wo"}


@dataclass
class _Syllable:
    consonant: str
    #: The vowel written on it; None is the inherent "a", "" is none at all.
    vowel: str | None
    tail: str = ""
    letter: str = ""


def _syllables(word: str) -> list[_Syllable]:
    found: list[_Syllable] = []
    for char in word:
        last = found[-1] if found else None
        if char in _CONSONANTS:
            found.append(_Syllable(_CONSONANTS[char], None, letter=char))
        elif char in _VOWELS:
            found.append(_Syllable("", _VOWELS[char]))
        elif last is None:
            continue
        elif char == _DOT:
            last.consonant = _DOTTED.get(last.letter, last.consonant)
        elif char in _SIGNS:
            last.vowel = _SIGNS[char]
        elif char == _HALANT:
            last.vowel = ""
        elif char in _NASAL:
            last.tail += "n"
        elif char == _VISARGA:
            last.tail += "h"
    return found


def _drop_unspoken(found: list[_Syllable]) -> None:
    """The inherent "a" is silent at the end of a word, and between two sounded syllables."""
    for index in range(len(found) - 1, 0, -1):
        this = found[index]
        if this.vowel is not None or this.tail:
            continue
        if index == len(found) - 1:
            this.vowel = ""
            continue
        after, before = found[index + 1], found[index - 1]
        if after.consonant and after.vowel != "" and before.vowel != "":
            this.vowel = ""


def _word(word: str) -> str:
    if word in _AS_SPOKEN:
        return _AS_SPOKEN[word]
    found = _syllables(unicodedata.normalize("NFD", word))
    _drop_unspoken(found)
    said = []
    for index, syllable in enumerate(found):
        vowel = "a" if syllable.vowel is None else syllable.vowel
        last = index == len(found) - 1
        if vowel == "aa" and last and syllable.consonant and not syllable.tail:
            vowel = "a"  # "karna", "kya": a long final vowel is typed short
        tail = syllable.tail
        if tail == "n":
            following = found[index + 1].consonant if not last else ""
            if vowel == "e" and last:
                vowel = "ei"  # "mein"
            elif following in _LABIALS:
                tail = "m"  # "sambhav"
        said.append(syllable.consonant + vowel + tail)
    return "".join(said)


def _run(match: re.Match[str]) -> str:
    said, word = [], ""
    for char in match.group():
        if char in _STOPS or char in _DIGITS:
            said.append(_word(word) + (_STOPS.get(char) or _DIGITS[char]))
            word = ""
        else:
            word += char
    said.append(_word(word))
    return "".join(said)


def romanise(text: str) -> str:
    """``text`` with every Devanagari word written in Latin letters; other text untouched."""
    return _RUN.sub(_run, text) if _RUN.search(text) else text


class Romaniser:
    """``romanise`` for a stream split at arbitrary points: a word is held until it ends."""

    def __init__(self) -> None:
        self._held = ""
        #: Devanagari runs written out so far: how often the guard was needed.
        self.written_out = 0

    def feed(self, text: str) -> str:
        buffer = self._held + text
        trailing = _TRAILING_RUN.search(buffer)
        cut = trailing.start() if trailing else len(buffer)
        self._held = buffer[cut:]
        return self._say(buffer[:cut])

    def flush(self) -> str:
        held, self._held = self._held, ""
        return self._say(held)

    def _say(self, text: str) -> str:
        self.written_out += len(_RUN.findall(text))
        return romanise(text)
