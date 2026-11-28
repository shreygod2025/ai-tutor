"""Live session e09b1075 (5 Nov 2026, Describe Image, the redesign build cba9f62), replayed
offline on its own plan: ``fixtures/plans/describe-image-e09b1075-t1t3.v3.json`` is the plan
the session taught, cut to the three targets around the turns below. The learner's words and
the assessor's verdicts are the session's, and the tutor's turns are spoken as the session
spoke them, through the live stream and its fidelity guard (the transcript ledger's turn
numbers are named below). Each test holds the structure a defect that session found broke;
none reads the tutor's words for taste.

- A check's case lost, and no question for 103 seconds (ledger 8.1, 9.0, 10.1). Turn 8.1 led
  to t2c2k's case, one made for the lesson, and read it aloud in quotation marks, word for
  word the plan's own. The guard read the quote as invented, since the texts a quote may
  come from held only the document's instances, and cut the sentence, the case's token and
  the question with it. The ask repair (9.0) quoted the case again with a comma for its
  ellipsis and was cut again; the floor stayed closed, with no question and no listening
  line. Turn 10.1 said the case and never drew it: the engine counted it shown once the
  turn that cut its question was heard. A case's words are the plan's to quote, whatever
  their punctuation (the case is the document's own words now; see below); a turn whose
  question was cut puts its case up all the same;
  a case counts as shown once it is drawn; and a repair whose own question is cut opens the
  floor on its check.
- A wrong answer credited (4.0): "read out the rainfall for each month instead" is the label
  reading t1m1 names, and it was credited t1c1k.2. The assessor's card held the case, both
  criteria, the material ("not to read labels one by one") and t1m1 among the misconceptions
  it may name: the credit was the model's own reading of a right card.

Nothing in a plan is made for the lesson now: the fixture holds the document's own words
where the session's plan held a case or an example made for it, on the same ids, and a
turn below that read a made case aloud reads the document's in its place.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from support import BRAIN, InkPublisher, _lines, judgment
from tutor_agent.continuous_board import ContinuousBoard
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.live import LiveLesson
from tutor_agent.lesson.response import accept_assessment, assessment_request
from tutor_agent.lesson.turns import finish_turn, turn_guard

PLAN = (
    Path(__file__).resolve().parent / "fixtures" / "plans"
    / "describe-image-e09b1075-t1t3.v3.json"
)
GREETING = (
    "Hi Asha, lovely to see you! In this lesson we're looking at Describe Image — you'll look "
    "at a graph, chart, map, diagram or photo, and then say out loud what it shows in your "
    "own words."
)
#: The learner's words, by the ledger's turn.
SAID = {
    "2.0": (
        "A bit nervous, honestly. When I look at a chart I start reading out every number and "
        "I lose the main point halfway."
    ),
    "4.0": (
        "They're only naming the axes, which doesn't say anything about the rainfall. I think "
        "they should read out the rainfall for each month instead, January, February and so "
        "on."
    ),
    "6.0": (
        "You get an academic image, like a graph, chart, table, map, diagram or photo, and you "
        "describe out loud what it shows. There are usually five or six questions, with 25 "
        "seconds to study the image and 40 seconds to speak, and only your speaking is scored, "
        "with partial credit. You're scored on Content from 0 to 6, Pronunciation from 0 to 5 "
        "and Oral fluency from 0 to 5. If you memorise a response or say something irrelevant, "
        "Content is zero, and then the other two scores aren't given at all."
    ),
    "8.0": "Hmm, I don't know. They both seem to describe the chart to me.",
    "10.0": "Sorry, I don't see a new one on the board. Which one should I look at?",
}
#: The tutor's turns as the session spoke them, by the ledger's turn.
SPOKEN = {
    "2.1": (
        "That's a very honest thing to say, and it tells me a lot: you're watching the numbers "
        "instead of the picture, and by the time you reach the middle you've lost your thread.  "
        "I want to start by getting clear on what this task actually asks you to do and how it "
        "is scored, so you know exactly what to aim for.  In this task you explain an academic "
        "visual, and the visual can be a graph, a chart, a table, a map, a diagram or a "
        "photograph.  [[t1c1]] There are several kinds of visual, and each one carries its "
        "information in a different shape, so you describe each a little differently.  [[t1c2]] "
        "You get between five and six questions in this task.  [[t1c3]] Marks are awarded for "
        "a full and accurate description of what the image shows.  [[t1c4]] There is also a "
        "zero-content rule, which means you get nothing for a response that has no image "
        "content in it at all.  [[t1c1kc]] Here's a case I've put up for practice, not one "
        "from the exam.  An imaginary learner says this about a line graph of rainfall: the "
        "vertical axis is called Rainfall, and the horizontal axis has the months January to "
        "December.  What is that learner doing here, and what should they be doing instead?"
    ),
    "4.1": (
        "You saw that naming the axes, as you put it, says nothing about the rainfall, and you "
        "went for the rainfall itself instead.  [[t1c2b1]] [[t1c2b2]] [[t1c2b3]] [[t1c3b1]] "
        "[[t1c3b2]] [[t1c3b3]] [[t1c3b4]] [[t1c4b1]] [[t1c4b2]] The image stays on screen while "
        "you speak, and you get five or six questions, each with twenty-five seconds to study "
        "the image and forty seconds to speak, and only your speaking is scored, with partial "
        "credit available.  [[t1kc]] There's a question up there from an imaginary friend, made "
        "for practice: your friend asks what Describe Image is and how it is scored.  [[ask]] "
        "Tell your friend what the task asks you to do, the key facts about the questions and "
        "the timing, the three things you are scored on, and what happens to your score when "
        "you memorise a response or say something irrelevant."
    ),
    "6.1": (
        "You gave the key facts, the three criteria by name, Content, Pronunciation and Oral "
        "fluency, and what happens when a response is memorised or irrelevant.  Now that you "
        "know what's scored, let's look at what a top-scoring response actually sounds like "
        "and what goes into it.  [[t2c1kc]] Two imaginary descriptions of the same chart are on "
        "the board now. They're made up for practice, not taken from the exam.  [[ask]] Which "
        "of the two gives a complete picture of the chart, A or B, and what makes you choose "
        "that one?"
    ),
    "8.1": (
        "Both of them describing the chart is what you saw, and this is your first go at a new "
        "idea, so let's take it slowly from what you noticed.  [[t2c1b1]] A strong response "
        "describes the image fully and accurately, so that whoever is listening can build a "
        "complete mental picture of it in their head.  [[t2c1b2]] It doesn't just list the "
        "features one after another; it expands on the important relationships between them.  "
        "[[t2c1b3]] And the language is varied and precise, rather than one sentence shape "
        "repeated again and again.  [[t2c1x1]] There's a made-up example up there of a "
        "description of hotel bars across four regions.  [[highlight: the hotel bar is tallest "
        "in every region]] This part gives the listener the pattern.  [[highlight: caravan is "
        "lowest in England but second tallest in Northern Ireland]] And this part gives the "
        "exception, so the two together let the listener see how the bars relate instead of "
        "hearing them counted off one by one.  Now here's another one to try.  [[t2c2kc]] "
        "Here's a line from the lesson: \"hotels were the most popular choice, in all four "
        "regions.\"  How should those words be said so they sound natural, and why?"
    ),
    "9.0": (
        "You've done your first pass at this, so let's look at the line up on the board "
        "again.  The lesson's line is \"hotels were the most popular choice, in all four "
        "regions.\"  How would you say it so it sounds natural, and why?"
    ),
}
#: Words the plan never gave t2c2k's case, for a turn whose quote the guard must still cut.
PLANS_WORDS = "the most popular choice"
INVENTED = "the top pick"
#: What 8.1 said before the sentence the guard cut: what the learner heard of it.
HEARD_8_1 = SPOKEN["8.1"][: SPOKEN["8.1"].index("[[t2c2kc]]")]


def plan() -> BlueprintV3:
    """The session's plan, its case checks marked as the document's try-first questions
    (``try_first``), so the replay opens each on its case as the session did."""
    from tutor_agent.lesson.pedagogy.target import TRY_FIRST

    taught = BlueprintV3.model_validate(json.loads(PLAN.read_text(encoding="utf-8")))
    for target in taught.targets:
        for chunk in target.chunks:
            if chunk.check is not None and chunk.check.case is not None:
                object.__setattr__(chunk.check, TRY_FIRST, True)
    return taught


def _live() -> tuple[LiveLesson, InkPublisher]:
    publisher = InkPublisher()
    state = SimpleNamespace(
        speak_in=lambda locale: None, paused=False, document=ContinuousBoard(publisher),
        lifecycle=SimpleNamespace(current_step=None), plan=SimpleNamespace(units=[]),
    )

    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    live = LiveLesson(
        plan(), state=state, learner_name="Asha", session_seconds=None, start_reply=nothing,
        schedule=lambda coro: coro.close(), session_id="test", on_complete=nothing, known=[],
    )
    return live, publisher


def _to_8_1(engine: LessonEngine) -> Beat:
    """The session replayed in the engine up to t2c1k's response (ledger 8.1), not yet
    spoken: every turn before it heard as spoken, every answer assessed as it was."""
    engine.open_with(engine.blueprint.opening_question, greeting=GREETING)
    beat = engine.on_learner(SAID["2.0"])
    beat = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    turn = finish_turn(engine, beat, f"INTENT: answer\nTONE: warm\n{SPOKEN['2.1']}")
    for learner, tutor in (("4.0", "4.1"), ("6.0", "6.1")):
        assert turn.next_beat is None and engine.floor_open
        beat = engine.on_learner(SAID[learner])
        beat = accept_assessment(engine, beat, judgment(engine, beat, "correct"))
        turn = finish_turn(engine, beat, f"INTENT: answer\nTONE: warm\n{SPOKEN[tutor]}")
    assert engine.pending_check == "t2c1k"
    beat = engine.on_learner(SAID["8.0"])
    beat = accept_assessment(engine, beat, judgment(
        engine, beat, "incorrect", intent="dont_know", reason="non_answer",
    ))
    assert beat.then is not None and beat.then.check_id == "t2c2k"
    assert [item.id for item in beat.cases] == ["t2c2kc"]
    return beat


async def _chunks(text: str) -> AsyncIterator[str]:
    yield text


async def _spoken(live: LiveLesson, beat: Beat, text: str) -> str:
    """``beat`` spoken in ``text``'s words through the live stream and its guard: every token
    the voice carries is drawn as it is heard, and the turn ends heard to its end. Returns
    what the voice said, its tokens still in it."""
    live.current = beat
    await live.prepare_turn(beat)
    said = "".join([part async for part in live.stream(_chunks(text), labelled=False)])
    for token in re.findall(r"\[\[(.+?)\]\]", said):
        await live.board_token(token)
    await live.tutor_final(said, interrupted=False, owner=beat)
    return said


def _texts(publisher: InkPublisher) -> list[str]:
    return [c["text"] for _at, batch in publisher.boards for c in batch if c.get("op") == "text"]


def _case_drawn(publisher: InkPublisher, case: str) -> int:
    """How many times the case's words are on the board: its lines, read in order."""
    return " ".join(" ".join(_texts(publisher)).split()).count(" ".join(case.split()))


