"""Model-selected personal diagnostics keep their question separate from a lesson test."""

from __future__ import annotations

import json

import pytest

from support import (
    EXAMPLE,
    _target,
    _three,
    answer,
    answer_opening,
    blueprint,
    document_question,
    start,
    to_check,
)
from support import past_tense_plan as plan
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.prompts import EXPRESSION_RULE
from tutor_agent.lesson.response import accept_assessment, assessment_request
from tutor_agent.lesson.turns import agent_instructions, finish_turn

PERSONAL = "When do you lose track of what to say?"
#: The first question of the lesson when it is the document's own question with no answer.
UNGRADED = "Have you tried reading aloud under time before?"


def _ungraded_first() -> BlueprintV3:
    """The two-target lesson whose first question is the document's own, placed on the
    first chunk, with no answer in the document: it is asked and acknowledged, never
    graded. The next chunk writes a note and is checked by the document's keyed question,
    which the turn that teaches it ends on."""
    first = _target("s1", "Not a race", check=False, example=False)
    first["chunks"][1]["points"][0]["board"] = [
        {"id": "s1b3", "kind": "note", "text": "Pause at commas, not mid-phrase"},
    ]
    first["chunks"][1]["checkedBy"] = "s1q2"
    first["documentQuestions"] = [
        document_question("s1q1", UNGRADED, "", stage="chunk", chunk="s1c1", keyed=False),
        {**first["documentQuestions"][0], "id": "s1q2", "stage": "chunk", "chunk": "s1c2"},
    ]
    return blueprint(targets=[first, _target("s2", "Thought groups", chunks=3)])


def _nothing_assessed(engine: LessonEngine) -> bool:
    """No answer was assessed and no target holds a result: a claim proves nothing."""
    return not engine.learning_evidence.questions and all(
        state.status in ("unseen", "in_progress") for state in engine.states.values()
    )


def _reading(card: str) -> dict:
    """The data a private reading card carries."""
    return json.loads(card.rsplit("DATA: ", 1)[1])


def test_partial_familiarity_has_objective_context_and_survives_without_a_whole_part_claim():
    first = _target(
        "s1", "A reader's path", target_check=True,
        capability="Recognize the purpose of a request and organise its wording.",
    )
    engine = LessonEngine(blueprint(targets=[first]))
    engine.open_with("What have you tried, and what feels difficult?")
    experience = "I know what a request is, but putting one into words is hard."
    beat = engine.on_learner(experience)
    # The title does not name the familiar basic concept. The private reading needs the
    # capability in its map of the lesson, without receiving the document's answer key.
    reading = assessment_request(engine, beat)
    assert first["capability"] in [part["capability"] for part in _reading(reading)["parts"]]
    assert all(q["key"]["expected"] not in reading for q in first["documentQuestions"])
    place = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    followup = "Where do you get stuck when you put the request into words?"
    # The opening offers no personal question: one written anyway is refused, and the
    # lesson has started from the first move, the learner's words kept about them.
    assert engine.followup_refused(place)
    result = finish_turn(engine, place, (
        "INTENT: answer\nTONE: warm\n"
        f"<speech>You know its purpose. {followup} [[followup: {followup}]]</speech>"
    ))
    assert engine.stage != "opening" and engine.pending_kind != "personal"
    assert not engine.claimed and _nothing_assessed(engine) and not result.reveals
    assert engine.learner_told == [experience]


