"""Live session e4a587d2 (5 Nov 2026, Describe Image on DeepSeek, the redesign build
eaaaebc), replayed offline on its own plan: ``fixtures/plans/describe-image-e4a587d2-t1t3.v3.json``
is the plan the session taught, cut to the three targets it reached. The learner's words and
the assessor's readings are the session's, as its decisions log has them, and the tutor's
turns are spoken as the session spoke them (its transcript ledger's turn numbers are named
below). The place turn (ledger 2.1) and t3c1's turn (18.0) now hand the floor back on their
own idea, and the case each led to is asked in a floor of its own: the learner's reply to
each is this replay's own. The replay of what is said and when (``session``) writes those
two turns anew; the board's tests speak them in the session's words, whose tokens the board
depends on. The question the learner barged in with (11.0) is read with the answer it
followed (10.0), as the session kept that answer. The plan's case checks are marked as
the document's try-first questions (``try_first``), so the replay opens each on its case as
the session did. A miss is met once: 13.0's "I don't know" on t2k is taught and t2 ends
there, so the session's later askings of t2k (14.0-17.0) are never reached. Each test holds
the structure a defect that session found broke; none reads the tutor's words for taste.

The board's defects:

- The wrong image in view: t3c1's example, a chart dated 2010, went up at the start of the
  turn that taught t3c1 (ledger 18.0), was never mentioned, and stood right above t3c2's
  case, a process with no dates; t2c2's example went up under t1's part, above t2's
  heading (ledger 6.1). Examples are now offered for their own token, as cases are.
- A part's board never drawn: ledger 18.0 wrote no token, so t3c1's three items never
  went up, and nothing logged the loss.
- Rows said and never drawn: row tokens back to back before the one sentence that said
  them (ledger 2.1, 11.1) were dropped as bare.
- "It's up on the board" said a sentence before the case's token (ledger 4.1, 8.1, 11.1,
  21.1): the card put the token "right before that line, just before the question".
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from support import BRAIN, InkPublisher, _lines, judgment
from tutor_agent.continuous_board import ContinuousBoard
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.compiler import _read_review
from tutor_agent.lesson.engine import TRY, Beat, LessonEngine
from tutor_agent.lesson.live import LiveLesson
from tutor_agent.lesson.prompts import (
    _NO_PRAISE,
    AS_IT_IS,
    CASE_NOT_THE_QUESTION,
    EXAM_QUESTION_RULE,
    EXPRESSION_RULE,
    FIRST_TRY_TAUGHT,
    FIRST_TRY_UNMET,
    TRY_IT,
    TUTOR_SYSTEM,
    WRONG_FIRST,
)
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import finish_turn

PLAN = (
    Path(__file__).resolve().parent / "fixtures" / "plans"
    / "describe-image-e4a587d2-t1t3.v3.json"
)
GREETING = (
    "Hello Asha, welcome along! Today's lesson is Describe Image: you'll look at an "
    "academic visual and put into spoken words what you can see in it."
)
OPENING = (
    "How comfortable do you feel right now about talking about a picture or chart in "
    "English — fairly at ease, or a bit unsure?"
)
#: The learner's words, by the ledger's turn.
SAID = {
    "2.0": (
        "A bit unsure, honestly. When I see a chart I start reading every number on it and "
        "I lose the main point halfway."
    ),
    "4.0": (
        "They are just going through the countries one by one and reading out every "
        "accommodation type. I think I would do the same but say it faster, so I cover all "
        "four countries before the time runs out."
    ),
    "6.0": (
        "I'd tell them you get an academic visual, like a graph, chart, table, map, diagram "
        "or photo, and it stays on screen while you speak, so saying everything faster is "
        "pointless. You select the main features, show how they relate, like the main "
        "pattern and the exception, and organise that into a short, clear spoken "
        "description of thirty to forty seconds."
    ),
    "8.0": "Hmm, I don't know. It sounds okay to me, it does describe the chart?",
    "10.0": (
        "The grouping helps, because hotels were the most popular choice in all four "
        "regions is one meaningful phrase. The short pause after it is fine since it's "
        "brief and they carry on. I'd only change it if the pause got long or they started "
        "repeating themselves."
    ),
    "11.0": "Sorry to cut in, does a pause between phrases cost me marks in fluency?",
    "13.0": "I don't know, I can't remember all three.",
    "14.0": "Oral fluency. So they mark Content, Pronunciation and Oral fluency.",
    "15.0": (
        "They mark Content, Pronunciation and Oral fluency. If my friend uses a memorised "
        "answer, Content can be scored zero, and when Content is zero, Pronunciation and "
        "Oral fluency are not scored at all, so the whole answer gets nothing."
    ),
    "17.0": (
        "They mark Content, Pronunciation and Oral fluency. A memorised answer can get zero "
        "for Content, and then the other two aren't scored. A strong response describes the "
        "image fully and accurately, expands on the important relationships, uses varied "
        "precise language so the listener gets a complete picture, and it sounds natural: "
        "words grouped into meaningful phrases, key information stressed, and no "
        "hesitations or false starts."
    ),
    "20.0": (
        "Before I answer, why does PTE have a human expert check the Content score as well "
        "as the AI?"
    ),
    "21.0": (
        "Present tense, because the paper recycling one is a process, and there are no "
        "dates anywhere on it, so there's no time reference."
    ),
}
#: The tutor's turns as the session spoke them, by the ledger's turn.
SPOKEN = {
    "4.1": (
        "You saw exactly what that learner was doing: [[t1c2b1]] going through the "
        "countries one by one and reading out every accommodation type.  Wanting to say it "
        "faster so you cover all four countries is a fair instinct for a first try, and "
        "it's worth seeing why that route still leads you away from the point.  [[t1c2b2]] "
        "[[t1c2b2.1]] [[t1c2b2.2]] [[t1c2b2.3]] The task is built on three things together, "
        "and the first is to select the main features, the few things that matter most in "
        "the visual.  From there you show how those features relate to each other, and then "
        "you organise all of it into a short spoken description.  [[example: A learner "
        "facing a bar chart of holiday accommodation says: \"Hotels were the most popular "
        "choice in every country except Northern Ireland, where caravans were highest.\"]] "
        "There's an example up on the board of what that looks like.  Once example selects "
        "[[highlight: Hotels were the most popular choice in every country]]) and then "
        "shows [[highlight: except Northern Ireland, where caravans were highest]] one "
        "place where the pattern breaks, and that is how the parts are shown to relate.  "
        "[[t1c3b1]] So your description needs to be clear and original, and it runs for "
        "thirty to forty seconds.  There's a short case up on the board for you. [[t1kc]]  "
        "An imaginary friend asks you what the Describe Image task wants you to do. What "
        "would you tell them, given that your instinct is to say everything faster so "
        "nothing is left out?"
    ),
    "6.1": (
        "You gave the whole shape of it: the image types, that it stays on screen while you "
        "speak, the main features, showing how they relate with the main pattern and the "
        "exception, and a short description of thirty to forty seconds.  Now that you know "
        "what the task is, let's see how it's scored, so you know what to aim for.  "
        "[[t2c1b1]] There are three criteria, and each one reflects something different "
        "about your response.  [[t2c2b1]] [[t2c2b2]] Content is scored from zero to six, "
        "and when Content is zero, Pronunciation and Oral Fluency are not scored at all.  "
        "[[example: An imaginary candidate recites a fixed opening about \"interesting "
        "information on various aspects\" without saying anything specific to the image "
        "shown.]] There's an example up on the board, and notice that it never says "
        "anything about [[highlight: the image shown]].  [[t2c3kc]] This one is a case made "
        "for practice, and it's up there for you. Is this description enough to give the "
        "listener a complete picture of the chart, and why?"
    ),
    "8.1": (
        "You gave a reason with your answer, and that's a good habit: you said it sounds "
        "okay because it describes the chart.  On this first try you judged it by whether "
        "it describes the chart at all, and a top-scoring response has to do more than "
        "that.  [[t2c3b1]] The strongest answers share a few qualities, and they all serve "
        "one aim.  [[t2c3b1.1]] The description has to be full and accurate, so nothing "
        "important is missing or wrong.  [[t2c3b1.2]] Beyond naming things, it expands on "
        "the important relationships, so the parts are shown to connect.  [[t2c3b1.3]] It "
        "uses varied and precise language, so the words are chosen rather than repeated.  "
        "[[t2c3b1.4]] And the test of all of it is that the listener can form a complete "
        "mental picture.  Here's a short case made for practice, and it's up on the board "
        "now.  [[t2c4kc]] [[ask]] The candidate says hotels were the most popular choice in "
        "all four regions, then pauses briefly and carries on with the next point. Which of "
        "those two bits serves the natural sound of the response, the grouping of the words "
        "or the short pause, and what would you change?"
    ),
    "11.1": (
        "Good question, and no, it doesn't cost you in itself. What fluency looks at is "
        "smooth rhythm at a natural rate, without disruptive hesitation, repetition, false "
        "starts or long pauses.  A brief pause between phrases isn't a long one, and you "
        "carry on after it, which is exactly the line you drew.  [[t2c4b1]] [[t2c4b1.1]] "
        "[[t2c4b1.2]] [[t2c4b1.3]] A response sounds natural when you group words into "
        "meaningful phrases, stress the information that matters and keep clear of "
        "hesitations or false starts.  You had the grouping already: [[highlight: hotels "
        "were the most popular choice in all four regions]] is one meaningful phrase, as "
        "you said.  There's a short case up on the board now, made for practice.  [[t2kc]] "
        "Tell me what they're marking in Describe Image, using all three criteria, and what "
        "happens if your friend uses a memorised answer."
    ),
    "13.1": (
        "No fuss. Three names is a lot to hold after one telling.  Start with the one you "
        "know: the marks come from Content, from Pronunciation, and from the one you "
        "described a moment ago, the one about smooth rhythm and phrasing.  [[highlight: "
        "Smooth rhythm and phrasing, natural rate]] Which criterion does that line belong "
        "to, Pronunciation or Oral fluency? [[supported]]"
    ),
    "14.1": (
        "You had two of the three names already, and the third one came once you heard it "
        "described.  [[note: Content 0 → Pronunciation and Oral fluency not scored]] What "
        "your answer needed is the consequence of a memorised answer, because a score of "
        "zero in Content means the other two are not scored at all.  [[answered]] A "
        "top-scoring response is full and accurate, expands the important relationships, "
        "uses varied and precise language, and lets the listener form a complete mental "
        "picture.  Your friend's question is still up on the board.  [[ask]] Answer it in "
        "full this time: what are they marking in Describe Image, and what happens if you "
        "use a memorised answer? [[supported]]"
    ),
    "15.1": (
        "That's the full answer, Asha: all three criteria, and you carried it through to "
        "the end, where Content is zero and the other two are not scored at all.  That last "
        "piece is the one people forget, so it's worth a proper look.  There's a case still "
        "up on the board, the one with your imaginary friend.  Take it from the top, in "
        "your own words: what gets marked, what happens to a memorised answer, and what a "
        "strong response looks like when it sounds natural."
    ),
    "17.1": (
        "That's everything the question asked for, in your own words: the three criteria, "
        "zero in Content meaning the other two aren't scored, and the strong response from "
        "full and accurate through to no hesitations or false starts."
    ),
    "20.1": (
        "Today's material doesn't say why a human expert would check the Content score, so "
        "I can't give you a reason for it.  What it does say is that the marks come from "
        "three criteria, Content, Pronunciation and Oral fluency, and that when Content is "
        "zero, the other two aren't scored at all.  Take another look at the chart up on "
        "the board, and tell me which tense you'd use for it, and what in the image tells "
        "you that."
    ),
}
#: This replay's own: the learner's reply to the question a chunk taught in depth with no
#: check hands the floor back on (the place turn's t1c1, and t3c1).
TRIED = {
    "t1c1": "I'd look at how long I get to speak, so twenty-five and forty seconds.",
    "t3c1": "I'd read the title and the axis labels first.",
}
#: A tutor turn that hands the floor back on a question, for the turns this replay writes.
ASKS = "Here it is, up on the board. [[ask]] What would you say about it?"
#: How each check's askings were assessed in the session, in order.
VERDICTS = {
    "t1c2k": ("partial",), "t1k": ("correct",), "t2c3k": ("incorrect",),
    "t2c4k": ("partial",), "t2k": ("incorrect", "partial", "correct", "correct"),
}
#: The place turn as the session spoke it (ledger 2.1).
PLACE = (
    "Reading every number and then losing the main point is a very real thing to run into, "
    "and it's good that you told me plainly.  We'll start by understanding exactly what this "
    "task wants from you, because that shapes everything else you do with a chart.  "
    "[[t1c1b1]] This task is built around an academic visual, and that could be a graph, a "
    "chart, a table, a map, a diagram or a photograph.  [[t1c1b2]] [[t1c1b2.1]] [[t1c1b2.2]] "
    "You get twenty-five seconds to study the image and then you have forty seconds to speak "
    "about it.  [[t1c1b3]] The image stays on your screen the whole time you speak, so you "
    "can keep glancing at it as you go.  [[t1c1b4]] [[t1c1b4.1]] [[t1c1b4.2]] It's a speaking "
    "score only, and you get partial credit for it.  [[t1c1b5]] You'll usually meet five or "
    "six of these questions in the test.  [[t1c2kc]] Here is a case I've made for you to work "
    "on, and it's up on the board.  Can you tell me what this learner is actually doing with "
    "the chart, and what you would do instead?"
)
#: The teaching turn on t3c1 as the session spoke it (ledger 18.0): not one token.
STEP_ONE = (
    "With the scoring in mind, we'll begin the five-step method. Step 1 is about quickly "
    "getting the topic and image type, which sets your tense. That first grab of a chart is "
    "exactly where your habit of reading every number costs you, because Step 1 takes about "
    "five seconds of your preparation time. In those five seconds you read the title, the axis "
    "labels, the units, the legend and the time period. Here's one up on the board, and it's "
    "a case made for practice, so take a look before you answer. What tense would you use for "
    "this image, and why?"
)
#: The words 18.0 led to t3c2's case with, which now opens a floor of its own.
CASE_WORDS = STEP_ONE[STEP_ONE.index("Here's one up"):]
#: The question that turn handed over, as the board writes it.
ASK = "ask: What tense would you use for this image, and why?"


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


def _placed(engine: LessonEngine) -> Beat:
    """The place turn (ledger 2.1), not yet spoken."""
    engine.open_with(OPENING, greeting=GREETING)
    beat = engine.on_learner(SAID["2.0"])
    return accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))


def _session_to(engine: LessonEngine, reached: Any) -> Beat:
    """The session replayed in the engine up to the first beat ``reached`` holds, not yet
    spoken: the place turn as spoken, then every turn heard, every try met (``TRIED``) and
    every check answered with the session's verdicts."""
    beat = _placed(engine)
    if reached(beat):
        return beat
    turn = finish_turn(engine, beat, f"INTENT: answer\nTONE: warm\n{PLACE}")
    asked: dict[str, int] = {}
    for _ in range(30):
        if turn.next_beat is not None:
            beat = turn.next_beat
        elif engine.pending_kind == TRY:
            # A chunk taught in depth with no check handed the floor back on its idea: the
            # reply is met, never graded.
            assert beat.then is not None
            beat = engine.on_learner(TRIED[beat.then.chunk_id])
        else:
            check = engine.pending_check
            asked[check] = asked.get(check, 0) + 1
            verdicts = VERDICTS.get(check, ("correct",))
            verdict = verdicts[min(asked[check], len(verdicts)) - 1]
            beat = engine.on_learner("They read the labels one by one, so I would select instead.")
            beat = accept_assessment(engine, beat, judgment(engine, beat, verdict))
        if reached(beat):
            return beat
        turn = finish_turn(engine, beat, "INTENT: answer\nTONE: warm\nHere. What would you say?")
    raise AssertionError("the session never reached that beat")


