"""Does the voice say what the board shows?

A board note is the written form of the sentence the tutor is saying. When the voice says
one thing and the note beside it says another, the learner experiences the board as out
of sync, whatever the audio timing. These helpers measure the rule "say the note's words,
then explain them": the words a note owes the voice, and how much of them the speech right
after its marker contains. Eval and the live session share them so the gate and the log
agree. They measure; nothing here puts words into the tutor's mouth. The one thing code
holds is the board side of the rule: a row token with no sentence of its own draws nothing
(``rows_unsaid``), and a row whose words the tutor says while writing its list goes up
with that sentence (``RowWriter``).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import NamedTuple

from tutor_agent.continuous_board import (
    board_note_identity,
    board_visual_identity,
    note_rows,
)
from tutor_agent.ink_markers import voiced
from tutor_agent.lesson.blueprint import BoardItem

_TOKEN = re.compile(r"\[\[([^\]]+)\]\]")
_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_STOP = frozenset(
    "a an the and or but of to in on at for with by from as is are was were be been being "
    "it its this that these those you your they their we our i my he she his her not no "
    "do does did have has had can could will would should may might than then so if".split()
)
#: How many sentences after the marker may carry a note's words, and the most any item gets.
SENTENCES_AFTER_MARKER = 2
MAX_SENTENCES_AFTER_MARKER = 6


def owed_phrases(item: BoardItem) -> list[str]:
    """The phrases a board item owes the voice, each said as written: a note's text; a
    list's title and then its lines or steps; a table's title and headers; a group's title
    and group names; a diagram's title and the label of each part. Cells and group items
    are talked through, not read."""
    if item.kind == "note":
        return [item.text] if item.text.strip() else []
    phrases = [item.title]
    if item.kind == "key_points":
        phrases += item.lines
    elif item.kind == "flow":
        phrases += item.steps
    elif item.kind == "table":
        phrases += item.headers
    elif item.kind == "diagram":
        phrases += [item.piece_phrase(number) for number in range(1, item.pieces() + 1)]
    else:
        phrases += [str(g.get("name") or "") for g in item.groups]
    return [p for p in phrases if p.strip()]


#: A row token: a list line (``s1b2.2``), a flow step, or a table cell (``s1b3.1.2``).
_LINE_MARKER = re.compile(r"\[\[\s*([A-Za-z0-9]+)\.(\d+(?:\.\d+)?)\s*\]\]")


def written_aliases(
    items: Iterable[BoardItem], written: set[str] | frozenset[str],
) -> frozenset[str]:
    """Project visible content onto compiler ids without turning titles into completion.

    Full visual identity keeps bodies case sensitive. A table's base includes its
    grid and headers, so a shared title alone never aliases a different visual.
    """
    items = list(items)
    notes: set[str] = set()
    visuals: set[str] = set()
    pieces: dict[str, set[int]] = {}
    for item in items:
        if item.kind == "note":
            if item.id in written:
                notes.add(board_note_identity(item.text))
            continue
        visible = {
            number for number in range(1, item.pieces() + 1)
            if f"{item.id}.{item.piece_token(number)}" in written
        }
        identity = board_visual_identity(item.kind, item.spec())
        if item.id in written or visible:
            visuals.add(identity)
        if visible:
            pieces.setdefault(identity, set()).update(visible)
    aliases = set(written)
    for item in items:
        if item.kind == "note":
            if board_note_identity(item.text) in notes:
                aliases.add(item.id)
            continue
        identity = board_visual_identity(item.kind, item.spec())
        if identity in visuals:
            aliases.add(item.id)
        for number in pieces.get(identity, ()):
            aliases.add(f"{item.id}.{item.piece_token(number)}")
    return frozenset(aliases)


def pending_item(item: BoardItem, written: set[str] | frozenset[str]) -> bool:
    """A title is not completion: a progressive item remains until every piece is up."""
    return item.id not in written or any(
        f"{item.id}.{item.piece_token(number)}" not in written
        for number in range(1, item.pieces() + 1)
    )


_WORD_CHAR = re.compile(r"\w")
#: Why a row token drew nothing.
ROW_FOLLOWED_BY_TOKEN = "followed by another token"
ROW_AT_END = "at the end of the turn"


def _past_rows(text: str) -> str:
    """``text`` past the row tokens it starts with (whitespace between them included)."""
    while (found := _LINE_MARKER.match(text.lstrip())) is not None:
        text = text.lstrip()[found.end() :]
    return text


def rows_unsaid(text: str) -> tuple[str, list[tuple[str, str]]]:
    """``text`` with every bare row token removed, and ``(token, reason)`` for each. A row
    token (``[[s1b2.2]]``, a list line; ``[[s1b3.1.2]]``, a table cell) that the model's own
    words follow, before the next token or the end of ``text``, stays: the row goes up with
    that sentence, which is why the model put the token there. So do row tokens back to back
    before one sentence (``[[s1b2.1]] [[s1b2.2]] You get 25 seconds to study and 40 to
    speak.``): the model put them all before the sentence that says them, and each row goes
    up with it (live, 5 Nov 2026, session e4a587d2: "25 seconds to study" and "Stress key
    information" were said and never drawn). A row token followed by another kind of token
    (a title, a note, the ask mark), or by nothing, has no sentence of its own, says nothing
    and so draws nothing; the step's next card lists the row as still to write. No words are
    ever put into the speech for a row."""
    out, last, bare = "", 0, []
    for match in _LINE_MARKER.finditer(text):
        after = _past_rows(text[match.end() :])
        following = _TOKEN.search(after)
        between = after[: following.start()] if following is not None else after
        if _WORD_CHAR.search(between):
            continue
        out += text[last : match.start()]
        last = match.end()
        reason = ROW_FOLLOWED_BY_TOKEN if following is not None else ROW_AT_END
        bare.append((f"{match.group(1)}.{match.group(2)}", reason))
    return out + text[last:], bare


def sentences_of(text: str) -> list[str]:
    """``text`` split where a spoken sentence ends (a full stop inside a marker does not
    count), each piece keeping its own whitespace, so joining them gives ``text`` back."""
    plain = _TOKEN.sub(lambda m: " " * len(m.group()), text)
    out: list[str] = []
    start = 0
    for index, char in enumerate(plain[:-1]):
        if char in ".!?" and plain[index + 1].isspace():
            out.append(text[start : index + 1])
            start = index + 1
    out.append(text[start:])
    return [piece for piece in out if piece]


def _row_words(phrase: str) -> set[str]:
    """The words a row owes a sentence: its content words, or all of them when it has no
    other ("graph" is matched as that word)."""
    return _content(phrase) or set(_words(phrase))


def _words_start(sentence: str) -> int:
    """Where the words of ``sentence`` begin: after its leading whitespace and the tokens
    before its first word, so a token put there comes after the item's own."""
    plain = _TOKEN.sub(lambda m: " " * len(m.group()), sentence)
    first = _WORD_CHAR.search(plain)
    return first.start() if first is not None else len(sentence)


#: Tokens that end the writing of a list: another note or the hand-over question.
_ENDS_WRITING = ("ask", "asked", "note")


class RowWriter:
    """A list row goes up when the tutor says its words after the title token (user
    decision, 18 Oct 2026: a six-type list was titled and then said, "The image may be a
    graph. Or a chart. ...", with no row tokens; nothing went up under the title).

    Once a piecewise item's title token is in a sentence, and while that item is the one
    being written, each sentence that carries one of its unwritten rows' words (all the
    row's content words, in any order, case free) gets that row's token in front of it,
    exactly as if the model had written the token there: the row goes up with that
    sentence, the ledger shows it with that sentence. A row token the model wrote itself
    marks the row written and keeps working as before. No share, no number.
    """

    def __init__(self, items: Callable[[str], BoardItem | None]) -> None:
        self._items = items
        self._item: BoardItem | None = None
        self._written: set[int] = set()
        #: ``(token, sentence)`` for each row this writer put up.
        self.said: list[tuple[str, str]] = []

    def feed(self, sentence: str) -> str:
        for token in _TOKEN.findall(sentence):
            ident = token.strip()
            head = ident.partition(":")[0].strip().lower()
            if ":" in ident or is_ask_token(ident):
                if head in _ENDS_WRITING:
                    self._item = None
                continue
            base, dot, suffix = ident.partition(".")
            if dot:
                if self._item is None or base != self._item.id:
                    listed = self._items(base)
                    if listed is None or not listed.pieces():
                        continue
                    self._item, self._written = listed, set()
                number = self._item.piece_index(suffix)
                if number is not None:
                    self._written.add(number)
                continue
            listed = self._items(ident)
            if listed is None:
                continue
            self._item, self._written = (listed, set()) if listed.pieces() else (None, set())
        item = self._item
        if item is None:
            return sentence
        # Markers are drawing instructions, not speech. Keep function words here: a
        # row made of them (for example an article) owes those literal words too.
        said = set(_words(_TOKEN.sub(" ", sentence)))
        tokens: list[str] = []
        for number in range(1, item.pieces() + 1):
            if number in self._written:
                continue
            words = _row_words(item.piece_phrase(number))
            if words and words <= said:
                self._written.add(number)
                tokens.append(f"{item.id}.{item.piece_token(number)}")
        if not tokens:
            return sentence
        plain = " ".join(_TOKEN.sub(" ", sentence).split())
        self.said.extend((token, plain) for token in tokens)
        at = _words_start(sentence)
        marks = " ".join(f"[[{token}]]" for token in tokens)
        return f"{sentence[:at]}{marks} {sentence[at:]}"


def trailing_row_tokens(sentence: str) -> tuple[str, str]:
    """``(sentence without them, the row tokens after its last word)``: tokens a streamed
    sentence ends on may still get their words from the sentence that follows, so the
    stream carries them forward instead of judging them here."""
    plain = _TOKEN.sub(lambda m: " " * len(m.group()), sentence)
    last_word = max((m.end() for m in _WORD_CHAR.finditer(plain)), default=0)
    tail = [m for m in _LINE_MARKER.finditer(sentence) if m.start() >= last_word]
    if not tail:
        return sentence, ""
    kept = sentence
    for match in reversed(tail):
        kept = kept[: match.start()] + kept[match.end() :]
    kept = re.sub(r"\s+(?=[.!?,;:])", "", kept)
    return kept, " ".join(m.group(0) for m in tail)


def owed_words(item: BoardItem) -> str:
    """Everything a board item owes the voice, as one text."""
    return " ".join(owed_phrases(item))


def board_words(items: tuple[BoardItem, ...] | list[BoardItem]) -> int:
    """The words a turn's board items add to what the tutor says: each is said as written."""
    return sum(len(owed_words(item).split()) for item in items)


def window(item: BoardItem) -> int:
    """How many sentences after the marker may carry the item's words: two for a note, one
    more per line of a list, never more than ``MAX_SENTENCES_AFTER_MARKER``."""
    return min(SENTENCES_AFTER_MARKER + len(owed_phrases(item)) - 1, MAX_SENTENCES_AFTER_MARKER)


_NUMBER_WORDS = {
    word: str(value)
    for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen "
        "fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
    )
} | {
    word: str(value)
    for value, word in zip(
        range(30, 100, 10), "thirty forty fifty sixty seventy eighty ninety".split()
    )
}