def test_an_opening_claim_survives_recovery_before_any_assessment():
    engine = LessonEngine(_three())
    engine.open_with("What have you tried, and what feels difficult?")
    experience = "I know why reading is not a race, but keeping the flow is hard."
    first = answer_opening(engine, experience, claims=["s1"])
    assert "THEY SAY THEY ALREADY KNOW (not yet checked" in first.card
    restored = LessonEngine(engine.blueprint)
    restored.restore(json.loads(json.dumps(engine.snapshot())))
    # The claimed first target is where code goes first, on its target check, and its
    # teaching policy, not the claim, decides any result.
    assert restored.claimed == ["s1"] and _nothing_assessed(restored)
    assert first.then is not None and first.then.target.id == "s1"
    assert first.then.check_id == "s1k" and first.then.purpose == "entry"
    finish_turn(restored, first, (
        "INTENT: answer\nTONE: warm\n<speech>We can work on choosing pauses. Where would you "
        "pause in a long sentence?</speech>"
    ))
    assert restored.open_check is not None and restored.open_check.check_id == "s1k"
    assert restored.claimed == ["s1"] and _nothing_assessed(restored)


def test_a_learner_can_withdraw_an_unverified_claim_before_the_opening_is_heard():
    engine = LessonEngine(_three())
    engine.open_with("What have you tried before?")
    beat = answer_opening(engine, "I have done the first part, but I lose my place.",
                          claims=["s1"])
    assert beat.then.check_id == "s1k"  # the claim would open s1 on its target check
    # Cut before any of it was heard: their correction is more of the same answer, read whole.
    finish_turn(engine, beat, "", interrupted=True)
    assert engine.claimed == ["s1"] and engine.stage == "opening"
    correction = answer_opening(
        engine, "Actually I confused it with something else; this is new.", claims=[],
    )
    # Nothing is checked first now: the turn says s1c1 in passing, teaches s1c2 and ends
    # on its check.
    assert correction.policy.ref == "s1c1" and correction.then.chunk_id == "s1c2"
    assert correction.then.check_id == "s1c2k" and correction.then.purpose == "check"
    result = finish_turn(engine, correction, (
        "INTENT: answer\nTONE: warm\nWe can build from the beginning. Here is the first idea. "
        "What would you keep steady?"
    ))
    assert not engine.claimed and _nothing_assessed(engine)
    # The turn taught s1 and handed its check over.
    assert engine.states["s1"].delivered == ("s1c1", "s1c2", "s1x1")
    assert result.next_beat is None and engine.floor_open and engine.pending_check == "s1c2k"


def test_an_erroneous_model_claim_cannot_grade_a_personal_answer():
    engine = LessonEngine(_three())
    engine.open_with("What feels difficult?")
    # The private reading is evaluated separately. Even a wrongly read claim remains
    # unverified: it cannot become mastery, and the personal question written on the
    # opening anyway takes no floor of its own.
    beat = answer_opening(engine, "I feel nervous.", claims=["s1"])
    result = finish_turn(engine, beat, (
        f"INTENT: feeling\nTONE: warm\n{PERSONAL} [[followup: {PERSONAL}]]"
    ))
    assert engine.claimed == ["s1"] and _nothing_assessed(engine)
    assert engine.stage != "opening" and engine.pending_kind != "personal"
    assert not result.reveals and not result.result.praise_allowed


@pytest.mark.parametrize("heard", [False, True])
def test_an_opening_spoken_over_after_a_personal_question_leaves_none_on_the_floor(heard):
    """The claim is read privately from the learner's own words before the turn that meets
    them (REDESIGN 3.5), so it stands however that turn ends. Spoken over after some of it
    was heard, receipt or not, the opening ended: no personal question is left on the
    floor, and what they told about themselves is kept."""
    engine = LessonEngine(_three())
    engine.open_with("What have you tried before?")
    experience = "I know why reading is not a race, but I lose my place."
    beat = answer_opening(engine, experience, claims=["s1"])
    assert beat.then.check_id == "s1k"
    if heard:
        engine.followup_delivered(beat, PERSONAL)
    finish_turn(engine, beat, (
        f"INTENT: answer\nTONE: warm\n{PERSONAL} [[followup: {PERSONAL}]]"
    ), interrupted=True)
    restored = LessonEngine(engine.blueprint)
    restored.restore(json.loads(json.dumps(engine.snapshot())))
    assert restored.stage != "opening" and _nothing_assessed(restored)
    assert restored.pending_kind != "personal" and restored.pending_question != PERSONAL
    assert restored.claimed == ["s1"]
    assert restored.learner_told == [experience]