def _teaches_t3(beat: Beat) -> bool:
    return beat.kind == "teach" and beat.target_id == "t3"


def _asks_on_t3c2s_case(beat: Beat) -> bool:
    return beat.then is not None and beat.then.check_id == "t3c2k" and bool(beat.cases)


def _leads_into_t2(beat: Beat) -> bool:
    return beat.then is not None and beat.then.target.id == "t2" and bool(beat.examples)


def _texts(publisher: InkPublisher) -> list[dict]:
    return [c for _at, batch in publisher.boards for c in batch if c.get("op") == "text"]


def _first(text: str) -> str:
    """The words a drawn text's first line starts with: enough to tell the example, a
    chart "titled 'The holiday accommodation...'", from the case, "titled 'How paper...'"."""
    return " ".join(text.split()[:5])


def _at(lines: list[dict], text: str) -> int:
    return next(n for n, line in enumerate(lines) if line["text"].startswith(_first(text)))


def _drawn(lines: list[dict], text: str) -> bool:
    return any(line["text"].startswith(_first(text)) for line in lines)


def _question(lines: list[dict]) -> int:
    return next(n for n, line in enumerate(lines) if line["text"].startswith("Question:"))


# -- the wrong image in view: examples go up as the tutor points to them ------------------


def test_t3c1s_example_is_offered_for_its_token_never_put_up_before_the_turn() -> None:
    engine = LessonEngine(plan(), learner_name="Asha")
    beat = _session_to(engine, _teaches_t3)
    t3c1 = engine.targets[2].chunks[0]
    [example] = t3c1.examples
    assert not beat.auto_reveal
    assert [(item.id, item.text) for item in beat.examples] == [(example.id, example.text)]
    assert f"begin that sentence with [[{example.id}]]" in beat.card
    assert "EXAMPLE, up on the board now" not in beat.card


