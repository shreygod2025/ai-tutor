"""One tutor turn, identically for the live session and the harnesses.

``agent_instructions`` is the single system message a session starts with: the stable
tutor prompt, then the lesson header. A beat's card is appended as a trailing system
message for that generation only (``AgentSession.generate_reply(instructions=card)``).

``finish_turn`` turns raw model text into what the learner gets: the header lines read and
removed, ``[[id]]`` tokens resolved to board items through the engine (unknown or repeated
ids are dropped; a row token with no sentence of its own draws nothing), markers taken out
of the speech, and a sentence that is nothing but praise dropped unless the engine's
verdict allows it. Every other sentence is spoken as the model wrote it. The live session
applies the same steps to a stream.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from tutor_agent.ink_markers import voiced
from tutor_agent.lesson.blueprint import BlueprintV3, BoardItem
from tutor_agent.lesson.board_speech import (
    RowWriter,
    ask_form,
    board_asking,
    board_question,
    handover_start,
    is_ask_token,
    rows_unsaid,
    sentences_of,
)
from tutor_agent.lesson.engine import ADHOC_PREFIX, Beat, LessonEngine, TurnResult
from tutor_agent.lesson.fidelity import FidelityContext, TurnGuard
from tutor_agent.lesson.latin import romanise
from tutor_agent.lesson.opening import SelectedOpening, choose_opening_variant, question_for
from tutor_agent.lesson.prompts import (
    FOLLOWUP_TOKEN,
    TUTOR_SYSTEM,
    document_line,
    session_header,
    standing_rules,
)
from tutor_agent.lesson.tone import without_stray_marks

_TOKEN = re.compile(r"\[\[([^\]]+)\]\]")
#: The verdicts whose turn hints and asks again, when it is not the learner's last go.
#: A board id written with single brackets ("[s2b1]"): still a reveal, and never spoken.
_LOOSE_TOKEN = re.compile(r"(?<!\[)\[((?:s\d+b\d+(?:\.\d+)?)|recap)\](?!\])")
#: The longest text that could still become a board id once its closing bracket arrives.
_TOKEN_HOLD_CHARS = 12


def normalise_tokens(text: str) -> str:
    return _LOOSE_TOKEN.sub(r"[[\1]]", text)


#: Beats that answer the learner and open with a reaction to what they said. The lab
#: measures the reaction's length on these (``eval/tutor_lab``); code holds nothing.
REACTED_BEATS = frozenset(
    {"ack", "grade", "reply", "reask", "place", "presence"}
)
#: What the learner did that earns a reaction: an answer, a give-up, a remark. A question,
#: a feeling or a request is met on its own terms, and its first sentence is the answer.
REACTED_INTENTS = frozenset({"answer", "dont_know", "chat"})
#: Verdicts whose turn opens with a reaction; a question is answered first instead.
REACTED_VERDICTS = frozenset({"correct", "partial", "incorrect"})


#: Markers that are not board notes: the ask marks and the engine's own ``[[taught: ...]]``,
#: ``[[need: ...]]`` and ``[[followup: ...]]`` records and receipts, which never carry the
#: idea.
_NOT_A_NOTE = re.compile(
    r"\[\[\s*(?:ask|asked|taught|need|followup|supported|answered)\b", re.IGNORECASE,
)


def has_note(piece: str) -> bool:
    """Whether ``piece`` carries a board note marker (``[[ask]]``, ``[[asked: ...]]`` and
    ``[[taught: ...]]`` are not notes)."""
    return any(not _NOT_A_NOTE.match(m) for m in _MARKER.findall(piece))


def _asks(sentence: str, question: str) -> bool:
    words = {w for w in re.findall(r"[a-z0-9]+", question.lower()) if len(w) > 3}
    said = set(re.findall(r"[a-z0-9]+", sentence.lower()))
    return bool(words) and len(words & said) >= max(1, len(words) // 2)


class TokenNormaliser:
    """``normalise_tokens`` for a stream split at arbitrary points."""

    def __init__(self) -> None:
        self._held = ""

    def feed(self, text: str) -> str:
        buffer = self._held + text
        cut = buffer.rfind("[")
        if cut >= 0 and "]" not in buffer[cut:] and len(buffer) - cut <= _TOKEN_HOLD_CHARS:
            while cut > 0 and buffer[cut - 1] == "[":
                cut -= 1  # hold a whole bracket run, so [[ is never split from its id
            self._held, buffer = buffer[cut:], buffer[:cut]
        else:
            self._held = ""
        return normalise_tokens(buffer)

    def flush(self) -> str:
        held, self._held = self._held, ""
        return normalise_tokens(held)


def agreement_only(text: str) -> str:
    """``text`` up to the end of its first sentence: what a turn that agrees to a request
    (stop, move on, an example, a question) may say before code moves the lesson."""
    match = _SENTENCE_END.search(text)
    return text if match is None else text[: match.end()]


_MARKER = re.compile(r"\[\[[^\]]*\]\]")
_ASK = re.compile(r"\[\[\s*ask(?:\s*:[^\]]*)?\s*\]\]", re.IGNORECASE)
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")
#: The ``[[ask]]`` mark before the hand-over question, for the live stream.
ASK_RE = _ASK
#: Turns whose sentences are checked against what the lesson has already said. The recap
#: restates on purpose; a quick check's result and a re-ask are a sentence long.
_WORD = re.compile(r"[\w'’-]+")


def unmarked(text: str) -> str:
    """``text`` with every board marker blanked out, the same length, so a full stop inside
    a note is not counted as the end of a spoken sentence."""
    blank = _MARKER.sub(lambda match: " " * len(match.group()), text)
    # A marker still streaming in has no end yet: what there is of it is not speech either.
    opened = blank.rfind("[[")
    if opened >= 0:
        blank = blank[:opened] + " " * (len(blank) - opened)
    return blank


# -- the stream's sentences, held to the document ---------------------------------------


def is_asking(sentence: str) -> bool:
    """Whether ``sentence`` asks: it carries ``[[ask]]`` or ends on a question mark."""
    return ASK_RE.search(sentence) is not None or unmarked(sentence).rstrip().endswith("?")


def spoken_sentence_end(text: str) -> int:
    """Where the first complete spoken sentence of ``text`` ends (its gap has arrived), a
    full stop inside a board marker not counting; -1 while there is none."""
    plain = unmarked(text)
    for index, char in enumerate(plain[:-1]):
        if char in ".!?" and plain[index + 1].isspace():
            return index
    return -1


def release(pending: str, *, hold_last: bool = False) -> tuple[str, str] | None:
    """``(sentence, rest)``: the first sentence of ``pending`` the stream may judge and speak
    now, and the text after it. None while it must wait: no sentence has ended yet, or a
    question has ended with nothing complete after it, which may be the turn's hand-over.
    When more speech follows a question it was asked inside the turn, and is spoken in its
    place, so a rhetorical "?" never holds the rest of the turn. ``hold_last``
    (``TurnGuard.holds_last``): the turn's last sentence must be known, so a sentence no
    spoken word follows yet waits until one does or the turn ends."""
    cut = spoken_sentence_end(pending)
    if cut < 0:
        return None
    sentence, rest = pending[: cut + 1], pending[cut + 1 :]
    if is_asking(sentence) and spoken_sentence_end(rest) < 0:
        return None
    if hold_last and not unmarked(rest).strip():
        return None
    return sentence, rest


def turn_guard(engine: LessonEngine, beat: Beat | None, *,
               reasks: bool = False) -> tuple[TurnGuard, Exception | None]:
    """The fidelity guard for ``beat``'s turn (``fidelity.TurnGuard``), held to the engine's
    inputs for it (``LessonEngine.fidelity_inputs``), read once. Inputs that cannot be read
    leave a guard that reads nothing, since the guard never stops a turn; the error is
    returned for the caller's log."""
    guard = TurnGuard(waits=bool(beat is not None and beat.waits), reasks=reasks)
    if beat is None:
        return guard, None
    try:
        given = engine.fidelity_inputs(beat)
        guard.checks = bool(given.check_or_hint)
        guard.context = FidelityContext.from_inputs(given)
    except Exception as error:  # noqa: BLE001 - the guard never stops a turn
        return guard, error
    return guard, None


