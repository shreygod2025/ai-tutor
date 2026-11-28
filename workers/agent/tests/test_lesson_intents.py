"""What the learner meant is the model's to read, on the INTENT line; what happens next is
code's. No code reads the learner's words (user decision, 8 Oct 2026)."""

from __future__ import annotations

import pytest

from support import (
    ANSWER,
    CHECK,
    HANDS_OVER,
    _target,
    answer,
    answer_opening,
    blueprint,
    judgment,
    speak,
    to_check,
)
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.prompts import (
    EXAM_QUESTION_RULE,
    INTENTS,
    STEERING_INTENTS,
    TUTOR_SYSTEM,
    _also_asked_line,
    intent_definitions,
    intent_rules,
    parse_intent,
    reply_card,
    speech_of,
)
from tutor_agent.lesson.response import WAIT, accept_assessment, assessment_request
from tutor_agent.lesson.source import from_sources
from tutor_agent.lesson.turns import agent_instructions, finish_turn, opener_line


def _asked() -> LessonEngine:
    """The lesson taught up to the first target's first check, open for the answer: the
    check of its last chunk, written live."""
    engine = LessonEngine(blueprint())
    to_check(engine)
    assert engine.stage == "ask" and engine.pending_check == "s1c2k"
    return engine


def _unanswered(engine: LessonEngine) -> bool:
    """No attempt was spent on the first check and nothing was graded."""
    record = engine.states["s1"].check("s1c2k")
    return (record is None or record.attempts == 0) and not engine.learning_evidence.questions


def _checked_by_the_document() -> BlueprintV3:
    """The two-target lesson whose first target's last chunk has no check of its own: the
    document's keyed question checks it, placed right after its teaching."""
    first = _target("s1", "Not a race", check=False)
    first["chunks"][-1]["checkedBy"] = "s1q1"
    first["documentQuestions"][0].update(stage="chunk", chunk="s1c2")
    return blueprint(targets=[first, _target("s2", "Thought groups", chunks=3)])


def test_the_intent_line_is_read_and_never_spoken() -> None:
    stopped = parse_intent("INTENT: stop\nTONE: warm\nOf course.")
    assert stopped == ("stop", "TONE: warm\nOf course.")
    assert parse_intent("intent: Dont Know.\nhello") == ("dont_know", "hello")
    assert parse_intent("INTENT: whatever\nhello") == (None, "hello")
    assert parse_intent("Hello there.") == (None, "Hello there.")
    assert speech_of("INTENT: answer\nVERDICT: correct\nTONE: warm\nNice.", graded=True) == "Nice."
    assert speech_of("INTENT: next\nTONE: warm\nSure.", graded=False) == "Sure."
    assert set(STEERING_INTENTS) < set(INTENTS)
    # The learner's choices for the target on the floor are steering intents too.
    assert {"teach_first", "move_on", "show_source"} <= set(STEERING_INTENTS)
    for name in ("teach_first", "move_on", "show_source"):
        assert parse_intent(f"INTENT: {name}\nTONE: warm\nSure.")[0] == name


def test_header_lines_are_read_in_any_order_and_never_spoken() -> None:
    from tutor_agent.lesson.tone import parse_tone, split_headers
    from tutor_agent.lesson.turns import agreement_only

    # A model that writes TONE before INTENT must not leak INTENT into speech.
    found, speech = split_headers("TONE: warm\nINTENT: stop\nVERDICT: question\nOf course.")
    assert found == {"TONE:": "warm", "INTENT:": "stop", "VERDICT:": "question"}
    assert speech == "Of course."
    assert parse_intent("TONE: warm\nINTENT: stop\nOf course.")[0] == "stop"
    from tutor_agent.lesson.tone import TONES

    name = next(iter(TONES["presets"]))
    assert parse_tone(f"INTENT: answer\nTONE: {name}\nHello.") == (name, "Hello.")
    assert speech_of("TONE: warm\nINTENT: answer\nVERDICT: correct\nNice.", graded=True) == "Nice."
    # A header line written again after a sentence is never spoken either (live, 3 Nov
    # 2026), and nothing inside a sentence is removed.
    assert speech_of("INTENT: answer\nNice. INTENT: answer Nice again.", graded=False) == (
        "Nice. Nice again."
    )
    assert speech_of("INTENT: answer\nThe right tone: polite.", graded=False) == (
        "The right tone: polite."
    )
    # A request is agreed to in one sentence; anything taught past it is not spoken.
    assert agreement_only("Of course, Rakesh. The three areas are content, flow.") == (
        "Of course, Rakesh."
    )
    assert agreement_only("Sure") == "Sure"