def test_an_example_never_pointed_to_is_not_drawn(caplog) -> None:
    """Ledger 18.0, spoken as the session spoke it: the turn names no example, so t3c1's
    chart is never drawn (``example_unsaid``). The turn hands the floor back on t3c1's own
    idea, and t3c2's case comes in a floor of its own (below)."""
    caplog.set_level(logging.INFO, logger=BRAIN)
    live, publisher = _live()
    beat = _session_to(live.engine, _teaches_t3)
    [example] = beat.examples
    assert not beat.cases

    async def run() -> None:
        await live.begin(beat)
        await live.board_token(ASK)
        await live.tutor_final(STEP_ONE, interrupted=False, owner=beat)

    asyncio.run(run())
    assert not _drawn(_texts(publisher), example.text)
    unsaid = [line for line in _lines(caplog, "example_unsaid") if line["target"] == "t3"]
    assert [line["example"] for line in unsaid] == [example.id]


def test_the_case_is_what_the_question_holds() -> None:
    """t3c2's case, asked in a floor of its own after t3c1's try, in the words 18.0 led to
    it with (no token): it goes up before the question, right above it, the question's
    camera hold is on it, and t3c1's chart, never pointed to, is nowhere near it."""
    live, publisher = _live()
    beat = _session_to(live.engine, _asks_on_t3c2s_case)
    [case] = beat.cases
    [example] = live.engine.targets[2].chunks[0].examples

    async def run() -> None:
        await live.begin(beat)
        # The voice's text up to the mark heard, the question after it.
        live._turn_text = CASE_WORDS.replace("What tense", f"[[{ASK}]] What tense")
        await live.board_token(ASK)
        await live.tutor_final(CASE_WORDS, interrupted=False, owner=beat)

    asyncio.run(run())
    lines = _texts(publisher)
    assert not _drawn(lines, example.text)
    question = _question(lines)
    case_at = _at(lines, case.text)
    assert " ".join(line["text"] for line in lines[case_at:question]) == " ".join(
        case.text.split()
    )
    assert {line.get("caseTop") for line in lines[question:]} == {
        round(lines[case_at]["y"], 1)
    }