def personal_response(engine, utterance, *, intent="answer"):
    beat = engine.on_learner(utterance)
    return accept_assessment(engine, beat, json.dumps({
        "verdict": "correct" if intent == "answer" else "uncertain",
        "reason": "demonstrated", "intent": intent, "evidence": utterance,
        "metCriteria": [], "missingCriteria": [], "misconception": "",
    }))


def test_the_opening_asks_no_diagnostic_and_teaches_from_the_answer():
    engine = LessonEngine(blueprint())
    engine.open_with("What feels difficult about this topic?")
    placed = answer_opening(engine, "I freeze when I see too many numbers")
    assert "[[followup" not in placed.card and "personal question" not in placed.card
    assert placed.then is not None and placed.policy.ref == "s1c1"
    assert placed.then.chunk_id == "s1c2" and placed.then.check_id == "s1c2k"
    finished = finish_turn(
        engine, placed,
        "INTENT: answer\nTONE: warm\nWe can start with one idea. Fluency is a steady pace. "
        "What would you keep steady?",
    )
    # The turn taught s1 (s1c1 in passing, s1c2 taught) and handed its check over.
    assert engine.states["s1"].delivered == ("s1c1", "s1c2", "s1x1")
    assert finished.next_beat is None and engine.pending_check == "s1c2k"
    assert _nothing_assessed(engine)


def test_an_opening_spoken_over_after_its_personal_question_leaves_the_floor_without_it():
    engine = LessonEngine(blueprint())
    opener = "What feels difficult about this topic?"
    engine.open_with(opener)
    beat = answer_opening(engine, "Content")
    # A caption completion receipt may arrive before the interruption finishes.
    engine.followup_delivered(beat, PERSONAL)
    finish_turn(engine, beat, f"{PERSONAL} [[followup: {PERSONAL}]]", interrupted=True)
    assert engine.pending_question != PERSONAL and engine.pending_kind != "personal"


def test_a_followup_marker_without_its_spoken_question_is_not_a_delivery_receipt():
    engine = LessonEngine(blueprint())
    engine.open_with("What feels hard?")
    beat = answer_opening(engine, "Content")
    finish_turn(engine, beat, f"[[followup: {PERSONAL}]]", interrupted=True)
    assert engine.pending_question == "What feels hard?"


@pytest.mark.parametrize("feeling", [True, False])
def test_personal_followup_and_its_curriculum_destination_survive_recovery(feeling):
    engine = LessonEngine(plan() if feeling else _ungraded_first())
    start(engine)
    curriculum = engine.pending_question
    beat = personal_response(
        engine, "I panic around a big graph", intent="feeling" if feeling else "answer",
    )
    destination = beat.then
    finish_turn(
        engine, beat, f"That sounds stressful. {PERSONAL} [[followup: {PERSONAL}]]",
    )
    assert engine.aside and engine.aside_question == PERSONAL
    assert engine.pending_question == curriculum and engine.listening_question == PERSONAL
    assert not engine.learning_evidence.questions
    restored = LessonEngine(engine.blueprint)
    restored.restore(json.loads(json.dumps(engine.snapshot())))
    ask = restored.resume_question()
    assert PERSONAL in ask.card and curriculum not in ask.card
    finish_turn(restored, ask, PERSONAL)
    response = restored.on_learner("when I see too many numbers")
    # After a feeling the open question comes back; after an acknowledged answer the
    # lesson goes on: its next move is a chunk to teach, a turn of its own, so the
    # reaction leads back into the lesson.
    assert response.kind == ("reask" if feeling else "ack")
    assert not response.grades and assessment_request(restored, response) is None
    assert PERSONAL in response.card and "when I see too many numbers" in response.card
    assert not restored.aside and not restored.aside_question
    if feeling:
        assert response.then is None and curriculum in response.card
        finish_turn(restored, response, f"We can work through that. {curriculum}")
        assert restored.pending_question == curriculum
    else:
        assert response.then is None and destination is None
        assert "lead back into the lesson" in response.card
        heard = finish_turn(restored, response, "We can work through that, step by step.")
        nxt = heard.next_beat
        assert nxt is not None and nxt.kind == "teach" and nxt.then.question
        finish_turn(restored, nxt, f"Pause at commas. {nxt.then.question}")
        assert restored.pending_question == nxt.then.question
    assert not restored.learning_evidence.questions


