"""What the cards say about what went wrong in the live sessions of 3 Nov 2026.

Each test quotes the live line it answers and checks the card, or the lesson's system
message where a v3 lesson says a standing rule once, that now says, in plain words, what
the tutor does instead. Behaviour is the prompt's: none of these is a filter over the
tutor's speech.
"""

from __future__ import annotations

from support import ANSWER, answer, blueprint, to_check
from tutor_agent.lesson.engine import LessonEngine
from tutor_agent.lesson.prompts import (
    ASK_WITHOUT_TELLING,
    NO_NEW_WHY,
    PARTS_RULE,
    SAME_TURN,
    SHAPE,
    WRONG_FIRST,
    _also_asked_line,
    _answer_first,
)
from tutor_agent.lesson.turns import agent_instructions


def _system(engine: LessonEngine) -> str:
    """The lesson's one system message: the standing rules its cards no longer repeat."""
    return agent_instructions(engine.blueprint, "Asha")


def test_a_side_question_is_answered_now_and_never_brought_back() -> None:
    # run7: "[[taught: s4]] We'll look at that in more detail in a moment."; run11 and
    # run13: "I'm going to hold that for a moment", and later "you asked about your accent,
    # and that's still on your mind, so let me place this next point beside it".
    engine = LessonEngine(blueprint())
    engine.opening()  # the turn that teaches s1, under way
    reply = engine.on_learner("Does my accent matter?")
    assert reply.kind == "reply"
    for card in (
        _answer_first("Which word goes first?"),
        _also_asked_line("Does my accent matter?"),
        reply.card,
    ):
        assert "answer it now" in card.lower() or "answered now" in card.lower()
        assert "we'll come" in card or "come back to it" in card
    system = _system(engine)
    assert "Never say it comes later or that you will say more about it later" in PARTS_RULE
    assert "A question of theirs you already answered is done" in SHAPE
    assert "never promise to come back to anything later" in SHAPE
    assert PARTS_RULE in system and SHAPE in system


def test_a_part_taught_early_does_not_bring_the_learners_question_back() -> None:
    # Viji proposal 7: the card said 'we covered this when you asked', which re-raised it.
    engine = LessonEngine(blueprint())
    to_check(engine)
    pending = engine.pending_question
    answer(
        engine, "question", "What are thought groups?",
        "[[taught: s2]] Thought groups are the chunks you breathe between. "
        f"[[ask]] {pending}",
        intent="question",
    )
    assert engine.taught_ahead == {"s2"}
    answer(engine, "correct")  # s1's check: on to the document's mastery question
    _closing, turn = answer(engine, "correct")  # s1 closes: on to s2, taught early
    beat = turn.next_beat  # s2's first move, a turn of its own
    assert beat is not None and beat.then.target.id == "s2" and beat.then.taught_ahead
    assert "we covered this when you asked" not in beat.card
    assert "go through it quickly, without mentioning their question" in beat.card


def test_the_lessons_own_engine_carries_the_rules_in_its_system_message() -> None:
    engine = LessonEngine(blueprint())
    turn = to_check(engine)
    assert "A question of theirs you already answered is done" in _system(engine)
    assert "A question of theirs you already answered is done" not in turn.beat.card


def test_a_move_carried_into_the_same_turn_asks_for_no_second_header_block() -> None:
    # run13: "Let's move on to the next part.  TONE: cheerful [[s3b1]] ..." The header
    # filter caught it (LateHeaders); the card no longer invites it.
    engine = LessonEngine(blueprint())
    to_check(engine)
    beat, _turn = answer(engine, "correct", ANSWER)
    assert beat.then is not None
    assert f"THEN, {SAME_TURN}" in beat.card
    assert "no second TONE, VERDICT or INTENT line" in SAME_TURN
    assert "NEXT (go straight on" not in beat.card


def test_a_wrong_answer_is_named_wrong_first_never_opened_with_agreement() -> None:
    # run13, an incorrect answer: "You're right that an extra word is a problem, Asha, but
    # it doesn't lower only pronunciation."
    from support import judgment, start
    from support import past_tense_plan as plan
    from tutor_agent.lesson.response import accept_assessment

    assert "Your first sentence says so plainly" in WRONG_FIRST
    assert "Never open with words of agreement ('You're right'" in WRONG_FIRST

    def missed(said: str, intent: str = "answer", reason: str = "") -> object:
        """The document's question missed: met once, its answer shown, and on."""
        engine = LessonEngine(plan())
        start(engine)
        beat = engine.on_learner(said)
        return accept_assessment(
            engine, beat, judgment(engine, beat, "incorrect", intent=intent, reason=reason),
        )

    wrong = missed("He goed yesterday.")
    assert wrong.decision.verdict == "incorrect" and wrong.decision.action == "correct"
    assert WRONG_FIRST in wrong.card
    # "I don't know" gets no fuss: nothing is named wrong when it is taught.
    blank = missed("I don't know.", intent="dont_know", reason="non_answer")
    assert blank.decision.action == "correct" and WRONG_FIRST not in blank.card


