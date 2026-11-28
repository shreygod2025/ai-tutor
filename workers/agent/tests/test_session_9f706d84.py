"""Live session 9f706d84 (5 Nov 2026, Describe Image, the redesign build f6a83a3), replayed
offline on its own plan: ``fixtures/plans/describe-image-9f706d84-t1t4.v3.json`` is the plan
the session taught, cut to the four targets it reached, and the engine reads the document the
plan was compiled from (``fixtures/documents/PTE_Describe_Image_Lesson_2026.json``, its
blocks), as the session did. The learner's words and the assessor's verdicts are the
session's, and the tutor's turns are spoken as the session spoke them (the transcript
ledger's turn numbers are named below). Each test holds the structure a defect that session
found broke; none reads the tutor's words for taste.
Nothing in a plan is made for the lesson now: the fixture holds the document's own words
where the session's plan held a case or an example made for it, on the same ids, and a
turn below that read a made case aloud reads the document's in its place.

- A wrong number let through (ledger 11.1): "five to six seconds of silence after you start
  stops the recording", where the document says more than three seconds. The document binds
  5–6 to questions; the learner had said "five or six of them" of the questions (6.0), and
  the guard let any number the learner said through with any unit. A number the learner said
  is now theirs with the unit they said it with, and one they said with none takes no unit
  the document binds that number otherwise.
- The question line repeated the case (ledger 2.1, 4.1; screenshots 01, 02). Both turns
  wrote ``[[ask]]`` and then read the made case aloud before the question: the question
  line, cut from the mark to the first question mark, held the case again under the case
  itself, and 2.1's check opened on "What is the other one doing wrong?" alone, its last
  question sentence, with "Which learner is doing what Describe Image asks for, and why?"
  lost. The asking is now cut from the mark past the case read aloud (the case's own
  words, sentence by sentence) to its last question sentence, on the board and in what the
  check heard alike.
- Praise-like words with praise off (ledger 13.1, 4.1). 13.1 met a misconception, a first
  try that met nothing, with "That's a careful instinct": the labelling rule and the card
  named a habit or a way of answering, never an instinct, among what is never commended.
  4.1 met a first try the assessor credited with a reason the learner never gave ("because
  it sounds more like a proper sentence") with "you gave the reason for it", in the
  criterion's words: the card asked for what their answer did "as MET has it".
- A document picture up long before it was pointed to (ledger 17.1). M1, t4c1's example,
  went up as the turn began, with the step's media, and the tutor pointed to it 43
  seconds later, after four notes; the card said it was "up on the board now". A picture
  the turn talks through is now offered for its token, as an example in words is, and goes
  up with the sentence that points to it; one the turn never points to is not drawn.
- "There's a second case on the board" (ledger 15.1), said of t4's first case, the fifth
  case of the lesson: the card told the tutor to point to a case in a few words, and said
  nothing of counting the cases before it.
- The pointing sentence and the question in one sentence (ledger 8.1): "[[t3c2kc]] There's
  a case made for practice waiting on the board, so look at it and tell me which tense
  you would use for this image, and why." The check heard, the question line and the
  notes' Quick check all held the pointing words; the card asked for the case's token at
  the start of the sentence that points to it, right before the question, and never for
  the question in a sentence of its own.

The session's sixty-minute stop held a plan of twelve targets, short of time, so no target
was asked again between t3 and t4; the plan cut to four is not short, so its replay asks
for none either (``retrieval_per_target`` 0).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import documents
from support import BRAIN, InkPublisher, _lines, judgment
from tutor_agent.continuous_board import ContinuousBoard
from tutor_agent.expression import expression_text
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.live import LiveLesson
from tutor_agent.lesson.pedagogy.session import SessionPolicy
from tutor_agent.lesson.prompts import (
    CASE_IS_THEIRS,
    EXPRESSION_RULE,
    FIRST_TRY_TAUGHT,
    FIRST_TRY_UNMET,
)
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import finish_turn, guard_speech, turn_guard

PLAN = (
    Path(__file__).resolve().parent / "fixtures" / "plans"
    / "describe-image-9f706d84-t1t4.v3.json"
)
DOCUMENT = "PTE_Describe_Image_Lesson_2026"
#: The learner's words and the tutor's turns, by the ledger's turn.
SAID = {
    "2.0": (
        "Somewhere in between, I guess. With charts I tend to panic and just start reading "
        "numbers off it, and then I run out of time."
    ),
    "4.0": (
        "Learner B, I think, because it sounds more like a proper sentence. I'm not sure A "
        "is doing anything wrong though, it's all accurate."
    ),
    "6.0": (
        "You get an academic image, like a graph, chart, table, map, diagram or photo, and "
        "it stays on screen the whole time you speak. Your job isn't to read the labels "
        "one by one, it's to pick out the main features and show how they relate. There "
        "are usually five or six of them, you get 25 seconds to study the image and 40 "
        "seconds to speak, it only counts for speaking, and it's marked with partial "
        "credit."
    ),
    "8.0": (
        "Sorry, I don't know. There's a lot written there and I'm not sure which part "
        "answers which question."
    ),
    "10.0": (
        "Past tense, because the graph covers 2007 to 2015, and those are completed dates."
    ),
    "11.0": (
        "Sorry to cut in, if I finish my answer at around 30 seconds instead of 40, do I "
        "lose marks?"
    ),
    "13.0": (
        "I'd use the preparation time to read every label on it, including every printed "
        "value above the bars, so I don't miss anything when I start speaking. None of it "
        "can be left unread really."
    ),
    "15.0": (
        "It's about how bottled water is produced. It's a process, so it shows stages from "
        "the spring to the sealed bottle rather than measuring a quantity, so there's no "
        "unit. There are no dates, so no time period, and that means I'd speak in the "
        "present tense."
    ),
    "17.0": (
        "The main feature is City A rising to a big peak in July and then falling again. "
        "My key points would be City A's July peak and that City C peaks lower in July."
    ),
}
SPOKEN = {
    "1.0": (
        "Hi Asha, welcome! Our lesson today is Describe Image — you look at a graph, "
        "chart, map, diagram or photograph and say out loud what it shows. We'll ease into "
        "it together. How do you feel about describing a picture out loud in English right "
        "now — pretty comfortable, a little unsure, or somewhere in between?"
    ),
    "2.1": (
        "That's an honest answer, and it makes sense: the numbers are right there in front "
        "of you, so panic pulls the eye straight to them, and then the clock is against "
        "you.  Reading numbers off isn't a silly thing to do, and it's a very fixable "
        "habit.  The quick fix is knowing what Describe Image actually asks for. So before "
        "any planning, here's a small case to look at on the board.  [[t1c1kc]] This is a "
        "line from the lesson.  [[ask]] The image gives a lot of interesting information "
        "about various aspects. Is that line doing what Describe Image asks for, and why? "
        "What is it doing wrong?"
    ),
    "4.1": (
        "You picked the right learner, and you gave the reason for it: B says what the "
        "[[highlight: most popular choice]] was and how the others compare, and that is "
        "exactly what this task counts.  [[t1c1b1]] Describe Image is a speaking task, and "
        "what you explain in it is an academic visual — a graph, a chart, a table, a map, "
        "a diagram or a photograph.  [[t1c1b2]] The image stays on screen the whole time "
        "you speak, so nothing has to be carried in your head from memory.  [[t1c1b3]] "
        "[[t1c1b3.1]] [[t1c1b3.2]] [[t1c1b3.3]] [[t1c1b3.4]] Your job is to select the "
        "main features, show how they relate and organise them into a short spoken "
        "description, and reading the labels one by one is the thing to move away from.  "
        "You weren't wrong that everything in A is accurate, and that is the trap: "
        "accurate is not the same as useful to a listener, so listing every label uses "
        "your seconds without showing the pattern.  [[t1c1x1]] Here's an example to show "
        "the difference, up on the board.  With the holiday accommodation chart, you would "
        "not say every bar label in turn; you would say [[highlight: which choice was most "
        "popular]] and how the others compared.  [[t1c2b1]] [[t1c2b2]] [[t1c2b3]] In the "
        "real thing you get usually five to six questions, twenty-five seconds to study "
        "the image and forty seconds to speak, it scores for speaking only, and you get "
        "partial credit.  [[t1kc]] There's a line from the lesson on the board for you "
        "now.  [[ask]] hotels were the most popular choice / in all four regions. Tell me "
        "what you actually do in Describe Image to say a line like that, and the conditions "
        "you sit it under."
    ),
    "6.1": (
        "You gave the whole picture there: the image staying on screen, picking out the "
        "main features instead of reading labels one by one, and every condition too — the "
        "five or six questions, the twenty-five seconds to study, the forty seconds to "
        "speak, speaking score only, partial credit.  [[t2c1b1]] [[t2c1b2]] [[t2c1b3]] "
        "[[t2c1b4]] [[t2c2b1]] [[t2c2b2]] [[t2c3b1]] [[t2c3b2]] Content carries the most "
        "marks, out of six, while pronunciation and fluency are each out of five, and if "
        "content is zero the other two are not scored at all, so there is everything to "
        "gain from saying something relevant about the image.  With the scoring in mind, "
        "we start the method where the clock starts, in the first few seconds, when you "
        "read the title and the labels and decide the tense of your first sentence.  "
        "[[t3c1kc]] There's a short case on the board, one I've made up for practice, so "
        "have a look at it.  [[ask]] From that case, tell me what the image is about, what "
        "is being measured and in what unit, and whether there is a time period shown."
    ),
    "8.1": (
        "That's an honest answer, and it's a normal first try at something new: nothing "
        "here has been taught to you yet, so not knowing which part answers which question "
        "is fair.  [[t3c1b1]] You don't read the image to understand every word on it; you "
        "read it to settle three things only, and that takes about five seconds.  "
        "[[t3c1b2]] In that short read, you look at five things, and they all sit around "
        "the image rather than inside it.  [[t3c1b2.1]] You start with the title, because "
        "it tells you what the whole image is about.  [[t3c1b2.2]] The axis labels tell "
        "you what each side of the image is measuring.  [[t3c1b2.3]] The units tell you "
        "the size of the numbers, whether they are in thousands or in percentages.  "
        "[[t3c1b2.4]] The legend, when there is one, tells you what each colour or line "
        "stands for.  [[t3c1b2.5]] And the time period tells you which years, or whether "
        "any time is shown at all.  [[t3c1b3]] Those five things are there for just three "
        "questions, and each question takes its answer from a place you have now looked "
        "at.  [[t3c1b3.1]] \"What is this about?\" comes mostly from the title.  "
        "[[t3c1b3.2]] \"What is measured, and in what unit?\" comes from the axis labels "
        "and the units.  [[t3c1b3.3]] \"Is there a time period?\" comes from the dates you "
        "saw.  So the writing on the image stops being a crowd of words and becomes an "
        "answer to each question in turn.  [[t3c2kc]] There's a case made for practice "
        "waiting on the board, so look at it and tell me which tense you would use for "
        "this image, and why."
    ),
    "11.1": (
        "You took the tense straight from the dates you saw, and you gave the reason with "
        "them: the graph covers two thousand and seven to two thousand and fifteen, and "
        "those years are already completed. And there's no need to apologise for cutting "
        "in, because your question is a fair one. What I can tell you is that five to six "
        "seconds of silence after you start stops the recording, so the danger is at the "
        "beginning rather than at the end, and the material doesn't say what a "
        "thirty-second finish in particular does to your marks. What it does say is about "
        "pauses and stopping, and that a top-scoring response reaches its conclusion "
        "before forty seconds. So the aim is a finish just before forty, not at half past "
        "it. Let's go to Step 1 properly now. [[t3c3kc]]  There's a case waiting on the "
        "board, one I've made for practice rather than the exam's own. Look at that case, "
        "and tell me which labels a Step 1 reading really needs, and which ones you can "
        "leave unread."
    ),
    "13.1": (
        "You've said what you'd do with the preparation time: read every label, including "
        "every printed value above the bars, so that you don't miss anything. That's a "
        "careful instinct, and it's a first try at a step you haven't been shown yet.  "
        "[[t3c3b1]] The trap in this step is exactly that, spending the preparation time "
        "reading every label, and the printed values above the bars are part of that trap "
        "because they cost you seconds and give you nothing you need yet.  [[t3c3b2]] So "
        "read only enough to answer the three questions, and then stop reading.  That's "
        "why the five seconds are enough for this step and not a moment more.  [[t3kc]] "
        "Here's a new case for you on the board, one I've made for practice.  Tell me what "
        "it's about, what is measured and in what unit, whether a time period is shown, "
        "and which tense you'd speak in."
    ),
    "15.1": (
        "You read the case well, Asha: you named the topic as how bottled water is "
        "produced, and you spotted that a process shows stages rather than a measured "
        "quantity, so there's no unit and no time period, and you chose the present tense "
        "for that reason.  Once you know what the image is about and which tense you need, "
        "the next job is choosing what you'll actually say and in what order, because "
        "forty seconds won't hold every feature.  [[t4c1kc]] There's a second case on the "
        "board, one I've made for practice rather than the exam's own, so have a look at "
        "it.  [[ask]] From that case, tell me what the main feature is, give me two or "
        "three key points you'd actually say, and tell me which point is the exception or "
        "the contrast."
    ),
    "17.1": (
        "[[t4c1b1]] Your main feature is the shape of the whole line for City A, and that "
        "is the right kind of thing to look for.  [[t4c1b2]] Ask what your eye goes to "
        "first, and in that case it goes to the highest value or the steepest change "
        "before anything else.  [[t4c1b3]] Then look for the overall trend or pattern, and "
        "for any exception that breaks it, because your second point there was City C, "
        "which peaks lower.  [[t4c1b4]] You pick the few figures you will actually say, "
        "and you consciously ignore minor details, since forty seconds is not enough for "
        "every feature.  The second step is finding the main feature and two or three key "
        "points, and it takes about fifteen seconds, with the route fixed in the last "
        "five.  [[example: A grouped bar chart titled \"The holiday accommodation chosen "
        "by the British in 2010\", with a vertical axis labelled \"Percentage\" from 0 to "
        "60, and four regions on the horizontal axis: England, Scotland, Wales and "
        "Northern Ireland. Each region has four bars for Self-catering, Caravan, Camping "
        "and Hotel.]] There's an example up on the board, and your eye would go first to "
        "the tallest bars, the hotels in England, Scotland and Wales.  The pattern is that "
        "hotels are the most popular choice in three of those four regions, and the "
        "exception is Northern Ireland, where the hotels are the lowest.  [[t4c2kc]] "
        "There's a case made for practice up on the board now, and it's yours to work on.  "
        "From that case, give me your route in order, from introduction through to "
        "conclusion, and say your first sentence ready to speak."
    ),
}
#: What 10.1 said before the learner cut in (11.0).
HEARD_10_1 = "You took the past tense straight from the"
#: Each graded answer: the assessor's verdict, the criteria it met and the misconception
#: it named, as the session read it (its brain trace's assess lines).
VERDICTS: dict[str, dict[str, Any]] = {
    "4.0": {"verdict": "partial", "met": ["t1c1k.1"], "misconception": "t1m1"},
    "6.0": {"verdict": "correct"},
    "8.0": {"verdict": "incorrect", "intent": "dont_know", "reason": "non_answer"},
    "10.0": {"verdict": "correct"},
    "13.0": {"verdict": "incorrect", "reason": "misconception", "misconception": "t3m1"},
    "15.0": {"verdict": "correct"},
    "17.0": {"verdict": "partial", "met": ["t4c1k.1", "t4c1k.2"]},
}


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


def _as_the_session(engine: LessonEngine) -> LessonEngine:
    """No target asked again between targets, as the session's plan, short of time, had
    none."""
    engine.session = SessionPolicy(replace(engine.policy.config, retrieval_per_target=0))
    return engine


def engine() -> LessonEngine:
    return _as_the_session(LessonEngine(plan(), source=documents.source(DOCUMENT, "blocks")))


def _spoken(text: str) -> str:
    return f"INTENT: answer\nTONE: warm\n{text}"


def _assessed(engine: LessonEngine, beat: Beat, verdict: str, *, met: list[str] | None = None,
              **read: str) -> Beat:
    """``beat`` assessed as the session's assessor read it: ``met``, when given, the
    criteria it credited and the rest missing."""
    judged = json.loads(judgment(engine, beat, verdict, **read))
    if met is not None:
        criteria = judged["metCriteria"] + judged["missingCriteria"]
        judged["metCriteria"] = met
        judged["missingCriteria"] = [c for c in criteria if c not in met]
    return accept_assessment(engine, beat, json.dumps(judged))


def _graded(engine: LessonEngine, said: str) -> Beat:
    return _assessed(engine, engine.on_learner(SAID[said]), **VERDICTS[said])


def _to_2_1(engine: LessonEngine) -> Beat:
    """The session replayed up to the place turn (ledger 2.1), not yet spoken."""
    engine.open_with(engine.blueprint.opening_question, greeting=SPOKEN["1.0"])
    beat = engine.on_learner(SAID["2.0"])
    return accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))


def _to(engine: LessonEngine, turn: str) -> Beat:
    """The session replayed in the engine up to the tutor's ``turn`` (4.1 to 17.1), not yet
    spoken: every turn before it heard as the session spoke it, every answer assessed as
    it was."""
    beat = _to_2_1(engine)
    finish_turn(engine, beat, _spoken(SPOKEN["2.1"]))
    for said, tutor in (("4.0", "4.1"), ("6.0", "6.1"), ("8.0", "8.1"), ("10.0", "11.1"),
                        ("13.0", "13.1"), ("15.0", "15.1"), ("17.0", "17.1")):
        beat = _graded(engine, said)
        if said == "10.0":
            # 10.1 was cut short by the learner's own question (11.0), read with their
            # answer.
            finish_turn(engine, beat, _spoken(HEARD_10_1), interrupted=True)
            beat = engine.on_learner(SAID["11.0"])
            assert beat.question_id == "t3c2k"
            beat = _assessed(engine, beat, "correct")
        if tutor == turn:
            return beat
        finish_turn(engine, beat, _spoken(SPOKEN[tutor]))
    raise AssertionError(f"no turn {turn}")


# -- 11.1: a number said with a unit the document never gives it -------------------------------


def test_11_1s_five_to_six_seconds_is_cut_and_its_hand_over_with_it() -> None:
    """The learner said "five or six of them" (6.0) of the questions the document says are
    usually 5–6; 11.1's "five to six seconds of silence" is cut, as the document gives 6 no
    seconds, and the hand-over after it goes too, so the ask repair puts it again."""
    lesson = engine()
    beat = _to(lesson, "11.1")
    guard, error = turn_guard(lesson, beat)
    assert error is None
    heard = guard_speech(guard, SPOKEN["11.1"])
    assert "five to six seconds" not in heard
    (cut, handover) = guard.cuts
    assert cut.finding.fields() == {"value": "6", "unit": "time", "said": "five to six"}
    assert handover.finding.kind == "setup" and guard.handover_cut
    # What the learner and the document both say of the questions still passes.
    assert "the five or six questions" in guard_speech(
        turn_guard(lesson, beat)[0], SPOKEN["6.1"],
    )


# -- 2.1, 4.1: a case read aloud inside the asking ---------------------------------------------

#: The questions 2.1 and 4.1 asked after reading their cases aloud.
ASKED_2_1 = (
    "Is that line doing what Describe Image asks for, and why? What is it doing wrong?"
)
ASKED_4_1 = (
    "Tell me what you actually do in Describe Image to say a line like that, and the "
    "conditions you sit it under."
)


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
        source=documents.source(DOCUMENT, "blocks"),
    )
    _as_the_session(live.engine)
    return live, publisher


async def _chunks(text: str) -> AsyncIterator[str]:
    yield text


async def _speak(live: LiveLesson, beat: Beat, text: str) -> None:
    """``beat`` spoken in ``text``'s words through the live stream: every token the voice
    carries drawn as it is heard, and the turn heard to its end."""
    live.current = beat
    await live.prepare_turn(beat)
    said = "".join([part async for part in live.stream(_chunks(text), labelled=False)])
    for token in re.findall(r"\[\[(.+?)\]\]", said):
        await live.board_token(token)
    await live.tutor_final(said, interrupted=False, owner=beat)


def _texts(publisher: InkPublisher) -> list[str]:
    return [" ".join(c["text"].split()) for _at, batch in publisher.boards for c in batch
            if c.get("op") == "text"]


def test_2_1s_question_line_holds_its_two_questions_and_the_case_goes_up_once() -> None:
    live, publisher = _live()
    beat = _to_2_1(live.engine)
    case = beat.cases[0].text
    asyncio.run(_speak(live, beat, SPOKEN["2.1"]))
    # The board's lines, read in order: the case once, then the question line, which ends
    # the board.
    board = " ".join(_texts(publisher))
    assert board.count("Question:") == 1
    assert board.endswith(f"Question: {ASKED_2_1}")
    assert board.count("The image gives a lot of interesting information") == 1
    assert board.index(" ".join(case.split()[:6])) < board.index("Question:")
    # The check opened on both questions, as asked and as the board writes them.
    assert live.engine.pending_check == "t1c1k"
    assert live.engine.pending_question == ASKED_2_1


def test_the_lab_turn_writes_and_hears_the_same_question_as_the_session() -> None:
    """2.1 and 4.1 finished as the lab finishes a turn (``finish_turn``): the question line
    and the check heard hold the question only, never the case read aloud before it."""
    lesson = engine()
    turn = finish_turn(lesson, _to_2_1(lesson), _spoken(SPOKEN["2.1"]))
    (line,) = [item.text for item in turn.reveals if item.id.startswith("ask")]
    assert line == f"Question: {ASKED_2_1}"
    assert lesson.pending_question == ASKED_2_1
    beat = _graded(lesson, "4.0")
    turn = finish_turn(lesson, beat, _spoken(SPOKEN["4.1"]))
    (line,) = [item.text for item in turn.reveals if item.id.startswith("ask")]
    assert line == f"Question: {ASKED_4_1}"
    assert "A friend who has never seen" not in line
    assert lesson.pending_check == "t1k" and lesson.pending_question == ASKED_4_1


# -- 13.1, 4.1: praise-like words with praise off --------------------------------------------


def test_13_1s_card_names_an_instinct_among_what_a_first_try_is_never_commended_for() -> None:
    lesson = engine()
    beat = _to(lesson, "13.1")
    assert beat.decision is not None and beat.decision.action == "acknowledge"
    assert not beat.decision.praise_allowed and beat.taught is not None
    assert "\nMET: " not in beat.card and FIRST_TRY_UNMET in beat.card
    assert "commending no habit, instinct, motive or way of answering of theirs" in FIRST_TRY_UNMET
    # The labelling rule calls commending an instinct praise, which praise off never says.
    assert "'That's a careful instinct.'" in EXPRESSION_RULE
    labelled = (
        "<speech>You've said what you'd do with the preparation time.</speech>"
        "<praise>That's a careful instinct.</praise>"
        "<speech>[[t3c3b1]] The trap in this step is reading every label.</speech>"
    )
    assert "instinct" not in expression_text(labelled, praise_allowed=False)


def test_4_1s_card_names_what_their_words_did_never_a_reason_they_did_not_give() -> None:
    lesson = engine()
    beat = _to(lesson, "4.1")
    assert beat.decision is not None and not beat.decision.praise_allowed
    assert "\nMET: Chooses Learner B, because it selects the main feature" in beat.card
    assert FIRST_TRY_TAUGHT in beat.card
    assert "only as far as their words go (never a reason or a point they did not say)" in (
        FIRST_TRY_TAUGHT
    )


# -- 17.1: a document picture goes up as the tutor points to it --------------------------------

#: 17.1 as the card now asks for it: the sentence that points to M1 begins with t4c1x1's
#: token, where the session's tutor wrote the picture's description as an example of its own.
_OWN = SPOKEN["17.1"][SPOKEN["17.1"].index("[[example:") :]
POINTED_17_1 = SPOKEN["17.1"].replace(_OWN[: _OWN.index("]]") + 2], "[[t4c1x1]]")
M1 = "85278ab8-17fb-4178-a354-7e4d27da5ccc"


def _ops(publisher: InkPublisher) -> list[dict[str, Any]]:
    return [command for _at, batch in publisher.boards for command in batch]


def _image_at(ops: list[dict[str, Any]]) -> int:
    return next(n for n, op in enumerate(ops) if M1 in json.dumps(op))


def test_17_1s_picture_goes_up_with_the_sentence_that_points_to_it() -> None:
    live, publisher = _live()
    beat = _to(live.engine, "17.1")
    assert [(key, [item.id for item in media]) for key, media in beat.pictures] == [
        ("t4c1x1", ["M1"]),
    ]
    assert "begin that sentence with [[t4c1x1]]" in beat.card
    assert "up on the board now: a picture" not in beat.card
    asyncio.run(_speak(live, beat, POINTED_17_1))
    ops = _ops(publisher)
    notes = [n for n, op in enumerate(ops) if op.get("op") == "text"
             and "Pick few figures" in str(op.get("text"))]
    # Up after the four notes the turn taught first, never as the turn began, and the
    # turn's first sound waited for no picture.
    assert notes and notes[0] < _image_at(ops)
    assert M1 not in live._media_wanted
    assert "t4c1x1" in live.engine.revealed


def test_a_picture_the_turn_never_points_to_is_not_drawn(caplog) -> None:
    """17.1 as the session spoke it, with no token for M1: the picture never goes up."""
    caplog.set_level(logging.INFO, logger=BRAIN)
    live, publisher = _live()
    beat = _to(live.engine, "17.1")
    asyncio.run(_speak(live, beat, SPOKEN["17.1"]))
    assert not any(M1 in json.dumps(op) for op in _ops(publisher))
    assert [line["example"] for line in _lines(caplog, "example_unsaid")] == ["t4c1x1"]


def test_the_lab_turn_counts_a_picture_up_once_it_is_pointed_to() -> None:
    lesson = engine()
    beat = _to(lesson, "17.1")
    turn = finish_turn(lesson, beat, _spoken(POINTED_17_1))
    assert "t4c1x1" in lesson.revealed and "t4c1x1" not in turn.rejected_tokens
    assert lesson.examples_unsaid(beat) == ()


# -- 15.1: a case pointed to by a count of the cases before it ---------------------------------


def test_15_1s_card_points_to_t4s_first_case_never_by_a_count_of_the_cases_before_it() -> None:
    lesson = engine()
    beat = _to(lesson, "15.1")
    assert beat.then is not None and beat.then.check_id == "t4c1k"
    assert [case.id for case in beat.cases] == ["t4c1kc"]
    assert "never by a count of the cases before it ('a second case')" in CASE_IS_THEIRS
    case_line = next(line for line in beat.card.splitlines() if "THE CASE" in line)
    assert "[[t4c1kc]]" in case_line and CASE_IS_THEIRS in case_line


# -- 8.1: the pointing sentence and the question in one -----------------------------------------


def test_8_1s_card_asks_for_the_question_in_a_sentence_of_its_own_after_its_case() -> None:
    lesson = engine()
    beat = _to(lesson, "8.1")
    assert beat.then is not None and beat.then.check_id == "t3c2k"
    case_line = next(line for line in beat.card.splitlines() if "THE CASE" in line)
    assert "begin that sentence with [[t3c2kc]]" in case_line
    assert "ask the question on it in a sentence of its own after that one" in case_line
    # Asked so, the check hears the question alone.
    pointed = SPOKEN["8.1"].replace(
        ", so look at it and tell me", ". [[ask]] Look at it and tell me",
    )
    finish_turn(lesson, beat, _spoken(pointed))
    assert lesson.pending_check == "t3c2k"
    assert lesson.pending_question == (
        "Look at it and tell me which tense you would use for this image, and why."
    )