def test_t2c2s_example_goes_up_under_t2s_heading_with_the_line_that_points_to_it() -> None:
    """Ledger 6.1: t1k right, the turn led into t2. t2c2's example went up as the turn began,
    under t1's part, above t2's heading; and the tutor wrote it as an example of its own,
    which the board refused. It goes up now with the line that points to it, under t2's
    heading, and the plan's example in the tutor's own marker is that example."""
    live, publisher = _live()
    beat = _session_to(live.engine, _leads_into_t2)
    [example] = beat.examples
    assert example.id == "t2c2x1" and not beat.auto_reveal

    async def run() -> None:
        live.current = beat
        await live.prepare_turn(beat)
        assert not publisher.boards  # nothing of it before the turn
        for token in ("t2c1b1", "t2c2b1", f"example: {example.text}"):
            await live.board_token(token)

    asyncio.run(run())
    lines = _texts(publisher)
    assert _at(lines, "How marks are awarded") < _at(lines, example.text)
    assert example.id in live.engine.revealed
    assert live.engine._adhoc_texts == []


# -- a part's board never drawn: what a turn taught goes up -------------------------------


def test_a_teaching_turn_that_wrote_no_token_puts_its_chunks_board_up_before_the_floor(
    caplog,
) -> None:
    """Ledger 18.0 wrote no token: t3c1b1..b3 were never drawn and nothing logged it. They go
    up whole, under t3's heading, before the floor is the learner's, logged ``board_owed``:
    the turn hands the floor back on t3c1's own try, a question the board never writes, so
    they go up at the turn's end."""
    caplog.set_level(logging.INFO, logger=BRAIN)
    live, publisher = _live()
    beat = _session_to(live.engine, _teaches_t3)
    assert [item.id for item in beat.board] == ["t3c1b1", "t3c1b2", "t3c1b3"]

    async def run() -> None:
        await live.begin(beat)
        await live.board_token(ASK)
        await live.tutor_final(STEP_ONE, interrupted=False, owner=beat)

    asyncio.run(run())
    lines = _texts(publisher)
    t3c1b1, t3c1b2, t3c1b3 = beat.board
    order = [
        _at(lines, "Step 1: Topic and image type"), _at(lines, t3c1b1.text),
        _at(lines, t3c1b2.title), _at(lines, t3c1b3.title),
    ]
    assert order == sorted(order)
    owed = [line for line in _lines(caplog, "board_owed") if line["target"] == "t3"]
    assert [(line["item"], line["why"]) for line in owed] == [
        ("t3c1b1", "turn end"), ("t3c1b2", "turn end"), ("t3c1b3", "turn end"),
    ]
    assert {"t3c1b1", "t3c1b2", "t3c1b2.5", "t3c1b3.3"} <= live.engine.revealed