def test_every_card_that_answers_the_learner_asks_for_the_intent_line() -> None:
    engine = LessonEngine(blueprint())
    engine.opening()  # the turn that teaches s1, under way
    beat = engine.on_learner("steady")
    assert beat.listens and "INTENT: line" in beat.card
    # What each intent means is said once, in the system message (REDESIGN 5.1), never on
    # the card.
    system = agent_instructions(engine.blueprint, "")
    assert intent_definitions() in system and "never skip a word" in system
    assert "never skip a word" not in beat.card
    for name in INTENTS:
        assert f"{name} =" in intent_rules(graded=False)
    # An answer to an open check is read by the private assessor, whose card asks the same.
    engine = _asked()
    beat = engine.on_learner("steady")
    assert beat.grades and beat.listens
    card = assessment_request(engine, beat)
    assert card is not None and "never skip a word" in card


@pytest.mark.parametrize(
    ("intent", "kind"),
    [
        ("stop", "recap"), ("next", "check"), ("restart", "teach"), ("move_on", "check"),
        ("teach_first", "check"),
    ],
)
def test_a_request_the_model_reads_moves_the_lesson_once_the_turn_is_spoken(
    intent: str, kind: str
) -> None:
    engine = _asked()
    beat, turn = answer(
        engine, "uncertain", "whatever they said, the model read it",
        "Of course. Now, content is", intent=intent,
    )
    assert beat.kind == "grade"  # the words are not read by code
    assert turn.speech == "Of course."  # the agreement only; the move is code's next beat
    assert turn.next_beat is not None and turn.next_beat.kind == kind
    assert _unanswered(engine)  # a request is not an attempt at the question
    if intent == "stop":
        assert engine.stage == "recap"
    if intent in ("next", "move_on"):
        # The question on the floor is skipped, never asked again; the part goes on to its
        # next question.
        s1 = engine.states["s1"]
        assert turn.next_beat.target_id == "s1" and s1.check("s1c2k").result == "skipped"
        assert s1.chunk("s1c2").status == "skipped" and s1.status == "in_progress"
        assert turn.next_beat.then.check_id == "s1q1"
    if intent == "restart":
        assert engine.index == 0 and engine.stage == "teach" and turn.next_beat.fresh_board
    if intent == "teach_first":
        # Taught before asked from now on. This check was asked after its teaching, so
        # it is put again; nothing is asked before its teaching from here on.
        assert engine.teach_first and engine.states["s1"].flagged("teach_first")
        assert turn.next_beat.then.check_id == "s1c2k"
        assert turn.next_beat.then.purpose == "check"


def test_teach_first_is_a_choice_made_once() -> None:
    engine = _asked()
    assert engine.steers("teach_first")
    answer(engine, "uncertain", "teach me first please", "Sure.", intent="teach_first")
    assert engine.teach_first and not engine.steers("teach_first")


def test_teach_first_sets_aside_a_check_asked_before_its_teaching_and_teaches() -> None:
    """A check put before its teaching (a claimed target's target check) is set aside
    unanswered when they ask to be taught first, and the teaching starts. From then on no
    target opens on its check, and the document's own question is still asked."""
    engine = LessonEngine(blueprint(targets=[
        _target("s1", "Not a race", target_check=True),
        _target("s2", "Thought groups", chunks=3, target_check=True),
    ]))
    engine.open_with(opener_line(engine.blueprint))
    place = answer_opening(engine, "I know both of these already", claims=["s1", "s2"])
    finish_turn(engine, place, f"INTENT: answer\nTONE: warm\nGood. {HANDS_OVER}")
    assert engine.pending_check == "s1k" and engine.stage == "ask"
    _beat, turn = answer(engine, "uncertain", "teach me first please", "Of course.",
                         intent="teach_first")
    taught = turn.next_beat
    assert taught is not None and taught.kind == "teach" and taught.policy.ref == "s1c1"
    assert taught.then.chunk_id == "s1c2" and taught.then.purpose == "check"
    assert engine.states["s1"].check("s1k").attempts == 0
    assert not engine.learning_evidence.questions
    asked = []
    for _ in range(40):
        if engine.floor_open and engine.pending_check:
            asked.append(engine.pending_check)
            beat, turn = answer(engine, "correct")
        else:
            beat = turn.next_beat
            turn = speak(engine, beat)
        if beat.then is not None and beat.then.target.id == "s2":
            break
    # The document's question, then the target check asked again now that it was taught;
    # s2, claimed too, is taught from its first chunk.
    assert asked == ["s1c2k", "s1q1", "s1k"]
    # s2's two brief chunks in passing, then s2c3 taught and checked: nothing first.
    assert [part.chunk_id for part in beat.then.briefs] == ["s2c1", "s2c2"]
    assert beat.then.check_id == "s2c3k" and beat.then.purpose == "check"


