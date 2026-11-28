"""Live session 99897a8e (5 Nov 2026, Describe Image on DeepSeek), replayed offline on its
own plan: ``fixtures/plans/describe-image-99897a8e-t1t3.v3.json`` is the plan the session taught,
cut to its first three targets. The learner's words and the assessor's readings are the
session's, as its decisions log has them, and the tutor's turns are spoken as the session
spoke them (its transcript ledger's turn numbers are named below). The plan's case checks
are marked as the document's try-first questions (``try_first``), so the replay opens each
on its case as the session did. Each test holds the structure a blocker that session found
broke; none reads the tutor's words for taste. A miss is met once and the lesson goes on,
so the session's later askings of t1k (ledger 7.0-10.1) are never reached.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tutor_agent.lesson.blueprint import BlueprintV3, ideas_ahead
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.prompts import HELD_BACK, PART_ONLY, RETRY_WHOLE
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import finish_turn

PLAN = (
    Path(__file__).resolve().parent / "fixtures" / "plans"
    / "describe-image-99897a8e-t1t3.v3.json"
)
GREETING = "Hi Asha, good to see you!"
OPENING = (
    "Imagine you're chatting with a friend about a chart from your work or studies — how "
    "do you usually feel about explaining it to them?"
)
#: The learner's words, by the ledger's turn.
SAID = {
    "2.0": "Honestly a bit nervous. I tend to just read out every number on it and lose the "
           "point halfway through.",
    "3.0": "I think the image stays on screen while you speak, so the learner is wrong there. "
           "And you have to describe it by going through all the labels and numbers one by one "
           "so you don't miss anything.",
    "4.0": "Because it is just reading labels one by one. It never picks out the main feature "
           "or shows how the parts relate to each other, so the listener gets a list instead "
           "of a picture of what the chart shows.",
    "6.0": "Sorry, I don't know. What would I even say to them?",
    "7.0": "Then show how those features relate, like which is highest and what the exception "
           "is, and organise it all into one short spoken description.",
    "9.0": "I'd tell them the task gives you an academic visual, like a graph, chart, table, "
           "map, diagram or photo, and it stays on screen the whole time you speak, so there's "
           "no need to rush through every label. Pick the main features, show how they relate, "
           "and organise them into a short description. Reading labels one by one just gives a "
           "list, not a picture.",
    "12.0": "Because a list of every label uses up the 40 seconds and never gives the main "
            "feature or how things compare, so the listener can't picture the chart.",
}
#: The tutor's turns as the session spoke them, by the ledger's turn.
SPOKEN = {
    "2.1": "That nervousness makes sense, and the pattern you describe is a real one: you "
           "start with the numbers, and the point of the picture slips away while you're still "
           "reading.  Today is about the opposite habit, choosing what matters and saying it in "
           "a clear order.  [[t1p1]] There's a short case up on the board for us to work with.  "
           "[[ask]] In that case, the learner thinks the image vanishes before they speak. What "
           "does Describe Image actually ask you to do with the visual, and what happens to the "
           "image while you talk?",
    "3.1": "[[t1c1b1]] Describe Image asks you to explain an academic visual, and that covers a "
           "graph, a chart, a table, a map, a diagram or a photograph.  [[t1c1b2]] You also had "
           "it that the image stays on screen while you speak, so you can keep looking at it as "
           "you describe it.  Going through every label and number one by one isn't what the "
           "task asks for; your job is to select the main features, show how they relate, and "
           "organise them into a short spoken description.  [[example: A learner plans to "
           "describe a chart by saying each label and its value in order, from left to right.]] "
           "There's a case for practice up on the board.  Why would that learner's plan of "
           "saying each label and its value in order give a poor description?",
    "4.1": "You named the thing that goes missing: with the labels read one by one, the "
           "listener gets a list instead of a picture of what the chart shows.  [[t1c2b1]] "
           "[[t1c2b1.1]] [[t1c2b1.2]] [[t1c2b1.3]] So your job in this task is to select the "
           "main features, to show how they relate, and to organise them into a short spoken "
           "description, rather than reading labels one by one.  [[t1c3b1]] [[t1c3b2]] "
           "[[t1c3b3]] Usually there are five or six questions, you get twenty-five seconds to "
           "study the image and forty seconds to speak, it counts towards your Speaking score "
           "only, and partial credit is given.  There's a fresh case for you up on the board.  "
           "Take that learner who wants to read every label one by one, and tell me what you "
           "would say to them instead.",
    "6.1": "You'd say that the labels can wait, because the examiner already knows them.  "
           "[[highlight: Select main features]] So the first thing you'd tell them is to pick "
           "out the main features of the chart, the few things that matter most.  Then you'd "
           "tell them to show how those features relate to each other, and finally to organise "
           "all of it into one short description.  Finish this half-built start for me: instead "
           "of reading every label one by one, you would say, first pick out the main features "
           "and then… [[supported]]",
    "7.1": "You brought the whole method together in your own words: show how the features "
           "relate, like which is highest and what the exception is, and organise it into one "
           "short spoken description.  [[note: Explain an academic visual: graph, chart, table, "
           "map, diagram, photograph · image stays on screen]] The part still to add is "
           "what the picture itself is, an academic visual, and the fact that it stays on "
           "screen while you speak.  [[answered]] Now, with that quiet nervousness you told me "
           "about at the start, tell me what you would actually say to the learner in the case "
           "on the board, and why that plan of reading every label one by one would let them "
           "down.",
    #: Ledger 9.1 was spoken over; 10.1 met the side question and asked the fresh asking.
    "10.1": "You don't leave the numbers out. The main features carry their figures, and the "
            "labels you leave behind are the ones that aren't part of those features. In the "
            "case on the board, that learner wants to read every label on the chart one by one "
            "so they don't miss anything. How would you say why that plan would still let them "
            "down?",
}


def plan() -> BlueprintV3:
    from tutor_agent.lesson.pedagogy.target import TRY_FIRST

    taught = BlueprintV3.model_validate(json.loads(PLAN.read_text(encoding="utf-8")))
    for target in taught.targets:
        for chunk in target.chunks:
            if chunk.check is not None and chunk.check.case is not None:
                object.__setattr__(chunk.check, TRY_FIRST, True)
    return taught


def reading(verdict: str, met: list[str], missing: list[str], *, reason: str = "",
            misconception: str = "", evidence: str = "", intent: str = "answer",
            credits: list[dict[str, str]] | None = None) -> str:
    """The assessor's reply as the session's decisions log has it."""
    return json.dumps({
        "verdict": verdict,
        "reason": reason or ("demonstrated" if verdict == "correct" else "missing"),
        "metCriteria": met, "missingCriteria": missing, "misconception": misconception,
        "intent": intent, "evidence": evidence, "navigationTarget": "", "learnerQuestion": "",
        "formSlip": "", "credits": credits or [],
    })


def spoken(engine: LessonEngine, beat: Beat, text: str, *, header: str = "TONE: warm") -> Any:
    return finish_turn(engine, beat, f"{header}\n{text}")


def opened(engine: LessonEngine | None = None) -> tuple[LessonEngine, Beat]:
    """The session to the end of its place turn (ledger 2.1): t1c1's case is up and its
    check is on the floor."""
    engine = engine if engine is not None else LessonEngine(plan(), learner_name="Asha")
    engine.open_with(OPENING, greeting=GREETING)
    beat = engine.on_learner(SAID["2.0"])
    beat = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    turn = spoken(engine, beat, SPOKEN["2.1"], header="INTENT: answer\nTONE: warm")
    assert turn.next_beat is None and engine.floor_open
    assert engine.pending_check == "t1c1k"
    return engine, beat


def first_try(engine: LessonEngine | None = None) -> tuple[LessonEngine, Beat]:
    """The session's reply to the first try at t1c1 (ledger 3.1), as the policy chose it:
    acknowledged, t1c1 taught from the answer, then t1c2's case and check."""
    engine, _place = opened(engine)
    beat = engine.on_learner(SAID["3.0"])
    beat = accept_assessment(engine, beat, reading(
        "incorrect", ["t1c1k.1"], ["t1c1k.2"], reason="misconception", misconception="t1m1",
        evidence="And you have to describe it by going through all the labels and numbers one "
                 "by one so you don't miss anything.",
    ))
    assert beat.decision is not None and beat.decision.action == "acknowledge"
    assert beat.taught is not None and beat.taught.chunk_id == "t1c1"
    assert beat.then is not None and beat.then.check_id == "t1c2k"
    return engine, beat