def test_the_lab_turn_puts_up_what_it_taught_and_never_wrote() -> None:
    engine = LessonEngine(plan(), learner_name="Asha")
    beat = _session_to(engine, _teaches_t3)
    turn = finish_turn(engine, beat, f"TONE: cheerful\n{STEP_ONE}")
    assert [item.id for item in turn.owed_board] == ["t3c1b1", "t3c1b2", "t3c1b3"]
    assert (engine.pending_kind, engine.pending_check) == (TRY, "")
    # The chunk is taught: its items are up, never on a later card as still to write.
    assert {"t3c1b1", "t3c1b2", "t3c1b3"} <= engine.revealed


def test_a_turn_spoken_over_puts_nothing_up_and_its_next_card_lists_what_is_left() -> None:
    engine = LessonEngine(plan(), learner_name="Asha")
    beat = _session_to(engine, _teaches_t3)
    turn = finish_turn(engine, beat, f"TONE: cheerful\n{STEP_ONE}", interrupted=True)
    assert turn.owed_board == [] and "t3c1b1" not in engine.revealed


# -- rows said and never drawn: tokens back to back before their sentence -----------------


def test_the_place_turns_rows_back_to_back_go_up_with_the_sentence_that_says_them() -> None:
    engine = LessonEngine(plan(), learner_name="Asha")
    beat = _placed(engine)
    turn = finish_turn(engine, beat, f"INTENT: answer\nTONE: warm\n{PLACE}")
    drawn = {item.id for item in turn.reveals}
    assert {"t1c1b2.1", "t1c1b2.2", "t1c1b4.1", "t1c1b4.2"} <= drawn
    assert "25 seconds to study" in " ".join(engine.board_lines())


