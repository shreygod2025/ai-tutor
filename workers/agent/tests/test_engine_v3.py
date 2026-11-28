"""The Lesson Engine on a Blueprint v3 plan (REDESIGN 3.3-3.5, 3.8, 5; 8.5 D).

The plan is lane A's Describe Image fixture (``test_blueprint_v3.fixture``) and the
policy is lane C's. The learner's words are the owner's own from session 30b8ffda (4 Nov
2026); the tutor's words and the private readings are scripted, so what is tested is what
code does with them: which card each turn gets, what opens, what is judged and how.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import replace
from typing import Any

import pytest

from test_blueprint_v3 import fixture, stored
from tutor_agent.lesson.blueprint import BlueprintV3, ChunkExample
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.pedagogy import Credit, TeachingPolicy
from tutor_agent.lesson.prompts import (
    DOCUMENT_MARK,
    DOCUMENT_RULE,
    PARTS_RULE,
    TUTOR_SYSTEM,
    intent_definitions,
    teach_card,
)
from tutor_agent.lesson.response import (
    accept_assessment,
    accept_credits,
    assessment_request,
    evidence_request,
)
from tutor_agent.lesson.turns import agent_instructions, finish_turn
from tutor_agent.limits import LESSON

#: The owner's answer to the opening question, word for word (journal turn 2).
OPENING = (
    "Um, so basically it felt like it was normal like I had to, um, I normally see the highs "
    "and the lows of a graph or maybe like, you know, I see the main features of an image."
)
#: The private reading Appendix A describes: "main features" claims t1c2k.1.
READING = {"claims": [], "credits": [
    {"criterion": "t1c2k.1", "quote": "I see the main features of an image", "kind": "claimed"},
]}
#: The check the tutor writes for t1c2k, built on the owner's words (Appendix A): a lead
#: and the hand-over question, which is what opens (and what the board writes).
CHECK_LEAD = "You said you look for the highs and lows."
CHECK_QUESTION = (
    "On this chart, which bar would you lead with, and what would you say about it next to "
    "the others?"
)
CHECK_SPOKEN = f"{CHECK_LEAD} {CHECK_QUESTION}"
#: t1c1's points and t1c2's: the latter is "the main idea" the owner's answer claims.
T1C2_IDEA = "Your job is not to read the labels one by one"
CARD_SIZES = logging.getLogger("tutor-agent.card-sizes")


def started(plan_name: str = "describe-image") -> LessonEngine:
    plan, source = fixture(plan_name)
    engine = LessonEngine(plan, learner_name="Priyanshu", source=source)
    engine.open_with(
        plan.opening_question, greeting=plan.opening.replace("{name}", "Priyanshu"),
    )
    return engine


def placed(engine: LessonEngine, reading: dict[str, Any] = READING, said: str = OPENING) -> Beat:
    """The opening answer, read privately, and the turn that meets it."""
    beat = engine.on_learner(said)
    assert beat.kind == "place" and beat.grades
    assert assessment_request(engine, beat) is not None
    return accept_assessment(engine, beat, json.dumps(reading))


def spoken(*sentences: str, header: str = "TONE: warm") -> str:
    """A turn as the session hands it over once its speech spans are decoded."""
    return header + "\n" + " ".join(sentences)


def assessed(engine: LessonEngine, beat: Beat, verdict: str, met: list[str], missing: list[str],
             *, intent: str = "answer", credits: list[dict[str, str]] | None = None) -> Beat:
    raw = json.dumps({
        "verdict": verdict, "reason": "demonstrated" if verdict == "correct" else "missing",
        "metCriteria": met, "missingCriteria": missing, "misconception": "",
        "intent": intent, "evidence": "", "navigationTarget": "", "learnerQuestion": "",
        "formSlip": "", "credits": credits or [],
    })
    return accept_assessment(engine, beat, raw)


def data_of(card: str) -> dict[str, Any]:
    return json.loads(card.rsplit("DATA: ", 1)[1])


#: The place turn's first words: their opening met, t1c1 said in passing with its note.
PLACE_SPOKEN = (
    "You already look for the main features, and that is what this task rewards.",
    "[[t1c1b1]] Describe Image is a speaking task about an academic visual.",
)


def owner_turns(engine: LessonEngine) -> tuple[Beat, Beat]:
    """The owner's first turn rebuilt on v3, case first: the place turn meets the opening,
    says t1c1 in passing and opens t1c2 on its case, the bar chart, with its check, in
    the same turn. Returned twice: as the place turn and as the turn that asks."""
    place = placed(engine)
    assert place.then is not None and place.then.check is not None and place.waits
    return place, place


def at_check(engine: LessonEngine) -> Beat:
    place, _asking = owner_turns(engine)
    finish_turn(engine, place, spoken(*PLACE_SPOKEN, "The chart is up there for you.",
                                      CHECK_SPOKEN, header="INTENT: answer\nTONE: warm"))
    return place


# -- the owner's first three turns (REDESIGN Appendix A; 8.5 D) -------------------------------


def test_the_owners_opening_is_read_privately_and_t1s_main_idea_is_not_taught_before_its_check():
    engine = started()
    place, example = owner_turns(engine)
    # The place turn says the gist and the basics in passing (t1c1); nothing of t1c2's idea.
    assert "t1c1b1" in {item.id for item in place.board}
    assert "IN PASSING FIRST, nothing asked on it" in place.card
    assert T1C2_IDEA not in place.card and T1C2_IDEA not in example.card
    # The claim makes t1c2 checked first: its instance goes up and its check is asked, in
    # the same turn.
    assert engine.claimed == []
    assert [c.criterion_id for c in engine.credits_log] == ["t1c2k.1"]
    assert example.then is not None and example.then.check["id"] == "t1c2k"
    assert example.then.purpose == "check_first"
    # The card gives the true reason: their opening answer claimed it.
    assert "They told you they already know this, so this comes before" in example.card
    assert engine.states["t1"].chunk("t1c2") is None or engine.states["t1"].chunk(
        "t1c2").status != "taught"


#: What to notice in t1c2x1, the bar chart t1c2k works on: the check's answer.
T1C2X1_USE = "Which feature stands out, and how it compares with the rest"


def test_the_case_a_check_works_on_goes_up_raw_with_what_it_shows_for_the_tutor_only():
    """Diagnosis of the first v3 trial (4 Nov 2026), fix 1a: 23 of 66 echo-answerable checks
    were asked on an example the same turn talked through, "what to notice" said first.
    The bar chart t1c2k works on goes up raw: the tutor knows what it shows, and says none
    of it before the learner answers."""
    engine = started()
    _place, example = owner_turns(engine)
    assert [item.id for item in example.media] == ["M1"]
    assert example.then.raw and example.then.case.id == example.then.check["uses"]
    assert example.then.case.kind == "picture" and example.then.instance is example.then.case
    assert teach_card(example.then).startswith('TURN CARD — CHECK (t1 "Understanding the task"')
    assert "THE CASE, up on the board now: a picture." in example.card
    assert "What it shows, for you only: A bar chart" in example.card
    assert "The red Hotel bar is the tallest in every country" in example.card
    assert "A check works on it, so what is in it is theirs to find" in example.card
    assert "say nothing of what it shows or what to notice in it" in example.card
    assert "What to notice" not in example.card and T1C2X1_USE not in example.card
    # The rule is a standing one, in the lesson's system message.
    assert "Never say first what to notice in it or what it shows" in TUTOR_SYSTEM


def walked_to(engine: LessonEngine, found: Any, *, steps: int = 40) -> Beat:
    """Speak each turn and answer each check right, unaided, until a beat ``found`` holds
    for; the learner's opening answer claims nothing."""
    beat = placed(engine, {"claims": [], "credits": []}, "I have never tried this task.")
    for _ in range(steps):
        if found(beat):
            return beat
        header = "INTENT: answer\nTONE: warm" if beat.kind == "place" else "TONE: warm"
        turn = finish_turn(engine, beat, spoken("Here it is.", "What would you say?",
                                                 header=header))
        if turn.next_beat is not None:
            beat = turn.next_beat
            continue
        assert engine.floor_open
        beat = engine.on_learner("I would say the main thing first.")
        criteria = list(engine.assessment_context(beat)["criteria"])
        beat = assessed(engine, beat, "correct", criteria, [])
    raise AssertionError("the lesson never got there")


