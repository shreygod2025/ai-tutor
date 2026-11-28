"""A check asked on a case has its case in view, right above it, as it is asked.

Live, 5 Nov 2026 (session 99897a8e, the Describe Image PDF; its plan is the fixture
``describe-image-99897a8e``): three of the four cases asked on were off the screen when their
question came. Each case went up whole at the start of the turn that asked on it, and the
turn's teaching was written under it before the question:

- t1k's case went up at y=1065 with a run of t1c2 and t1c3 notes under it; its question, put
  as an instruction ("Take that learner ... and tell me what you would say to them
  instead."), drew no question line, so nothing pointed back at it;
- t3c1k's case went up at the very start of a turn that said the whole of t2 in passing
  (y=1923, under t1's heading, before t2's); its question came 81 seconds later at y=3467;
- t3c2k's case went up before t3's heading, which went up only with its question.

The session taught case first, so it is replayed with every check on a case set to be
tried first (``test_case_first.tried_first``); a lesson teaches first otherwise. A case is
now offered for its token, the case's own id: the tutor writes it right before the
line that leads the learner to the case, just before the question, so the case goes up as
that line is heard, under its own part's heading, right above its question. A case the turn
never led to goes up right before the question line, else at the turn's end. The question's
lines name where the case begins (``caseTop``), and the browser keeps both in view while the
learner answers. A case with other ink under it before its question still gets the pen's
point-back.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

from support import ANSWER, InkPublisher, feedback_runs_on, judged, judgment, speak, to_check
from test_blueprint_v3 import stored
from test_case_first import tried_first
from tutor_agent.continuous_board import ContinuousBoard
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.board_speech import ask_form, is_ask_token
from tutor_agent.lesson.engine import Beat, LessonEngine
from tutor_agent.lesson.live import LiveLesson
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.turns import finish_turn
from tutor_agent.limits import CANVAS
from tutor_agent.speech_markers import SpeechMarkerTimeline

POINT_WORDS = int(CANVAS["questionPointWords"])
QUESTION = "ask: Which part of that line would you read first?"
SESSION = "describe-image-99897a8e"
#: The session's learner, check by check: what each asking of it was assessed.
ANSWERS = {
    "t1c1k": ("incorrect",), "t1c2k": ("partial",), "t1k": ("incorrect", "partial", "correct"),
}


def _live(plan: BlueprintV3 | None = None) -> tuple[LiveLesson, InkPublisher]:
    publisher = InkPublisher()
    state = SimpleNamespace(
        speak_in=lambda locale: None, paused=False, document=ContinuousBoard(publisher),
        lifecycle=SimpleNamespace(current_step=None), plan=SimpleNamespace(units=[]),
    )

    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    live = LiveLesson(
        plan if plan is not None else tried_first(feedback_runs_on()), state=state,
        learner_name="Asha",
        session_seconds=None, start_reply=nothing, schedule=lambda coro: coro.close(),
        session_id="test", on_complete=nothing, known=[],
    )
    return live, publisher


def _texts(publisher: InkPublisher) -> list[dict]:
    """Every text line drawn, in the order the board drew them."""
    return [c for _at, batch in publisher.boards for c in batch if c.get("op") == "text"]


def _at(lines: list[dict], text: str) -> int:
    """Where the first line of ``text`` (a note, a heading, a case) was drawn."""
    first = " ".join(text.split()[:3])
    return next(n for n, line in enumerate(lines) if line["text"].startswith(first))


def _question_lines(lines: list[dict]) -> list[dict]:
    start = next(n for n, line in enumerate(lines) if line["text"].startswith("Question:"))
    return lines[start:]


# -- the session's own turns ---------------------------------------------------------------


def _session() -> tuple[LiveLesson, InkPublisher]:
    return _live(tried_first(BlueprintV3.model_validate(stored(SESSION))))


def _session_to(live: LiveLesson, check: str) -> Beat:
    """The session replayed in the engine up to the response that goes on to ``check``,
    every turn heard and every check answered as the learner did; the response not yet
    spoken."""
    engine = live.engine
    engine.open_with(engine.blueprint.opening_question, greeting="Hi Asha.")
    beat = engine.on_learner("Honestly a bit nervous. I tend to just read out every number.")
    beat = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    asked: dict[str, int] = {}
    for _ in range(20):
        if beat.then is not None and beat.then.check_id == check and beat.cases:
            return beat
        turn = finish_turn(engine, beat, "INTENT: answer\nTONE: warm\nHere. What would you say?")
        if turn.next_beat is not None:
            beat = turn.next_beat
            continue
        asked[engine.pending_check] = asked.get(engine.pending_check, 0) + 1
        verdicts = ANSWERS.get(engine.pending_check, ("correct",))
        verdict = verdicts[min(asked[engine.pending_check], len(verdicts)) - 1]
        beat = engine.on_learner(ANSWER)
        beat = accept_assessment(engine, beat, judgment(engine, beat, verdict))
    raise AssertionError(f"the session never went on to {check}")


def _spoken(live: LiveLesson, beat: Beat, *tokens: str) -> None:
    """``beat`` begins as a turn that answers the learner, and its markers are heard: an
    ask mark's board line with the question the voice says after it, in the same words."""
    async def run() -> None:
        live.current = beat
        await live.prepare_turn(beat)
        for token in tokens:
            if is_ask_token(token):
                live._turn_text += f" [[{token}]] {ask_form(token)}"
            await live.board_token(token)

    asyncio.run(run())


