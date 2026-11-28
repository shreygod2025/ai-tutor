"""Text leaves the tutor's prompt only when code now does what it said.

Each test names one passage that left ``TUTOR_SYSTEM`` or a card, checks it is gone, and
proves on the code path that the behaviour it asked for still holds without it.
"""

from __future__ import annotations

from support import _target, blueprint, judgment, plan_of, speak
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.prompts import (
    ASK_LINE,
    MIRROR_RULE,
    TUTOR_SYSTEM,
    language_line,
    standing_rules,
)
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import agent_instructions, finish_turn, handover_marked
from tutor_agent.praise import strip_praise

DEVANAGARI = range(0x0900, 0x0980)


def _devanagari(text: str) -> bool:
    return any(ord(char) in DEVANAGARI for char in text)


def test_latin_letters_are_written_by_code_not_asked_for_at_length() -> None:
    # The voice cannot read Devanagari; the Romaniser writes every Devanagari run out in
    # Latin letters before the voice or the board sees it (``latin.Romaniser`` live,
    # ``romanise`` in ``finish_turn``), so the system prompt no longer argues it.
    assert "ALWAYS LATIN LETTERS" not in TUTOR_SYSTEM
    assert not _devanagari(TUTOR_SYSTEM)
    assert "in Latin letters" not in MIRROR_RULE
    # What the model still reads: the language and how to meet the learner's own mix.
    assert "answer in the mix of English and Hindi they just used" in TUTOR_SYSTEM
    # A lesson taught in Hindi still asks for Latin letters: there every sentence would
    # otherwise go through the Romaniser's rough spelling.
    assert "typed in Latin letters" in language_line("hi")

    engine = LessonEngine(blueprint())
    beat = engine.opening()
    spoken = finish_turn(engine, beat, "[[note: बहुत अच्छा]] बिल्कुल सही, आगे चलते हैं.")
    assert spoken.speech == "bilkul sahi, aage chalte hain."
    assert all(not _devanagari(item.text) for item in spoken.reveals)


def _asking(engine: LessonEngine):
    """The lesson taught up to the turn that ends on its first check, not yet spoken."""
    beat = engine.opening()
    while beat.then is None or not beat.then.asks:
        beat = speak(engine, beat).next_beat
    return beat


def _missed(engine: LessonEngine):
    """The open check answered off its point: the rephrase that puts it again in fresh
    words, selected (the one response that keeps the check open)."""
    beat = engine.on_learner("the speed?")
    hint = accept_assessment(engine, beat, judgment(engine, beat, "incorrect",
                                                    reason="off_topic"))
    assert hint.decision is not None and hint.decision.action == "rephrase"
    return hint


def test_code_marks_a_question_the_model_left_unmarked() -> None:
    # A waiting turn that ends on a question sentence with no ask mark has it marked and
    # drawn by code (``turns.handover_marked``: ``LiveLesson._mark_handover`` live,
    # ``finish_turn`` in the lab), so no rule says where a bare [[ask]] goes or that it is
    # written once, and the rephrase after a miss asks for no mark. What a card asks for is the
    # question's board line in the mark, which only the model can write (``ASK_LINE``,
    # held to the question's own words by ``board_speech.board_question``).
    assert "write [[ask]]" not in TUTOR_SYSTEM
    assert "[[ask]]" not in standing_rules()
    assert "it is written once per turn" not in TUTOR_SYSTEM

    engine = LessonEngine(blueprint())
    beat = _asking(engine)
    assert ASK_LINE in beat.card  # the check is written live: its board line is the model's
    spoken = finish_turn(engine, beat, "Here is the idea. So what matters most, and why?")
    written = [item.text for item in spoken.reveals if item.text.startswith("Question:")]
    assert written == ["Question: So what matters most, and why?"]
    assert engine.floor_open
    assert "[[ask" not in _missed(engine).card


