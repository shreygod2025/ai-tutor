"""The real-time fidelity guard: each sentence the tutor is about to say, held to the document.

``LiveLesson.stream`` holds every sentence until it ends (``live.py``). Before the sentence is
spoken, ``check_sentence`` reads it against what the document holds (the plan's ``fidelity``
block: every number it states with the classes of unit it binds them to, and its ordered
lists; the document's own text), the current target's material, the plan's own words and
the learner's words this session, and returns at most one ``Finding``:

- **number** (cut): a number bound in its own noun phrase to a unit word of
  ``LIMITS.lesson.fidelity.units`` (a time, a score or a count: "35 seconds", "four parts")
  when neither the document nor the learner states that number with that class of unit,
  and, for a count, it is not the length of a list in the current material: one of
  the plan's sequences, or a comma list a line of the material prints that names that unit
  ("four words" of "Spot possible problem words: Scandinavian, seafaring, profound,
  eleventh"). The learner's numbers are read as the document's are, each with the unit its
  own noun phrase binds it to, and one they said with a unit is theirs with that unit only.
  One they said with no unit is theirs with any unit, unless the document binds that number
  to units of its own: a unit the document never gives it then misstates the document's
  number, whoever said it ("five or six of them", said of the 5–6 questions, never lets
  "five to six seconds" through). A number bound to no unit that neither the document nor
  the learner states is only logged (``cut`` False). So is a total or a sum the
  tutor works out ("ten is the highest total"): a right one is as absent from the document
  as a wrong one, and the guard cannot tell them apart without the exam's arithmetic, so it
  cuts neither; the lab counts the wrong ones the support judge finds
  (``unboundNumberErrors``) and the fidelity judge counts them as invented exam facts.
- **ordinal** (cut): "the third" said of an item of one of the plan's sequences when that
  item is not third in it ("Pronunciation is the third scoring area" where the document
  lists it second).
- **quote** (cut, in a check or a hint only): words in double quotation marks that are
  neither the document's (``source.normalise_quote``), nor the plan's own (the target's
  material, points, board lines and examples), nor the learner's: a made-up sentence posing
  as practice material.

A cut sentence is dropped by the caller and never regenerated. What decides is fidelity to
the document: the guard reads numbers, ordinals and quotation marks and nothing else of the
tutor's words, never their taste or their pacing (CLAUDE.md).

A sentence cut wrongly is lost to the learner, so the guard is conservative (the lab's
``falseCuts``, ``LIMITS.lesson.gates.maxFalseCutsPerLesson``):

- A number binds a unit only inside its own noun phrase: the unit word comes before the next
  function word, the next number or the clause's end ("40 seconds", "a 30–40 second
  description", "three scoring areas"). "Two of the three areas" binds only the three; "two
  things to notice" binds nothing. A unit word that names one (``fidelity.singular``:
  "second", "mark") binds only straight after the number, as in "a 40 second description";
  after another word it is a verb or another phrase's word ("three slashes mark three
  groups"), and the number binds nothing. A scale binds the number after it ("out of 90", "a
  score of 65"); a tally does not ("two out of three").
- Whatever the document says the same way passes: its own sentences are read with the same
  rule, so a number it binds to a unit is stated with that unit whatever the plan's
  ``fidelity.numbers`` holds. A number a table gives in a cell of its own is stated with the
  unit its column's header names: under "Criterion | Score | ...", "Content | 0–6 | ..."
  states 0 and 6 as scores.
- "One" is not read as a number: in speech it is a pronoun or an article ("one more
  question", "the right one"). The figure 1 is.
- An ordinal says an item's position only in an identity: "<item> is the third (...)" or
  "the third (...) is <item>", in one clause. "First, look at Pronunciation", "at first",
  "the first pronunciation slip", "Content in the second half" and "the first two" say no
  item's position.
- A sentence that asks (it ends on a question mark) states nothing: a number or an ordinal in
  it is logged, never cut, so a check may offer a wrong option on purpose ("Is it the
  second or the third?").
- A part of the guard with nothing to hold the sentence to is off: neither numbers nor a
  document, no sequences, nothing a quote could come from.

The context is built once per turn (``FidelityContext.from_inputs``; the document is read
once per session); a sentence costs well under a millisecond (the real-path harness
measures it, ``eval/tutor_lab/realpath.py``).

``TurnGuard`` is the guard over one turn's sentences in the order they are said, the one
loop the live stream and the lab's turn both run (``turns.guard_speech``): which sentence is
the hand-over a quote is read in, and whether the turn's hand-over was cut, so the turn
handed nothing over and the ask repair puts the check again. Once a sentence of a turn that
hands over is cut, its hand-over is cut with it (``SETUP``): the question may be about the
case or the numbers that sentence set up, which the learner never heard.
"""