def test_a_case_goes_up_with_the_line_that_leads_to_it_not_at_the_turns_start() -> None:
    timeline = SpeechMarkerTimeline()
    timeline.feed("Step 1 is about the first seconds. [[t3c1kc]] There's a case up on the "
                  "board for practice. [[ask]] What is it about?")
    timeline.finish()
    # Nothing goes up with the teaching before it: the case waits for its own line.
    assert timeline.heard("Step 1 is about the first seconds. ") == []
    assert [m.text for m in timeline.heard("There's")] == ["t3c1kc"]

    live, publisher = _session()
    beat = _session_to(live, "t3c1k")
    assert "begin that sentence with [[t3c1kc]]" in beat.card
    _spoken(live, beat)
    assert not publisher.boards  # nothing of the turn is drawn before it is spoken


def test_the_lead_on_turn_puts_each_part_under_its_heading_and_the_case_above_its_question(
) -> None:
    """t1k right: the response says t2 in passing (its notes up whole with their tokens) and
    goes on to t3c1k's case and question, as the session's turn did."""
    live, publisher = _session()
    beat = _session_to(live, "t3c1k")
    assert [part.chunk_id for part in beat.then.briefs] == ["t2c1", "t2c2", "t2c3"]
    assert [item.id for item in beat.cases] == ["t3c1kc"] and not beat.auto_reveal
    _spoken(live, beat, *(item.id for item in beat.then.board), "t3c1kc",
            "ask: Looking at that one, what is it about and what type is it?")
    lines = _texts(publisher)
    case = beat.cases[0].text
    t2, t3 = "How marks are awarded", "Step 1: Topic, type and tense"
    # t2's heading, its notes, then t3's heading and its case: never a case before them.
    assert _at(lines, t2) < _at(lines, "Content: accuracy") < _at(lines, t3) < _at(lines, case)
    # The question right under its case: nothing between them.
    question = _question_lines(lines)
    case_lines = lines[_at(lines, case) : lines.index(question[0])]
    assert " ".join(line["text"] for line in case_lines) == " ".join(case.split())
    # Each of its lines names where the case begins.
    assert {line.get("caseTop") for line in question} == {round(case_lines[0]["y"], 1)}