def test_a_personal_question_marked_as_a_followup_is_never_drawn() -> None:
    marked, asked = handover_marked(
        "How do you feel about reading aloud? [[followup: How do you feel about it?]]"
    )
    assert asked == "" and "[[ask]]" not in marked
    assert handover_marked("Read it. [[ask]] Which word?")[1] == ""  # the model's own mark
    text, asked = handover_marked("That is the rule. Which word goes first?")
    assert asked == "Which word goes first?" and "[[ask]] Which word goes first?" in text


def _document_asks(prompt: str):
    """A one-target lesson whose chunks ask nothing and which closes on the document's own
    question ``prompt``: the turn that asks it, not yet spoken."""
    target = _target("s1", "Not a race", check=False)
    target["documentQuestions"][0]["prompt"] = prompt
    beat = _asking(LessonEngine(plan_of([target])))
    assert beat.then.question == prompt and beat.then.check_id == "s1q1"
    return beat


def test_a_document_question_is_marked_with_its_board_line_an_instruction_too() -> None:
    # "Read the text aloud." ends on no question mark, so code cannot mark it: the card's
    # mark is all there is, and the card says it goes before an instruction all the same.
    # A question that ends on one is asked for its board line too: only the model can
    # write it.
    instruction = _document_asks("Read the text aloud.").card
    assert ASK_LINE in instruction
    assert "It is an instruction, not a question: the mark goes before it" in instruction
    question = _document_asks("Which word is stressed?").card
    assert ASK_LINE in question and "It is an instruction" not in question


def test_a_question_is_written_once_by_code_not_by_the_models_care() -> None:
    # engine.question_note writes a lesson question once; asked again (a re-ask, a hint's
    # short ask) the live stream's pen points at the line already up (_draw_asked,
    # engine.question_line), so nothing tells the model the question is never rewritten.
    system = agent_instructions(blueprint(), "Rakesh")
    assert "never written again: asking it once more" not in system
    assert "A question already on the board is never written again" not in system
    assert "the question already up is pointed at" not in system

    engine = LessonEngine(blueprint())
    beat = _asking(engine)
    first = finish_turn(engine, beat, "Here is the idea. So what matters most, and why?")
    asked = [item for item in first.reveals if item.text.startswith("Question:")]
    pending = engine.pending_question
    assert len(asked) == 1 and engine.question_line(pending) == asked[0].text
    # The model reads their words as a request for the question again.
    said = engine.on_learner("Sorry, can you ask me that again?")
    again = accept_assessment(engine, said, judgment(
        engine, said, "question", intent="again", target="question",
    ))
    turn = finish_turn(engine, again, f"TONE: warm\nOf course. {pending}")
    assert not [item for item in turn.reveals if item.text.startswith("Question:")]
    assert "the question already up is pointed at" not in _missed(engine).card


def test_the_praise_gate_is_codes_and_the_cards_no_longer_describe_it() -> None:
    # The praise channel is dropped and an opening praise clause is cut on a turn whose
    # decision may not praise (expression.ExpressionGate, praise.strip_praise, checked by
    # .agents/hooks/verify-praise-gate.py), so no card explains that mechanism. What the
    # model still reads is the behaviour: never call a wrong answer right.
    from tutor_agent.expression import expression_text
    from tutor_agent.lesson.prompts import _NO_PRAISE, EXPRESSION_RULE

    assert "Code gates the praise channel" not in EXPRESSION_RULE
    assert "praise channel is not permitted" not in _NO_PRAISE
    assert "Never call their answer or method right, complete or mastered" in _NO_PRAISE
    assert "<praise> holds congratulation" in EXPRESSION_RULE  # the labelling stays

    said = expression_text(
        "<praise>Well done!</praise><speech>That's right, it is a day.</speech>",
        praise_allowed=False, lenient=True,
    )
    assert "Well done" not in said
    assert strip_praise(said) == "It is a day."