def guard_speech(guard: TurnGuard, text: str) -> str:
    """``text`` as the learner hears it: its sentences, released as the live stream releases
    them (``release``), each judged by ``guard`` in order, the cut ones dropped. The lab's
    turn runs this, so its learner hears what a session's would."""
    kept: list[str] = []
    pending = text
    while (found := release(pending, hold_last=guard.holds_last)) is not None:
        sentence, pending = found
        if not guard.judge(sentence, asks=is_asking(sentence)).cut:
            kept.append(sentence)
    if pending.strip() and not guard.judge(pending, asks=is_asking(pending), last=True).cut:
        kept.append(pending)
    return "".join(kept)


def agent_instructions(
    blueprint: BlueprintV3,
    learner_name: str,
    known: list[str] | None = None,
    *,
    document: Sequence[tuple[str, str]] = (),
) -> str:
    """The one system message of a lesson (REDESIGN 5.1): TUTOR_SYSTEM with HOW YOU
    CHECK, the standing rules no card repeats, THE DOCUMENT SAYS (``document``: the
    document's teaching text, ``LessonEngine.document_blocks``, fixed for the lesson, which
    no card carries), and its header with the lesson's parts."""
    said = f"{document_line(list(document))}\n\n" if document else ""
    return (
        f"{TUTOR_SYSTEM}\n\n{standing_rules()}\n\n{said}"
        f"{session_header(blueprint, learner_name, known)}"
    )