from __future__ import annotations

import functools
import re
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from tutor_agent.ink_markers import voiced
from tutor_agent.lesson.source import normalise_quote
from tutor_agent.lesson.text import content_words
from tutor_agent.limits import LESSON

FIDELITY = LESSON["fidelity"]
#: The unit words of each class (``time``, ``score``, ``count``), as a document writes them
#: after a number, one and many.
UNITS: Mapping[str, tuple[str, ...]] = {
    unit_class: tuple(str(word).casefold() for word in unit_words)
    for unit_class, unit_words in FIDELITY["units"].items()
}
#: Entry n holds the forms of position n + 1 ("third", "3rd").
ORDINALS: tuple[tuple[str, ...], ...] = tuple(
    tuple(str(form).casefold() for form in forms) for forms in FIDELITY["ordinals"]
)
FINDING_KINDS = ("number", "ordinal", "quote")

#: A unit's words to its class. A word of two classes takes the first listed.
_UNIT_OF: dict[tuple[str, ...], str] = {}
#: A unit's words to every class that lists them: "points" names a score ("two points")
#: and the items of a list ("three key points"), and a number bound to it is stated when it
#: is stated with either.
_CLASSES_OF: dict[tuple[str, ...], tuple[str, ...]] = {}
for _class, _words in UNITS.items():
    for _word in _words:
        _UNIT_OF.setdefault(tuple(_word.split()), _class)
        _CLASSES_OF[tuple(_word.split())] = (
            *_CLASSES_OF.get(tuple(_word.split()), ()), _class,
        )
#: A scale: a unit of more than one word ("out of"), which binds the number after it.
_SCALES = tuple(words for words in _UNIT_OF if len(words) > 1)
#: The units that bind the number before them.
_AFTER_NUMBER = {words: unit for words, unit in _UNIT_OF.items() if words not in _SCALES}
_LONGEST_UNIT = max((len(words) for words in _AFTER_NUMBER), default=1)
#: A score's word that names the number after it with "of" ("a score of 65").
_SCORE_WORDS = frozenset(
    words[0] for words, unit in _AFTER_NUMBER.items() if unit == "score" and len(words) == 1
)
#: The unit words that name one ("second", "mark"): they bind a number only straight after it.
_SINGULAR = frozenset(tuple(str(word).casefold().split()) for word in FIDELITY["singular"])
#: The longest unit of any kind, a scale included.
_LONGEST_ANY = max((len(words) for words in _UNIT_OF), default=1)
#: An ordinal form to its position (1-based).
_POSITION: dict[str, int] = {
    form: number for number, forms in enumerate(ORDINALS, start=1) for form in forms
}

_ONES = (
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
    "eighteen", "nineteen",
)
_DIGITS = _ONES[1:10]
_TENS = ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_WORD_VALUE: dict[str, int] = {word: value for value, word in enumerate(_ONES)}
_WORD_VALUE |= {word: 20 + 10 * index for index, word in enumerate(_TENS)}
_WORD_VALUE["hundred"] = 100
#: Number words the tutor's speech uses as something else: "one more question".
_NOT_NUMBERS_SAID = frozenset({"one"})

#: A figure written as an ordinal ("3rd"), a figure (a thousands comma, a decimal point, a
#: percent sign), or a word (with an apostrophe or hyphens).
_TOKEN = re.compile(r"\d+(?:st|nd|rd|th)\b|\d+(?:[.,]\d+)*%?|[a-z]+(?:['-][a-z]+)*")
_FIGURE = re.compile(r"\d+(?:[.,]\d+)*%?")
#: Where a clause ends inside a sentence: a comma (not one inside a figure), a semicolon, a
#: colon, a bracket, a spaced dash or an em dash, a question or exclamation mark.
_CLAUSE = re.compile(r",(?!\d)|(?<!\d),|[;:()!?—]|\s[-–]\s")
#: A range written with a dash between two figures ("30–40", "5-6"): read as "30 to 40".
_RANGE = re.compile(r"(\d)\s*[-–]\s*(\d)")
_QUOTED = re.compile(r"“([^”]*)”|\"([^\"]*)\"")
_QUOTE_MARKS = "“”\""
_TAG = re.compile(r"</?[a-z]+>", re.IGNORECASE)
#: What may stand between the two numbers of a range ("30 to 40 seconds", "five or six").
_RANGE_WORDS = frozenset({"to", "or", "and"})
#: An identity that says an item's position: "<item> is the third", "the third is <item>".
_COPULA = frozenset({"is", "are", "was", "were"})
_THE = "the"
#: The cells of a table row, as a document's text writes it ("Content | 0–6 | ...").
_CELL = "|"
#: Where a list inside a line ends: a full stop, a colon, a semicolon, a question or an
#: exclamation mark, a bracket or a dash.
_LIST_EDGE = re.compile(r"[.;:!?()]|\s[-–—]\s|—")
#: The words that join a list's last item to it ("A, B and C", "A, B, or C").
_JOINS = frozenset({"and", "or"})
#: The kind of a hand-over cut because a sentence before it in the turn was cut: what the
#: question asks about may be what that sentence set up.
SETUP = "setup"