def target_check(engine: LessonEngine | None = None) -> tuple[LessonEngine, Beat]:
    """The session to the turn that asks t1's target check (ledger 4.1): t1c2's first try
    was met, t1c2 taught from it, t1c3 said in passing, and t1k asked on its case."""
    engine, beat = first_try(engine)
    spoken(engine, beat, SPOKEN["3.1"])
    assert engine.pending_check == "t1c2k"
    beat = engine.on_learner(SAID["4.0"])
    beat = accept_assessment(engine, beat, reading(
        "partial", ["t1c2k.1"], ["t1c2k.2"], evidence="It never picks out the main feature",
        credits=[{"criterion": "t1k.3", "kind": "shown", "quote": "It never picks out the "
                  "main feature or shows how the parts relate to each other"}],
    ))
    assert beat.then is not None and beat.then.check_id == "t1k"
    return engine, beat


def t1_met() -> tuple[LessonEngine, Beat]:
    """The session to t1k's first answer (ledger 6.0, "I don't know"): it is taught once and
    t1 ends shown; the turn that meets it is returned unspoken."""
    engine, beat = target_check()
    spoken(engine, beat, SPOKEN["4.1"])
    assert engine.pending_check == "t1k"
    beat = engine.on_learner(SAID["6.0"])
    beat = accept_assessment(engine, beat, reading(
        "incorrect", [], ["t1k.1", "t1k.2", "t1k.3"], reason="non_answer", intent="dont_know",
    ))
    assert beat.decision is not None and beat.decision.action == "correct"
    return engine, beat