def test_an_example_no_check_uses_is_talked_through_and_the_check_names_its_own_case():
    """t3c2 shows the dates "2010, 2007–2015", which no check uses: an example, talked
    through with its teaching. Its check works on the bar chart already up from t1. Taught
    first (TCY #4), the dates go up with the teaching, what to notice in them said, and the
    CHECK that follows names the chart and what the tutor knows of it, never the dates. An
    answer in the right direction is completed, and the lesson goes on."""
    plan = stored("describe-image")
    for target in plan["targets"]:
        target["needs"] = []  # every target opens on its teaching
    model, source = BlueprintV3.model_validate(plan), fixture("describe-image")[1]
    engine = LessonEngine(model, learner_name="Priyanshu", source=source)
    engine.open_with(model.opening_question, greeting=model.opening.replace("{name}", "x"))
    beat = walked_to(engine, lambda b: b.then is not None and b.then.check is not None
                     and b.then.check["id"] == "t3c2k")
    move = beat.then
    assert move.case.id == move.check["uses"] and move.case.kind == "picture"
    assert move.points and [example.id for example in move.examples] == ["t3c2x1"]
    assert move.purpose == "check" and move.why == ""
    card = beat.card
    check = next(line.strip() for line in card.splitlines()
                 if line.strip().startswith("CHECK t3c2k"))
    assert "the picture already on the board (A bar chart titled" in check
    assert "2010, 2007–2015" not in check
    assert ('EXAMPLE (a worked case from the material): "2010, 2007–2015". What to notice: '
            'Finished dates like these') in card
    assert "begin that sentence with [[t3c2x1]]" in card
    assert [item.id for item in beat.examples] == ["t3c2x1"]
    assert "This check works on it, so what is in it is theirs to find" in card
    finish_turn(engine, beat, spoken("[[t3c2x1]] Dates like these are finished.",
                                     "Which tense fits the chart?"))
    tried = engine.on_learner("the past, I think")
    criteria = list(engine.assessment_context(tried)["criteria"])
    response = assessed(engine, tried, "partial", criteria[:1], criteria[1:])
    assert response.decision.action == "complete" and response.taught is None
    assert response.policy.state.check("t3c2k").result == "assisted"