@dataclass(frozen=True)
class FidelityInputs:
    """What the guard holds a turn's sentences to (REDESIGN 8.3). ``FidelityContext.
    from_inputs`` reads any object with these fields: this one, or the engine's own
    (``LessonEngine.fidelity_inputs``, which has no ``document``).

    ``numbers``: the plan's ``fidelity.numbers`` (each with ``value`` and ``units``, the unit
    classes the document binds it to). ``sequences``: its ``fidelity.sequences`` (each with
    ``id`` and ``items`` in the document's order). Models or mappings with those fields both
    do. ``material``: the material the move rests on, its chunks' slices. ``learner_words``:
    what the learner has said this session, one text or one per turn as heard.
    ``quotable``: other words of the document or the plan the tutor may quote (its
    questions, instances and tasks; points, board lines). ``check_or_hint``: the turn hands
    over on a check or gives help, so its quotes are read (the live stream reads which of
    its sentences). ``document``: the document's own text."""

    numbers: Sequence[Any] = ()
    sequences: Sequence[Any] = ()
    material: str = ""
    learner_words: str | Sequence[str] = ""
    quotable: Sequence[str] = ()
    check_or_hint: bool = False
    document: str = ""


@dataclass(frozen=True)
class Finding:
    """One thing wrong with a sentence. ``kind``: ``number``, ``ordinal`` or ``quote``.
    ``detail``: what was found, as ``key=value`` pairs joined by ``"; "`` (``fields``).
    ``cut``: the sentence is dropped; else it is only logged."""

    kind: str
    detail: str
    cut: bool

    def fields(self) -> dict[str, str]:
        """``detail`` as a brain line's fields: ``value``, ``unit`` and ``said`` for a
        number; ``ordinal``, ``item``, ``position`` and ``sequence`` for an ordinal; ``quote``
        for a quote."""
        out: dict[str, str] = {}
        for pair in self.detail.split("; "):
            key, _sep, value = pair.partition("=")
            if key:
                out[key] = value
        return out


@dataclass(frozen=True)
class _Item:
    sequence: str
    position: int
    words: tuple[str, ...]


@dataclass(frozen=True)
class FidelityContext:
    """A turn's inputs, read once: each number the document states with the unit classes it
    is bound to, each number the learner said with the unit classes they bound it to ("" for
    a number they said bound to none), the lengths of the plan's sequences in the current
    material, the lengths of the comma lists the material prints with the units their lines
    name, every sequence's items as words, and the texts a quote may come from, as compared
    and as the guard's words (``quoted_words``)."""

    stated: Mapping[str, frozenset[str]] = field(default_factory=dict)
    learner: Mapping[str, frozenset[str]] = field(default_factory=dict)
    lengths: frozenset[str] = frozenset()
    #: A comma list's length to the unit words (as ``_lemma`` reads them) its line names.
    lists: Mapping[str, frozenset[str]] = field(default_factory=dict)
    items: tuple[_Item, ...] = ()
    quotable: tuple[str, ...] = ()
    learner_words: tuple[tuple[str, ...], ...] = ()
    quoted_words: tuple[str, ...] = ()

    @classmethod
    def from_inputs(cls, inputs: Any) -> FidelityContext:
        """``inputs``: a ``FidelityInputs`` or anything with its fields (``document`` and
        ``quotable`` may be missing)."""
        document = str(getattr(inputs, "document", "") or "")
        quotes = tuple(str(text) for text in (getattr(inputs, "quotable", ()) or ()))
        stated: dict[str, set[str]] = {}
        for number in inputs.numbers:
            value = _figure(str(_get(number, "value", "")))
            if value:
                stated.setdefault(value, set()).update(
                    str(unit) for unit in _get(number, "units", ()) or ()
                )
        for text in (document, inputs.material, *quotes):
            for value, units in _bindings(str(text)).items():
                stated.setdefault(value, set()).update(units)
        material = _words(inputs.material)
        items: list[_Item] = []
        lengths: set[str] = set()
        for sequence in inputs.sequences:
            listed = [_words(str(item)) for item in _get(sequence, "items", ()) or ()]
            listed = [words for words in listed if words]
            name = str(_get(sequence, "id", ""))
            items += [_Item(name, n, words) for n, words in enumerate(listed, start=1)]
            if material and listed and all(_has(material, words) for words in listed):
                lengths.add(str(len(listed)))
        quotable = tuple(
            text for text in (
                _quotable_document(document),
                *(_quote_text(str(text)) for text in (inputs.material, *quotes)),
            ) if text
        )
        quoted_words = tuple(
            text for text in (
                _document_words(document),
                *(_joined(_words(str(text))) for text in (inputs.material, *quotes)),
            ) if text.strip()
        )
        said = inputs.learner_words
        learner = [str(text) for text in ([said] if isinstance(said, str) else said)]
        learner = [text for text in learner if text.strip()]
        return cls(
            stated={value: frozenset(units) for value, units in stated.items()},
            learner=_said(learner),
            lengths=frozenset(lengths),
            lists={
                count: frozenset(units)
                for count, units in _list_lengths(str(inputs.material)).items()
            },
            items=tuple(items),
            quotable=quotable,
            learner_words=tuple(_words(text) for text in learner),
            quoted_words=quoted_words,
        )