def test_a_case_the_tutor_never_led_to_goes_up_right_above_its_question() -> None:
    """t3c2k, case first: the model forgot the case's token. It goes up as the question is
    asked, under t3's heading, right above the question line."""
    live, publisher = _session()
    beat = _session_to(live, "t3c2k")
    assert [item.id for item in beat.cases] == ["t3c2kc"]
    _spoken(live, beat, "ask: What tense would you use for that image?")
    lines = _texts(publisher)
    case = beat.cases[0].text
    assert lines[0]["text"] == "Step 1: Topic, type and tense"
    question = _question_lines(lines)
    assert " ".join(line["text"] for line in lines[1 : lines.index(question[0])]) == " ".join(
        case.split()
    )
    assert {line.get("caseTop") for line in question} == {round(lines[1]["y"], 1)}


def test_a_check_put_as_an_instruction_has_its_case_up_before_the_floor_is_theirs() -> None:
    """t1k, as the session's turn put it: "Take that learner ... and tell me what you would
    say to them instead." No question mark, so no question line; the model wrote no case
    token. The case goes up at the turn's end, after the notes, before the learner answers."""
    live, publisher = _session()
    beat = _session_to(live, "t1k")
    assert [item.id for item in beat.cases] == ["t1kc"]
    text = ("You named it. So your job is to select the main features. Take that learner who "
            "wants to read every label one by one, and tell me what you would say instead.")

    async def run() -> None:
        live.current = beat
        await live.prepare_turn(beat)
        for token in (item.id for item in beat.board):
            await live.board_token(token)
        await live.tutor_final(text, interrupted=False, owner=beat)

    asyncio.run(run())
    lines = _texts(publisher)
    case = beat.cases[0].text
    assert " ".join(line["text"] for line in lines[_at(lines, case) :]) == " ".join(case.split())
    assert live.engine.floor_open and live.engine.pending_check == "t1k"


def test_a_question_on_a_picture_names_where_the_picture_begins() -> None:
    """A picture case goes up before the turn that shows it, the turn's first audio held
    for it: its question names the picture's top, so the camera keeps both in view."""
    from test_turn_preparation import CLAIM, _plan
    from tutor_agent.lesson.pedagogy import Credit

    live, publisher = _live(_plan("picture"))

    async def run() -> None:
        to_check(live.engine)
        live.engine.credit((Credit("s2c1k.1", CLAIM, 1, "claimed"),), 1)
        live.user_turn(ANSWER)
        selected = accept_assessment(live.engine, live.current, judged(live, "correct"))
        live.current = selected
        assert selected.then.case.kind == "picture" and not selected.cases
        await live.prepare_turn(selected)
        live._turn_text = "[[ask: Where does the line stay level?]] Where does the line stay level?"
        await live.board_token("ask: Where does the line stay level?")

    asyncio.run(run())
    commands = [c for _at, batch in publisher.boards for c in batch]
    [picture] = [c for c in commands if c.get("op") == "image"]
    question = [c for c in commands if str(c.get("text", "")).startswith("Question:")]
    assert question and {c.get("caseTop") for c in question} == {round(picture["y"], 1)}


def test_a_place_turn_that_asks_about_them_anyway_still_puts_its_case_up() -> None:
    """The place turn offers t1c1k's case. The opening offers no personal question (TCY,
    6 Nov 2026: "there is not a clear starting point"): one asked anyway is refused, the
    check opens as heard, and its case goes up before they answer."""
    live, publisher = _session()
    engine = live.engine
    engine.open_with(engine.blueprint.opening_question, greeting="Hi Asha.")
    beat = engine.on_learner("Honestly a bit nervous.")
    beat = accept_assessment(engine, beat, json.dumps({"claims": [], "credits": []}))
    assert beat.kind == "place" and [item.id for item in beat.cases] == ["t1c1kc"]
    asked = "What makes you nervous about it?"

    async def run() -> None:
        live.current = beat
        await live.prepare_turn(beat)
        await live.tutor_final(f"That makes sense. {asked}", interrupted=False, owner=beat)

    live._intent = "answer"
    engine.followup_delivered(beat, asked)
    asyncio.run(run())
    assert engine.pending_kind != "personal" and engine.pending_check == beat.then.check_id
    assert publisher.boards and "t1c1kc" in engine.revealed