def test_a_picture_the_documents_question_works_on_is_theirs_to_find():
    engine = started()
    _place, example = owner_turns(engine)
    asked = replace(
        example.then, check=None, case=None, case_media=(), instance=None, instance_media=(),
        shows=False, raw=False, question="What does the graph show?", document=True,
    )
    card = teach_card(asked)
    assert "An image is on the board. What it shows, for you only: A bar chart" in card
    assert "The question works on it, so what is in it is theirs to find" in card
    assert "say what to notice" not in card


def test_a_case_in_the_documents_words_goes_up_raw_and_is_the_lessons_own():
    engine = started()
    _place, example = owner_turns(engine)
    case = ChunkExample(id="t1c2kc", kind="passage", text="Hotels are highest everywhere.")
    card = teach_card(replace(
        example.then, instance=case, case=case, instance_media=(), case_media=(), media=(),
    ))
    assert ("THE CASE (a passage from the material): \"Hotels are highest everywhere.\". It "
            "goes up on the board with the sentence that points them to it, said right before "
            "the question on it: begin that sentence with [[t1c2kc]], never say it is up there "
            "before that token, and ask the question on it in a sentence of its own after "
            "that one, which [[ask]] begins: whatever you say of the case comes before the "
            "mark") in card
    assert "made for" not in card and "the exam's own" not in card
    assert "the case now on the board" in card and "What to notice" not in card
    # No case or example is made for the lesson: the kind is no kind a plan holds.
    with pytest.raises(ValueError):
        ChunkExample(id="t1c2kc", kind="made", text="A bar chart of four friends' books.")


def test_the_check_names_its_instance_and_carries_its_criteria_and_the_learners_words():
    engine = started()
    _place, example = owner_turns(engine)
    check_line = next(line.strip() for line in example.card.splitlines()
                      if line.strip().startswith("CHECK"))
    assert "t1c2k (apply)" in check_line and "bar chart" in check_line
    assert "(1) Picks out one feature of the chart that stands out" in example.card
    assert "THEIR LAST WORDS:" in example.card and "the main features of an image" in example.card


def test_no_card_offers_a_frame_or_a_reason_to_finish_before_a_miss():
    engine = started()
    place, example = owner_turns(engine)
    for card in (place.card, example.card):
        assert "___" not in card and "SCAFFOLD" not in card
        assert "No half-built start, no hint." in card or "CHECK" not in card
        assert "because" not in card.casefold().replace("because that is what", "")


# -- the check is written live and opens as heard (REDESIGN 3.3) -------------------------------


def test_the_check_opens_as_the_learner_heard_it():
    engine = started()
    at_check(engine)
    check = engine.open_check
    assert check is not None and check.check_id == "t1c2k" and check.question == CHECK_QUESTION
    assert engine.pending_question == CHECK_QUESTION and engine.stage == "ask"
    assert engine.states["t1"].check("t1c2k").question_as_heard == CHECK_QUESTION
    assert engine.snapshot()["checksAsked"] == [{
        "check_id": "t1c2k", "target_id": "t1", "chunk_id": "t1c2", "question": CHECK_QUESTION,
        "line": CHECK_QUESTION, "result": "unassessed",
    }]


def test_the_question_as_heard_goes_on_the_board_once_and_a_reask_points_at_it():
    engine = started()
    _place, example = owner_turns(engine)
    turn = finish_turn(engine, example, spoken("The chart is up there.", CHECK_SPOKEN))
    written = [item for item in turn.reveals if item.text.startswith("Question:")]
    assert len(written) == 1 and "which bar would you lead with" in written[0].text
    assert engine.question_line(CHECK_QUESTION) == written[0].text


def test_a_turn_cut_before_its_question_opens_nothing_and_the_next_turn_asks_it():
    engine = started()
    _place, example = owner_turns(engine)
    finish_turn(engine, example, spoken(*PLACE_SPOKEN, "The chart is up there for you.",
                                        header="INTENT: answer\nTONE: warm"),
                interrupted=True)
    assert engine.open_check is None and engine.stage != "ask"
    # Heard in part, the place turn met their opening answer: their words over it are a
    # turn of their own, and the reply to them carries the opening on from what they heard,
    # opening t1c2 on its chart and asking its check (live, 6 Nov 2026, c63a6205: the
    # opening was made again from its start, meeting the opening answer each time).
    again = engine.on_learner("While you speak")
    assert again.kind == "reply" and "You were opening the lesson" in again.card
    assert "CHECK t1c2k" in again.card and again.waits
    finish_turn(engine, again, spoken("Yes, it stays in front of you.", CHECK_SPOKEN,
                                      header="INTENT: answer\nTONE: warm"))
    assert engine.open_check is not None and engine.open_check.question == CHECK_QUESTION