def check_sentence(
    sentence: str, ctx: FidelityContext, *, check_or_hint: bool,
) -> Finding | None:
    """What is wrong with ``sentence`` against ``ctx``, or None. A cut comes first: a number,
    then an ordinal, then (``check_or_hint``: the sentence hands over a check or is part of a
    hint) a quote; else a finding that is only logged."""
    said = _TAG.sub(" ", voiced(sentence))
    asks = said.rstrip().rstrip(_QUOTE_MARKS + "' ").endswith("?")
    clauses = _clauses(said)
    noted: Finding | None = None
    if ctx.stated:
        for finding in _numbers(clauses, ctx):
            if finding.cut and not asks:
                return finding
            noted = noted or Finding(finding.kind, finding.detail, False)
    if ctx.items:
        for finding in _ordinals(clauses, ctx):
            if not asks:
                return finding
            noted = noted or Finding(finding.kind, finding.detail, False)
    if check_or_hint and ctx.quotable:
        found = _invented_quote(said, ctx)
        if found is not None:
            return found
    return noted


# -- one turn -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Ruling:
    """What the guard made of one sentence of a turn. ``finding``: what it found (None:
    nothing); the sentence is ``cut`` when the finding cuts it, and is then never spoken,
    captioned or drawn. ``check``: the quote rule read it. ``ms``: the time the guard took,
    None when it read nothing. ``error``: the guard failed on it, and it is spoken."""

    sentence: str
    finding: Finding | None = None
    check: bool = False
    ms: float | None = None
    error: str = ""

    @property
    def cut(self) -> bool:
        return self.finding is not None and self.finding.cut


