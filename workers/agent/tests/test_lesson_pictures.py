"""A picture from the lesson is on the learner's screen before the tutor talks about it.

TCY (23 Oct 2026, A2): "look at the graph below" was said twelve to fifteen seconds before
the graph appeared. The browser now puts a picture up the moment it arrives and says so
(``media_ready``); the first audio of the turn that shows it waits for that receipt, at
most ``LIMITS.session.media.readyWaitMs`` after the picture went up. The model's
generation is never held: only the voice's first sound. A picture a check works on, or
the document's question asks about, is what the turn shows; a picture the turn talks
through as an example of the chunk it teaches goes up with the sentence that points to it
instead, and holds no first sound.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import pytest

from support import (
    ANSWER,
    PICTURE,
    answer,
    document_question,
    judged,
    live_for,
    picture_plan,
    to_check,
)
from tutor_agent.lesson import live as live_module
from tutor_agent.lesson.blueprint import BlueprintV3
from tutor_agent.lesson.compiler import unshown_media
from tutor_agent.lesson.prepare import omitted_at_publication
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.source import from_sources
from tutor_agent.limits import SESSION

ASSET = "asset-1"
BRAIN = "tutor-agent.brain"
#: The bound, shortened so the tests do not sit through it.
WAIT = 0.3


@pytest.fixture(autouse=True)
def short_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live_module, "READY_WAIT_S", WAIT)


def _shown(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage() for r in caplog.records
        if r.name == BRAIN and "event=media" in r.getMessage() and "what=shown" in r.getMessage()
    ]


def _picture_case() -> BlueprintV3:
    """The two-target lesson with the rainfall chart as the case the first target's second
    chunk's check works on: the turn that teaches that chunk shows it."""
    stored = picture_plan().model_dump(by_alias=True)
    chunk = stored["targets"][0]["chunks"][1]
    chunk["examples"] = []
    chunk["check"]["uses"] = "s1c2kc"
    chunk["check"]["case"] = {"id": "s1c2kc", "kind": "picture", "media": ["M1"],
                              "cites": ["P1"], "text": ""}
    return BlueprintV3.model_validate(stored)


async def _picture_beat() -> tuple[Any, Any, list[float]]:
    """A live lesson that has just begun the turn that shows the rainfall chart: the first
    target's opening turn, which says its first chunk in passing and teaches its second,
    then its check on the chart, up as the turn begins."""
    live, state = live_for(_picture_case())
    started: list[float] = []

    async def start_reply(_card: str, **_kwargs: Any) -> None:
        started.append(time.monotonic())

    live._start_reply = start_reply
    beat = live.engine.opening()
    assert beat is not None and [m.id for m in beat.media] == ["M1"]
    assert beat.then is not None and beat.then.check_id == "s1c2k"
    await live.begin(beat)
    return live, state, started


def _picture_ahead() -> BlueprintV3:
    """The two-target lesson with the rainfall chart on the second target instead: the
    document's own question about the chart, its practice. The turn that closes the first
    target goes on to that question, which shows the chart."""
    stored = picture_plan().model_dump(by_alias=True)
    stored["targets"][0]["chunks"][1]["examples"] = []
    stored["targets"][1].update(
        chunks=[], targetCheck=None, needs=[],  # left open when the first is put aside
        documentQuestions=[{
            **document_question(
                "s2q1", "Look at the rainfall chart. When does it rain steadily?",
                "From May to August.", stage="practice", accept=["May", "August"],
                criteria=["names May to August"],
            ),
            "media": ["M1"],
        }],
    )
    return BlueprintV3.model_validate(stored)


def answered(verdict: str) -> tuple[Any, Any, Any]:
    """The first target's mastery question answered and assessed (``verdict``): a right
    answer's feedback goes on to the second target, whose question shows the chart."""
    live, state = live_for(_picture_ahead())
    to_check(live.engine)
    answer(live.engine)  # the chunk's check: on to the document's mastery question
    live.user_turn(ANSWER)
    assert live.current.grades
    selected = accept_assessment(live.engine, live.current, judged(live, verdict))
    live.current = selected
    return live, state, selected