def test_show_me_the_material_puts_its_own_words_up_and_moves_nothing() -> None:
    page = "Reading aloud is not a race: a steady pace scores better than a fast one."
    source = from_sources([{"id": "page-1", "text": page}], title="PTE Read Aloud", locale="en")
    engine = LessonEngine(blueprint(), source=source)
    to_check(engine)
    pending = engine.pending_question
    _beat, turn = answer(engine, "uncertain", "can I see what the PDF says?", "Sure, it is up.",
                         intent="show_source")
    shown = turn.next_beat
    assert shown is not None and shown.kind == "show_source" and shown.show_first
    assert [item.text for item in shown.auto_reveal] == [page]
    assert pending in shown.card
    after = speak(engine, shown, f"There it is: a steady pace. {pending}")
    assert after.next_beat is None and engine.floor_open
    assert engine.stage == "ask" and engine.pending_check == "s1c2k" and _unanswered(engine)
    # Without the document's text there is nothing to show, and nothing moves.
    bare = _asked()
    assert not bare.steers("show_source")


def test_asking_for_a_question_brings_the_documents_question_now() -> None:
    # The chunk being taught is checked by the document's own question: "test me" brings
    # it now, word for word, before the rest of the chunk.
    engine = LessonEngine(_checked_by_the_document())
    engine.opening()  # the turn that teaches the chunk, under way
    turn = speak(engine, engine.on_learner("test me"), "INTENT: quiz\nVERDICT: question\nSure.")
    assert turn.next_beat is not None and turn.next_beat.kind == "quiz"
    assert turn.next_beat.then.check_id == "s1q1" and turn.next_beat.then.document
    assert CHECK in turn.next_beat.card and "EXACTLY as written" in turn.next_beat.card
    speak(engine, turn.next_beat, f"Sure. [[ask]] {CHECK}")
    assert engine.floor_open and engine.pending_check == "s1q1"


def test_an_answer_that_uses_steering_words_is_still_an_answer() -> None:
    engine = _asked()
    beat, turn = answer(
        engine, "correct", "You should not stop, and never skip a word or restart.",
        intent="answer",
    )
    assert beat.kind == "grade" and beat.decision.action == "advance"
    assert engine.stage == "ask" and engine.floor_open and turn.next_beat is None
    assert engine.pending_check == "s1q1" and engine.index == 0


def test_i_dont_know_as_the_assessor_reads_it_is_the_verdict_that_counts() -> None:
    engine = _asked()
    # The private assessor's card says dont_know is a miss; the accepted assessment is the
    # verdict, and the speaker's VERDICT header grades nothing (18 Oct 2026).
    beat, turn = answer(engine, "incorrect", "pata nahi, skip it", intent="dont_know")
    assert beat.assessment.intent == "dont_know" and beat.decision.verdict == "incorrect"
    assert turn.result.verdict == "incorrect" and not turn.result.praise_allowed
    assert engine.states["s1"].check("s1c2k").attempts == 1
    assert engine.decide("correct") == "question" and engine.decide("incorrect") == "question"


def test_a_question_back_is_answered_once_and_the_question_comes_straight_back() -> None:
    engine = _asked()
    pending = engine.pending_question
    beat, turn = answer(
        engine, "question", "what does steady mean?", f"Even. {pending}", "question"
    )
    assert beat.kind == "grade" and beat.decision.action == "clarify" and pending in beat.card
    assert turn.next_beat is None and engine.floor_open and _unanswered(engine)
    answer(engine, "correct", ANSWER)
    assert engine.stage == "ask" and engine.pending_check == "s1q1"