@dataclass
class TurnGuard:
    """The guard over one turn's sentences, in the order they are said: the live stream
    judges each sentence as it ends (``LiveLesson.stream``), the lab each sentence of the
    turn as the stream would release it (``turns.guard_speech``), so what the lab's learner
    hears is what a session's learner would.

    ``context``: what the sentences are held to; None reads nothing and every sentence is
    spoken. ``checks``: the engine says the turn hands over on a check or gives help
    (``FidelityInputs.check_or_hint``), so quotes are read: in the question a waiting turn
    (``waits``) hands over, and in every sentence of a turn that puts the question again
    after a miss (``reasks``, known once the verdict is read)."""

    context: FidelityContext | None = None
    checks: bool = False
    waits: bool = False
    reasks: bool = False
    rulings: list[Ruling] = field(default_factory=list)
    #: The turn's hand-over: "spoken", or "cut".
    asked: str = ""
    #: A sentence of the turn asked: the hand-over is the last that did.
    _asked_any: bool = field(default=False, repr=False)
    #: The kind of the turn's first cut, "" while none.
    _first_cut: str = field(default="", repr=False)

    @property
    def hands_over(self) -> bool:
        """The turn ends on a question the learner is to answer."""
        return self.waits or self.reasks

    @property
    def holds_last(self) -> bool:
        """The stream holds a sentence until a word of the next arrives (``turns.release``),
        so the turn's last is known: the turn hands over and a sentence of it was cut, so its
        hand-over, perhaps an instruction it ends on, is to be cut with it. Every other
        sentence goes to the voice as soon as its gap arrives."""
        return self.hands_over and bool(self._first_cut)

    @property
    def handover_cut(self) -> bool:
        """The turn's hand-over question was cut: it handed over nothing, and the ask repair
        puts the question again."""
        return self.hands_over and self.asked == "cut"

    @property
    def cuts(self) -> list[Ruling]:
        return [ruling for ruling in self.rulings if ruling.cut]

    @property
    def flags(self) -> list[Ruling]:
        """What the guard found in sentences it let through: logged, never cut."""
        return [r for r in self.rulings if r.finding is not None and not r.cut]

    @property
    def timing(self) -> list[float]:
        """The milliseconds each sentence it read took."""
        return [ruling.ms for ruling in self.rulings if ruling.ms is not None]

    def judge(self, sentence: str, *, asks: bool, last: bool = False) -> Ruling:
        """``sentence`` as the guard rules on it. ``asks``: it is a question or an
        ask-marked line; ``last``: it ends the turn. In a turn that hands over, the hand-over
        is its last question, else, when the turn ends on an instruction, its last sentence:
        the question the engine opens as heard (``LessonEngine._heard_question``). Once a
        sentence of the turn is cut, the hand-over after it is cut too (``SETUP``). It never
        raises: a sentence the guard fails on is spoken."""
        if not sentence.strip():
            return Ruling(sentence)
        handover = self.hands_over and (asks or (last and not self._asked_any))
        self._asked_any = self._asked_any or asks
        check = self.checks and (self.reasks or (handover and self.waits))
        found: Finding | None = None
        ms: float | None = None
        error = ""
        if self.context is not None:
            started = time.perf_counter()
            try:
                found = check_sentence(sentence, self.context, check_or_hint=check)
            except Exception as failed:  # noqa: BLE001 - the guard never stops a turn
                error = f"{type(failed).__name__}: {failed}"
            ms = (time.perf_counter() - started) * 1000
        if handover and self._first_cut and not (found is not None and found.cut):
            # The case or the numbers it asks about may be what the cut sentence said.
            found = Finding(SETUP, _detail(after=self._first_cut), True)
        ruling = Ruling(sentence, found, check, ms, error)
        if ruling.cut and not self._first_cut:
            self._first_cut = ruling.finding.kind if ruling.finding is not None else ""
        if handover:
            self.asked = "cut" if ruling.cut else "spoken"
        self.rulings.append(ruling)
        return ruling


# -- numbers ----------------------------------------------------------------------------------


def _numbers(clauses: list[list[str]], ctx: FidelityContext) -> Iterable[Finding]:
    """Each number of the sentence neither the document nor the learner holds: cut when it is
    bound to a unit neither states it with, only noted when it is bound to none. A number
    the learner said bound to no unit holds with any unit the document does not contradict:
    one the document binds to no unit of its own."""
    for tokens in clauses:
        for value, unit, said, named in _bound(tokens, said_by_tutor=True):
            theirs = ctx.learner.get(value, frozenset())
            if unit is None:
                if value not in ctx.stated and not theirs:
                    yield Finding("number", _detail(value=value, unit="", said=said), False)
                continue
            classes = _classes(unit, named)
            if any(each in ctx.stated.get(value, ()) or each in theirs for each in classes):
                continue
            if "" in theirs and not ctx.stated.get(value):
                continue
            if "count" in classes and (
                value in ctx.lengths or _lemma(named) in ctx.lists.get(value, ())
            ):
                continue
            yield Finding("number", _detail(value=value, unit=unit, said=said), True)


def _bound(
    tokens: list[str], *, said_by_tutor: bool,
) -> Iterable[tuple[str, str | None, str, tuple[str, ...]]]:
    """Every number in a clause's ``tokens``, with the unit class its noun phrase binds it
    to (None when none), the words that say it and the unit's own words."""
    index = 0
    while index < len(tokens):
        found = _number_at(tokens, index, said_by_tutor=said_by_tutor)
        if found is None:
            index += 1
            continue
        value, after = found
        values, first = [value], index
        # A range: "30 to 40 seconds", "five or six questions": both take the unit.
        while (
            after + 1 < len(tokens) and tokens[after] in _RANGE_WORDS
            and (partner := _number_at(tokens, after + 1, said_by_tutor=said_by_tutor))
        ):
            values.append(partner[0])
            after = partner[1]
        named = _unit_after(tokens, after)
        unit = named[0] if named is not None else _scale_before(tokens, first)
        said = " ".join(tokens[first:after])
        for each in values:
            yield each, unit, said, named[1] if named is not None else ()
        index = after


