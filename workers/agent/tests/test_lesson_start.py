"""The lesson begins where the learner is. What they say they know is read privately from
their opening answer, before the turn that meets it; each claimed target is checked when the
lesson reaches it, by its target check, written live: right with no help, its chunks are
passed over and it goes straight to the document's question; not yet, and it is taught. A
claim never skips a target, never drops another claim, and how sure they sound sets no pace
(TCY, "Determine Starting Point"; user decision, 9 Oct 2026; REDESIGN 3.2, 3.5)."""

from __future__ import annotations

import copy
import json

from support import (
    HANDS_OVER,
    _target,
    _three,
    answer,
    answer_opening,
    blueprint,
    judgment,
    speak,
    to_check,
)
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.response import WAIT, accept_assessment, assessment_request
from tutor_agent.lesson.turns import agent_instructions, finish_turn, opener_line

KNOWS_IT = "I already know that it is not a race, I have done that part before"


def _with_entries() -> BlueprintV3:
    """Three targets, each with its target check, which a claimed target opens on; the
    first two then close on the document's own question."""
    return blueprint(targets=[
        _target("s1", "Not a race", target_check=True),
        _target("s2", "Thought groups", chunks=3, target_check=True),
        _target("s3", "Stress the key words", chunks=3, document=False),
    ])


def _claimed(engine: LessonEngine, ids: list[str], speech: str = f"Good. {HANDS_OVER}"):
    """The opening answer, read privately: these targets are claimed. The place turn that
    meets it says ``speech`` and makes the first move the policy chose with the claims."""
    engine.open_with(opener_line(engine.blueprint))
    place = answer_opening(engine, KNOWS_IT, claims=ids)
    return place, finish_turn(engine, place, f"INTENT: answer\nTONE: cheerful\n{speech}")


def _to_target(engine: LessonEngine, target: str) -> None:
    """Answer every check right until the lesson stands on ``target`` with a check open."""
    for _ in range(40):
        owner = engine.check_target(engine.pending_check) if engine.pending_check else None
        if owner is not None and owner.id == target and engine.floor_open:
            return
        if engine.floor_open and engine.pending_check:
            _beat, turn = answer(engine, "correct")
        else:
            turn = speak(engine, engine.last_beat)
        while turn.next_beat is not None and not engine.floor_open:
            turn = speak(engine, turn.next_beat)
    raise AssertionError(f"{target} was never reached")


def _without_examples(plan: BlueprintV3) -> BlueprintV3:
    """``plan`` with no chunk showing an example."""
    data = plan.model_dump(by_alias=True)
    for target in data["targets"]:
        for chunk in target["chunks"]:
            chunk["examples"] = []
    return BlueprintV3.model_validate(data)


def _first_move_of(engine: LessonEngine, target_id: str) -> Beat:
    """Answer every check right and speak every turn until a turn makes ``target_id``'s
    first move; that turn's beat."""
    turn = None
    for _ in range(60):
        if engine.floor_open and engine.pending_check:
            beat, turn = answer(engine, "correct")
        else:
            beat = turn.next_beat if turn is not None else engine.last_beat
            assert beat is not None, "the lesson stopped"
            turn = speak(engine, beat)
        if beat.then is not None and beat.then.target.id == target_id:
            return beat
    raise AssertionError(f"{target_id} was never reached")