def _words(text: str) -> list[str]:
    """Lower-case words; a spoken number counts as the figure the board shows."""
    return [_NUMBER_WORDS.get(w, w) for w in _WORD.findall(text.casefold().replace("’", "'"))]


def _content(text: str) -> set[str]:
    return {w for w in _words(text) if w not in _STOP}


def following(text: str, token: str, sentences: int = SENTENCES_AFTER_MARKER) -> str:
    """The speech right after ``[[token]]``: up to ``sentences`` sentences, and never past
    the next marker."""
    loose = r"\s+".join(re.escape(part) for part in token.split())
    match = re.search(r"\[\[\s*" + loose + r"\s*\]\]", text, flags=re.IGNORECASE)
    if match is None:
        return ""
    rest = text[match.end() :]
    own = token.strip().lower() + "."
    for nxt in _TOKEN.finditer(rest):
        if nxt.group(1).strip().lower().startswith(own):
            continue  # the item's own line tokens ([[s2b1.2]]): still its speech
        rest = rest[: nxt.start()]
        break
    rest = _TOKEN.sub(" ", rest)
    parts = [p.strip() for p in _SENTENCE.split(rest.strip()) if p.strip()]
    return " ".join(parts[:sentences])


def spoken_share(item: BoardItem, speech: str) -> float:
    """Share of the note's content words that ``speech`` says. 1.0 means every word."""
    owed = _content(owed_words(item))
    if not owed:
        return 1.0
    return len(owed & _content(speech)) / len(owed)