# -- B3: a reply taught the next chunk ahead of its case (ledger 3.1) --------------------


def test_one_block_holds_two_chunks_ideas_and_the_later_ones_are_found() -> None:
    t1 = plan().target("t1")
    assert t1 is not None
    t1c1, t1c2, t1c3 = t1.chunks
    # Both of t1's checked chunks rest on P11 alone, and t1c1's check needs it, so its slice
    # keeps the whole block: t1c2's point is in it.
    assert t1c1.material.block_ids == t1c2.material.block_ids == ["P11"]
    assert t1c2.points[0].text.split(";")[0] in t1c1.material.text
    assert ideas_ahead(t1.chunks, "t1c1") == (t1c2,)
    # t1c3 rests on P5-P9, which t1c1's slice does not keep; nothing follows t1c3.
    assert ideas_ahead(t1.chunks, "t1c2") == ()
    assert ideas_ahead(t1.chunks, "t1c3") == ()


def test_the_reply_that_teaches_t1c1_holds_t1c2s_point_back() -> None:
    engine, beat = first_try()
    t1c2 = engine.targets[0].chunks[1]
    idea = " ".join(point.text for point in t1c2.points)
    assert beat.taught is not None and beat.taught.held == (idea,)
    card = beat.card
    assert HELD_BACK in card
    taught, _then = card.split("\nTHEN, ", 1)
    teach = taught.split("TEACH, from their answer", 1)[1]
    # t1c2's point is on the card under HELD BACK, which names the MATERIAL that holds it
    # too: never among the points the turn teaches.
    points, rest = teach.split("\nMATERIAL (nothing beyond it): ", 1)
    material, held = rest.split(HELD_BACK, 1)
    assert idea not in points
    assert idea in material
    assert held.splitlines()[1].strip() == idea


def test_a_chunk_the_learner_already_showed_is_not_held_back() -> None:
    engine, _place = opened()
    # Their words showed every criterion of t1c2's check: it is credited, never taught, so
    # nothing of it is held back from t1c1's teaching.
    from tutor_agent.lesson.pedagogy.assessment import Credit

    engine.credit((
        Credit("t1c2k.1", "select the main features", engine.learner_turn, "shown"),
        Credit("t1c2k.2", "a short spoken description", engine.learner_turn, "shown"),
    ), engine.learner_turn)
    assert engine._held_back(0, "t1c1") == ()