def _number_at(
    tokens: list[str], index: int, *, said_by_tutor: bool,
) -> tuple[str, int] | None:
    """The number that starts at ``tokens[index]`` and the index after it: a figure, or
    number words ("forty", "twenty-five", "twenty five")."""
    if index >= len(tokens):
        return None
    token = tokens[index]
    if _FIGURE.fullmatch(token):
        return _figure(token), index + 1
    if said_by_tutor and token in _NOT_NUMBERS_SAID:
        return None
    if "-" in token:
        tens, _dash, ones = token.partition("-")
        if tens in _TENS and ones in _DIGITS:
            return str(_WORD_VALUE[tens] + _WORD_VALUE[ones]), index + 1
        return None
    if token not in _WORD_VALUE:
        return None
    value = _WORD_VALUE[token]
    following = tokens[index + 1] if index + 1 < len(tokens) else ""
    if token in _TENS and following in _DIGITS:
        return str(value + _WORD_VALUE[following]), index + 2
    return str(value), index + 1


def _unit_after(tokens: list[str], index: int) -> tuple[str, tuple[str, ...]] | None:
    """The class of the unit word the noun phrase from ``index`` holds, before the next
    function word, number or the clause's end, and that word; a figure written with % is a
    percent. A unit word that names one binds only at ``index``, straight after the
    number."""
    if index > 0 and tokens[index - 1].endswith("%"):
        return _UNIT_OF[("percent",)], ("percent",)
    start = index
    while index < len(tokens):
        for length in range(_LONGEST_UNIT, 0, -1):
            words = tuple(tokens[index : index + length])
            unit = _AFTER_NUMBER.get(words)
            if unit is not None:
                # "three slashes mark ...": a verb, or another phrase's word.
                return None if index > start and words in _SINGULAR else (unit, words)
        token = tokens[index]
        if _FIGURE.fullmatch(token) or token in _WORD_VALUE or _function(token):
            return None
        index += 1
    return None


def _scale_before(tokens: list[str], index: int) -> str | None:
    """The class of a scale that names the number after it: "out of 90" (but not the tally
    "two out of three"), "a score of 65"."""
    for words in _SCALES:
        start = index - len(words)
        if start >= 0 and tuple(tokens[start:index]) == words:
            tally = start > 0 and _number_at(tokens, start - 1, said_by_tutor=False) is not None
            return None if tally else _UNIT_OF[words]
    if index >= 2 and tokens[index - 1] == "of" and tokens[index - 2] in _SCORE_WORDS:
        return _UNIT_OF[(tokens[index - 2],)]
    return None


@functools.lru_cache(maxsize=32)
def _bindings(text: str) -> dict[str, frozenset[str]]:
    """Each number ``text`` binds to a unit, with the classes it binds it to: what the
    document says the same way the tutor might."""
    found: dict[str, set[str]] = {}
    for tokens in _clauses(text):
        for value, unit, _said, named in _bound(tokens, said_by_tutor=False):
            if unit is not None:
                found.setdefault(value, set()).update(_classes(unit, named))
    for value, unit in _table_cells(text):
        found.setdefault(value, set()).add(unit)
    return {value: frozenset(units) for value, units in found.items()}


def _table_cells(text: str) -> Iterable[tuple[str, str]]:
    """Each number a table of ``text`` gives in a cell of its own, with the unit class its
    column's header names: under "Criterion | Score | ...", the row "Content | 0–6 | ..."
    states 0 and 6 as scores. A table is a run of lines with as many cells each; its first
    line is its header."""
    header: list[str] | None = None
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.split(_CELL)]
        if len(cells) < 2:
            header = None
            continue
        if header is None or len(cells) != len(header):
            header = cells
            continue
        for cell, head in zip(cells, header, strict=True):
            unit = _named_unit(head)
            if unit is not None:
                for value in _cell_values(_words(cell)):
                    yield value, unit


def _named_unit(head: str) -> str | None:
    """The unit class a column's header names ("Score": a score), None when it names none or
    holds a number of its own."""
    tokens = list(_words(head))
    if any(_number_at(tokens, at, said_by_tutor=False) for at in range(len(tokens))):
        return None
    for at in range(len(tokens)):
        for length in range(_LONGEST_ANY, 0, -1):
            unit = _UNIT_OF.get(tuple(tokens[at : at + length]))
            if unit is not None:
                return unit
    return None


def _cell_values(tokens: tuple[str, ...]) -> list[str]:
    """The numbers of a cell that holds nothing else ("0 to 6", "5"); none for any other."""
    values: list[str] = []
    at = 0
    while at < len(tokens):
        found = _number_at(list(tokens), at, said_by_tutor=False)
        if found is not None:
            values.append(found[0])
            at = found[1]
        elif values and tokens[at] in _RANGE_WORDS:
            at += 1
        else:
            return []
    return values