def _phrase_in(owed: list[str], said: list[str]) -> bool:
    n = len(owed)
    return any(said[i : i + n] == owed for i in range(len(said) - n + 1))


def said_as_written(item: BoardItem, speech: str) -> bool:
    """True when every phrase the item owes appears in ``speech`` word for word."""
    said = _words(speech)
    return all(_phrase_in(_words(phrase), said) for phrase in owed_phrases(item))


#: The marker the tutor writes right before a question, so it is written on the board while
#: it is being asked, and the id prefix of the board note it becomes.
ASK_TOKEN = "ask"
#: The ask mark as the model writes it: ``[[ask: its board line]]``, or a bare ``[[ask]]``
#: (code's own mark at a hand-over the model left unmarked is bare).
_ASK_MARK = re.compile(r"\[\[\s*ask(?:\s*:[^\]]*)?\s*\]\]", re.IGNORECASE)
#: What a question's line on the board opens with.
QUESTION_LABEL = "Question:"


def is_ask_token(token: str) -> bool:
    """Whether a board token is the ask mark: ``ask`` or ``ask: its board line``."""
    lowered = token.strip().lower()
    return lowered == ASK_TOKEN or lowered.startswith(ASK_TOKEN + ":")


def ask_form(token: str) -> str:
    """The board line the model wrote in ``[[ask: ...]]``; "" for a bare ask."""
    _head, _colon, given = token.strip().partition(":")
    return " ".join(given.split())