def test_the_bound_is_the_contracts():
    assert live_module.READY_WAIT_S == WAIT  # patched here; the module reads the limit
    assert SESSION["media"]["readyWaitMs"] > 0


def test_the_first_audio_waits_for_the_pictures_receipt(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run() -> None:
        live, state, _started = await _picture_beat()
        # Nothing written over it: its name is its alt text.
        drawn = ("image", {"title": "", "asset_id": ASSET, "alt": PICTURE})
        assert drawn in state.document.diagrams
        hold = asyncio.create_task(live.media_hold())
        await asyncio.sleep(0.05)
        assert not hold.done()  # no receipt yet: no sound
        live.media_ready(ASSET)
        await asyncio.wait_for(hold, timeout=WAIT)

    began = time.monotonic()
    asyncio.run(run())
    assert time.monotonic() - began < WAIT
    [line] = _shown(caplog)
    assert f"asset={ASSET}" in line and "before_speech=yes" in line and "receipt=ready" in line


def test_the_tutor_speaks_once_the_limit_has_passed(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run() -> float:
        live, _state, _started = await _picture_beat()
        began = time.monotonic()
        await live.media_hold()
        return time.monotonic() - began

    waited = asyncio.run(run())
    assert WAIT * 0.5 < waited < WAIT * 2
    [line] = _shown(caplog)
    assert "before_speech=no" in line and "receipt=none" in line


def test_a_media_error_ends_the_wait(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run() -> None:
        live, _state, _started = await _picture_beat()
        hold = asyncio.create_task(live.media_hold())
        await asyncio.sleep(0.02)
        live.media_ready(ASSET, ok=False)
        await asyncio.wait_for(hold, timeout=WAIT / 2)

    asyncio.run(run())
    [line] = _shown(caplog)
    assert "before_speech=no" in line and "receipt=error" in line


def test_a_picture_already_confirmed_holds_nothing():
    async def run() -> float:
        live, _state, _started = await _picture_beat()
        live.media_ready(ASSET)
        began = time.monotonic()
        await live.media_hold()
        return time.monotonic() - began

    assert asyncio.run(run()) < 0.05


def test_an_old_picture_never_holds_a_later_turn():
    async def run() -> None:
        live, _state, _started = await _picture_beat()
        # Up longer than the bound with no receipt: the same step taught again waits for
        # nothing, and nor does a learner's turn after it.
        live._media_drawn_at[ASSET] -= WAIT * 2
        await live.begin(live.current)
        began = time.monotonic()
        await live.media_hold()
        assert time.monotonic() - began < 0.05
        # Drawn just now but the turn was answered by the learner: a new turn shows
        # nothing of it until it is put up for that turn.
        live._media_drawn_at[ASSET] = time.monotonic()
        live._media_wanted = (ASSET,)
        live.user_turn("I think it rains most in July")
        began = time.monotonic()
        await live.media_hold()
        assert time.monotonic() - began < 0.05
        # And once a turn's first audio has gone, the picture holds nothing more.
        live._media_wanted = (ASSET,)
        live.media_ready(ASSET)
        await live.media_hold()
        live._media_wanted = ()
        await live.media_hold()

    asyncio.run(run())


def test_a_receipt_for_a_picture_the_lesson_does_not_have_is_ignored():
    async def run() -> None:
        live, _state, _started = await _picture_beat()
        live.media_ready("not-a-lesson-asset")
        assert "not-a-lesson-asset" not in live._media_receipts
        # A receipt that beats the board's save (the picture was published first) counts.
        live.media_ready(ASSET)
        assert live._media_receipts[ASSET][0] is True

    asyncio.run(run())


def test_the_model_generation_is_never_delayed_by_the_picture():
    async def run() -> None:
        began = time.monotonic()
        live, _state, started = await _picture_beat()
        # The model turn started at once, with no receipt: only playout is held.
        assert started and started[0] - began < WAIT / 2
        assert live._media_wanted == (ASSET,)

    asyncio.run(run())


def test_the_next_steps_picture_a_turn_goes_on_to_is_waited_for(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run() -> None:
        live, state, selected = answered("correct")
        assert selected.then is not None and [m.id for m in selected.then.media] == ["M1"]
        await live.prepare_turn(selected)
        assert f"diagram:{PICTURE}" in state.document.log
        assert live._media_wanted == (ASSET,)
        hold = asyncio.create_task(live.media_hold())
        await asyncio.sleep(0.05)
        assert not hold.done()
        live.media_ready(ASSET)
        await asyncio.wait_for(hold, timeout=WAIT)

    asyncio.run(run())
    [line] = _shown(caplog)
    assert "before_speech=yes" in line


def test_the_hold_is_set_when_the_header_lines_are_read_before_any_speech_reaches_the_voice():
    """The turn's board and pictures go up once its INTENT and TONE lines are read
    (``_prepare_unless_steering``), inside the stream and before its first sentence is
    yielded: the voice's ``media_hold`` before the first audio always finds the picture."""

    async def run() -> list[tuple[str, tuple[str, ...]]]:
        live, state, _selected = answered("correct")

        async def chunks():
            yield "INTENT: answer\nTONE: warm\n<speech>Exactly, it rises in July.</speech>"
            yield "<speech>Look at the chart. What do you see?</speech>"

        seen = [
            (str(piece), live._media_wanted)
            async for piece in live.stream(chunks(), labelled=True)
        ]
        assert f"diagram:{PICTURE}" in state.document.log
        return seen

    seen = asyncio.run(run())
    assert seen and all(wanted == (ASSET,) for _piece, wanted in seen)


def test_a_turn_that_agrees_to_a_move_shows_nothing_and_holds_nothing():
    async def run() -> None:
        live, state = live_for(_picture_ahead())
        to_check(live.engine)
        live.user_turn("Can we move on to the next bit?")
        assert live.current.grades
        # The private assessor reads a request to move on: code makes the move as it is
        # read, and the turn that agrees draws nothing of the next target, whose question
        # shows the chart.
        live.current = accept_assessment(live.engine, live.current, json.dumps({
            "verdict": "uncertain", "reason": "non_answer", "intent": "next",
            "navigationTarget": "s2",
            "metCriteria": [], "missingCriteria": [], "misconception": "",
            "evidence": "Can we move on to the next bit?",
        }))

        async def chunks():
            yield "TONE: warm\n<speech>Sure, moving on.</speech>"

        async for _piece in live.stream(chunks(), labelled=True):
            pass
        assert not any(line.startswith("diagram:") for line in state.document.log)
        assert live._media_wanted == ()
        moved = live.engine.pending_move()
        assert moved is not None and moved.target_id == "s2"
        assert [m.id for m in moved.media] == ["M1"]

    asyncio.run(run())


def test_a_rephrase_waits_for_no_picture():
    """The question put again in fresh words stays on the floor: nothing of the next
    target is shown, and its first sound waits for no picture."""
    async def run() -> None:
        live, state = live_for(_picture_ahead())
        to_check(live.engine)
        answer(live.engine)  # the chunk's check: on to the document's mastery question
        live.user_turn("I like pizza")
        selected = accept_assessment(live.engine, live.current, json.dumps({
            "verdict": "incorrect", "reason": "off_topic", "intent": "answer",
            "metCriteria": [], "missingCriteria": [], "misconception": "",
            "evidence": "I like pizza",
        }))
        live.current = selected
        assert selected.decision.action == "rephrase"
        await live.prepare_turn(selected)
        assert live._media_wanted == ()
        began = time.monotonic()
        await live.media_hold()
        assert time.monotonic() - began < 0.05

    asyncio.run(run())


def test_a_correction_that_goes_on_shows_the_next_question_s_picture_first():
    """A miss is met once and the lesson goes on in the same turn: the next target's
    question shows the chart, so the chart is on the screen before the turn speaks."""
    async def run() -> None:
        live, _state, selected = answered("incorrect")
        assert selected.decision.action == "correct"
        await live.prepare_turn(selected)
        assert live._media_wanted == (ASSET,)

    asyncio.run(run())


# -- pictures the learner would never see are listed, not left silent ---------------------


def _source(pages: list[dict[str, Any]]):
    return from_sources(pages, title="Describe Image", locale="en")


def test_a_picture_left_out_at_publication_is_in_the_prepare_result():
    pages = [
        {"id": "page-1", "title": "Page 1", "text": "Study the chart."},
        {
            "id": "page-2", "title": "Page 2", "text": "Describe it.",
            "omitted": [{"id": "M7", "reason": "could not be encoded"}],
        },
    ]
    [warning] = omitted_at_publication(pages)
    assert "M7" in warning and "Page 2" in warning and "could not be encoded" in warning


def test_a_picture_the_plan_never_shows_is_listed():
    from tutor_agent.limits import LESSON

    shown = {"id": "M1", "kind": "image", "assetId": "a1", "title": "Chart"}
    unplaced = {"id": "M2", "kind": "image", "assetId": "a2"}
    plan = BlueprintV3.model_validate({
        "schemaVersion": LESSON["blueprintSchemaVersion"], "compilerVersion": "test",
        "pedagogyVersion": "test", "sourceDigest": "d", "locale": "en", "title": "Charts",
        "goal": "Describe a chart",
        "sections": [{"blockIds": ["P1", "P2"], "treatment": "in_depth", "reason": "The chart.",
                      "targetIds": ["t1"]}],
        "targets": [{
            "id": "t1", "kind": "know", "capability": "Describe the chart",
            "evidence": "Names its main feature",
            "sources": [{"blockId": "P1", "role": "teach"}, {"blockId": "P2", "role": "teach"}],
            "chunks": [{"id": "t1c1",
                        "points": [{"id": "t1c1p1", "text": "Study the chart.", "cites": ["P1"]}],
                        "examples": [{"id": "t1c1x1", "kind": "picture", "media": ["M1"],
                                      "cites": ["P1"]}]}],
        }],
        "media": [shown, unplaced],
    })
    media = [
        {"id": "M1", "kind": "image", "assetId": "a1", "title": "Chart"},
        {"id": "M2", "kind": "image", "assetId": "a2"},
        {"id": "M3", "kind": "image", "assetId": "a3", "title": "Skipped figure"},
    ]
    source = _source([{
        "id": "page-1", "title": "Page 1",
        "text": (
            "Study the chart. {{media:M1}}\n\nAnother one. {{media:M2}}\n\n"
            "A third. {{media:M3}}"
        ),
        "media": media,
    }])
    warnings = unshown_media(plan, source)
    assert warnings == [
        "picture M2 is never shown: no chunk, document question or task shows or plays it",
        'picture M3 ("Skipped figure") is never shown: its block is not taught',
    ]


def test_a_picture_example_goes_up_as_it_is_pointed_to_and_holds_no_first_sound():
    """The chart as an example of the chunk the opening turn teaches: offered for its
    token, not up as the turn begins, and up once the tutor points to it."""

    async def run() -> None:
        live, state = live_for(picture_plan())
        beat = live.engine.opening()
        assert [key for key, _media in beat.pictures] == ["s1x1"]
        assert "begin that sentence with [[s1x1]]" in beat.card
        await live.begin(beat)
        assert live._media_wanted == ()
        assert not any(d[0] == "image" for d in getattr(state.document, "diagrams", []))
        assert f"diagram:{PICTURE}" not in state.document.log
        await live.board_token("s1x1")
        assert f"diagram:{PICTURE}" in state.document.log
        assert "s1x1" in live.engine.revealed

    asyncio.run(run())