# -- a case with other ink under it before its question ----------------------------------


def _response_on_to_a_case(engine: LessonEngine) -> Beat:
    """s1 taught and its last question answered right: the response, not yet spoken, goes
    on to s2's brief chunks, said in passing with their notes, then s2's case and check."""
    turn = speak(engine, engine.opening())
    for _ in range(30):
        if turn.next_beat is not None:
            turn = speak(engine, turn.next_beat)
            continue
        beat = engine.on_learner(ANSWER)
        beat = accept_assessment(engine, beat, judgment(engine, beat, "correct"))
        if beat.then is not None and beat.then.case is not None:
            return beat
        turn = speak(engine, beat, "Yes. What do you think?")
    raise AssertionError("no response went on to a case")


def _ink(live: LiveLesson, publisher: InkPublisher, *tokens: str) -> tuple[Beat, list]:
    async def run() -> Beat:
        beat = _response_on_to_a_case(live.engine)
        await live.begin(beat)
        for token in tokens:
            if is_ask_token(token):
                live._turn_text += f" [[{token}]] {ask_form(token)}"
            await live.board_token(token)
        return beat

    beat = asyncio.run(run())
    return beat, [commands for _at, commands in publisher.boards]


def test_a_case_led_to_right_above_its_question_is_not_marked() -> None:
    live, publisher = _live()
    beat, batches = _ink(live, publisher, "s2b1", "s2c3kc", QUESTION)
    assert [item.id for item in beat.cases] == ["s2c3kc"]
    assert str(batches[-1][0].get("text", "")).startswith("Question:")
    assert not any(c.get("op") == "highlight" for batch in batches for c in batch)


def test_a_question_asked_on_a_case_left_behind_points_back_at_it_after_its_own_ink() -> None:
    """The case went up as the tutor led to it, then the tutor wrote a note of its own under
    it before the question: the pen points back at the case's first words after the
    question's own ink, and the question names where the case begins."""
    live, publisher = _live()
    beat, batches = _ink(
        live, publisher, "s2c3kc", "note: Pause where one thought ends", QUESTION,
    )
    case = beat.then.case.text
    first = next(c for batch in batches for c in batch
                 if c.get("op") == "text" and c["text"] in case)
    question = next(i for i, batch in enumerate(batches)
                    if any(str(c.get("text", "")).startswith("Question:") for c in batch))
    assert question == len(batches) - 2
    assert {c.get("caseTop") for c in batches[question] if c.get("op") == "text"} == {
        round(first["y"], 1)
    }
    [stroke] = batches[-1]
    assert stroke["op"] == "highlight"
    assert stroke["points"][0]["y"] < first["y"] < stroke["points"][0]["y"] + first["fontSize"]
    words = " ".join(first["text"].split()[:POINT_WORDS])
    assert words == " ".join(case.split()[:POINT_WORDS])


def test_the_tutors_own_example_that_repeats_one_up_is_not_kept_as_its_own() -> None:
    """The session's t1c2k response put the holiday accommodation example up, and the tutor
    wrote it again as its own example: the board refused it as already up, yet it was kept
    as the tutor's own, and the notes printed it a second time under "Also on the board". It
    is refused as a line already up, and kept nowhere."""
    live, publisher = _session()
    beat = _session_to(live, "t1k")
    [example] = beat.examples
    _spoken(live, beat, example.id, f"example: {example.text.upper()}")
    first = " ".join(example.text.split()[:4])
    assert sum(c.get("text", "").startswith(first) for c in _texts(publisher)) == 1
    assert live.engine._adhoc_texts == []