def test_feedback_names_what_they_did_and_adds_no_reason_of_its_own() -> None:
    # First v3 trial, 4 Nov 2026 (fix 5): the correct card asked for "one or two kind
    # sentences why" and 71 of its 86 turns carried a reason the document does not give;
    # advance turns, asked for "what this answer shows", did in 84 of 134; the system
    # message's own example turn gave a "because" of its own.
    from tutor_agent.lesson.prompts import TUTOR_SYSTEM

    engine = LessonEngine(blueprint())
    to_check(engine)
    right, _turn = answer(engine, "correct", ANSWER)
    assert right.decision.action == "advance"
    assert "name exactly what they got right, with a few of their words, as MET has it" in (
        right.card
    )
    assert NO_NEW_WHY in right.card and "what this answer shows" not in right.card
    # Missed: set right once, the idea it needed taught from the chunk and the material,
    # and a reason only where the material gives one.
    engine = LessonEngine(blueprint())
    to_check(engine)
    missed, _turn = answer(engine, "incorrect", "You read it as fast as you can.")
    assert missed.decision.action == "correct"
    do_line = next(line for line in missed.card.splitlines() if line.startswith("DO: "))
    assert "what a right answer does as MATERIAL says it" in do_line
    assert "from THE IDEA below and MATERIAL" in do_line
    assert "A reason is said only where MATERIAL gives that reason." in do_line
    # The lesson's system message says the same, and its example turn gives no reason.
    flat = " ".join(TUTOR_SYSTEM.split())
    assert "Say what they did, never a reason of your own for why it works" in flat
    assert "because they're longer stretches of time" not in flat
    # Its feedback example names what the learner did, no reason added.
    assert ("You compared the mass in the same space, and that is exactly what density "
            "measures.") in flat
    assert "what this particular response demonstrates" not in flat


def test_a_check_asks_without_telling_and_feedback_adds_nothing_to_the_next_teaching() -> None:
    # run15: the matching check read out each definition just taught, in the order that
    # answers it, and the feedback turn on the entry check ran 95 s and 231 words: the
    # feedback, the table, an explanation of its own, a half-built start read with "blank",
    # then that question.
    engine = LessonEngine(blueprint())
    asking = to_check(engine).beat
    system = _system(engine)
    # Asking without telling is a standing rule, said once for every question.
    assert ASK_WITHOUT_TELLING in system and ASK_WITHOUT_TELLING not in asking.card
    assert "never read the pairs, or the options in the order that answers it" in system
    # The check the tutor writes may not be answered from what it just taught, and no
    # half-built start comes before a miss.
    assert "Not answerable by repeating this turn or reading your notes off the board. No " \
        "half-built start, no hint." in asking.card
    assert "___" not in asking.card and "SCAFFOLD" not in asking.card

    beat, _turn = answer(engine, "correct", ANSWER)
    # The document's own question that follows keeps its words: it is not the tutor's.
    assert "THEN ASK, EXACTLY as written, every word" in beat.card
    # The feedback adds nothing to what follows it.
    assert "with a short natural bridge and no recap" in beat.card
    assert "No extra explanation, second task or summary." in beat.card
    assert "no second telling" in SHAPE and "nothing beyond what this card gives" in SHAPE


def test_say_it_again_slowly_is_said_more_simply_not_replayed() -> None:
    # Lab, MCQ weak learner: "say it again slowly" replayed the greeting word for word at
    # the same pace. Rumik's Mulberry takes no speed (limits.json speechOut $commentPace),
    # so a slower telling is a simpler one, in the model's words.
    from tutor_agent.lesson.prompts import intent_definitions

    definitions = intent_definitions()
    assert "Asked to say it slower or more simply ('say it again slowly'" in definitions
    assert "it is not again: the voice has one speed, so that is question" in definitions
    assert "fewer, simpler words in short sentences, never the same words again" in (
        _answer_first("Which word?")
    )


def test_the_learner_is_known_only_by_what_they_say_never_by_an_assumed_accent() -> None:
    # run7: "PTE does not mark you down for having an Indian accent", to a learner who
    # never said where they were from. The tutor's first line names no audience (Shiftora's
    # tutor teaches any subject to anyone); the session header says what may not be assumed.
    from tutor_agent.lesson.prompts import KNOW_THEM, TUTOR_SYSTEM, session_header

    flat = " ".join(TUTOR_SYSTEM.split())
    assert "Indian" not in flat and "PTE and IELTS" not in flat
    assert "You are an expert tutor in the subject of this lesson, whatever it is" in flat
    header = session_header(LessonEngine(blueprint()).blueprint, "Asha")
    assert KNOW_THEM in header
    assert "never assume where they are from, how they sound" in KNOW_THEM


def test_teaching_keeps_to_the_materials_meaning_and_offers_a_comparison_only_as_one() -> None:
    # run15: grounded share 0.65 -> 0.43 on Read Aloud, through "it costs you twice over".
    # (run13's "speed breaker" is the document's own comparison, P16, not an invented one.)
    # Owner, 11 Nov 2026 (CLAUDE.md, AGENTS.md invariant 5): the tutor explains the material
    # naturally from its own knowledge; nothing about the exam is added on top of it.
    from tutor_agent.lesson.prompts import KEEP_TO_THE_MEANING

    kept = " ".join(KEEP_TO_THE_MEANING.split())
    assert "no consequence, cause, number, cost or scoring claim of your own" in kept
    assert "'it costs you twice over'" in kept
    assert "Explaining them from what you know is teaching, and yours" in kept
    assert "said plainly as yours ('a bit like ...')" in KEEP_TO_THE_MEANING
    assert "claims nothing the idea does not say" in KEEP_TO_THE_MEANING
    engine = LessonEngine(blueprint())
    assert KEEP_TO_THE_MEANING in _system(engine)
    # The teaching card carries the material it keeps to, not the rule again.
    teach = engine.opening()
    assert "MATERIAL (nothing beyond it):" in teach.card
    assert KEEP_TO_THE_MEANING not in teach.card
    turn = to_check(engine, teach)
    assert KEEP_TO_THE_MEANING not in turn.beat.card