# -- the assessor judges against criteria and material (REDESIGN 3.4) ---------------------------


def test_a_live_checks_assessment_card_has_no_written_answer_and_carries_criteria_and_material():
    engine = started()
    at_check(engine)
    beat = engine.on_learner("the hotel bars, they are the tallest everywhere")
    card = assessment_request(engine, beat)
    data = data_of(card)
    assert data["expected"] == "" and data["accept"] == []
    assert [c["id"] for c in data["criteria"]] == ["t1c2k.1", "t1c2k.2"]
    assert data["material"].startswith("Describe Image asks you to explain an academic visual")
    assert "The red Hotel bar is the tallest in every country" in data["instance"]
    assert data["question"] == CHECK_QUESTION and CHECK_LEAD in data["previousTutorSpeech"]
    assert "A check written live has no written answer" in card
    assert "If a graded question's key is missing" not in card
    assert {m["id"] for m in data["knownMisconceptions"]} == {"t1m1", "t1m2"}
    assert "t1c2k.1" not in {c["id"] for c in data["openCriteria"]}


def test_an_answer_in_pieces_is_assessed_whole():
    engine = started()
    at_check(engine)
    engine.on_learner("Um, it's")
    beat = engine.on_learner("the hotel bars, the tallest everywhere")
    assert data_of(assessment_request(engine, beat))["learnerAnswer"] == (
        "Um, it's the hotel bars, the tallest everywhere"
    )


def test_a_miss_is_met_once_and_no_frame_is_ever_offered():
    engine = started()
    at_check(engine)
    beat = engine.on_learner("the hotel bars")
    selected = assessed(engine, beat, "partial", ["t1c2k.1"], ["t1c2k.2"])
    # Asked first (they claimed it): the response teaches t1c2 from their answer and goes
    # on to the target check.
    assert selected.decision.action == "acknowledge"
    assert "now you teach it from what they found" in selected.card
    assert "TEACH, from their answer, in your own words" in selected.card
    assert "MET: Picks out one feature of the chart that stands out" in selected.card
    assert selected.then is not None and selected.then.check["id"] == "t1k"
    finish_turn(engine, selected, spoken(
        "You picked the hotel bars.", "[[t1c2b1]] Select the main features.",
        "Here is another chart.", "Which feature would you lead with on this one?"))
    assert engine.pending_check == "t1k"
    # The target check was asked after the teaching: a partial answer is completed and the
    # lesson goes on; nothing is asked again, and no frame is offered.
    beat = engine.on_learner("the hotel one")
    criteria = list(engine.assessment_context(beat)["criteria"])
    selected = assessed(engine, beat, "partial", criteria[:1], criteria[1:])
    assert selected.decision.action == "complete" and "MISSING:" in selected.card
    assert "SCAFFOLD" not in selected.card and "Offer ONE half-built" not in selected.card
    assert selected.policy.state.check("t1k").result == "assisted"


def test_a_right_answer_to_a_check_asked_first_passes_the_chunk_untaught():
    engine = started()
    at_check(engine)
    beat = engine.on_learner(
        "the hotel bars are the tallest, way above the camping ones in every country",
    )
    selected = assessed(engine, beat, "correct", ["t1c2k.1", "t1c2k.2"], [])
    assert selected.decision.action == "advance"
    assert selected.policy is not None and selected.policy.card_inputs["first"] is True
    assert "it is not taught to them" in selected.card
    assert T1C2_IDEA not in selected.card


class _SaysNothingOfFirst(TeachingPolicy):
    """Lane C's policy with ``first`` taken off every move: what the engine says then is
    its own reading, if any."""

    def next_move(self, *args: Any, **kwargs: Any) -> Any:
        move = super().next_move(*args, **kwargs)
        return replace(move, card_inputs={
            key: value for key, value in move.card_inputs.items() if key != "first"
        })


def test_the_card_says_a_check_was_asked_first_only_when_the_policy_says_so():
    """The engine reads ``first`` from the policy's move; it no longer infers it from the
    purpose of the check that was open."""
    plan, source = fixture("describe-image")
    engine = LessonEngine(plan, learner_name="Priyanshu", source=source,
                          policy=_SaysNothingOfFirst())
    engine.open_with(plan.opening_question, greeting=plan.opening.replace("{name}", "Priyanshu"))
    at_check(engine)
    assert engine.open_check is not None and engine._open_purpose == "check_first"
    beat = engine.on_learner("the hotel bars are the tallest, way above the camping ones")
    selected = assessed(engine, beat, "correct", ["t1c2k.1", "t1c2k.2"], [])
    assert selected.decision.action == "advance"
    assert "it is not taught to them" not in selected.card
    assert "this was asked before teaching it" not in selected.card


# -- credits (REDESIGN 3.5) ----------------------------------------------------------------------


def test_the_opening_reading_sees_every_targets_criteria_and_names_no_knows_marker():
    engine = started()
    beat = engine.on_learner(OPENING)
    card = assessment_request(engine, beat)
    data = data_of(card)
    parts = {entry["part"] for entry in data["openCriteria"]}
    assert {"t1", "t3", "t4"} <= parts and data["learnerAnswer"] == OPENING
    place = accept_assessment(engine, beat, json.dumps(READING))
    assert "[[knows" not in place.card and not place.grades
    assert "THE GIST" in place.card