_NAME = re.compile(r",?\s*\{name\}")


def with_name(line: str, learner_name: str) -> str:
    """A compiled line with the learner's first name in its ``{name}`` slot, or without it."""
    if learner_name:
        return line.replace("{name}", learner_name)
    bare = re.sub(r"\s+([,.!?])", r"\1", _NAME.sub("", line)).strip(" ,")
    return bare[:1].upper() + bare[1:]


def opening_line(blueprint: BlueprintV3, learner_name: str) -> str:
    """The greeting, written for this lesson when it was compiled and played at once, before
    any model call. A lesson compiled without one gets a plain hello."""
    return select_opening(blueprint, learner_name).introduction


def opener_line(blueprint: BlueprintV3, learner_name: str = "") -> str:
    """The question the greeting ends on, about the learner and this task: the one the
    lesson's compiler wrote for it, so it belongs to this document and no other. A lesson
    compiled without a usable one gets a personal question about its approved task. A ``{name}``
    slot the compiler put here is filled or dropped like the greeting's (live, 13 Oct 2026:
    "Have you tried Describe Image before, {name}?" was spoken with the braces)."""
    return select_opening(blueprint, learner_name).question


def select_opening(
    blueprint: BlueprintV3, learner_name: str = "", *, session_id: str = "",
    previous_id: str = "", variant_id: str = "",
) -> SelectedOpening:
    """Shared runtime/lab selection, with the introduction and question kept together."""
    variant = choose_opening_variant(
        blueprint, session_id=session_id, previous_id=previous_id, variant_id=variant_id,
    )
    if variant is not None:
        return SelectedOpening(
            variant_id=variant.id, approach=variant.approach,
            introduction=with_name(variant.introduction, learner_name),
            question=with_name(variant.question, learner_name),
            paragraph_ids=tuple(variant.paragraph_ids),
        )
    hello = f"Hi {learner_name}!" if learner_name else "Hi there!"
    introduction = (
        with_name(blueprint.opening, learner_name) if blueprint.opening.strip()
        else f"{hello} Today we're working on {blueprint.title}. Let's begin!"
    )
    return SelectedOpening(
        variant_id="", approach="", introduction=introduction,
        question=with_name(question_for(blueprint), learner_name),
    )


def _receipt(marker: str) -> bool:
    return marker[2:-2].strip().partition(":")[0].strip().casefold() == FOLLOWUP_TOKEN