def test_the_expression_grammar_is_in_the_system_message_once_and_on_no_card():
    """A v3 lesson says the expression protocol once, in its system message (REDESIGN
    5.1); no card carries it, and a silent beat has no card at all."""
    engine = LessonEngine(blueprint())
    assert agent_instructions(engine.blueprint, "Rakesh").count(EXPRESSION_RULE) == 1
    assert EXPRESSION_RULE not in engine.opening().card
    emitted = engine._emit(Beat("reply", "Teach this.", "s1"))
    assert EXPRESSION_RULE not in emitted.card
    assert EXPRESSION_RULE not in engine._emit(emitted).card
    silent = engine._emit(Beat("task_prepare", "", "s1"))
    assert silent.card == ""


def test_a_terminal_personal_followup_recovers_to_the_wrap_up_without_reasking_it():
    document = plan().model_dump(by_alias=True)
    # The closing question is the document's own, and the document gives no answer.
    document["targets"][0]["documentQuestions"][-1]["key"] = None
    lesson = BlueprintV3.model_validate(document)
    engine = LessonEngine(lesson)
    start(engine)
    beat = personal_response(engine, "I struggle to choose a past verb")
    assert beat.kind == "ack" and not beat.grades and beat.then is None
    finish_turn(engine, beat, f"{PERSONAL} [[followup: {PERSONAL}]]")
    restored = LessonEngine(lesson)
    restored.restore(json.loads(json.dumps(engine.snapshot())))
    reply = restored.on_learner("when I rush")
    assert not reply.grades and PERSONAL in reply.card
    result = finish_turn(restored, reply, "We can give that a little more thinking time.")
    assert result.next_beat.kind == "recap"
    assert not restored.learning_evidence.questions


def _opens_on_sources() -> BlueprintV3:
    """One target whose target check is built on the document's example: claimed, it opens
    on that check with the example put up first, so the place turn offers its text."""
    first = _target("s1", "A source example", document=False)
    first["targetCheck"]["uses"] = "s1x1"
    return blueprint(targets=[first])