def test_a_claim_on_the_first_target_is_checked_at_once_and_its_teaching_skipped_when_right():
    engine = LessonEngine(_with_entries())
    engine.open_with(opener_line(engine.blueprint))
    beat = engine.on_learner(KNOWS_IT)
    # What they claim is read privately, before the turn that meets it: the reading sees
    # every part by id and their words; the speaking card asks for no marker.
    assert beat.kind == "place" and beat.grades and beat.listens
    reading = assessment_request(engine, beat)
    assert KNOWS_IT in reading and '"id": "s1"' in reading and '"claims"' in reading
    place = accept_assessment(engine, beat, json.dumps({"claims": ["s1"], "credits": []}))
    assert place.kind == "place" and not place.grades
    assert KNOWS_IT in place.card and "[[knows" not in place.card and "level" not in place.card
    assert (
        "THEY SAY THEY ALREADY KNOW (not yet checked; each part is checked with one question "
        "when the lesson reaches it): Not a race"
    ) in place.card
    # Nothing is believed yet: the target is claimed, and the place turn puts its target
    # check first, before any of its teaching.
    assert engine.claimed == ["s1"] and engine.states["s1"].status != "mastered"
    check = place.then
    assert check is not None and check.target.id == "s1" and check.check_id == "s1k"
    assert check.check_stage == "entry" and check.purpose == "entry" and not check.points
    asked = "Quick one then: why does a steady pace matter more than speed?"
    turn = finish_turn(
        engine, place, f"INTENT: answer\nTONE: cheerful\nGood, that helps. {asked}",
    )
    assert turn.speech == f"Good, that helps. {asked}" and turn.rejected_tokens == []
    assert engine.floor_open and engine.pending_check == "s1k"
    assert engine.open_check is not None and engine.open_check.question == asked
    # The question goes up as asked, labelled, in the words the tutor used.
    assert [i.text for i in turn.reveals] == [f"Question: {asked}"]
    # A right answer with no help: the chunks, their example and their checks are passed
    # over, and the lesson goes straight on to the document's own question.
    grade, turn = answer(engine, "correct", "because restarts break the rhythm")
    assert grade.kind == "grade" and grade.decision.action == "advance"
    assert "they already have it" in grade.card
    assert engine.states["s1"].flagged("expert")
    assert grade.then is not None and grade.then.check_id == "s1q1" and grade.then.document
    assert engine.pending_check == "s1q1"
    assert not {"s1c1", "s1c2", "s1x1"} & set(engine.states["s1"].delivered)


def test_a_later_claim_is_checked_when_the_lesson_reaches_it_not_at_the_start():
    engine = LessonEngine(_with_entries())
    place, turn = _claimed(engine, ["s2"])
    # The lesson starts at s1 in the same turn, by teaching it: s1 was not claimed, so it
    # is never opened on a guess. s2 waits its turn.
    assert engine.claimed == ["s2"] and engine.states["s2"].status == "unseen"
    assert engine.index == 0 and engine.states["s1"].check("s1k") is None
    assert place.policy.action == "explain" and place.policy.ref == "s1c1"
    assert place.then.chunk_id == "s1c2" and place.then.check_id == "s1c2k"
    assert turn.next_beat is None and engine.pending_check == "s1c2k"
    _to_target(engine, "s2")
    # s2 opens on its own target check when the lesson reaches it.
    assert engine.pending_check == "s2k" and engine.states["s2"].stage == "entry"


def test_a_miss_teaches_that_target_and_leaves_the_other_claims_standing():
    engine = LessonEngine(_with_entries())
    _claimed(engine, ["s2", "s3"])
    _to_target(engine, "s2")
    assert engine.pending_check == "s2k" and engine.claimed == ["s2", "s3"]
    grade, turn = answer(engine, "incorrect", "no idea", "Ok, worth going through together.",
                         intent="dont_know")
    # The target check asked first corrects nothing: it says the idea is new and teaching
    # starts from the first chunk.
    assert grade.decision.action == "acknowledge" and not grade.decision.praise_allowed
    assert "worth going through together" in grade.card
    # A response teaches no chunk whole: s2's chunks follow in a turn of their own, its
    # two brief chunks said in passing and its third taught and checked.
    assert grade.then is None
    teach = turn.next_beat
    assert teach is not None and teach.policy.ref == "s2c1" and teach.then.chunk_id == "s2c3"
    assert [part.chunk_id for part in teach.then.briefs] == ["s2c1", "s2c2"]
    assert not engine.states["s2"].flagged("expert")
    # s3 is still claimed: it is checked when the lesson gets there.
    assert engine.claimed == ["s2", "s3"]


def test_a_silent_learner_leaves_the_entry_check_open():
    engine = LessonEngine(_with_entries())
    _claimed(engine, ["s1"], "Good. Quick one then: what is it about?")
    asked = engine.pending_question
    assert asked == "Quick one then: what is it about?"
    assert engine.on_silence() is None
    assert engine.stage == "ask" and engine.pending_question == asked
    assert engine.pending_check == "s1k" and engine.claimed == ["s1"]