def asked_text(raw: str, cases: Iterable[str] = (), points: Iterable[str] = ()) -> str:
    """The question a turn asks, whole, as the learner heard it: the check opens on it and
    the answer is graded against it, and the board shows its line (``board_question``).
    What follows the turn's last ``[[ask]]`` marker, as the voice says it, to the end of
    its last question sentence, or to the end of the turn when it asks
    in instructions (live, 5 Nov 2026, session c1011c5e, ledger 8.1: "Read it, and tell me
    whether it sounds like what a top-scoring response sounds like, and why. Point to the
    words that decide it for you." is one asking). ``cases``: the words of the cases the
    turn puts up or asks on. A case read aloud there is the case, which the board shows as
    itself, never the question: the question starts after the last sentence that reads one
    (session 9f706d84: "[[ask]] Two learners describe the same chart. Learner A says:
    '...' Which learner is doing what Describe Image asks for, and why? What is the other
    one doing wrong?" wrote the case again as the question line, and the check heard only
    its last question; session c1011c5e, ledger 10.1: "What is it marked on, and what does
    a really good answer do?" read t2kc's own question before "Answer both of those for
    your friend."). ``points``: the cases' tokens. A sentence after the mark that carries
    one points to its case: the asking begins after the last such sentence that something
    follows, as it does with no mark (``handover_start``)."""
    matches = list(re.finditer(_ASK_MARK, raw))
    if not matches:
        return ""
    after = raw[matches[-1].end() :]
    pieces = sentences_of(after)
    pointed = [n for n, piece in enumerate(pieces) if points_to_case(piece, points)]
    if pointed and any(_WORD_CHAR.search(_TOKEN.sub(" ", piece))
                       for piece in pieces[pointed[-1] + 1 :]):
        after = "".join(pieces[pointed[-1] + 1 :])
    rest = " ".join(voiced(after).split())
    rest = rest[_case_read(rest, cases) :]
    asks = [found.end() for found in _SENTENCE_END.finditer(rest) if rest[found.start()] == "?"]
    question = rest[: asks[-1]] if asks else rest
    return " ".join(question.split())


#: Where a sentence of speech ends: its stop, then any quote or bracket that closes on it.
_SENTENCE_END = re.compile(r"[.!?][\"'’”)\]]*(?=\s|$)")