def test_opening_sources_wait_for_the_teaching_branch_and_successful_draw_after_recovery():
    engine = LessonEngine(_opens_on_sources())
    engine.open_with("What feels difficult about this topic?")
    beat = answer_opening(engine, "Content is hard", claims=["s1"])
    # The example the check works on is a case: offered for its token, up as the tutor
    # leads to it.
    sources = [item for item in beat.cases if item.id in engine._passage_previews]
    assert [item.text for item in sources] == [EXAMPLE]
    assert not beat.auto_reveal and not engine._shown
    first_ids = [item.id for item in sources]
    for detail in ("Content", "The example"):
        # A place turn cut before any of it was heard does not consume the first move's
        # example: their next words are more of the answer, met by the next one.
        turn = finish_turn(engine, beat, "", interrupted=True)
        assert not turn.reveals and not engine._shown
        assert engine.stage == "opening" and not engine.states["s1"].delivered
        beat = answer_opening(engine, detail, claims=["s1"])
        assert [item.id for item in beat.cases if item.id in first_ids] == first_ids
        assert not beat.auto_reveal and not engine._shown
    restored = LessonEngine(engine.blueprint)
    restored.restore(json.loads(json.dumps(engine.snapshot())))
    resumed = answer_opening(restored, "I cannot find words for the example", claims=["s1"])
    assert [item.id for item in resumed.cases if item.id in first_ids] == first_ids
    assert not restored._shown
    offered = restored.reveal(resumed, first_ids[0])
    assert offered is not None and not restored._shown
    before_draw = json.loads(json.dumps(restored.snapshot()))
    # A mismatched draw receipt cannot commit the offered source: neither another text
    # under its id nor its text under an id never offered.
    restored.passage_delivered(offered.model_copy(update={"text": "A text never offered."}))
    restored.passage_delivered(offered.model_copy(update={"id": "s1x9"}))
    assert not restored._shown
    restored.passage_delivered(offered)
    restored.passage_delivered(offered)
    assert restored._shown == {" ".join(offered.text.split()).casefold()}
    # Preview identity also survives recovery when delivery completes after a checkpoint.
    again = LessonEngine(engine.blueprint)
    again.restore(before_draw)
    again.passage_delivered(sources[0])
    assert again._shown == restored._shown


def test_a_request_to_repeat_is_not_automatically_copied_onto_the_board():
    engine = LessonEngine(plan())
    start(engine)
    request = "Could you explain that again?"
    selected = personal_response(engine, request, intent="question")
    before = set(engine.revealed)
    asked = set(engine.questions_written)  # the lesson's question, up from its hand-over
    turn = finish_turn(engine, selected, "Think of yesterday as a completed day.")
    assert not turn.reveals and engine.revealed == before
    assert not engine._adhoc_texts and engine.questions_written == asked
    assert engine.floor_open and engine.states["past"].check("past-check").attempts == 0


def test_a_paraphrased_personal_question_on_the_opening_is_refused_on_the_end_of_turn_path():
    # 20 Oct 2026 lab: the model named its question in other words. The live end-of-turn
    # path (after_tutor on the marked turn text) refuses it on the opening as the lab does.
    engine = LessonEngine(blueprint())
    engine.open_with("What feels hard?")
    beat = answer_opening(engine, "Content")
    spoken = "When you prepare, where does it usually go wrong for you?"
    engine.after_tutor(beat, (
        "INTENT: answer\nTONE: warm\n<speech>Okay, content."
        f"</speech> <speech>{spoken} [[followup: When do you lose track of what to say?]]"
        "</speech>"
    ))
    assert engine.stage != "opening" and engine.pending_kind != "personal"


def test_a_followup_receipt_before_any_spoken_words_is_not_a_receipt_in_either_path():
    for path in ("lab", "live"):
        engine = LessonEngine(blueprint())
        engine.open_with("What feels hard?")
        beat = answer_opening(engine, "Content")
        raw = f"INTENT: answer\nTONE: warm\n[[followup: {PERSONAL}]] {PERSONAL}"
        if path == "lab":
            finish_turn(engine, beat, raw)
        else:
            engine.after_tutor(beat, raw)
        assert engine.pending_kind != "personal", path


@pytest.mark.parametrize("live_check", [True, False])
def test_a_personal_followup_inside_a_rephrase_returns_to_the_open_graded_question(live_check):
    from support import judgment

    # The open question is a chunk's check written live, or the document's own; an answer
    # off its point has it put again in fresh words, the one response that keeps it open.
    engine = LessonEngine(plan(steps=live_check))
    start(engine)
    graded = engine.pending_question
    beat = engine.on_learner("The future")
    hint = accept_assessment(engine, beat, judgment(engine, beat, reason="off_topic"))
    assert hint.decision.action == "rephrase"
    personal = "Is it the rule or the words that trip you up?"
    finish_turn(engine, hint, f"TONE: encourage\nNot quite. {personal} [[followup: {personal}]]")
    assert engine.aside and engine.listening_question == personal
    reply = engine.on_learner("Mostly the words, honestly")
    assert reply.kind == "reask" and graded in reply.card and reply.then is None
    assert engine.pending_question == graded
    record = engine.learning_evidence.questions[hint.question_id]
    assert record.attempts == 1 and record.result == "unassessed"