# -- "it's up on the board" before the case's token -----------------------------------------


def test_the_case_line_puts_its_token_at_the_start_of_the_sentence_that_points_to_it() -> None:
    engine = LessonEngine(plan(), learner_name="Asha")
    beat = _session_to(engine, _asks_on_t3c2s_case)
    [case] = beat.cases
    line = next(line for line in beat.card.splitlines() if "THE CASE" in line)
    assert f"begin that sentence with [[{case.id}]]" in line
    assert "never say it is up there before that token" in line
    assert "right before that line, just before the question" not in line


# -- the table's title that only writes out its header row --------------------------------


def test_t2s_table_draws_no_title_that_only_writes_out_its_header_row() -> None:
    """t2c1b1's title, "Criterion | Score | What the score reflects", went up over the
    table's own header row; the notes sheet printed it twice too."""
    from tutor_agent.board import render_table, table_title

    t2 = plan().target("t2")
    assert t2 is not None
    [table] = [item for item in t2.chunks[0].points[0].board if item.kind == "table"]
    assert table.title.startswith("Criterion | Score")
    assert table_title(table.title, table.headers) == ""
    texts = [c["text"] for c in render_table(table.title, table.headers, table.rows)
             if c["op"] == "text"]
    assert texts[: len(table.headers)] == table.headers
    assert not any("|" in text for text in texts)
    # A title that names the table stays.
    assert table_title("Scoring criteria", table.headers) == "Scoring criteria"


def reading(verdict: str, met: list[str], missing: list[str], *, reason: str = "",
            intent: str = "answer", evidence: str = "", misconception: str = "",
            question: str = "") -> str:
    """The assessor's reply as the session's decisions log has it."""
    return json.dumps({
        "verdict": verdict,
        "reason": reason or ("demonstrated" if verdict == "correct" else "missing"),
        "metCriteria": met, "missingCriteria": missing, "misconception": misconception,
        "intent": intent, "evidence": evidence, "navigationTarget": "",
        "learnerQuestion": question, "formSlip": "", "credits": [],
    })


def spoken(engine: LessonEngine, beat: Beat, text: str, *,
           header: str = "TONE: warm") -> list[Beat]:
    """``beat`` spoken as ``text``, and the turns code puts straight after it spoken as a
    question on what they put up; those turns, in order."""
    turn = finish_turn(engine, beat, f"{header}\n{text}")
    after: list[Beat] = []
    while turn.next_beat is not None:
        after.append(turn.next_beat)
        turn = finish_turn(engine, turn.next_beat, f"TONE: warm\n{ASKS}")
    return after


def session() -> dict[str, Any]:
    """The session replayed to t3c2k's right answer (ledger 21.0): each beat that meets the
    learner, by the ledger turn that spoke it, and what the two tries led to."""
    beats: dict[str, Any] = {}
    engine = LessonEngine(plan(), learner_name="Asha")
    beat = beats["2.1"] = _placed(engine)
    spoken(engine, beat, f"[[t1c1b1]] {ASKS}", header="INTENT: answer\nTONE: warm")
    beats["2.1 floor"] = (engine.pending_kind, engine.pending_check)
    beat = beats["2.1 tried"] = engine.on_learner(TRIED["t1c1"])
    beats["2.1 after"] = spoken(engine, beat, "That is the timing.",
                                header="INTENT: answer\nTONE: warm")
    beats["3.0"] = engine.pending_check
    beat = engine.on_learner(SAID["4.0"])
    beat = beats["4.1"] = accept_assessment(engine, beat, reading(
        "partial", ["t1c2k.1"], ["t1c2k.2"], misconception="t1m1",
        evidence="going through the countries one by one",
    ))
    spoken(engine, beat, SPOKEN["4.1"])
    beat = engine.on_learner(SAID["6.0"])
    beat = beats["6.1"] = accept_assessment(engine, beat, reading(
        "correct", ["t1k.1", "t1k.2", "t1k.3"], [], evidence="You select the main features",
    ))
    spoken(engine, beat, SPOKEN["6.1"])
    beat = engine.on_learner(SAID["8.0"])
    beat = beats["8.1"] = accept_assessment(engine, beat, reading(
        "incorrect", [], ["t2c3k.1", "t2c3k.2"], reason="non_answer", intent="dont_know",
    ))
    spoken(engine, beat, SPOKEN["8.1"])
    beat = engine.on_learner(SAID["10.0"])
    beat = beats["11.1"] = accept_assessment(engine, beat, reading(
        "partial", ["t2c4k.1"], ["t2c4k.2"], evidence="one meaningful phrase",
        question=SAID["11.0"],
    ))
    spoken(engine, beat, SPOKEN["11.1"])
    beat = engine.on_learner(SAID["13.0"])
    beat = beats["13.1"] = accept_assessment(engine, beat, reading(
        "incorrect", [], ["t2k.1", "t2k.2", "t2k.3"], reason="non_answer", intent="dont_know",
    ))
    # 13.0's "I don't know" on t2k, the deciding check, is taught once and t2 ends shown;
    # t3c1 is taught in a turn of its own after it. The session asked t2k three more times
    # (14.0-17.0); its unaided chance is now the retrieval's, later in the lesson.
    beats["18.0"] = spoken(engine, beat, SPOKEN["13.1"])
    beats["18.0 floor"] = (engine.pending_kind, engine.pending_check)
    beat = engine.on_learner(TRIED["t3c1"])
    beats["18.0 after"] = spoken(engine, beat, "The title comes first.",
                                 header="INTENT: answer\nTONE: warm")
    beats["19.0"] = engine.pending_check
    beat = engine.on_learner(SAID["20.0"])
    beat = beats["20.1"] = accept_assessment(engine, beat, reading(
        "question", [], [], reason="question", intent="question",
    ))
    spoken(engine, beat, SPOKEN["20.1"])
    beat = engine.on_learner(SAID["21.0"])
    beats["21.1"] = accept_assessment(engine, beat, reading(
        "correct", ["t3c2k.1", "t3c2k.2"], [], evidence="there are no dates anywhere on it",
    ))
    return beats