def board_asking(raw: str, cases: Iterable[str] = (), points: Iterable[str] = ()) -> str:
    """The asking a question's line is held to (``board_question``): what the turn's last
    ask mark asks (``asked_text``); when nothing is said after that mark (a mark written
    after its question), the last question sentence said before it, else the last sentence
    before it, as the check then hears it (``LessonEngine._heard_question``). "" when
    ``raw`` holds no ask mark."""
    marks = list(re.finditer(_ASK_MARK, raw))
    asked = asked_text(raw, cases, points)
    if asked or not marks:
        return asked
    said = [" ".join(piece.split()) for piece in sentences_of(voiced(raw[: marks[-1].start()]))]
    said = [sentence for sentence in said if _WORD_CHAR.search(sentence)]
    for sentence in reversed(said):
        if sentence.rstrip(" \"'”’)").endswith("?"):
            return sentence
    return said[-1] if said else ""


#: Where a question's line came from (``board_question``): the model's own ``[[ask: ...]]``,
#: the asking's question sentences, or the asking whole, as spoken.
LINE_MODEL = "model"
LINE_QUESTION = "question sentences"
LINE_SPOKEN = "as spoken"
#: Why the model's ``[[ask: ...]]`` was not the line.
FORM_NOT_ITS_WORDS = "not the question's own words"
FORM_NOTHING_ASKED = "no question heard after it"
FORM_TOO_WIDE = "wider than a board line, and the question sentences are shorter"


class BoardQuestion(NamedTuple):
    """A question's line on the board, its words with no label (``text``; "" when the
    turn asked nothing), where they came from (``source``) and, when the model wrote a
    board line that is not the line, why (``refused``)."""

    text: str
    source: str
    refused: str = ""


#: The words that make a sentence a question: a board line may ask with one its asking
#: puts another way ("why" for "what makes it so").
_ASKING_WORDS = frozenset("what which why how who whom whose when where whether".split())


def _stem(word: str) -> str:
    """``word`` without an inflection ending, so "charts", "chart", "pauses" and "pausing"
    each meet the other's form."""
    for ending in ("ing", "ed", "es", "s"):
        if ending == "s" and word.endswith("ss"):
            continue
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            word = word[: -len(ending)]
            break
    return word[:-1] if word.endswith("e") and len(word) > 3 else word


def _said_words(text: str) -> set[str]:
    """Every word of ``text``, stemmed, a possessive as its noun."""
    return {_stem(word.removesuffix("'s")) for word in _words(text)}


def _line_content(text: str) -> set[str]:
    """The words of a board line that must be its asking's own: every word but a function
    word, a contraction or a question word."""
    out: set[str] = set()
    for word in _words(text):
        word = word.removesuffix("'s")
        if "'" in word or word in _STOP or word in _ASKING_WORDS:
            continue
        out.add(_stem(word))
    return out


def question_sentences(asked: str) -> str:
    """The sentences of ``asked`` that end on a question mark, as said: a lead-in, a case
    told again or an instruction on how to answer, said before or between them, is not the
    question. "" when no sentence of it does: an asking in instructions is its own
    question."""
    pieces: list[str] = []
    start = 0
    for found in _SENTENCE_END.finditer(asked):
        if asked[found.start()] == "?":
            pieces.append(asked[start : found.end()].strip())
        start = found.end()
    return " ".join(pieces)


def fits_a_board_line(text: str) -> bool:
    """Whether ``text``, labelled as a question, is one row of the board (``note_rows``)."""
    return note_rows(f"{QUESTION_LABEL} {text}") <= 1


def board_question(asked: str, form: str = "") -> BoardQuestion:
    """The line a question goes up as, its voice asking it whole (``asked``, ``asked_text``):
    the board line the model wrote in its ask mark (``form``, ``[[ask: ...]]``), else the
    asking's question sentences (``question_sentences``), else the asking whole, as
    spoken (TCY, 6 Nov 2026: "really long questions are written on the board"; the line
    held the whole asking, lead-in and instructions included, as "In that light, tell me
    two things you would listen for in the poem, and say whether you think something tiny
    falling could be the turning point for the speaker's mood.").

    The model's line is the question's own words: every word of it but a function word or
    a question word is a word of the asking (stemmed, so "charts" meets "chart"), so
    nothing goes up that the voice did not ask; one with a word of its own is a new
    question and is refused, as is one written over nothing asked. One wider than a board
    line goes up only when the question sentences are no shorter. Code cuts no sentence
    short and reorders or adds no word: the line is the model's words, or whole sentences
    of the asking."""
    asked, form = " ".join(asked.split()), " ".join(form.split())
    sentences = question_sentences(asked)
    spoken = (
        BoardQuestion(sentences, LINE_QUESTION) if sentences and sentences != asked
        else BoardQuestion(asked, LINE_SPOKEN)
    )
    if not form:
        return spoken
    if not asked:
        return spoken._replace(refused=FORM_NOTHING_ASKED)
    own = _line_content(form)
    if not own or not own <= _said_words(asked):
        return spoken._replace(refused=FORM_NOT_ITS_WORDS)
    if fits_a_board_line(form) or len(form) <= len(spoken.text):
        return BoardQuestion(form, LINE_MODEL)
    return spoken._replace(refused=FORM_TOO_WIDE)


