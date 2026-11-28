"""The worker's half of the ink-against-voice ledger: when a board marker is heard, how long
its ink queues before it is published, and which markers never fire. Logging only."""

from __future__ import annotations

import asyncio
import logging

from support import ANSWER, BRAIN, _lines, _live, speak
from tutor_agent.board_ledger import BoardLedger, parse_brain_line
from tutor_agent.continuous_board import ContinuousBoard
from tutor_agent.livekit_session import TutorCaptionOutput
from tutor_agent.speech_markers import (
    UNHEARD_CUT,
    UNHEARD_NO_FOLLOWING_WORD,
    SpeechMarkerTimeline,
)


class Publisher:
    session_id = "sess-ink"

    def __init__(self):
        self.boards = []

    async def publish_board(self, commands, *, replace):
        self.boards.append(commands)
        return f"seg-{len(self.boards)}"

    async def publish_caption(self, **kwargs):
        pass



def test_reached_gives_each_marker_its_letter_offset():
    timeline = SpeechMarkerTimeline()
    timeline.feed("[[a]]Hi there. [[b]]Next one.")
    timeline.finish()
    assert [(m.text, offset) for m, offset in timeline.reached("Hi ")] == [("a", 0)]
    assert timeline.reached("there. ") == []
    assert [(m.text, offset) for m, offset in timeline.reached("Next")] == [("b", 7)]
    assert timeline.audible == 11 and timeline.spoken == 14


def test_unheard_names_a_cut_marker_and_one_with_no_following_word():
    timeline = SpeechMarkerTimeline()
    timeline.feed("[[s1b1]]First idea. [[s1b2]]Second idea. [[s1b3]]")
    timeline.finish()
    assert [m.text for m in timeline.heard("First idea. ")] == ["s1b1"]
    unheard = timeline.unheard()
    assert [(u.marker.text, u.offset, u.reason) for u in unheard] == [
        ("s1b2", 9, UNHEARD_CUT),
        ("s1b3", 19, UNHEARD_NO_FOLLOWING_WORD),
    ]
    # It only reads: the marker still fires when its word is heard.
    assert [m.text for m in timeline.heard("Second")] == ["s1b2"]
    assert [u.marker.text for u in timeline.unheard()] == ["s1b3"]


def test_an_unheard_receipt_or_an_unfinished_text_is_a_cut():
    receipt = SpeechMarkerTimeline()
    receipt.feed("Which article fits? [[answered]]")
    receipt.finish()
    receipt.heard("Which ")
    assert [(u.marker.text, u.reason) for u in receipt.unheard()] == [("answered", UNHEARD_CUT)]
    # The text never finished: whether a word would have followed is not known.
    stream = SpeechMarkerTimeline()
    stream.feed("Intro. [[s1b2]]")
    assert [u.reason for u in stream.unheard()] == [UNHEARD_CUT]
    assert SpeechMarkerTimeline().unheard() == []


def test_a_heard_marker_logs_its_heard_time_queue_save_and_the_unheard_rest(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)
    publisher = Publisher()
    board = ContinuousBoard(publisher)

    asked = []
    # The board asks for a save and never waits for it.
    board.on_change = lambda: asked.append(1)

    async def write(token):
        await board.write(f"Note {token}")

    async def run():
        work = []
        output = TutorCaptionOutput(publisher, work.append, write_board=write, speak_notes=False)
        timeline = SpeechMarkerTimeline()
        timeline.feed("[[s1b1]]Heat lifts water. [[s1b2]]Then it cools.")
        timeline.finish()
        output.set_timeline(timeline)
        await output.capture_text("Heat lifts water.")
        output.flush()  # the voice stopped here
        for coroutine in work:
            await coroutine

    asyncio.run(run())

    heard = _lines(caplog, "ink_heard")
    assert [(h["token"], h["offset"], h["audible"]) for h in heard] == [("s1b1", "0", "14")]
    assert int(heard[0]["at_ms"]) > 0 and heard[0]["session"] == "sess-ink"
    (ran,) = _lines(caplog, "ink_run")
    assert ran["token"] == "s1b1" and ran["source_id"] == heard[0]["source_id"]
    assert ran["segments"] == "seg-1" and ran["shapes"] == "1" and ran["saves_queued"] == "1"
    assert asked == [1] and "save_ms" not in ran
    # Each figure is rounded to the millisecond on its own: a millisecond either way.
    assert int(ran["queue_ms"]) >= 0 and int(ran["at_ms"]) >= int(heard[0]["at_ms"]) - 1
    assert int(ran["total_ms"]) >= int(ran["queue_ms"]) - 2
    (unheard,) = _lines(caplog, "ink_unheard")
    assert unheard["token"] == "s1b2" and unheard["reason"] == UNHEARD_CUT
    assert (unheard["offset"], unheard["audible"], unheard["spoken"]) == ("14", "14", "25")


def test_a_marker_that_publishes_nothing_logs_no_run(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)
    publisher = Publisher()

    async def refuse(_token):
        return None

    async def run():
        work = []
        output = TutorCaptionOutput(publisher, work.append, write_board=refuse, speak_notes=False)
        timeline = SpeechMarkerTimeline()
        timeline.feed("[[s1b1]]Heat lifts water.")
        timeline.finish()
        output.set_timeline(timeline)
        await output.capture_text("Heat lifts water.")
        output.flush()
        for coroutine in work:
            await coroutine

    asyncio.run(run())
    assert [h["token"] for h in _lines(caplog, "ink_heard")] == ["s1b1"]
    assert _lines(caplog, "ink_run") == [] and _lines(caplog, "ink_unheard") == []


def test_ink_heard_on_a_beat_the_lesson_has_left_is_logged_dropped(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)

    async def run():
        live, _state, _waits = _live()
        speak(live.engine, live.engine.opening())
        live.current = live.engine.on_learner(ANSWER)
        queued = live.board_token("s1b1")
        live.current = live.engine.on_learner("I am not sure about that one")
        await queued

    asyncio.run(run())
    (dropped,) = _lines(caplog, "board_dropped")
    assert dropped["token"] == "s1b1" and dropped["reason"] == "beat changed"
    assert dropped["session"] == "test" and dropped["turn"]


def test_the_board_ledger_renders_left_lists_and_unheard_markers():
    ledger = BoardLedger("s")
    for line in (
        'brain event=list_left session=s turn=3 id=s2b1 lines=2,3 reason="not said"',
        "brain event=ink_unheard session=s utterance=tutor-1 token=s2b4 reason=cut offset=40 "
        "audible=12 spoken=80",
        'brain event=ink_unheard session=s utterance=tutor-1 token=s2b5 reason="no following '
        'word" offset=80 audible=80 spoken=80',
    ):
        assert ledger.feed(parse_brain_line(line))
    text = ledger.render()
    assert "[turn 3] **LEFT list**" in text and "(not said) lines 2,3 `[[s2b1]]`" in text
    assert "**UNHEARD marker**" in text
    assert "(cut) offset=40 audible=12 spoken=80 `[[s2b4]]`" in text
    assert "(no following word) offset=80 audible=80 spoken=80 `[[s2b5]]`" in text
    summary = ledger.summary()
    assert summary["drawn"] == {} and summary["refusals"] == {}
    assert summary["undrawn"] == {
        "LEFT (not said)": 1, "UNHEARD (cut)": 1, "UNHEARD (no following word)": 1,
    }
    assert "Never drawn: LEFT (not said) 1, UNHEARD (cut) 1, UNHEARD (no following word) 1" in text