def _action(beat: Beat) -> tuple[str, str]:
    assert beat.decision is not None
    return beat.decision.action, beat.decision.verdict


# -- 5. the opening chunk said point by point (ledger 2.1, and 18.0) ---------------------------


def test_a_chunk_taught_in_depth_with_no_check_hands_the_floor_back_before_a_case() -> None:
    # Ledger 2.1: t1c1 rests on P11, in "Understand the task", a section taught in depth, so
    # it is taught whole, its five points with their notes: an in-depth teach, never a run
    # said in passing. The place turn then put up t1c2's case and asked on it, which only a
    # run said in passing may lead into: t1c1 is taught in a turn of its own that hands the
    # floor back on its idea, and t1c2's case is a floor of its own. 18.0 did the same with
    # t3c1 and t3c2's case.
    lesson = plan()
    t1, t3 = lesson.target("t1"), lesson.target("t3")
    assert t1 is not None and t3 is not None
    t1c1, t3c1 = t1.chunks[0], t3.chunks[0]
    assert not t1c1.said_in_passing and t1c1.check is None
    assert not t3c1.said_in_passing and t3c1.check is None
    beats = session()
    place = beats["2.1"]
    assert place.then is not None and place.then.chunk_id == "t1c1" and place.then.tries
    assert TRY_IT in place.card
    assert "THE CASE" not in place.card and "CHECK t1c2k" not in place.card
    assert beats["2.1 floor"] == (TRY, "")
    # Their reply is met, never graded, and t1c2's case comes next, asked on its own.
    tried = beats["2.1 tried"]
    assert tried.kind == "ack" and not tried.grades
    [case] = beats["2.1 after"]
    assert case.then is not None and case.then.check_id == "t1c2k"
    assert case.then.purpose == "check_first" and not case.then.points
    assert beats["3.0"] == "t1c2k"
    # t3c1 (ledger 18.0): the same.
    [taught] = beats["18.0"]
    assert taught.then is not None and taught.then.chunk_id == "t3c1" and taught.then.tries
    assert "CHECK t3c2k" not in taught.card
    assert beats["18.0 floor"] == (TRY, "")
    [case] = beats["18.0 after"]
    assert case.then is not None and case.then.check_id == "t3c2k"
    assert beats["19.0"] == "t3c2k"


# -- 2. praise-like words without praiseAllowed (ledgers 8.1, 15.1, 17.1, 21.1) ---------------


def test_a_first_try_that_met_nothing_is_met_plainly_never_called_a_good_habit() -> None:
    # Ledger 8.1: "Hmm, I don't know. It sounds okay to me" met nothing, and the card asked
    # what in it "already does what a good answer does (MET)" with no MET to name: the
    # tutor said "You gave a reason with your answer, and that's a good habit".
    beats = session()
    beat = beats["8.1"]
    assert _action(beat) == ("acknowledge", "incorrect")
    assert beat.decision is not None and not beat.decision.praise_allowed
    assert beat.taught is not None and beat.taught.chunk_id == "t2c3"
    assert "\nMET: " not in beat.card
    assert FIRST_TRY_UNMET in beat.card and FIRST_TRY_TAUGHT not in beat.card
    assert "commending no habit, instinct, motive or way of answering of theirs" in FIRST_TRY_UNMET
    # The praise rule labels it congratulation, and praise not allowed forbids it.
    assert "'That's a good habit.'" in EXPRESSION_RULE
    assert "commends anything of theirs (a reason they gave, a habit" in EXPRESSION_RULE
    assert "no 'that's a good habit'" in _NO_PRAISE
    # A first try that met something still starts from what it met.
    first = beats["4.1"]
    assert "\nMET: " in first.card and FIRST_TRY_TAUGHT in first.card