def test_the_first_answer_card_quotes_the_greeting_so_the_first_turn_builds_on_it():
    from tutor_agent.lesson.prompts import GREETING_MARK

    engine = LessonEngine(blueprint())
    greeting = "Hello Rakesh. Today is Read Aloud: a short text appears and you read it aloud."
    engine.open_with("What feels harder for you?", greeting=greeting)
    beat = engine.on_learner("Keeping a smooth flow")
    # The private reading of their answer has the greeting, and so has the turn that
    # meets it.
    assert _reading(assessment_request(engine, beat))["greeting"] == greeting
    placed = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    assert placed.kind == "place" and GREETING_MARK in placed.card and greeting in placed.card
    restored = LessonEngine(engine.blueprint)
    restored.restore(json.loads(json.dumps(engine.snapshot())))
    assert restored.greeting == greeting


def test_what_the_learner_said_about_themselves_reaches_later_teaching_cards_only():
    from support import judgment
    from tutor_agent.lesson.prompts import LEARNER_MARK

    engine = LessonEngine(blueprint())
    engine.open_with("What feels harder for you?")
    beat = answer_opening(engine, "I freeze when I see too many numbers")
    assert LEARNER_MARK not in beat.card  # the opening card already quotes them
    turn = finish_turn(engine, beat, (
        "INTENT: answer\nTONE: warm\nNumbers can wait. Fluency is a steady pace."
    ))
    assert engine.learner_told == ["I freeze when I see too many numbers"]
    to_check(engine, turn.next_beat)
    said = engine.on_learner("The future")
    hint = accept_assessment(engine, said, judgment(engine, said, reason="off_topic"))
    assert hint.decision.action == "rephrase" and LEARNER_MARK not in hint.card
    finish_turn(engine, hint, f"TONE: encourage\nNot quite. {engine.pending_question}")
    restored = LessonEngine(engine.blueprint)
    restored.restore(json.loads(json.dumps(engine.snapshot())))
    assert restored.learner_told == engine.learner_told
    # The first target answered through; the next target's teaching card carries them.
    answer(restored, "correct")
    _beat, turn = answer(restored, "correct")
    teach = turn.next_beat
    assert teach is not None and teach.kind == "teach" and teach.target_id == "s2"
    assert LEARNER_MARK in teach.card and "I freeze when I see too many numbers" in teach.card


def test_an_acknowledged_answer_ending_on_a_followup_keeps_its_decision_and_the_learner():
    # 20 Oct 2026 lab: 18 acknowledgement turns ended on a follow-up and lost their
    # accepted verdict (decision drift). The answer stays conversation, never evidence.
    # An ungraded question's answer is read by the one reply that answers it: no private
    # assessment.
    engine = LessonEngine(_ungraded_first())
    to_check(engine)
    beat = engine.on_learner("I panic around a big graph")
    assert beat.kind == "ack" and beat.decision is None and not beat.grades
    assert "never call their answer right, correct or exactly right" in beat.card
    finished = finish_turn(
        engine, beat, f"That sounds stressful. {PERSONAL} [[followup: {PERSONAL}]]",
    )
    assert not finished.result.praise_allowed
    assert engine.aside and engine.listening_question == PERSONAL
    assert engine.learner_told == ["I panic around a big graph"]
    assert not engine.learning_evidence.questions