def test_8_1s_case_read_aloud_word_for_word_is_the_plans_and_goes_up_above_its_question(
    caplog,
) -> None:
    caplog.set_level(logging.INFO, logger=BRAIN)
    live, publisher = _live()
    beat = _to_8_1(live.engine)
    case = beat.cases[0].text
    said = asyncio.run(_spoken(live, beat, SPOKEN["8.1"]))
    assert _lines(caplog, "fidelity_cut") == [] and _lines(caplog, "handover_cut") == []
    assert "hotels were the most popular choice, in all four regions" in said
    assert "How should those words be said so they sound natural, and why?" in said
    # The case is up, right above the question on it, and the floor is the learner's on it.
    lines = _texts(publisher)
    question = next(n for n, line in enumerate(lines) if line.startswith("Question:"))
    assert _case_drawn(publisher, case) == 1
    assert " ".join(case.split()[:4]) in " ".join(lines[:question])
    assert live.engine.floor_open and live.engine.pending_check == "t2c2k"


def test_the_repairs_quote_of_the_case_in_its_own_punctuation_is_the_plans() -> None:
    """9.0 put the case's words with a comma where the plan has an ellipsis: still the
    plan's words. A quote in words the plan never gave the case is cut as before."""
    live, _publisher = _live()
    beat = _to_8_1(live.engine)
    guard, error = turn_guard(live.engine, beat)
    assert error is None
    sentence = SPOKEN["9.0"][SPOKEN["9.0"].index("The lesson's line") :]
    assert not guard.judge(sentence, asks=True, last=True).cut
    invented = guard.judge(sentence.replace(PLANS_WORDS, INVENTED), asks=True, last=True)
    assert invented.cut and invented.finding.kind == "quote"