def test_nothing_is_skipped_unless_they_show_it_and_the_lesson_always_teaches_something():
    engine = LessonEngine(_three())
    engine.open_with(opener_line(engine.blueprint))
    place = answer_opening(engine, KNOWS_IT)
    # No claim: the same turn teaches the first chunk.
    assert engine.claimed == [] and engine.index == 0
    assert place.policy.action == "explain" and place.policy.ref == "s1c1"
    assert place.then.chunk_id == "s1c2" and place.then.check_id == "s1c2k"
    turn = finish_turn(engine, place, "INTENT: answer\nTONE: cheerful\nGood to hear. " + HANDS_OVER)
    assert turn.next_beat is None and engine.pending_check == "s1c2k"
    # Every target named, and one that does not exist: the claims are recorded, and a
    # claim is never belief. The first target opens on its target check, never skipped.
    engine = LessonEngine(_three())
    place, _turn = _claimed(engine, ["s1", "s2", "s3", "s9"])
    assert engine.claimed == ["s1", "s2", "s3"]
    assert place.then.check_id == "s1k" and place.then.purpose == "entry"
    assert engine.states["s1"].status == "in_progress"
    # With no target check to put first, every target is still taught from its first chunk.
    plan = blueprint(targets=[
        _target("s1", "Not a race", target_check=False),
        _target("s2", "Thought groups", chunks=3, target_check=False),
    ])
    engine = LessonEngine(plan)
    place, _turn = _claimed(engine, ["s1", "s2", "s9"])
    assert engine.claimed == ["s1", "s2"]
    assert place.policy.action == "explain" and place.policy.ref == "s1c1"
    # Claimed, s1c2 is checked first, after s1c1 said in passing.
    assert place.then.check_id == "s1c2k" and place.then.purpose == "check_first"
    assert engine.states["s1"].delivered == ("s1c1",)


def test_how_sure_they_sound_sets_no_pace():
    for said in ("This is new to me, I have never tried it", "I know all of this very well"):
        engine = LessonEngine(_three())
        engine.open_with(opener_line(engine.blueprint))
        beat = engine.on_learner(said)
        assert beat.kind == "place" and beat.target_id == "s1", said
        # The private reading is told that confidence claims nothing and credits nothing.
        reading = assessment_request(engine, beat)
        assert "not confidence or a guess of yours" in reading, said
        assert "Confidence, a guess or a topic merely named is no credit" in reading, said
        place = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
        assert place.then.number == 1 and place.policy.ref == "s1c1", said
        speak(engine, place, "INTENT: answer\nTONE: warm\nRight. " + HANDS_OVER)
        assert not hasattr(engine, "mode"), said


def test_a_target_where_the_document_sets_a_task_still_asks_it_after_a_right_entry():
    plan = blueprint(targets=[
        _target("s1", "Not a race", target_check=True),  # it closes on the document's own
        _target("s2", "Thought groups", chunks=3),
    ])
    engine = LessonEngine(plan)
    _claimed(engine, ["s1"])
    assert engine.pending_check == "s1k"
    grade, _turn = answer(engine, "correct")
    assert engine.states["s1"].flagged("expert")
    assert grade.then.check_id == "s1q1" and grade.then.document
    assert engine.pending_check == "s1q1"


def test_asking_for_an_example_never_moves_the_lesson():
    """An example of the idea on the floor is given in the turn itself, the chunk's own
    example when it has one, else one of the model's own; the lesson never jumps to a
    later move or another target for it. The lesson's worked example is a goto by id. The
    rule is the system message's (REDESIGN 5.1); the card points at it."""
    for with_example in (True, False):
        plan = _three() if with_example else _without_examples(_three())
        system = agent_instructions(plan, "")
        assert "if they ask for an example of this idea, give it in this turn" in system
        assert "INTENT goto with its id" in system
        engine = LessonEngine(plan)
        engine.opening()  # the turn that teaches s1, under way
        beat = engine.on_learner("can I see an example?")
        assert "Asked for an example of this idea: give it as the EXAMPLE rule says" in beat.card
        assert not engine.steers("example")
        # With a check open, the example is the assessor's reading and nothing moves.
        engine = LessonEngine(plan)
        to_check(engine)
        asked = engine.on_learner("can I see an example?")
        assert not engine.steers("example")
        selected = accept_assessment(engine, asked, judgment(engine, asked, intent="example"))
        turn = speak(engine, selected, "Sure: 'I run every day' flows. " + HANDS_OVER)
        assert turn.next_beat is None and engine.index == 0 and engine.pending_check == "s1c2k"
        # An example request supplies no academic evidence and consumes no attempt.
        assert engine.states["s1"].check("s1c2k").attempts == 0 and engine.floor_open
        assert not engine.learning_evidence.questions