def test_a_remark_after_a_question_is_not_graded_and_never_spends_the_question() -> None:
    # "Thank you" after the tutor repeated itself was graded as an answer in a live session
    # (8 Oct 2026); a remark gets the model's own brief reply (never the scripted presence
    # line: live, 4 Nov 2026) and the question stays open, however often.
    engine = _asked()
    for _ in range(3):
        beat = engine.on_learner("thank you")
        replied = accept_assessment(engine, beat, judgment(engine, beat, "uncertain",
                                                          intent="chat"))
        assert replied.kind != WAIT and replied.decision.action == "clarify"
        assert not replied.decision.counts_attempt
        assert "they made a remark, not an answer" in replied.card
        assert "do not ask it again" in replied.card
        speak(engine, replied, "INTENT: chat\n<speech>You're welcome.</speech>")
        assert engine.stage == "ask" and engine.floor_open and engine.pending_check == "s1c2k"
    assert _unanswered(engine)
    assert engine.states["s1"].status == "in_progress"


def test_a_why_about_how_the_exam_is_scored_gets_what_the_material_says_never_a_reason() -> None:
    """First v3 trial, 4 Nov 2026 (fix 6, because-what): asked "but why is that?" about the
    scoring again and again, the tutor gave a mechanism of its own each time, called "my
    own reasoning, beyond today's material", and once said "Ten is the highest total"
    (6+5+5 is 16). How the exam works or is scored, and why, is an exam fact: the material
    says it or the tutor says the material does not. Any other side question is still
    answered from what the tutor knows, said to be beyond today's material."""
    flat = " ".join(TUTOR_SYSTEM.split())
    assert "say plainly that today's material does not say, then what it does say" in (
        EXAM_QUESTION_RULE
    )
    assert "even one you call your own reasoning or beyond today's material" in (
        EXAM_QUESTION_RULE
    )
    assert "Asked again, say so once more in a sentence and go back to the lesson" in (
        EXAM_QUESTION_RULE
    )
    # The system message settles it once: the exam's own questions, then any other.
    rule = flat[flat.index("When nothing in the PLAN or the document covers the question"):]
    assert rule.index(EXAM_QUESTION_RULE) < rule.index(
        "Any other question (the subject beyond today's material, a word, the world, how "
        "to study) you answer from what you know"
    )
    assert ("and the reason it is so, comes only from the card or the document's own words, "
            "never from memory or your own reasoning") in flat
    assert "a total or a range you work out yourself included" in flat
    assert ("calling it your own reasoning or beyond today's material does not make it "
            "allowed") in flat
    assert "never answer with only 'the lesson does not cover it'" in flat
    # The card that answers their question carries it before the answer from knowledge.
    engine = _asked()
    beat = engine.on_learner("But why does a zero in Content stop the other two scores?")
    selected = accept_assessment(engine, beat, judgment(engine, beat, intent="question"))
    assert selected.decision.action == "clarify"
    assert selected.card.index(EXAM_QUESTION_RULE) < selected.card.index(
        "a few words that say it goes beyond today's material"
    )
    # So do the line for a question asked beside an answer, and the reply card.
    assert EXAM_QUESTION_RULE in _also_asked_line("Why is that?")
    assert EXAM_QUESTION_RULE in reply_card(None, said="Why is it scored like that?")


def test_a_question_beyond_the_plan_is_answered_from_what_the_tutor_knows() -> None:
    """User decision, 18 Oct 2026 (option A): a question the document does not answer and
    no part of the plan covers is answered from the model's own knowledge, said to go
    beyond today's material, never contradicting the document and never inventing lesson
    content. No web search, no tools, and no "the lesson does not cover it"."""
    assert "saying in a few words that this goes beyond today's material" in TUTOR_SYSTEM
    assert "never contradicts the document" in TUTOR_SYSTEM
    assert "no practice question, no answer key, no passage" in TUTOR_SYSTEM
    assert "Nothing about exams, examiners, scores, fees or marks" not in TUTOR_SYSTEM
    engine = _asked()
    beat = engine.on_learner("is the IELTS speaking test longer than this one?")
    selected = accept_assessment(engine, beat, judgment(engine, beat, intent="question"))
    assert selected.decision.action == "clarify"  # the assessor read it as a question
    assert "a few words that say it goes beyond today's material" in selected.card
    assert "A refusal is never the answer" in selected.card
    assert "nothing about exams, examiners or marks" not in selected.card