def test_a_case_whose_sentence_the_guard_cuts_still_goes_up_and_the_repair_opens_the_floor(
    caplog,
) -> None:
    """8.1 and 9.0 as the session spoke them, each quote in words the plan never gave the
    case, so the guard cuts both as it cut them live: the case goes up at 8.1's end, the
    repair asks on a case in view, and the repair whose own question is cut leaves the floor
    open on t2c2k, the listening line due on a quiet floor and the learner's next words read
    against the check."""
    caplog.set_level(logging.INFO, logger=BRAIN)
    live, publisher = _live()
    engine = live.engine
    beat = _to_8_1(engine)
    case = beat.cases[0].text

    async def run() -> Beat:
        live.started = True
        said = await _spoken(live, beat, SPOKEN["8.1"].replace(PLANS_WORDS, INVENTED))
        assert "top pick" not in said
        assert _case_drawn(publisher, case) and not engine.floor_open
        repair = live.current
        assert repair is not beat and repair.then is not None
        assert repair.then.check_id == "t2c2k"
        await _spoken(live, repair, SPOKEN["9.0"].replace(PLANS_WORDS, INVENTED))
        return repair

    repair = asyncio.run(run())
    (owed,) = _lines(caplog, "case_owed")
    assert owed["case"] == "t2c2kc" and owed["why"] == "turn end" and owed["turn"] == "8"
    assert "The case, already on the board" in repair.card
    assert _case_drawn(publisher, case) == 1
    repairs = _lines(caplog, "ask_repair")
    assert [r.get("repair") for r in repairs] == ["check", None]
    assert repairs[-1]["floor_open"] == "yes" and repairs[-1]["check"] == "t2c2k"
    assert engine.floor_open and engine.open_check is not None
    assert engine.open_check.check_id == "t2c2k" and engine.open_check.question == ""
    assert live._presence_due()
    answer = engine.on_learner(SAID["10.0"])
    assert answer.kind == "grade" and answer.question_id == "t2c2k"