def test_a_check_asked_on_its_case_before_teaching_has_none_of_its_idea_on_its_card() -> None:
    # The place turn (ledger 2.1) opens t1c1 on its case: its card carries the case and what
    # the check verifies, never t1c1's material, which holds its idea (and t1c2's).
    engine = LessonEngine(plan(), learner_name="Asha")
    engine.open_with(OPENING, greeting=GREETING)
    beat = engine.on_learner(SAID["2.0"])
    beat = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    t1c1 = engine.targets[0].chunks[0]
    assert beat.then is not None and beat.then.purpose == "check_first"
    assert beat.then.material == t1c1.material.text
    assert "MATERIAL (nothing beyond it)" not in beat.card
    assert t1c1.material.text not in beat.card
    assert "THE CASE" in beat.card and "CHECK t1c1k" in beat.card
    # The fidelity guard still holds the turn to the material.
    assert t1c1.material.text in engine.fidelity_inputs(beat).material


# -- the target check stalled for five answers (ledger 6-14) ---------------------------------


def test_i_dont_know_on_the_target_check_is_taught_once_and_the_lesson_goes_on() -> None:
    # Ledger 6.0: "Sorry, I don't know." The session met it with a half-built start and
    # asked t1k four more times; it is taught once now, t1 ends shown, and the lesson goes on
    # in the same turn to t3c1's case. t1k is never asked again in a row.
    engine, beat = t1_met()
    assert beat.decision is not None and beat.decision.result == "shown"
    assert "They did not know it, which is fine" in beat.card
    assert "half-built" not in beat.card.split("THEN, ", 1)[0]
    then = beat.then
    assert then is not None and then.check_id == "t3c1k"
    assert "CHECK t1k" not in beat.card and RETRY_WHOLE not in beat.card
    spoken(engine, beat, "Here is what you'd tell them. [[answered]] There's a case up on the "
                         "board. What is it about, what type is it, what is measured and in "
                         "what unit, and is there a time period?")
    state = engine.states["t1"]
    assert state.done and state.status == "shown" and state.flagged("retrieve")
    assert state.check("t1k").asked == 1


def test_a_partial_answer_to_the_target_check_is_completed_once_and_never_asked_again() -> None:
    engine, beat = target_check()
    spoken(engine, beat, SPOKEN["4.1"])
    # Off the session's path: a first answer to t1k that meets one criterion of three.
    beat = engine.on_learner(SAID["7.0"])
    beat = accept_assessment(engine, beat, reading(
        "partial", ["t1k.3"], ["t1k.1", "t1k.2"], evidence="show how those features relate",
    ))
    assert beat.decision is not None and beat.decision.action == "complete"
    assert "and also" in beat.card and "never put the question again" in beat.card
    missing = beat.card.split("MISSING: ", 1)[1].splitlines()[0]
    assert "academic visual" in missing and "stays on screen" in missing
    # Completed for them: assisted, and the lesson goes on; t1k is not asked again.
    assert beat.decision.result == "assisted" and not beat.decision.praise_allowed
    assert beat.then is not None and beat.then.check_id != "t1k"


def test_the_reply_that_goes_on_to_t3c2s_case_does_not_hand_over_its_tense_rule() -> None:
    # Live (beat 22): t3c1k right with no help, and t3c2 opened on its case in the same
    # turn with its tense rule as MATERIAL beside "explain nothing of the idea first"; the
    # tutor taught the rule before the learner tried it. That reply is driven here.
    engine, beat = t1_met()
    assert beat.then is not None and beat.then.check_id == "t3c1k"
    spoken(engine, beat, "Right. There's a case up on the board. What is it about, what type "
                         "is it, what is measured and in what unit, and is there a time "
                         "period?")
    beat = engine.on_learner("It's about household spending on transport, a line graph, "
                             "pounds per week, and there's a time period.")
    beat = accept_assessment(engine, beat, reading(
        "correct", ["t3c1k.1", "t3c1k.2", "t3c1k.3", "t3c1k.4"], [], evidence="a line graph",
    ))
    then = beat.then
    t3c2 = engine.targets[2].chunks[1]
    assert then is not None and then.check_id == "t3c2k" and then.purpose == "check_first"
    after = beat.card.split("\nTHEN, ", 1)[1]
    assert "MATERIAL" not in after and t3c2.material.text not in beat.card
    assert "completed dates" not in after
    assert "explain nothing of the idea first" in after
    assert t3c2.material.text in engine.fidelity_inputs(beat).material