def test_moving_on_to_a_claimed_target_asks_its_entry_check_first():
    engine = LessonEngine(_with_entries())
    _place, turn = _claimed(engine, ["s2"])
    while not engine.floor_open:
        turn = speak(engine, turn.next_beat)
    assert engine.index == 0 and engine.pending_check.startswith("s1")
    # The model names the part they move on to: with a question open and no part named, a
    # move on would skip only that question.
    grade, turn = answer(engine, "uncertain", "can we skip this part?", "Sure.", intent="next",
                         target="s2")
    assert turn.next_beat is not None and turn.next_beat.kind == "check"
    assert turn.next_beat.target_id == "s2" and turn.next_beat.then.check_stage == "entry"
    assert turn.next_beat.then.check_id == "s2k"
    assert engine.states["s1"].status == "skipped"


def test_the_recap_counts_a_target_they_showed_they_had_as_theirs_not_as_unreached():
    engine = LessonEngine(_with_entries())
    _claimed(engine, ["s2"])
    _to_target(engine, "s2")
    answer(engine, "correct", "at commas")  # right at s2's target check: expert
    assert engine.states["s2"].flagged("expert")
    answer(engine, "correct")  # the document's question: mastered on its target check
    assert engine.states["s2"].status == "mastered"
    recap = engine._recap_beat()
    title = "Thought groups"
    assert "already had these" in recap.card and title in recap.card
    # Only the target the lesson never reached is what to pick up next time.
    assert "what to pick up next time" in recap.card
    assert recap.card.index(title) < recap.card.index("what to pick up next time")
    unreached = recap.card.split("is not a list of the next): ", 1)[1].split("\n", 1)[0]
    assert title not in unreached and "Stress the key words" in unreached


def test_a_one_chunk_target_with_no_check_of_its_own_still_asks_the_documents_question():
    plan = blueprint(targets=[
        _target("s1", "Not a race", chunks=1, check=False),
        _target("s2", "Thought groups", chunks=3),
    ])
    engine = LessonEngine(plan)
    to_check(engine)
    assert engine.index == 0 and engine.pending_check == "s1q1" and engine.pending_document


def test_the_next_card_does_not_quote_what_was_just_said_the_conversation_holds_it():
    # The tutor's last turn is the last assistant message of the window the model reads
    # (``memory.assemble``); a card that quoted it again was a second copy.
    engine = LessonEngine(_three())
    speak(engine, engine.opening(), "That nervous thing gets so many people. " + HANDS_OVER)
    selected, _turn = answer(engine, "correct")
    card = selected.card
    assert "YOUR LAST TURN SAID:" not in card
    assert "That nervous thing gets so many people." not in card


def test_a_feeling_comes_first_is_met_and_asked_about_and_the_lesson_waits():
    """"I'm bored", "I'm mad": the turn meets it, asks them about it, and ends there; the
    learner's next words answer that question and are never graded; then the lesson's own
    question comes back (user decision, 12 Oct 2026: the student comes first)."""
    engine = LessonEngine(_three())
    to_check(engine)
    beat = engine.on_learner("honestly I'm bored and a bit mad")
    assert "feeling = they shared how they feel" in assessment_request(engine, beat)
    selected = accept_assessment(engine, beat, judgment(engine, beat, intent="feeling"))
    assert selected.decision.action == "acknowledge" and not selected.decision.counts_attempt
    spoken = (
        "That's fair, and I'd rather know. What would make this feel less slow for you? "
        "Anyway, the next idea is pausing at commas."
    )
    turn = speak(engine, selected, spoken)
    # The question about them is asked; code cuts nothing that follows it: the card says
    # it is the last thing said.
    assert "less slow for you?" in turn.speech
    assert turn.next_beat is None and engine.floor_open and engine.aside
    assert engine.states["s1"].check("s1c2k").attempts == 0
    # Their answer is to that question: met, not graded; the lesson's question comes back,
    # put again by a turn that reacts to what they said and grades nothing.
    pending = engine.pending_question
    follow = engine.on_learner("less talking, and a story or two")
    assert follow.kind == "reask" and not engine.aside and not follow.grades
    assert pending in follow.card and engine.pending_question == pending
    assert engine.states["s1"].check("s1c2k").attempts == 0