def test_an_acknowledgement_asks_a_followup_only_when_it_helps_and_otherwise_goes_on():
    # 20 Oct 2026 lab: every answer to an ungraded question drew another personal question,
    # two thirds of the turns were acknowledgements and replies, and no lesson finished.
    engine = LessonEngine(_ungraded_first())
    to_check(engine)
    curriculum = engine.pending_question
    assert curriculum == UNGRADED
    beat = engine.on_learner("Yes, I did this at work last week")
    # The next move teaches s1c2 whole, so it is a turn of its own: the acknowledgement
    # meets their answer and ends there.
    assert beat.kind == "ack" and beat.then is None
    assert "(a) Only when their answer leaves their need unclear" in beat.card
    assert "(b) Otherwise: go straight on" in beat.card
    assert "what comes next follows in a turn of its own" in beat.card and not beat.board
    finished = finish_turn(engine, beat, "That is real practice already.")
    assert not engine.aside and engine.pending_question != curriculum
    nxt = finished.next_beat
    assert nxt is not None and nxt.kind == "teach" and nxt.then.question
    assert engine.learner_told == ["Yes, I did this at work last week"]


def test_a_personal_question_after_the_turn_s_check_never_displaces_it() -> None:
    """Live, 5 Nov 2026 (session c97eccc0): a response to a first try put up the next
    chunk's case and asked on it, then added a personal question with its receipt. The
    check it asked never opened, the learner's right answer was read as an aside and went
    ungraded, and the check was asked again in other words. A response card offers no
    personal question: the receipt is refused, and the turn's check opens as heard."""
    from test_blueprint_v3 import fixture

    lesson, source = fixture("describe-image")
    engine = LessonEngine(lesson, learner_name="Asha", source=source)
    engine.open_with(lesson.opening_question, greeting="Hello Asha.")
    beat = engine.on_learner("I have never tried this task.")
    beat = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    finish_turn(engine, beat, "INTENT: answer\nTONE: warm\nThis chart is for you. "
                              "[[ask]] Which bar would you start with?")
    first = engine.pending_check
    assert first
    beat = engine.on_learner("The hotels, I think.")
    criteria = list(engine.assessment_context(beat)["criteria"])
    beat = accept_assessment(engine, beat, json.dumps({
        "verdict": "partial", "reason": "missing", "metCriteria": criteria[:1],
        "missingCriteria": criteria[1:], "misconception": "", "intent": "answer",
        "evidence": "", "navigationTarget": "", "learnerQuestion": "", "formSlip": "",
        "credits": [],
    }))
    assert beat.then is not None and beat.then.asks and beat.then.check_id != first
    asked = "Which of those two options does the job this task asks for, A or B?"
    personal = "And which would you notice first in that chart, the colour or the number?"
    finish_turn(engine, beat, f"TONE: encourage\nYou started from the hotels. [[ask]] {asked} "
                              f"{personal} [[followup: {personal}]]")
    assert engine.pending_check == beat.then.check_id
    assert engine.pending_question == asked
    assert engine.floor_open and not engine.aside
    graded = engine.on_learner("B, because it picks the main feature.")
    assert graded.grades
    assert engine.assessment_context(graded)["question_id"] == beat.then.check_id


def test_the_opening_offers_no_personal_question_and_refuses_one_written_anyway() -> None:
    """An answer met with no approved answer and a feeling offer a personal question in
    place of their move. The opening offers none: it says what today covers and takes the
    first step (TCY, 6 Nov 2026: "there is not a clear starting point"), so a receipt on it
    is refused and the first move's check opens as heard."""
    from test_blueprint_v3 import fixture

    lesson, source = fixture("describe-image")
    engine = LessonEngine(lesson, learner_name="Asha", source=source)
    engine.open_with(lesson.opening_question, greeting="Hello Asha.")
    beat = engine.on_learner("I have never tried this task.")
    beat = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    assert beat.kind == "place" and engine.followup_refused(beat)
    finish_turn(engine, beat, f"INTENT: answer\nTONE: warm\nThanks. {PERSONAL} "
                              f"[[followup: {PERSONAL}]]")
    assert engine.pending_kind != "personal" and engine.pending_check