def handover_marked(
    text: str, *, before: str = "", personal: bool = True, instruction: bool = False,
    cases: Sequence[str] = (), points: Sequence[str] = (),
) -> tuple[str, str]:
    """``(text, asked)``: ``text`` with ``[[ask]]`` put where the turn's hand-over begins,
    and the hand-over as spoken, when the turn (``before`` is what it already said) wrote
    no ask mark and no personal-question receipt. The model is not asked to mark a
    question: a turn that hands over on one has it drawn as spoken, in the model's words
    (TCY: every question the tutor asks is on the board).

    A turn that points to a case it puts up or asks on (``points``: the cases' tokens; the
    card asks for the token at the start of the sentence that points to the case, and the
    question on it in sentences of their own after that one) hands over on everything after
    that sentence, instructions included, past a case read aloud (``cases``: their words;
    ``board_speech.reads_case``): live, 5 Nov 2026, session c1011c5e, ledger 8.1, "Read
    it, and tell me whether it sounds like what a top-scoring response sounds like, and
    why. Point to the words that decide it for you." was marked at its last sentence alone,
    and ledger 10.1's "Answer both of those for your friend.", after t2kc's own question
    read aloud, was not marked at all. Otherwise the mark goes before the last question
    sentence. ``instruction``: the turn hands over a check written live, which opens on what
    it heard (``LessonEngine._heard_question``): with no question sentence anywhere in the
    turn, its last spoken sentence is the check, an instruction ("Tell me what you would say
    to them."), and is marked the same way (live, 5 Nov 2026, session 99897a8e: three of
    eight checks were asked as instructions and none was written). The document's own
    instruction handed over as written ("Read the text aloud.") is the card's to mark.
    ``personal`` False: the turn's card offers no personal question, so a receipt the model
    wrote anyway is refused (``LessonEngine.followup_refused``): the question it ends is
    never the one marked, and the turn's own question before it is. ``(text, "")`` when
    nothing is marked."""
    whole = before + text
    if personal and any(_receipt(marker) for marker in _MARKER.findall(whole)):
        return text, ""  # a model-labelled personal diagnostic is spoken, never drawn
    if _ASK.search(whole) is not None:
        return text, ""
    sentences = sentences_of(text)
    # A refused personal question is the last question before its receipt: not the turn's.
    skip = -1
    if not personal:
        receipts = [i for i, sentence in enumerate(sentences)
                    if any(_receipt(marker) for marker in _MARKER.findall(sentence))]
        if receipts:
            skip = next((i for i in range(receipts[-1], -1, -1)
                         if unmarked(sentences[i]).rstrip().endswith("?")), -1)
    start = None if skip >= 0 else handover_start(sentences, before, cases, points)
    if start is None:
        start = next((i for i in range(len(sentences) - 1, -1, -1)
                      if i != skip and unmarked(sentences[i]).rstrip().endswith("?")), None)
    if start is None and instruction and not any(
        unmarked(sentence).rstrip().endswith("?") for sentence in sentences_of(whole)
    ):
        start = next((i for i in range(len(sentences) - 1, -1, -1)
                      if unmarked(sentences[i]).strip()), None)  # a mark alone says nothing
    if start is None:
        return text, ""
    asked = " ".join(voiced("".join(sentences[start:])).split())
    sentence = sentences[start]
    lead = sentence[: len(sentence) - len(sentence.lstrip())]
    sentences[start] = f"{lead}[[ask]] {sentence.lstrip()}"
    return "".join(sentences), asked


def hands_over_live(beat: Beat | None, *, reasks: bool = False) -> bool:
    """Whether ``beat`` hands over a check written live for the first time on this turn:
    the check opens on the turn's question as heard, an instruction when it asks none."""
    return beat is not None and not reasks and beat.then is not None and (
        beat.then.check is not None
    )


def short_ask(beat: Beat, verdict: str | None, reasks: bool) -> bool:
    """Whether the turn ends on the open check put again in fresh words (a rephrase, by
    the accepted decision) rather than on a lesson question it hands over."""
    del verdict, reasks
    return beat.decision is not None and beat.decision.action == "rephrase" and not (
        beat.then is not None and beat.then.asks
    )


def closing_line(blueprint: BlueprintV3, learner_name: str) -> str:
    """The goodbye, spoken by code right after the recap, pointing to the notes; written for
    this lesson when it was compiled. Then the room closes."""
    if blueprint.closing.strip():
        return with_name(blueprint.closing, learner_name)
    name = f", {learner_name}" if learner_name else ""
    return (
        f"And that's the end of today's lesson on {blueprint.title}{name}. "
        "Your notes are ready to download. Well done today, and see you next time!"
    )


@dataclass
class FinishedTurn:
    beat: Beat
    raw: str
    speech: str
    reveals: list[BoardItem] = field(default_factory=list)
    rejected_tokens: list[str] = field(default_factory=list)
    #: What code put up whole after the turn's words wrote none of it: the board items of
    #: the chunks it taught (``LessonEngine.owed_board``).
    owed_board: list[BoardItem] = field(default_factory=list)
    result: TurnResult | None = None
    next_beat: Beat | None = None
    #: How the session listens once this turn is over (``LIMITS.enums.listenMode``): the
    #: next beat's way when one follows, else the engine's for the floor it opened ("" for
    #: the lesson's ordinary turn-taking). A task beat with no card (a preparation
    #: window) is finished with ``raw`` "": no model turn, and this says how to listen.
    listen_mode: str = ""