def test_a_question_about_a_later_target_is_taught_now_and_that_target_says_so_later():
    engine = LessonEngine(_three())
    to_check(engine)
    beat = engine.on_learner("wait, how do I stress the key words?")
    selected = accept_assessment(engine, beat, judgment(engine, beat, intent="question"))
    assert "in one go" in selected.card  # a later target's idea is taught now, whole
    spoken = (
        "You stress the words that carry the meaning. "
        "[[note: stress = meaning words]] [[taught: s3]]\nNow, what do you think matters most?"
    )
    turn = speak(engine, selected, spoken)
    assert engine.taught_ahead == {"s3"} and "[[taught" not in turn.speech
    assert turn.rejected_tokens == []
    other = LessonEngine(_three())
    other.restore(copy.deepcopy(engine.snapshot()))
    assert other.taught_ahead == {"s3"}
    # When the lesson reaches s3, the turn that makes its first move goes through it
    # quickly and never brings their question up again.
    first = _first_move_of(engine, "s3")
    assert first.then.taught_ahead and [part.chunk_id for part in first.then.briefs] == [
        "s3c1", "s3c2"]
    assert "go through it quickly, without mentioning their question" in first.card


def test_a_short_or_cut_off_answer_is_the_models_call_to_ask_more():
    """Whether a few words are an answer or a cut-off transcript is the model's reading
    (INTENT more); code counts no words and no turns. The question stays open and the
    next words join the first (user decisions, 12, 14 and 18 Oct 2026)."""
    engine = LessonEngine(blueprint())
    to_check(engine)
    answer(engine)  # the chunk's check is answered: the document's own question is next
    assert engine.pending_check == "s1q1" and engine.pending_document
    beat = engine.on_learner("the flow")
    selected = accept_assessment(engine, beat, judgment(engine, beat, intent="more"))
    # Code made no ask-for-more beat of its own and no model turn: the session says a
    # short scripted line back and the question stays open.
    assert selected.kind == WAIT and selected.card == "" and not selected.grades
    assert engine.floor_open and engine.answer_continues
    assert engine.states["s1"].check("s1q1").attempts == 0
    # Their next words join the first few, and the joined answer is what is assessed.
    follow = engine.on_learner("it keeps the rhythm steady and clear for the listener")
    assert "the flow it keeps the rhythm steady" in follow.card
    assert engine.pending_answer.startswith("the flow it keeps")
    # How often to ask for more is the model's reading too: a second "more" is honoured
    # as one, and the words that follow join the answer again.
    selected = accept_assessment(engine, follow, judgment(engine, follow, intent="more"))
    assert selected.kind == WAIT and engine.answer_continues and engine.floor_open
    third = engine.on_learner("so the listener never loses the thread")
    assert "never loses the thread" in third.card
    assert engine.pending_answer.startswith("the flow it keeps")


def test_hello_on_the_greetings_question_is_presence_and_the_lesson_still_opens_on_an_answer():
    # Integration 6c2ea62: the greeting's question is open like any other. "Hello? Are you
    # there?" over it is read privately like any opening answer, and the turn that meets
    # it reads it as presence: nothing of the first target moves, the opening answer is
    # not kept, and the learner's real answer then opens the lesson.
    engine = LessonEngine(_with_entries())
    engine.open_with(opener_line(engine.blueprint))
    opener = engine.pending_question
    hello = answer_opening(engine, "Hello? Are you there?")
    assert engine.presence_open(hello) and engine.claimed == []
    result = finish_turn(engine, hello, "INTENT: presence\nTONE: calm\nHi!")
    assert result.result.suppressed and result.next_beat is None
    assert engine.stage == "opening" and engine.floor_open
    assert engine.pending_question == opener and not engine._opening_answer
    assert all(state.status == "unseen" for state in engine.states.values())
    place = answer_opening(engine, "I have tried it twice, fluency is my problem")
    finish_turn(engine, place, f"INTENT: answer\nTONE: warm\nGood. {HANDS_OVER}")
    assert engine.stage != "opening" and engine.states["s1"].status == "in_progress"