def test_a_whole_part_claimed_opens_on_its_target_check():
    engine = started()
    place = placed(engine, {"claims": ["t1"], "credits": []})
    assert engine.claimed == ["t1"]
    assert place.then is not None and place.then.check["id"] == "t1k"
    assert place.then.purpose == "entry"


def test_accept_credits_drops_a_quote_that_is_not_the_learners_words():
    engine = started()
    at_check(engine)
    engine.on_learner("I already check what the chart measures, it's a percentage")
    request = evidence_request(engine, 7)
    assert request is not None and "t3c1k.2" in request
    raw = json.dumps({"credits": [
        {"criterion": "t3c1k.2", "quote": "it's a percentage", "kind": "shown"},
        {"criterion": "t3c1k.1", "quote": "holiday accommodation", "kind": "shown"},
        {"criterion": "nope.1", "quote": "a percentage", "kind": "shown"},
    ]})
    credits = accept_credits(engine, raw, 7)
    assert credits == (Credit("t3c1k.2", "it's a percentage", 7, "shown"),)


def test_a_credit_that_lands_while_a_turn_is_pending_is_not_lost_when_it_settles():
    engine = started()
    place = placed(engine)
    engine.credit((Credit("t1k.1", "the image stays there", 3, "shown"),), 3)
    finish_turn(engine, place, spoken("[[t1c1b1]] It is a speaking task.",
                                      header="INTENT: answer\nTONE: warm"))
    assert "t1k.1" in engine.states["t1"].met
    assert [c["criterion_id"] for c in engine.snapshot()["credits"]] == ["t1c2k.1", "t1k.1"]


def test_there_is_no_evidence_reading_in_the_opening_or_a_v2_lesson():
    engine = started()
    engine.on_learner("hello")
    assert evidence_request(engine, 1) is None


# -- cards and the system message (REDESIGN 5) ----------------------------------------------


def _walk(engine: LessonEngine) -> list[tuple[str, Beat]]:
    """The owner's opening turns, then a turn cut before its check, the reply that asks it,
    a check asked first and missed (acknowledged, taught, asked again), and an elicitation:
    every kind of v3 card, named."""
    place, example = owner_turns(engine)
    finish_turn(engine, example, spoken("The chart is up there."), interrupted=True)
    reply = engine.on_learner("is the chart the one from the test?")
    finish_turn(engine, reply, spoken("It is from the lesson.", CHECK_SPOKEN,
                                      header="INTENT: question\nTONE: warm"))
    beat = engine.on_learner("the hotel bars")
    respond = assessed(engine, beat, "partial", ["t1c2k.1"], ["t1c2k.2"])
    finish_turn(engine, respond, spoken("Fair.", "[[t1c2b1]] Select the main features.",
                                        "Which bar stands out, and next to what?"))
    beat = engine.on_learner("the hotel one")
    elicit = assessed(engine, beat, "partial", ["t1c2k.1"], ["t1c2k.2"])
    return [("place (gist, teach t1c1)", place), ("example + check t1c2k", example),
            ("reply asking t1c2k", reply), ("respond: acknowledge, teach t1c2, check", respond),
            ("respond: elicit", elicit)]


def test_no_card_carries_the_intent_definitions_the_parts_list_or_the_board_habit():
    engine = started()
    system = agent_instructions(engine.blueprint, "Priyanshu")
    assert intent_definitions() in system and PARTS_RULE in system
    assert "Board: write as you teach" not in system
    assert system.startswith(TUTOR_SYSTEM)
    for _name, beat in _walk(engine):
        assert intent_definitions()[:80] not in beat.card, beat.kind
        assert "Board: write as you teach" not in beat.card, beat.kind
        assert "THE LESSON'S PARTS:" not in beat.card, beat.kind
        assert "If what they said is about a part still ahead" not in beat.card, beat.kind


def test_the_system_message_checks_with_how_you_check_not_the_card_question_rule():
    assert "HOW YOU CHECK" in TUTOR_SYSTEM
    assert "Do not invent a question when the card supplies none" not in TUTOR_SYSTEM
    assert TUTOR_SYSTEM.index("HOW YOU CHECK") < TUTOR_SYSTEM.index(
        "HOW A GOOD TUTOR RESPONDS")


def test_the_document_says_is_in_the_system_message_once_and_on_no_card():
    """THE DOCUMENT SAYS is fixed for the lesson: the v3 system message holds it once, with
    the rule that answers a side question from it, and no card carries it (it was 578 of
    the reply card's 1,322 words on the DI fixture)."""
    engine = started()
    blocks = engine.document_blocks()
    assert blocks
    system = agent_instructions(engine.blueprint, "Priyanshu", document=blocks)
    assert system.count(DOCUMENT_MARK) == 1 and DOCUMENT_RULE in system
    assert f"[{blocks[0][0]}] " in system and f"[{blocks[-1][0]}] " in system
    # Before the parts, which the standing rules say end the instructions.
    assert system.index(DOCUMENT_MARK) < system.index("THE LESSON'S PARTS (what they will")
    assert "(in these instructions, before THE LESSON'S PARTS)" in TUTOR_SYSTEM
    assert "(on the card when it carries it)" not in TUTOR_SYSTEM
    for name, beat in _walk(started()):
        assert DOCUMENT_MARK not in beat.card, name
    # A session that holds no source has no document to give.
    assert DOCUMENT_MARK not in agent_instructions(engine.blueprint, "Priyanshu")