def test_a_sentence_that_calls_any_part_of_an_answer_right_is_labelled_praise() -> None:
    # A/B ab-confirm1, 5 Nov 2026: on three answers that were not correct the tutor said
    # "that reason is exactly right", "and that's right", "you had the aim exactly right" in
    # <speech>, as the protocol then allowed for a part. The labelled path never filters
    # speech by phrase (ADR-047), so the label is the gate: a sentence that calls any part
    # right is praise, and a part they got is named by what it does.
    from tutor_agent.expression import expression_text
    from tutor_agent.lesson.prompts import _NO_PRAISE, EXPRESSION_RULE

    assert "calls their answer, or any part of it, right" in EXPRESSION_RULE
    assert "by what it does, never by calling it right" in EXPRESSION_RULE
    assert "nor any part of it" in _NO_PRAISE and "exactly right" in _NO_PRAISE
    said = expression_text(
        "<speech>You gave the reason: forty seconds is short.</speech>"
        "<praise>That reason is exactly right.</praise>"
        "<speech>Which numbers would you keep?</speech>",
        praise_allowed=False, lenient=True,
    )
    assert "exactly right" not in said
    assert "You gave the reason: forty seconds is short." in said


def test_a_note_is_written_once_code_refuses_a_repeat_and_the_prompt_still_asks() -> None:
    # Kept, not removed: code refuses a repeat (engine._reveal draws a card's note only when
    # the beat lists it, once; engine._adhoc refuses a note of the tutor's own that is a line
    # already up, whatever its case, spacing or punctuation: board_identity), and the
    # prompt still asks for each note once. The paid A/B of 4 Nov 2026 (Read Aloud,
    # tcy-feedback, b2ecbbb vs p6-prompts) showed refused repeat notes go from 1 to 4
    # without the text: the guard kept the board clean, but the model spent sentences on
    # notes that never went up. The prompt asks; code refuses.
    assert "only ids the card lists, each once" in TUTOR_SYSTEM
    assert "never written twice" in TUTOR_SYSTEM
    # The rule for what is on the board is the system message's, said once.
    assert "by its id or in other words" in agent_instructions(blueprint(), "Rakesh")

    engine = LessonEngine(blueprint())
    beat = engine.opening()
    listed = beat.board[0].id
    first = finish_turn(engine, beat, f"[[{listed}]] Steady pace wins. [[{listed}]] Again.")
    assert [item.id for item in first.reveals].count(listed) == 1
    assert engine.reveal(beat, "[[not-on-this-card]]".strip("[]")) is None
    note = "note: Fluency = steady pace"
    assert engine.reveal(beat, note) is not None
    assert engine.reveal(beat, "note: fluency  =  STEADY pace!") is None


def test_no_card_quotes_the_last_turn_or_an_earlier_answer_the_conversation_holds_them() -> None:
    # The tutor's last turn and the learner's answers are in the window the model reads
    # (memory.assemble: the last session.llm.maxChatHistoryItems turns, whole, and the
    # lesson's memory for what left it), so a card no longer carries YOUR LAST TURN SAID
    # or an "Earlier, on ..., they said" echo. Live, 3 Nov 2026 (runs 7, 11, 13): the echo
    # of an answer that also asked about the accent brought the answered aside back.
    import json

    from support import ANSWER, answer, to_check

    engine = LessonEngine(blueprint())
    turn = to_check(engine)
    cards: list[str] = []
    for _ in range(12):  # answer right through the first target into the second
        if engine.floor_open:
            beat, turn = answer(engine, "correct", ANSWER)
            cards.append(beat.card)
        elif turn.next_beat is not None:
            turn = speak(engine, turn.next_beat)
            cards.append(turn.beat.card)
        else:
            break
    assert engine.index >= 1 and len(cards) > 2
    for card in cards:
        assert "YOUR LAST TURN SAID" not in card
        assert "Earlier, on" not in card  # the answer is data only on its own feedback
    # The recap still names what they said well.
    assert [echo.said for echo in engine.echoes if echo.right]
    # A checkpoint written before still restores.
    saved = json.loads(json.dumps(engine.snapshot()))
    saved["echoes"] = [{**echo, "used": True} for echo in saved["echoes"]]
    again = LessonEngine(engine.blueprint)
    again.restore(saved)
    assert [echo.said for echo in again.echoes] == [echo.said for echo in engine.echoes]
