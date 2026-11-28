"""The words the voice would misread, respelt for the voice alone.

Mulberry reads a word from its spelling, so a few words come out wrong (TCY #28: "incorrect
pronunciation of particular words"; 1 Oct 2026: "Read Aloud" was said "Red Aloud", "DE" as
the Hindi word). Two fixes, both before the voice only: captions, the board and the timed
text the voice returns keep the written form. Neither is a filter on what the tutor says:
every word stays, spelt the way the voice says it right.

* An acronym is spelt letter by letter: a word of ``acronyms.minLetters`` to ``maxLetters``
  capital letters, standing among words that are not all capitals, is said "P T E". One
  that ``acronyms.saidAsWords`` lists is said as a word (IELTS, TOEFL). A run of words in
  capitals (a heading said as written, "READ ALOUD") is left as it is.
* ``sayAs`` is the one-offs: a phrase the voice reads wrongly from its spelling, matched as
  whole words in any case and given the case it was written in ("Read aloud" is sent as
  "Reed aloud", "READ ALOUD" as "REED ALOUD").
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

#: A word, letters only: "PTE's" is "PTE", then "s".
_WORD = re.compile(r"[A-Za-z]+")
#: The letters after an apostrophe a word runs on through ("DON'T"): only a possessive
#: "'s" leaves the word before it a word of its own.
_RUN_ON = re.compile("['\u2019]([A-Za-z]+)")


def _cased(said: str, written: str) -> str:
    """``said`` in the case ``written`` was in: all capitals, all small, or word by word."""
    if written.isupper():
        return said.upper()
    if written.islower():
        return said.lower()
    words, saids = written.split(), said.split()
    if len(words) != len(saids):
        return said
    return " ".join(
        (s[:1].upper() if w[:1].isupper() else s[:1].lower()) + s[1:]
        for w, s in zip(words, saids, strict=True)
    )


class VoiceSpelling:
    """``speechOut``'s respellings, compiled once per voice (``rumik_tts.TTS``)."""

    def __init__(self, config: Mapping[str, Any]) -> None:
        self._say_as = [
            (re.compile(rf"(?<!\w){re.escape(written)}(?!\w)", re.IGNORECASE), said)
            for written, said in (config.get("sayAs") or {}).items()
        ]
        acronyms = config.get("acronyms") or {}
        self._letters = (
            (int(acronyms["minLetters"]), int(acronyms["maxLetters"])) if acronyms else None
        )
        self._words = frozenset(str(word) for word in acronyms.get("saidAsWords") or ())

    def __call__(self, text: str) -> str:
        for pattern, said in self._say_as:
            text = pattern.sub(lambda found, said=said: _cased(said, found.group(0)), text)
        return self._spelt(text) if self._letters else text

    def _acronym(self, word: str) -> bool:
        low, high = self._letters or (0, 0)
        return word.isupper() and low <= len(word) <= high and word not in self._words

    def _spelt(self, text: str) -> str:
        words = list(_WORD.finditer(text))
        capitals = [len(w.group(0)) > 1 and w.group(0).isupper() for w in words]
        out, at = [], 0
        for index, word in enumerate(words):
            plain = word.group(0)
            if not self._acronym(plain):
                continue
            # A heading said in capitals is a run of them: left as written.
            if (index and capitals[index - 1]) or (
                index + 1 < len(words) and capitals[index + 1]
            ):
                continue
            run_on = _RUN_ON.match(text, word.end())
            if run_on is not None and run_on.group(1).lower() != "s":
                continue  # a word run on through an apostrophe ("CAN'T")
            out.append(text[at : word.start()])
            out.append(" ".join(plain))
            at = word.end()
        out.append(text[at:])
        return "".join(out)