def test_card_sizes_are_reported(caplog, record_property):
    """Card sizes in words, per beat, for the lab and the report: logged, never asserted."""
    caplog.set_level(logging.INFO, logger=CARD_SIZES.name)
    engine = started()
    system = agent_instructions(engine.blueprint, "Priyanshu",
                                document=engine.document_blocks())
    sizes = {"system": len(system.split())}
    for name, beat in _walk(engine):
        sizes[name] = len(beat.card.split())
    for name, words in sizes.items():
        CARD_SIZES.info("card %s words=%d", name, words)
        record_property(f"card_words_{name}", words)
    assert sizes


# -- the checkpoint (REDESIGN 3.8, 7.1) ------------------------------------------------------------


def test_a_v2_snapshot_restores_nothing_and_the_session_opens_cleanly():
    engine = started()
    saved = engine.snapshot()
    saved["schemaVersion"] = 2
    saved["targets"] = {**saved["targets"], "policyVersion": "tcy.tutor.pedagogy.v2"}
    before = engine.snapshot()
    with pytest.raises(ValueError):
        engine.restore(saved)
    after = engine.snapshot()
    assert {k: v for k, v in after.items() if k != "elapsedSeconds"} == {
        k: v for k, v in before.items() if k != "elapsedSeconds"
    }
    v3 = engine.snapshot()
    v3["targets"] = {**v3["targets"], "policyVersion": "tcy.tutor.pedagogy.v2"}
    with pytest.raises(ValueError):
        engine.restore(v3)
    place = placed(engine)
    assert place.kind == "place" and place.then is not None


def test_a_checkpoint_at_an_open_check_restores_it_as_heard():
    engine = started()
    at_check(engine)
    saved = json.loads(json.dumps(engine.snapshot()))
    assert saved["openCheck"]["question"] == CHECK_QUESTION
    moves = [saved["move"], *(saved["plan"]["moves"] if saved["plan"] else [])]
    assert all("checkId" in move and "itemId" not in move for move in moves if move)
    restored = started()
    restored.restore(saved)
    assert restored.open_check == engine.open_check
    assert restored.pending_check == "t1c2k" and restored.credits_log == engine.credits_log
    beat = restored.on_learner("the hotel bars")
    assert data_of(assessment_request(restored, beat))["question"] == CHECK_QUESTION


def test_a_v3_checkpoint_that_names_its_open_check_pending_item_restores_it():
    # A v3 checkpoint written before the open check was called pendingCheck: the check
    # stays open, as heard.
    engine = started()
    at_check(engine)
    saved = json.loads(json.dumps(engine.snapshot()))
    assert saved["pendingCheck"] == "t1c2k" and "pendingItem" not in saved
    saved["pendingItem"] = saved.pop("pendingCheck")
    restored = started()
    restored.restore(saved)
    assert restored.pending_check == "t1c2k" and restored.open_check == engine.open_check
    beat = restored.on_learner("the hotel bars")
    assert data_of(assessment_request(restored, beat))["question"] == CHECK_QUESTION


def test_the_fidelity_inputs_are_the_plans_numbers_and_sequences_and_the_learners_words():
    engine = started()
    at_check(engine)
    inputs = engine.fidelity_inputs(engine.last_beat)
    assert inputs.numbers and inputs.sequences
    # The turn's material: t1c1's, said in passing, and t1c2's, which the check rests on.
    assert "Describe Image asks you" in inputs.material
    assert any("main features of an image" in words for words in inputs.learner_words)


def test_a_document_question_is_asked_exactly_and_judged_on_its_own_key():
    plan, source = fixture("describe-image")
    data = plan.model_dump(by_alias=True)
    target = data["targets"][0]
    target["documentQuestions"] = [{
        "id": "t1q1", "blockId": "P11", "prompt": "What does Describe Image ask you to do?",
        "chunk": "t1c1", "stage": "chunk",
        "key": {"expected": "Explain an academic visual.", "accept": ["explain"],
                "criteria": ["says explain a visual"], "cites": ["P11"]},
        "media": [],
    }]
    engine = LessonEngine(type(plan).model_validate(data), source=source)
    engine.open_with("How did it feel?")
    place = placed(engine, {"claims": [], "credits": []})
    assert place.then is not None and place.then.question.startswith("What does Describe")
    assert "EXACTLY as written" in place.card
    finish_turn(engine, place, spoken("[[t1c1b1]] It is a speaking task.",
                                      "What does Describe Image ask you to do?",
                                      header="INTENT: answer\nTONE: warm"))
    assert engine.open_check is not None and engine.open_check.check_id == "t1q1"
    beat = engine.on_learner("you explain a graph")
    data = data_of(assessment_request(engine, beat))
    assert data["expected"] == "Explain an academic visual." and data["criteria"] == [
        "says explain a visual"]