# -- questions asked as instructions were never written (ledger 4.1, 7.1, 18.1) ------------


def test_a_check_asked_as_an_instruction_is_written_as_heard() -> None:
    # Ledger 4.1 handed t1k over as an instruction, with no question mark and no mark of
    # the model's: the check opens on that sentence, and the board writes it as heard.
    engine, beat = target_check()
    turn = spoken(engine, beat, SPOKEN["4.1"])
    asked = ("Take that learner who wants to read every label one by one, and tell me what "
             "you would say to them instead.")
    assert engine.pending_check == "t1k" and engine.pending_question == asked
    assert [item.text for item in turn.reveals if item.text.startswith("Question:")] == [
        f"Question: {asked}"]
    assert engine.question_line(asked) == f"Question: {asked}"


def test_handover_marking_finds_an_instruction_only_for_a_live_check_with_no_question() -> None:
    from tutor_agent.lesson.turns import handover_marked

    said = "That is the idea. Tell me what you would say to them. [[supported]]"
    marked, asked = handover_marked(said, instruction=True)
    assert asked == "Tell me what you would say to them."
    assert "[[ask]] Tell me what you would say to them." in marked
    # Not a live check's hand-over (the document's instruction is its card's to mark).
    assert handover_marked(said) == (said, "")
    # A question asked earlier in the turn is the one handed over, never the instruction.
    assert handover_marked("Tell me more.", before="Why does it matter? ",
                           instruction=True) == ("Tell me more.", "")


def test_the_live_stream_holds_an_instruction_handover_to_the_end_and_marks_it() -> None:
    from support import _stream, _tone_live

    live = _tone_live([], plan())
    _engine, beat = target_check(live.engine)
    live.current = beat
    out = _stream(live, [
        "TONE: warm\n", "So the job is to choose and relate. ",
        "Take that learner who wants to read every label one by one, and tell me what you ",
        "would say to them instead.", "\n",
    ])
    assert "[[ask]] Take that learner who wants to read every label" in out


# -- a run said in passing grew to 123 words (ledger 14.1) -------------------------------------


def test_the_run_said_in_passing_is_given_its_notes_not_its_points_to_elaborate() -> None:
    # Ledger 14.1: t1k closed, then t2's three brief chunks led into t3c1's case in the same
    # turn; each point was on the card whole, with t2's material, and the run was said as
    # three sentences of about forty words. t1k closes at its first answer now (6.0), in
    # that turn.
    engine, beat = t1_met()
    then = beat.then
    t2 = engine.targets[1]
    assert then is not None and then.check_id == "t3c1k"
    assert [part.chunk_id for part in then.briefs] == ["t2c1", "t2c2", "t2c3"]
    run = beat.card.split("IN PASSING FIRST", 1)[1].split("THE CASE", 1)[0]
    for chunk in t2.chunks:
        for point in chunk.points:
            # Every point here has its note: the note goes up whole and is listed, never
            # the point's words for the tutor to say out.
            assert point.board and point.text not in beat.card
            for item in point.board:
                assert f"[[{item.id}]]" in run
        assert chunk.material.text not in beat.card
    assert "What is listed below is all that sentence needs" in run
    # The fidelity guard still holds the turn to what the document says.
    inputs = engine.fidelity_inputs(beat).material
    assert all(chunk.material.text in inputs for chunk in t2.chunks)


# -- an overstated acknowledgement on a partial answer (ledger 7.1) ---------------------------


def test_a_partial_answer_is_named_as_the_part_it_is() -> None:
    # Ledger 7.1: a partial answer, the completion of the half-built start, was met with
    # "You brought the whole method together in your own words" (praise not allowed). A
    # partial answer is completed now, and the part they got is named as the part it is.
    engine, beat = target_check()
    spoken(engine, beat, SPOKEN["4.1"])
    beat = engine.on_learner(SAID["7.0"])
    beat = accept_assessment(engine, beat, reading(
        "partial", ["t1k.3"], ["t1k.1", "t1k.2"], evidence="Then show how those features relate",
    ))
    assert beat.decision is not None and beat.decision.action == "complete"
    assert not beat.decision.praise_allowed
    assert PART_ONLY in beat.card and "in their own words" not in beat.card
