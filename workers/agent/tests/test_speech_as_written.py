"""The tutor's speech is spoken as the model wrote it (user decision, 18 Oct 2026). Code
reads the header lines at the start of a turn, takes the board markers out of the voice,
holds a task's secrets and a steering turn's one sentence, and drops a sentence that is
nothing but praise when praise is not allowed. Nothing else is cut, replaced or rewritten:
not a long reaction, not what they said, said back, not "let me show you", not a word that
looks like a header inside a sentence."""

from __future__ import annotations

from support import (
    GENTLE,
    PRAISE_ONLY,
    _stream,
    answer,
    blueprint,
    feedback_runs_on,
    judged,
    judgment,
    speak,
    to_check,
)
from support import _tone_live as _tone
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.live import LiveLesson
from tutor_agent.lesson.prompts import TONE_PREFIX, VERDICT_PREFIX, speech_of
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.tone import split_headers

#: Eleven words, no note, no question: what a reaction rule used to replace.
OPENER = "Yes, that is the very rule the examiner listens for here."
ONE = "That's the golden rule at work."
TWO = "It's all about what your mouth does, not what your eyes see."


def _runs_on() -> BlueprintV3:
    """``feedback_runs_on`` with s2's case check the document's try-first question
    (``try_first``): a response goes on to s2's brief chunks, the case and its check in the
    same turn, never a chunk taught whole."""
    from tutor_agent.lesson.pedagogy.target import TRY_FIRST

    plan = feedback_runs_on().model_copy(deep=True)
    for chunk in plan.targets[1].chunks:
        if chunk.check is not None and chunk.check.case is not None:
            object.__setattr__(chunk.check, TRY_FIRST, True)
    return plan


def _at_check(engine: LessonEngine) -> None:
    """Taught to the first target's mastery question, the document's own: a right answer
    to it goes straight on into s2's first chunk, said in passing, and its note, then s2's
    case and check, which these tests read as it is spoken."""
    to_check(engine)
    answer(engine, "correct")
    assert engine.pending_check == "s1q1"


def _engine_at_check() -> LessonEngine:
    engine = LessonEngine(_runs_on(), learner_name="Rakesh")
    _at_check(engine)
    return engine


def _live(tones: list[str]) -> LiveLesson:
    live = _tone(tones, _runs_on())
    _at_check(live.engine)
    return live


def _accepts(engine: LessonEngine) -> str:
    """The words the document's key for the open question accepts."""
    owner = engine.check_target(engine.pending_check)
    return " ".join(owner.document_question(engine.pending_check).key.accept)


def _assessed(engine: LessonEngine, said: str, verdict: str) -> Beat:
    """The learner says ``said`` and the private assessment reads ``verdict``."""
    beat = engine.on_learner(said)
    assert beat.kind == "grade"
    return accept_assessment(engine, beat, judgment(engine, beat, verdict))


def _live_assessed(live: LiveLesson, said: str, verdict: str) -> None:
    live.user_turn(said)
    live.current = accept_assessment(live.engine, live.current, judged(live, verdict))


def _in_order(text: str, *parts: str) -> bool:
    at = 0
    for part in parts:
        found = text.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    return True


def test_a_correct_answers_opener_and_the_sentences_before_the_note_are_spoken_whole():
    engine = _engine_at_check()
    beat = _assessed(engine, _accepts(engine) + " because it keeps the flow going", "correct")
    assert beat.kind == "grade" and beat.board
    note = beat.board[0]
    finished = speak(
        engine,
        beat,
        f"INTENT: answer\nVERDICT: correct\n{OPENER} {ONE} {TWO} "
        f"[[{note.id}]] {note.text} is the idea here. [[ask]] What do you think now?",
    )
    assert _in_order(
        finished.speech, OPENER, ONE, TWO, "is the idea here.", "What do you think now?"
    )
    assert "[[" not in finished.speech


def test_the_live_stream_speaks_a_correct_answers_turn_as_written():
    tones: list[str] = []
    live = _live(tones)
    _live_assessed(live, _accepts(live.engine), "correct")
    note = live.current.board[0]
    out = _stream(
        live,
        [
            f"{VERDICT_PREFIX} correct\n{TONE_PREFIX} {PRAISE_ONLY}\n{OPENER} ",
            f"{ONE} {TWO} ",
            f"[[{note.id}]] {note.text} is the idea here. ",
            "[[ask]] What do you think now?",
        ],
    )
    assert _in_order(out, OPENER, ONE, TWO, f"[[{note.id}]]", "is the idea here.", "[[ask]]")
    assert out.rstrip().endswith("What do you think now?")