def test_read_aloud_runs_from_the_opening_to_its_first_check():
    engine = started("read-aloud")
    place = placed(engine, {"claims": [], "credits": []})
    beat, seen = place, []
    for _ in range(8):
        seen.append(beat.kind)
        turn = finish_turn(engine, beat, spoken("Here it is.", "Which one is it, and why?",
                                                header="INTENT: answer\nTONE: warm"))
        if engine.open_check is not None or turn.next_beat is None:
            break
        beat = turn.next_beat
    assert engine.open_check is not None, seen
    assert re.fullmatch(r"t\dc\dk|t\dk", engine.open_check.check_id)
    assert LESSON["blueprintSchemaVersion"] == engine.snapshot()["schemaVersion"]


# -- the ladder, tasks and credits further on ----------------------------------------------------


def test_i_dont_know_after_the_teaching_is_taught_and_the_lesson_goes_on():
    engine = started()
    beat = walked_to(engine, lambda b: b.then is not None and b.then.check is not None
                     and b.then.check["id"] == "t1c2k")
    finish_turn(engine, beat, spoken("Here is the chart.", CHECK_QUESTION))
    assert engine.pending_check == "t1c2k"
    blank = engine.on_learner("I don't know")
    selected = assessed(engine, blank, "incorrect", [], ["t1c2k.1", "t1c2k.2"],
                        intent="dont_know")
    assert selected.decision.action == "correct" and not selected.decision.praise_allowed
    assert "They did not know it, which is fine" in selected.card
    assert "THE IDEA (what the check is on):" in selected.card
    assert "SCAFFOLD" not in selected.card and "Offer ONE half-built" not in selected.card
    assert selected.then is not None and selected.then.check["id"] == "t1k"


def _task_only() -> LessonEngine:
    """DI's worked example (t10) alone: a target the document's task decides."""
    plan, source = fixture("describe-image")
    data = plan.model_dump(by_alias=True)
    data["targets"] = [t for t in data["targets"] if t["id"] == "t10"]
    data["sections"] = [
        {**s, "targetIds": [i for i in s["targetIds"] if i == "t10"]} for s in data["sections"]
    ]
    data["sections"] = [s for s in data["sections"] if s["targetIds"] or s["treatment"] == "skip"]
    engine = LessonEngine(type(plan).model_validate(data), source=source)
    engine.open_with("How did it feel?")
    return engine


def test_a_worked_example_alone_is_shown_and_its_target_ends_taught():
    """DI t10 holds only the document's worked example: it is demonstrated, never tried
    (TCY #19), so nothing decides the target and it ends taught."""
    engine = _task_only()
    place = placed(engine, {"claims": [], "credits": []})
    beat = finish_turn(engine, place, spoken("Let's see one.",
                                             header="INTENT: answer\nTONE: warm")).next_beat
    assert beat is not None and beat.kind == "task_model"
    assert "WORKED EXAMPLE, SHOWN" in beat.card
    finish_turn(engine, beat, spoken("Here is how it is done."))
    state = engine.states["t10"]
    assert state.check("T1").result == "answered" and state.status == "taught"


def test_a_task_the_policy_asks_is_run_and_its_outcome_is_its_checks():
    from tutor_agent.lesson.pedagogy.target import TRY_FIRST

    engine = _task_only()
    # Set by the document to be tried first: the worked example runs as a task attempted.
    object.__setattr__(engine.targets[0].tasks[0], TRY_FIRST, True)
    place = placed(engine, {"claims": [], "credits": []})
    assert place.then is not None and place.then.task_next
    assert "the practice comes now, a task from the document" in place.card
    beat = finish_turn(engine, place, spoken("Let's try one.",
                                             header="INTENT: answer\nTONE: warm")).next_beat
    assert beat is not None and beat.kind == "task_present" and engine.stage == "task"
    while beat is not None and beat.kind != "task_prepare":
        beat = finish_turn(engine, beat, spoken("Your time starts now.")).next_beat
    graded_beat = engine.on_performance("hotels are the most popular in all four countries")
    assert assessment_request(engine, graded_beat) is not None
    raw = json.dumps({
        "verdict": "correct", "reason": "demonstrated", "metCriteria": [],
        "missingCriteria": [], "misconception": "", "intent": "answer",
        "evidence": "hotels are the most popular", "navigationTarget": "",
        "learnerQuestion": "", "formSlip": "", "good": "names the tallest bars", "fix": "",
    })
    beat = accept_assessment(engine, graded_beat, raw)
    for _ in range(4):
        beat = finish_turn(engine, beat, spoken("That was it. [[answered]]")).next_beat
        if beat is None or beat.kind == "recap":
            break
    state = engine.states["t10"]
    assert state.check("T1") is not None and state.check("T1").result == "independent"
    assert state.status == "mastered" and state.decided_by == "T1"