def test_a_right_answer_is_named_as_what_it_is_never_the_whole_rule_or_their_own_words() -> None:
    # Ledgers 6.1, 21.1: right answers were said back "in your own words", and 21.1
    # called a present tense and its reason "the whole rule". The system message and the
    # cards asked for what was right "in their own words".
    beats = session()
    for turn in ("6.1", "21.1"):
        beat = beats[turn]
        assert _action(beat) == ("advance", "correct"), turn
        assert AS_IT_IS in beat.card, turn
        assert "their own words" not in beat.card, turn
    assert "not the whole rule, idea or method" in AS_IT_IS
    assert "nothing of how they put it" in AS_IT_IS
    flat = " ".join(TUTOR_SYSTEM.split())
    assert "A right answer: say exactly what in it was right, with a few of their words" in flat
    assert "never the whole rule, idea or method when they gave part of it" in flat
    assert "in their own words" not in flat and "what they got, in their words" not in flat
    assert "in their own words" not in WRONG_FIRST and "with a few of their words" in WRONG_FIRST
    assert "in their own words" not in EXPRESSION_RULE


# -- 3. a check's case that does not invite every criterion (ledgers 11.1, 14.1) ---------------


#: The reviewer's reading of t2 as the compiler now asks for it: t2k's case asks two of its
#: three criteria (an id no criterion of the check has is not kept).
T2K_REVIEW = {
    "chunks": [], "order": [], "unsupportedPoints": [], "missingFacts": [], "figures": [],
    "targetCheck": {
        "answerable": True, "echo": False, "trivial": False, "faithful": True,
        "unasked": ["t2k.3", "t9k.1"],
        "problem": "The case asks whether the main features were described and whether "
                   "every sentence fits; nothing in that asks what a top-scoring response "
                   "includes.",
    },
}


def test_a_case_whose_own_question_names_part_of_the_check_is_never_the_question() -> None:
    # t2k's case puts questions of its own (the session's, made for the lesson, named two
    # of its three criteria; the document's self-check does now), and the tutor asked the
    # case's question at 11.1 and again "in full" at 14.1: neither asked for t2k.3, the
    # features of a top-scoring response. t2k is asked once now (11.1), and its "I don't
    # know" (13.0) is taught, never asked again.
    t2 = plan().target("t2")
    assert t2 is not None and t2.target_check is not None
    t2k = t2.target_check
    assert t2k.case is not None
    assert "Did I describe the main features and relationships?" in t2k.case.text
    assert [c.id for c in t2k.criteria] == ["t2k.1", "t2k.2", "t2k.3"]
    beats = session()
    beat = beats["11.1"]
    assert beat.then is not None and beat.then.check_id == "t2k"
    assert CASE_NOT_THE_QUESTION in beat.card
    assert "(3) Gives at least two features of a top-scoring response" in beat.card
    taught = beats["13.1"]
    assert taught.decision is not None and taught.decision.action == "correct"
    assert taught.then is None or taught.then.check_id != "t2k"
    assert "yours still asks for every point above" in CASE_NOT_THE_QUESTION


def test_the_reviewer_names_a_criterion_the_case_never_asks_for() -> None:
    # The compiler's reviewer reads whether a check's intent and case let a learner show
    # every criterion: a criterion none could show is a finding the author repairs, named
    # by its id, and only the check's own criteria are kept.
    target = json.loads(PLAN.read_text(encoding="utf-8"))["targets"][1]
    review = _read_review(T2K_REVIEW, target, [])
    assert review.checks["t2k"][0] == ("unasked",)
    assert review.unasked == {"t2k": ("t2k.3",)}
    [line] = review.own()
    assert line.startswith("- check t2k: its intent and case never ask for all it judges, so "
                           "no answer could show t2k.3")


# -- 4. a claim beyond the PDF in a clarify (ledger 11.1) --------------------------------------


def test_an_exam_question_asked_beside_an_answer_gets_only_what_the_material_says() -> None:
    # Ledger 11.1: "does a pause between phrases cost me marks in fluency?" The document
    # names only long or disruptive pauses; the tutor said "no, it doesn't cost you in
    # itself" from its own reading of that.
    beat = session()["11.1"]
    assert f'THEY ALSO ASKED: "{SAID["11.0"]}"' in beat.card
    assert EXAM_QUESTION_RULE in beat.card
    assert "answered with what the document says and no further" in EXAM_QUESTION_RULE
    assert "the very case they ask about" in EXAM_QUESTION_RULE
    assert ("Never a yes or no, reason, mechanism, rule or number of your own"
            in EXAM_QUESTION_RULE)
    assert EXAM_QUESTION_RULE in " ".join(TUTOR_SYSTEM.split())