def _list_lengths(text: str) -> dict[str, set[str]]:
    """How many items each comma list in a line of ``text`` holds, with the unit words the
    line names (``_lemma``): "Spot possible problem words: Scandinavian, seafaring, profound,
    eleventh" is a list of 4 words; "Norway, Sweden and Denmark" a list of 3, of no unit. A
    list runs from its clause's start, or the end of the list before it, to the part that
    holds its "and" or "or"; a clause of three parts or more with neither is a list of them
    all. A list counts only a unit its own line names, so "four parts" is no list of four
    fluency features."""
    found: dict[str, set[str]] = {}
    for line in text.splitlines():
        said = _words(line)
        named = {
            _lemma(said[at : at + length])
            for at in range(len(said)) for length in range(_LONGEST_UNIT, 0, -1)
            if said[at : at + length] in _AFTER_NUMBER
        }
        for clause in _LIST_EDGE.split(line):
            parts = [_tokens(_plain(part)) for part in clause.split(",")]
            if len(parts) < 2 or not all(parts):
                continue
            start, closed = 0, False
            for at, words in enumerate(parts):
                if at == 0 or not _JOINS & set(words):
                    continue
                # "..., or C" holds its last item alone; "B and C" holds two.
                count = at - start + (1 if words[0] in _JOINS else 2)
                found.setdefault(str(count), set()).update(named)
                start, closed = at + 1, True
            if not closed and len(parts) >= 3:
                found.setdefault(str(len(parts)), set()).update(named)
    return found


def _classes(unit: str, named: tuple[str, ...]) -> tuple[str, ...]:
    """Every class of unit a number bound to ``unit`` by the words ``named`` is stated with:
    the classes that list those words, or ``unit`` alone for a scale ("out of 90")."""
    return _CLASSES_OF.get(named, ()) or (unit,)


def _lemma(unit: tuple[str, ...]) -> str:
    """A unit word as one form: "words" and "word" are "word"."""
    said = " ".join(unit)
    one = said[:-1] if said.endswith("s") else said
    return one if (one,) in _AFTER_NUMBER else said


# -- ordinals ---------------------------------------------------------------------------------


def _ordinals(clauses: list[list[str]], ctx: FidelityContext) -> Iterable[Finding]:
    """Each ordinal that says an item of a sequence is somewhere that item is not."""
    for tokens in clauses:
        found = [
            index for index, token in enumerate(tokens)
            if token in _POSITION and index > 0 and tokens[index - 1] == _THE
            and _number_at(tokens, index + 1, said_by_tutor=False) is None  # "the first two"
        ]
        if not found:
            continue
        mentions = _mentions(tokens, ctx.items)
        for index in found:
            item = _identity(tokens, index, mentions)
            if item is None:
                continue
            position = _POSITION[tokens[index]]
            if any(each.position == position for each in ctx.items if each.words == item.words):
                continue
            yield Finding("ordinal", _detail(
                ordinal=tokens[index], item=" ".join(item.words),
                position=str(item.position), sequence=item.sequence,
            ), True)


def _mentions(tokens: list[str], items: tuple[_Item, ...]) -> list[tuple[int, int, _Item]]:
    """Where each item is said in the clause: ``(start, end, item)``."""
    out: list[tuple[int, int, _Item]] = []
    for item in items:
        size = len(item.words)
        for start in range(len(tokens) - size + 1):
            if tuple(tokens[start : start + size]) == item.words:
                out.append((start, start + size, item))
    return out


def _identity(
    tokens: list[str], index: int, mentions: list[tuple[int, int, _Item]],
) -> _Item | None:
    """The item the ordinal at ``index`` (after "the") is said to be: "<item> is the third"
    or "the third (scoring area) is <item>"; None for anything else."""
    for _start, end, item in mentions:
        if end == index - 2 and tokens[end] in _COPULA:
            return item
    after = index + 1
    while after < len(tokens) and not _function(tokens[after]) and not any(
        start == after for start, _end, _item in mentions
    ):
        after += 1  # the ordinal's own noun phrase: "the third scoring area"
    if after < len(tokens) and tokens[after] in _COPULA:
        for start, _end, item in mentions:
            if start == after + 1:
                return item
    return None


# -- quotes -----------------------------------------------------------------------------------


def _invented_quote(said: str, ctx: FidelityContext) -> Finding | None:
    """The first words in double quotation marks that are neither the document's nor the
    plan's nor the learner's. Their words are compared, in order and whole: a quote that
    says a text's own words with other punctuation ("Hotels were, er," for "Hotels were…
    er,") is that text's."""
    for span in _quoted(said):
        text = _quote_text(span)
        if not any(ch.isalpha() for ch in text):
            continue
        if any(text in source for source in ctx.quotable):
            continue
        words = _words(span)
        if words and any(_joined(words) in source for source in ctx.quoted_words):
            continue
        if any(_in_order(words, theirs) for theirs in ctx.learner_words):
            continue
        return Finding("quote", _detail(quote=" ".join(span.split())), True)
    return None