def test_let_me_show_you_is_spoken():
    engine = LessonEngine(blueprint(), learner_name="Rakesh")
    turn = speak(
        engine,
        engine.opening(),
        "Let me show you one example. [[s1b1]] Fluency is a steady pace. What do you notice?",
    )
    assert turn.speech.startswith("Let me show you one example. Fluency is a steady pace.")


def test_a_header_word_inside_a_sentence_is_spoken_intact():
    engine = _engine_at_check()
    beat = _assessed(engine, "I would just shout at them", "incorrect")
    turn = speak(
        engine,
        beat,
        f"INTENT: answer\n{VERDICT_PREFIX} incorrect\n{TONE_PREFIX} {GENTLE}\n"
        "Not quite. Choose the right tone: polite and firm. [[ask]] Which tone fits a complaint?",
    )
    assert "Choose the right tone: polite and firm." in turn.speech
    assert "INTENT" not in turn.speech and "VERDICT" not in turn.speech
    # Only the opening block's values are read; a header line written again after a
    # sentence is never spoken (live, 3 Nov 2026), while a header word inside one is.
    assert split_headers("INTENT: answer\nNice. INTENT: answer Nice again.") == (
        {"INTENT:": "answer"}, "Nice. Nice again."
    )
    assert speech_of("TONE: warm\nThe right tone: polite.", graded=False) == (
        "The right tone: polite."
    )


def test_the_live_stream_speaks_a_header_word_inside_a_sentence():
    tones: list[str] = []
    live = _live(tones)
    _live_assessed(live, "I would just shout at them", "incorrect")
    out = _stream(
        live,
        [
            f"{VERDICT_PREFIX} incorrect\n{TONE_PREFIX} {GENTLE}\nNot quite. ",
            "Choose the right tone: polite and firm. ",
            "Which tone fits a complaint?",
        ],
    )
    # The hand-over question the model left unmarked is marked for the board as spoken.
    assert out.rstrip() == (
        "Not quite. Choose the right tone: polite and firm. [[ask]] Which tone fits a complaint?"
    )


def test_praise_not_allowed_drops_only_a_sentence_that_is_nothing_but_praise():
    engine = _engine_at_check()
    beat = _assessed(engine, "reading quickly helps because it shows confidence", "partial")
    turn = speak(
        engine,
        beat,
        f"INTENT: answer\n{VERDICT_PREFIX} partial\n{TONE_PREFIX} {GENTLE}\n"
        "Well done! The present perfect is the tense here. [[ask]] Why does a restart hurt?",
    )
    assert not turn.result.praise_allowed
    assert turn.speech.startswith("The present perfect is the tense here.")
    assert "Well done" not in turn.speech


def test_praise_allowed_strips_nothing():
    engine = _engine_at_check()
    beat = _assessed(engine, _accepts(engine) + " because it keeps the flow going", "correct")
    note = beat.board[0]
    turn = speak(
        engine,
        beat,
        f"INTENT: answer\n{VERDICT_PREFIX} correct\n{TONE_PREFIX} {PRAISE_ONLY}\n"
        f"Well done, Rakesh! Exactly right. [[{note.id}]] {note.text} is the idea. [[ask]] Next?",
    )
    assert turn.result.praise_allowed
    assert turn.speech.startswith("Well done, Rakesh! Exactly right.")


def test_the_live_stream_drops_a_praise_only_sentence_and_keeps_the_teaching_whole():
    tones: list[str] = []
    live = _live(tones)
    _live_assessed(live, "reading quickly helps because it shows confidence", "partial")
    out = _stream(
        live,
        [
            f"{VERDICT_PREFIX} partial\n{TONE_PREFIX} {GENTLE}\nGreat job, Rakesh! ",
            "The present perfect is the tense here, exactly forty seconds of it. ",
            "Why does a restart hurt?",
        ],
    )
    assert "Great job" not in out
    assert "The present perfect is the tense here, exactly forty seconds of it." in out
    assert out.rstrip().endswith("Why does a restart hurt?")