def unlabelled(line: str) -> str:
    """A question's line without its label (``QUESTION_LABEL``)."""
    if line[: len(QUESTION_LABEL)].casefold() == QUESTION_LABEL.casefold():
        return line[len(QUESTION_LABEL) :].strip()
    return line.strip()


def reads_case(text: str, cases: Iterable[str]) -> bool:
    """Whether ``text`` reads one of ``cases`` aloud: its words are, in order, a stretch of
    that case's words."""
    said = _words(text)
    return bool(said) and any(
        f" {' '.join(said)} " in f" {' '.join(words)} "
        for words in (_words(case) for case in cases) if words
    )


def _case_read(text: str, cases: Iterable[str]) -> int:
    """Where ``text`` stops reading a case aloud: the end of the last sentence that reads
    one (``reads_case``) before its last sentence that does not; 0 when no sentence reads
    one, or when every sentence does: then the case is all it asked."""
    cases = tuple(cases)
    start, read, cut = 0, 0, 0
    ends = [found.end() for found in _SENTENCE_END.finditer(text)]
    if not ends or ends[-1] < len(text.rstrip()):
        ends.append(len(text))
    for end in ends:
        sentence = text[start:end]
        if reads_case(sentence, cases):
            read = end
        elif _WORD_CHAR.search(sentence):
            cut = read
        start = end
    return cut


def points_to_case(text: str, points: Iterable[str]) -> bool:
    """Whether ``text`` carries the token of one of the cases ``points`` names."""
    tokens = {p.strip().casefold() for p in points if p.strip()}
    return any(token.strip().casefold() in tokens for token in _TOKEN.findall(text))


def handover_start(sentences: list[str], before: str, cases: Iterable[str],
                   points: Iterable[str]) -> int | None:
    """Where the hand-over of a turn that points to a case begins, in ``sentences``
    (``sentences_of``; ``before`` is what the turn said before them): the sentence after
    the last one that carries a case's token (``points``; all of ``sentences`` when that
    sentence was said before them), past the last sentence that reads a case aloud
    (``cases``, ``reads_case``). The card asks for the token at the start of the sentence
    that points to the case and for the question on it after that sentence (live, 5 Nov
    2026, session c1011c5e, ledgers 8.1 and 10.1). None when the turn points to no case,
    or nothing follows but the case."""
    points, cases = tuple(points), tuple(cases)
    if not any(p.strip() for p in points):
        return None
    pointed = [i for i, sentence in enumerate(sentences) if points_to_case(sentence, points)]
    if not pointed and not points_to_case(before, points):
        return None
    after = [i for i in range(pointed[-1] + 1 if pointed else 0, len(sentences))
             if _WORD_CHAR.search(_TOKEN.sub(" ", sentences[i]))]
    read = [i for i in after if reads_case(voiced(sentences[i]), cases)]
    if read:
        after = [i for i in after if i > read[-1]]
    return after[0] if after else None


def marker_of(item: BoardItem) -> str:
    """The token the tutor writes for ``item``: its id, ``note: words`` for a note the
    tutor wrote itself, or ``ask`` for a question."""
    if item.id.startswith("adhoc"):
        return f"note: {item.text}"
    if item.id.startswith(ASK_TOKEN):
        return ASK_TOKEN
    return item.id


def note_report(item: BoardItem, text: str) -> dict[str, float | bool | str]:
    """One reveal measured against the raw turn text that carries its marker."""
    after = following(text, marker_of(item), window(item))
    return {
        "id": item.id,
        "owed": owed_words(item),
        "following": after,
        "share": round(spoken_share(item, after), 2),
        "asWritten": said_as_written(item, after),
    }