def test_what_an_aside_shows_credits_a_chunk_ahead_so_it_is_not_taught():
    engine = started()
    at_check(engine)
    engine.credit(tuple(
        Credit(criterion, quote, 9, "shown") for criterion, quote in (
            ("t3c1k.1", "it is about holiday accommodation"),
            ("t3c1k.2", "measured in percent"),
            ("t3c1k.3", "it is for 2010"),
        )
    ), 9)
    assert engine.states["t3"].chunk("t3c1").status == "credited"
    assert {c.criterion_id for c in engine.credits_log} >= {"t3c1k.1", "t3c1k.2", "t3c1k.3"}


# -- "quiz me" (Evidence.quiz) ---------------------------------------------------------------


def test_quiz_me_while_a_chunk_is_taught_asks_its_check_now_on_its_chart():
    engine = started()
    place = placed(engine, {"claims": [], "credits": []})
    # Taught first: the place turn teaches t1c2 and then asks its check on its chart.
    assert place.then is not None and place.then.chunk_id == "t1c2"
    assert place.then.points and place.then.check["id"] == "t1c2k"
    finish_turn(engine, place, spoken("[[t1c1b1]] It is a speaking task.",
                                      "Your job is not to read the labels.",
                                      header="INTENT: answer\nTONE: warm"), interrupted=True)
    reply = engine.on_learner("can you just quiz me on this instead?")
    assert reply.kind == "reply"
    quiz = finish_turn(engine, reply, spoken("Sure, here is one.",
                                             header="INTENT: quiz\nTONE: warm")).next_beat
    assert quiz is not None and quiz.kind == "quiz"
    assert "CHECK t1c2k" in quiz.card and quiz.then.purpose == "check_first"
    # Asked first because they asked to be quizzed, never because they claimed to know it.
    assert "They asked you to quiz them, so this comes now" in quiz.card
    assert "They told you they already know this" not in quiz.card
    assert [item.id for item in quiz.media] == ["M1"]
    finish_turn(engine, quiz, spoken("Sure.", CHECK_SPOKEN))
    assert engine.open_check is not None and engine.open_check.check_id == "t1c2k"
    beat = engine.on_learner("the hotel bars are the tallest, way above the camping ones")
    selected = assessed(engine, beat, "correct", ["t1c2k.1", "t1c2k.2"], [])
    assert "it is not taught to them" in selected.card
    finish_turn(engine, selected, spoken("You picked the tallest bars and compared them."))
    assert engine.states["t1"].chunk("t1c2").status == "passed"


def test_quiz_me_with_a_check_open_moves_nothing():
    engine = started()
    at_check(engine)
    assert not engine.steers("quiz") and engine.open_check.check_id == "t1c2k"


# -- a hand-over question the fidelity guard cut (the ask repair) ------------------------------


def test_a_check_whose_question_was_cut_opens_nothing_and_its_repair_restates_the_check():
    engine = started()
    _place, example = owner_turns(engine)
    # The guard cut the question: the turn was heard to its end with its teaching only.
    _result, following = engine.after_tutor(
        example, spoken("The chart is up there for you."), asked=False,
    )
    assert following is None and engine.open_check is None and engine.stage != "ask"
    assert engine.pending_question == "" and not engine.floor_open
    repair = engine.resume_question()
    assert repair is not None and repair.kind == "ask" and repair.waits
    assert repair.then is not None and repair.then.check["id"] == "t1c2k"
    card = repair.card
    assert card.startswith('TURN CARD — ASK (t1 "') and "CHECK t1c2k (apply)" in card
    assert "(1) Picks out one feature of the chart that stands out" in card
    assert "The red Hotel bar is the tallest in every country" in card  # the chart, known
    # Asked on its case before its teaching: the card carries none of the idea's material,
    # which the guard still holds the turn to.
    assert repair.then.purpose == "check_first" and "MATERIAL" not in card
    assert "Describe Image asks you" in engine.fidelity_inputs(repair).material
    assert "TEACH" not in card and not repair.board and not repair.media
    assert "The chart is up there for you" not in card
    inputs = engine.fidelity_inputs(repair)
    assert inputs.check_or_hint and inputs.document.startswith(engine.source.text()[:40])
    finish_turn(engine, repair, spoken(CHECK_QUESTION))
    assert engine.open_check is not None and engine.open_check.question == CHECK_QUESTION
    assert engine.states["t1"].check("t1c2k").question_as_heard == CHECK_QUESTION


def test_an_ask_beat_hands_the_open_question_over_for_the_guard():
    engine = started()
    at_check(engine)
    again = engine.resume_question()
    assert again is not None and again.kind == "ask" and again.then is None
    assert engine.fidelity_inputs(again).check_or_hint
    assert engine.fidelity_inputs(again).document == engine.document_text()


def test_the_recogniser_hint_reads_a_v3_plan_s_titles_and_board_notes():
    from tutor_agent.lesson.turn_taking import stt_context
    from tutor_agent.limits import SESSION

    plan, _source = fixture("describe-image")
    hint = stt_context(plan)
    assert hint.startswith(plan.title) and "Describe Image: the basics" in hint
    assert len(hint) <= int(SESSION["sarvam"]["sttPromptMaxChars"])