def finish_turn(
    engine: LessonEngine, beat: Beat, raw: str, *, interrupted: bool = False,
    decoded: bool = False, asked: bool = True,
) -> FinishedTurn:
    """``raw`` as the learner got it. ``asked`` False: the fidelity guard cut the turn's
    hand-over question before it was heard (``guard_speech``), so the turn handed nothing
    over and the ask repair puts the question again (``LessonEngine.after_tutor``)."""
    from tutor_agent.lesson.prompts import (
        ANSWER_TOKEN,
        ASKED_TOKEN,
        EXAMPLE_TOKEN,
        FOLLOWUP_TOKEN,
        INTENT_PREFIX,
        NEED_TOKEN,
        SUPPORT_TOKEN,
        TAUGHT_TOKEN,
        parse_intent,
        parse_intent_target,
        parse_verdict,
        speech_of,
    )
    from tutor_agent.lesson.response import response_headers, strip_response_headers
    from tutor_agent.praise import strip_praise

    # Board tokens belong to the beat being spoken, so they resolve before the engine moves
    # on; in a live session they are revealed as the words play, before the turn ends.
    # Header lines (INTENT, VERDICT, then TONE) are read by code and never spoken.
    for item in beat.auto_reveal:
        # Drawn before the turn, as the live session does: the passage is now shown.
        engine.passage_delivered(item)
    if beat.assessment is not None:
        raw = response_headers(beat) + strip_response_headers(raw)
    intent = parse_intent(raw)[0] if beat.listens else None
    target = (
        beat.assessment.navigation_target if beat.assessment is not None
        else parse_intent_target(raw) if intent in ("goto", "next") else ""
    )
    intent_header = f"{INTENT_PREFIX} {intent}{(' ' + target) if target else ''}\n"
    engine.note_intent(intent)
    text = without_stray_marks(normalise_tokens(romanise(speech_of(raw, graded=beat.grades))))
    if intent == "again" and not interrupted:
        # "Say that again": nothing of this turn is spoken or drawn (the live stream stops
        # it at its header lines); code says the last words once more, as the next beat.
        text = ""
    # A turn that asks them to go on (INTENT more) is said as the model wrote it: a cut
    # to its first sentence left "Good pick." with no ask (live, 14 Oct 2026). The
    # question stays theirs by code either way.
    steering = bool(intent) and engine.steers(intent, target)
    if steering:
        # A request to move is agreed to in one sentence; the move itself is code's next
        # beat (made here, as the live stream makes it when it reads the INTENT line), so
        # anything the model taught past that sentence is not spoken. A request for an
        # example of the idea is no move (it is answered in the turn itself), except at
        # the end offer, where it is another go.
        text = agreement_only(text)
        raw = intent_header + text
    if beat.grades:
        said = parse_verdict(raw)[0]
        engine.decide(said, beat)
        # Nothing is cut at a question mark any more (user decision, 14 Oct 2026).
    kept_verdict = engine.decide(parse_verdict(raw)[0], beat) if beat.grades else None
    # A row token the model's own sentence follows draws its row with that sentence; one
    # with no sentence of its own (another token at once, or the end of the turn) draws
    # nothing, and the step's next card lists the row as still to write.
    text, bare_rows = rows_unsaid(text)
    for token, reason in bare_rows:
        engine._brain("row_unsaid", token=token, reason=reason)
    # A row of the list being written goes up with the sentence that says its words,
    # as if its token had been written there (the live stream does the same); a note said
    # in passing goes up whole with its token, so none of its rows is written apart.
    whole = beat.whole
    rows = RowWriter({item.id: item for item in beat.board if item.id not in whole}.get)
    text = "".join(rows.feed(sentence) for sentence in sentences_of(text))
    for token, sentence in rows.said:
        engine._brain("row_said", token=token, text=sentence)
    reasks = engine.stops_at_question(beat, kept_verdict) if beat.grades else False
    if not interrupted and (beat.waits or reasks) and engine.asked_question(beat, reasks=reasks):
        # The question the turn hands over on goes up as spoken when the model did not
        # mark it, as the live stream does (``LiveLesson._mark_handover``).
        text, marked = handover_marked(
            text, personal=not engine.followup_refused(beat),
            instruction=hands_over_live(beat, reasks=reasks),
            cases=engine.case_words(beat, reasks=reasks),
            points=engine.case_points(beat, reasks=reasks),
        )
        if marked:
            engine._brain("ask_marked", text=marked, source="as spoken")
    reveals: list[BoardItem] = []
    rejected: list[str] = []
    ask_marks = 0
    for found in _TOKEN.finditer(text):
        token = found.group(1)
        name, _colon, value = token.strip().partition(":")
        name = name.strip().lower()
        if name in (SUPPORT_TOKEN, ANSWER_TOKEN):
            if beat.decision is not None and beat.decision.action in ("complete", "correct"):
                engine.feedback_delivered(
                    beat, assistance=True,
                    answer=name == ANSWER_TOKEN and beat.decision.action == "correct",
                )
            continue
        if name == FOLLOWUP_TOKEN:
            # The same rule as the live caption timeline: the receipt names the question
            # in the model's words and counts only after spoken words.
            if not interrupted and voiced(text[: found.start()]).strip():
                engine.followup_delivered(beat, value.strip())
            continue
        if is_ask_token(token):
            # The question goes up as it is asked, once per lesson question, as its line:
            # the model's [[ask: ...]] when it is the question's own words, else the
            # asking's question sentences, else as spoken, as the live stream draws it
            # (``LiveLesson._draw_asked``); never a check-in. Asking it again or a hint
            # writes nothing new.
            if not ask_marks:
                question = engine.asked_question(beat, reasks=reasks)
                form = ask_form(token)
                line = board_question(board_asking(
                    text, engine.case_words(beat, reasks=reasks),
                    engine.case_points(beat, reasks=reasks),
                ), form)
                if line.refused:
                    engine._brain("ask_form_refused", form=form, reason=line.refused,
                                  line=line.text)
                written = engine.question_note(question, line.text or question)
                if written is not None:
                    reveals.append(written)
            ask_marks += 1
            continue
        if token.strip().lower().startswith(ASKED_TOKEN + ":"):
            # The learner's question is never written on the board (the mark is retired):
            # a stray one is dropped, and the answer's own note is what goes up.
            engine._brain("board_withheld", token=token.strip(), reason="their question")
            continue
        if token.strip().lower().startswith(EXAMPLE_TOKEN + ":"):
            # An example of the tutor's own goes up as a note of its own, before the words
            # about it, with the same refusal of a line already up.
            token = f"{ADHOC_PREFIX}{token.strip().partition(':')[2].strip()}"
        if token.strip().lower().startswith((TAUGHT_TOKEN, NEED_TOKEN)):
            continue  # read by the engine when the turn ends; nothing is drawn
        if engine.picture_pointed(beat, token):
            continue  # a picture the turn talks through, up as it is pointed to
        item = engine.reveal(beat, token)
        if item is None:
            rejected.append(token)
        else:
            reveals.append(item)
            engine.passage_delivered(item)
    owed_board: list[BoardItem] = []
    if not interrupted and not steering:
        # Heard to its end, the turn taught its chunks: what of their board its words wrote
        # none of goes up whole, as the live session puts it before the floor is theirs
        # (``LiveLesson._put_owed_board``); an example it never pointed to is not drawn.
        for item in engine.owed_board(beat):
            engine.write_whole(item, beat, why="turn end")
            owed_board.append(item)
        for example in engine.examples_unsaid(beat):
            engine._brain("example_unsaid", example=example, beat=beat.kind,
                          target=beat.target_id)
    result, next_beat = engine.after_tutor(beat, raw, interrupted=interrupted, asked=asked)
    speech = " ".join(voiced(text).split())
    if result.suppressed:
        speech = ""
    elif not decoded and (
        not beat.allows_praise
        or (beat.grades and not result.praise_allowed)
        or beat.kind == "ack"
    ):
        speech = strip_praise(speech, name=engine.learner_name)
    listen = next_beat.listen_mode if next_beat is not None else engine.listen_mode()
    return FinishedTurn(
        beat, raw, speech, reveals, rejected, owed_board, result, next_beat, listen_mode=listen
    )