def _quoted(said: str) -> list[str]:
    """The spans in double quotation marks; a span the sentence opens or closes without its
    other mark (a quote the stream split at a full stop) runs to the sentence's edge."""
    spans = [first or second for first, second in _QUOTED.findall(said)]
    rest = _QUOTED.sub(" ", said)
    marks = [i for i, ch in enumerate(rest) if ch in _QUOTE_MARKS]
    if len(marks) == 1:
        mark = marks[0]
        opens = rest[mark] == "“" or (
            rest[mark] == '"' and (mark == 0 or rest[mark - 1].isspace())
        )
        spans.append(rest[mark + 1 :] if opens else rest[:mark])
    return [span for span in spans if span.strip()]


def _in_order(words: tuple[str, ...], said: tuple[str, ...]) -> bool:
    """Whether every one of ``words`` is in ``said``, in that order: what the learner said
    may carry fillers a quote of it leaves out."""
    if not words:
        return False
    position = 0
    for word in said:
        if word == words[position]:
            position += 1
            if position == len(words):
                return True
    return False


# -- text ---------------------------------------------------------------------------------------


def _clauses(text: str) -> list[list[str]]:
    lowered = _plain(text)
    return [_tokens(part) for part in _CLAUSE.split(lowered) if part.strip()]


def _words(text: str) -> tuple[str, ...]:
    """``text`` as the guard's words: lower case, a figure range read with "to"."""
    return tuple(_tokens(_plain(text)))


def _plain(text: str) -> str:
    lowered = str(text).casefold().replace("’", "'").replace("per cent", "percent")
    return _RANGE.sub(r"\1 to \2", lowered)


def _tokens(text: str) -> list[str]:
    """The words of ``text``; a number word joined to its unit ("two-minute") is two."""
    out: list[str] = []
    for token in _TOKEN.findall(text):
        parts = token.split("-")
        if len(parts) > 1 and parts[0] in _WORD_VALUE:
            joined = 2 if parts[0] in _TENS and parts[1] in _DIGITS else 1
            out += ["-".join(parts[:joined]), *parts[joined:]]
        else:
            out.append(token)
    return out


def _has(words: tuple[str, ...], part: tuple[str, ...]) -> bool:
    size = len(part)
    return any(words[i : i + size] == part for i in range(len(words) - size + 1))


def _quote_text(text: str) -> str:
    """A quote, or a text a quote may come from, as compared: ``normalise_quote`` with its
    edge punctuation off."""
    return normalise_quote(text).strip(" .,;:!?'‘’")


@functools.lru_cache(maxsize=8)
def _quotable_document(text: str) -> str:
    """The document's text as a quote is compared to it, read once per document."""
    return _quote_text(text)


@functools.lru_cache(maxsize=8)
def _document_words(text: str) -> str:
    """The document's text as the guard's words (``_joined``), read once per document."""
    return _joined(_words(text))


def _joined(words: tuple[str, ...]) -> str:
    """Words as one text a run of other words is found in whole: each word with a space on
    both sides."""
    return f" {' '.join(words)} "


def _said(texts: Sequence[str]) -> dict[str, frozenset[str]]:
    """Every number the learner said in ``texts``, as a figure, with the unit classes their
    own noun phrase bound it to, read as the document's numbers are (``_bound``); "" stands
    for a number they said bound to no unit. Their "one" counts."""
    found: dict[str, set[str]] = {}
    for text in texts:
        for tokens in _clauses(text):
            for value, unit, _words_said, named in _bound(tokens, said_by_tutor=False):
                found.setdefault(value, set()).update(
                    _classes(unit, named) if unit is not None else ("",),
                )
    return {value: frozenset(units) for value, units in found.items()}


def _figure(token: str) -> str:
    """A number as compared: no thousands comma, no percent sign."""
    token = token.rstrip("%")
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+", token):
        token = token.replace(",", "")
    return token


@functools.lru_cache(maxsize=4096)
def _function(token: str) -> bool:
    """A function word (an article, a preposition, a pronoun, a verb such as "is"): what
    ends a noun phrase (``text.content_words``)."""
    return not content_words(token)


def _get(value: Any, name: str, default: Any) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _detail(**fields: str) -> str:
    return "; ".join(f"{key}={value}" for key, value in fields.items())


__all__ = [
    "FIDELITY",
    "FINDING_KINDS",
    "ORDINALS",
    "SETUP",
    "UNITS",
    "FidelityContext",
    "FidelityInputs",
    "Finding",
    "Ruling",
    "TurnGuard",
    "check_sentence",
]