def test_a_cut_question_never_counts_its_case_as_shown_until_it_is_drawn() -> None:
    """8.1 heard with its question cut and nothing drawn (the engine alone, as a lab turn
    is): the case is not on the board, so the turn that next puts t2c2k offers it for its
    token, and it goes up before the question on it (``LiveLesson._put_owed_cases``), never
    said to be up already (10.1: "it is up on the board now", and nothing went up)."""
    engine = LessonEngine(plan())
    beat = _to_8_1(engine)
    turn = finish_turn(engine, beat, f"INTENT: answer\nTONE: warm\n{HEARD_8_1}", asked=False)
    assert turn.next_beat is None and not engine.floor_open
    repair = engine.resume_question()
    assert repair is not None and repair.then is not None and repair.then.check_id == "t2c2k"
    assert [item.id for item in repair.cases] == ["t2c2kc"]
    assert "begin that sentence with [[t2c2kc]]" in repair.card
    assert "already on the board" not in repair.card


def test_the_assessor_read_4_0_against_the_case_its_criteria_and_t1s_misconceptions() -> None:
    engine = LessonEngine(plan())
    engine.open_with(engine.blueprint.opening_question, greeting=GREETING)
    beat = engine.on_learner(SAID["2.0"])
    beat = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    finish_turn(engine, beat, f"INTENT: answer\nTONE: warm\n{SPOKEN['2.1']}")
    assert engine.pending_check == "t1c1k"
    card = assessment_request(engine, engine.on_learner(SAID["4.0"]))
    assert card is not None
    data = json.loads(card[card.index("DATA: ") + len("DATA: ") :])
    assert data["learnerAnswer"] == SAID["4.0"]
    assert [c["id"] for c in data["criteria"]] == ["t1c1k.1", "t1c1k.2"]
    assert "select the main features and show how they relate" in data["criteria"][1]["says"]
    assert "not to read labels one by one" in data["material"]
    t1c1k = plan().targets[0].chunks[0].check
    assert t1c1k is not None and t1c1k.case is not None
    assert t1c1k.case.text in data["instance"]
    assert {"id": "t1m1", "wrongIdea": (
        "Reading out every label and axis value is what gets Content marks."
    )} in data["knownMisconceptions"]
