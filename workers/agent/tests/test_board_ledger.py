"""The board ledger: the board as the learner saw it, rebuilt from brain lines alone."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

from tutor_agent.board_ledger import BoardLedger, SpeechTrace, parse_brain_line
from tutor_agent.board_source import board_source_fields
from tutor_agent.continuous_board import ContinuousBoard
from tutor_agent.dev_transcript import start_board_ledger, stop_board_ledger
from tutor_agent.livekit_session import ClassroomState, TutorCaptionOutput

BRAIN = "tutor-agent.brain"


class Publisher:
    session_id = "sess-ledger"

    def __init__(self):
        self.calls = []

    async def publish_board(self, commands, *, replace):
        self.calls.append((commands, replace))

    async def publish_caption(self, **kwargs):
        pass


def _brain_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == BRAIN]


def _ledger_from(lines: list[str], session: str) -> BoardLedger:
    ledger = BoardLedger(session)
    for line in lines:
        fields = parse_brain_line(line)
        if fields:
            ledger.feed(fields)
    return ledger


async def _drive(document: ContinuousBoard) -> None:
    document.start_step("s1")
    await document.heading("Water cycle")
    await document.write("Heat lifts water as vapour.")
    await document.write("Heat lifts water as vapour.")  # refused: already on the board
    await document.diagram(
        "flow", title="Four stages", steps=["Evaporate", "Condense", "Precipitate", "Collect"],
        part=0,
    )
    for part in (1, 2, 3, 4):
        await document.diagram(
            "flow", title="Four stages",
            steps=["Evaporate", "Condense", "Precipitate", "Collect"], part=part,
        )
    await document.mark("circle", "Condense")
    await document.mark("underline", "nowhere on the board")
    document.start_step("s2")
    await document.heading("Clouds")  # nothing goes under it


def test_the_ledger_renders_the_board_in_draw_order_with_refusals_inline(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)
    publisher = Publisher()
    document = ContinuousBoard(publisher)
    turn = {"n": 3}
    document.context = lambda: {"turn": turn["n"], "beat": "teach", "segment": "s1"}
    asyncio.run(_drive(document))

    ledger = _ledger_from(_brain_lines(caplog), "sess-ledger")
    text = ledger.render()
    kinds = [(entry.kind, entry.refused) for entry in ledger.entries]
    assert kinds == [
        ("heading", ""),
        ("note", ""),
        ("note", "already on the board"),
        ("visual", ""),
        ("piece", ""), ("piece", ""), ("piece", ""), ("piece", ""),
        ("mark", ""),
        ("mark", "no line holds it"),
        ("heading", ""),
    ]
    assert '**heading** "Water cycle"' in text
    assert '**note** "Heat lifts water as vapour." col 1' in text
    assert '**REFUSED note** (already on the board) "Heat lifts water as vapour."' in text
    assert '**visual** "Four stages" flow part 0/5' in text
    assert '**piece** "Condense" flow part 2/5' in text
    assert '**mark** "Condense" circle on "Condense"' in text
    assert '**REFUSED mark** (no line holds it) "nowhere on the board"' in text
    # Every line carries the lesson's position, the clock and the document position.
    assert all(e.turn == "3" and e.beat == "teach" and e.t is not None for e in ledger.entries)
    assert all(e.y is not None for e in ledger.entries)
    assert ledger.entries[0].step == "s1" and ledger.entries[-1].step == "s2"
    pieces = [e for e in ledger.entries if e.kind == "piece"]
    assert pieces[0].y is not None and pieces[-1].y is not None
    # The summary names the learner's exact complaint: a heading with nothing under it.
    empty = ledger.empty_headings()
    assert [e.text for e in empty] == ["Clouds"]
    assert "Headings with nothing under them: 1" in text and '"Clouds"' in text
    summary = ledger.summary()
    assert summary["drawn"] == {"heading": 2, "note": 1, "visual": 1, "piece": 4, "mark": 1}
    assert summary["refusals"] == {"already on the board": 1, "no line holds it": 1}
    assert summary["marks"] == {"circle": 1}


def test_a_note_under_a_heading_of_the_same_words_fills_the_heading(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)
    document = ContinuousBoard(Publisher())

    async def run():
        document.start_step("s1")
        await document.heading("Content is the gatekeeper")
        await document.write("Content is the gatekeeper.")
        await document.write("Content is the gatekeeper.")

    asyncio.run(run())
    ledger = _ledger_from(_brain_lines(caplog), "sess-ledger")
    assert [(e.kind, e.refused) for e in ledger.entries] == [
        ("heading", ""), ("note", ""), ("note", "already on the board"),
    ]
    assert ledger.empty_headings() == []


def test_tokens_and_sentences_attach_to_the_lines_they_put_up():
    lines = [
        "brain event=begin session=s turn=2 kind=teach segment=s1",
        "brain event=board_tool session=s turn=2 t=1.0 op=heading step=s1 "
        'title="Articles" written=yes y=40',
        "brain event=board_tool session=s turn=2 t=1.1 op=write step=s1 role=note "
        'text="A before a consonant." written=yes col=1 y=108',
        'brain event=draw session=s turn=2 id=k1 kind=note whole=no text="A before a consonant."',
        'brain event=board_said session=s token=k1 text="Use a before a consonant sound."',
        "brain event=board_tool session=s turn=2 t=2.0 op=mark step=s1 kind=highlight "
        'phrase=consonant placed=yes on="A before a consonant." y=108 '
        'token="highlight: consonant"',
        'brain event=board_said session=s token="highlight: consonant" '
        'text="Look at consonant here."',
        "brain event=board session=s turn=2 token=k9 drawn=none "
        'reason="not listed on this card" listed=k1,k2',
        'brain event=note_refused session=s turn=2 text="a very long note the board never drew" '
        'reason="too long" words=9',
        "brain event=withheld session=s turn=2 id=t1.key where=board "
        'reason="before the reveal"',
    ]
    ledger = _ledger_from(lines, "s")
    heading, note, mark, refused, own, withheld = ledger.entries
    assert heading.token == "k1" and heading.said == "Use a before a consonant sound."
    assert note.token == "k1" and note.said == heading.said
    assert mark.token == "highlight: consonant" and mark.said == "Look at consonant here."
    assert refused.refused == "not listed on this card" and refused.token == "k9"
    # Text the board never drew is not in the ledger, only its length and reason.
    assert own.refused == "too long" and own.text == "" and "chars=37" in own.detail
    assert withheld.refused == "withheld before the reveal" and withheld.text == ""
    assert all(e.beat == "teach" and e.segment == "s1" and e.turn == "2" for e in ledger.entries)
    rendered = ledger.render()
    assert "a very long note" not in rendered and "t1.key" in rendered


def test_the_ledger_file_is_kept_current_from_the_brain_logger(tmp_path):
    handler = start_board_ledger(str(tmp_path), "sess-file")
    assert handler is not None
    try:
        mine = Publisher()
        mine.session_id = "sess-file"
        document = ContinuousBoard(mine)
        other = ContinuousBoard(Publisher())  # another session's board: not in this file

        async def run():
            await document.heading("Alpha")
            await other.heading("Beta")
            await document.write("Under alpha.")

        asyncio.run(run())
        path = tmp_path / "board-sess-file.md"
        text = path.read_text(encoding="utf-8")
        assert '**heading** "Alpha"' in text and '**note** "Under alpha."' in text
        assert "Beta" not in text
        assert not (tmp_path / "board-sess-file.md.tmp").exists()
    finally:
        stop_board_ledger(handler)
    assert handler not in logging.getLogger(BRAIN).handlers


def test_the_caption_sink_logs_the_sentence_each_token_was_heard_in(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)
    published: list[dict[str, object]] = []

    async def publish_caption(**kwargs: object) -> None:
        published.append(kwargs)

    publisher = SimpleNamespace(session_id="sess-cap", publish_caption=publish_caption)
    scheduled: list[object] = []
    written: list[str] = []

    async def write_board(text: str) -> None:
        written.append(text)

    output = TutorCaptionOutput(
        publisher, scheduled.append, write_board=write_board, speak_notes=False
    )

    async def exercise() -> None:
        await output.capture_text("First, the ")
        await output.capture_text("[[k1]] rule. ")
        await output.capture_text("Then [[k2]] the exception")
        output.flush()
        for coroutine in scheduled:
            await coroutine

    asyncio.run(exercise())
    assert written == ["k1", "k2"]
    said = [parse_brain_line(line) for line in _brain_lines(caplog)]
    said = [f for f in said if f and f["event"] == "board_said"]
    assert [(f["token"], f["text"]) for f in said] == [
        ("k1", "First, the rule."),
        ("k2", "Then the exception"),
    ]
    assert all(f["session"] == "sess-cap" for f in said)


def test_the_caption_sinks_queued_draws_keep_each_tokens_sentence(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)
    publisher = Publisher()
    document = ContinuousBoard(publisher)
    scheduled = []

    async def write_board(token):
        await document.write({"k1": "A consonant.", "k2": "A vowel."}[token])
        from tutor_agent.lesson.brain_log import brain

        brain("draw", session=publisher.session_id, id=token)

    output = TutorCaptionOutput(
        publisher, scheduled.append, write_board=write_board, speak_notes=False
    )

    async def exercise():
        # The ordered board queue can be occupied while captions keep arriving.
        await output.capture_text("[[k1]] Use a before a consonant. ")
        await output.capture_text("[[k2]] Use an before a vowel. ")
        output.flush()
        for coroutine in scheduled:
            await coroutine

    asyncio.run(exercise())
    ledger = _ledger_from(_brain_lines(caplog), publisher.session_id)
    assert [(entry.token, entry.said) for entry in ledger.entries] == [
        ("k1", "Use a before a consonant."),
        ("k2", "Use an before a vowel."),
    ]


def test_an_early_sentence_never_attaches_to_an_unrelated_drawn_note():
    ledger = _ledger_from([
        'brain event=board_tool session=s op=write text="An unrelated note." written=yes',
        'brain event=draw session=s id=other',
        'brain event=board_said session=s token=k1 text="The first rule."',
        'brain event=board_tool session=s op=write text="First rule." written=yes',
        'brain event=draw session=s id=k1',
    ], "s")
    unrelated, note = ledger.entries
    assert unrelated.said == ""
    assert note.said == "The first rule."


@pytest.mark.parametrize("boundary", ["clear", "restore"])
def test_pending_sentences_do_not_cross_a_board_replacement(boundary):
    ledger = _ledger_from([
        'brain event=board_said session=s token=k1 text="The old rule."',
        f'brain event=board_tool session=s op={boundary}',
        'brain event=board_tool session=s op=write text="New rule." written=yes',
        'brain event=draw session=s id=k1',
    ], "s")
    assert ledger.entries[-1].said == ""


def test_interleaved_sessions_cannot_borrow_each_others_pending_sentences():
    ledger = BoardLedger()
    for line in [
        'brain event=board_said session=one token=k1 text="The first session."',
        'brain event=board_tool session=two op=write text="Second session." written=yes',
        'brain event=draw session=two id=k1',
        'brain event=board_tool session=one op=write text="First session." written=yes',
        'brain event=draw session=one id=k1',
        'brain event=board_said session=two token=k1 text="The second session."',
    ]:
        ledger.feed(parse_brain_line(line))
    assert [entry.said for entry in ledger.entries] == [
        "The second session.", "The first session.",
    ]


def test_renamed_questions_and_inline_visuals_keep_their_source_token():
    ledger = _ledger_from([
        'brain event=board_said session=s token="ask: Which article?" text="Which article?"',
        'brain event=board_tool session=s op=write role=question text="Which article?"',
        'brain event=draw session=s id=ask3 token="ask: Which article?"',
        'brain event=board_said session=s token="flow: Steps | First | Next" '
        'text="These are the two steps."',
        'brain event=board_tool session=s op=piece kind=flow part=0 text=Steps',
        'brain event=board_tool session=s op=piece kind=flow part=1 text=First',
        'brain event=draw session=s token="flow: Steps | First | Next"',
    ], "s")
    question, title, piece = ledger.entries
    assert question.token == "ask3" and question.said == "Which article?"
    assert title.said == piece.said == "These are the two steps."


def test_the_actual_board_token_and_visual_paths_keep_caption_source_identity(caplog):
    from support import _live, speak

    caplog.set_level(logging.INFO, logger=BRAIN)

    async def exercise():
        live, state, _waits = _live()
        publisher = Publisher()
        publisher.session_id = live.session_id
        document = state.document = ContinuousBoard(publisher)
        await live.start()
        # The turn that ends on the lesson's first check: its question is what [[ask]] writes.
        beat = live.engine.opening()
        while beat.then is None or not beat.then.asks:
            beat = speak(live.engine, beat).next_beat
        await live.begin(beat)
        scheduled = []
        visual_state = SimpleNamespace(document=document, session_id=live.session_id)

        async def draw_visual(markup):
            await ClassroomState.draw_inline_visual(visual_state, markup)

        output = TutorCaptionOutput(
            publisher, scheduled.append, write_board=live.board_token,
            draw_board=draw_visual, speak_notes=False,
        )
        # The turn's text as the live stream holds it: the question said after its mark.
        live._turn_text = "[[ask: Which matters?]] Which matters most? "
        await output.capture_text("[[note: Leave gaps between thoughts.]] Leave gaps. ")
        await output.capture_text("[[ask: Which matters?]] Which matters most? ")
        await output.capture_text("<<flow: Stages | Start | End>> Follow the stages. ")
        output.flush()
        for coroutine in scheduled:
            await coroutine
        return live.session_id

    session = asyncio.run(exercise())
    ledger = _ledger_from(_brain_lines(caplog), session)
    own = next(entry for entry in ledger.entries if entry.kind == "own")
    question = next(entry for entry in ledger.entries if entry.kind == "question")
    # The flow said with its sentence; the turn's own list, taught and never written, went
    # up whole by code before its question (``board_owed``).
    visual = [
        entry for entry in ledger.entries
        if entry.kind in ("visual", "piece") and entry.text in ("Stages", "Start", "End")
    ]
    assert own.token.startswith("adhoc") and own.said == "Leave gaps."
    assert question.token.startswith("ask") and question.said == "Which matters most?"
    assert visual and all(entry.said == "Follow the stages." for entry in visual)
    owed = [entry for entry in ledger.entries if entry.status == "OWED"]
    assert [(entry.token, entry.extra["why"]) for entry in owed] == [
        ("s1b1", "question"), ("s1b2", "question"),
    ]


def test_an_ignored_ask_cannot_label_a_later_utterances_question(caplog):
    from tutor_agent.lesson.brain_log import brain

    caplog.set_level(logging.INFO, logger=BRAIN)
    publisher = Publisher()
    document = ContinuousBoard(publisher)
    scheduled = []
    calls = 0

    async def write_board(token):
        nonlocal calls
        calls += 1
        if calls == 1:
            return  # a personal check-in has no board question
        await document.write("Question: Which article?", flow=False)
        brain("draw", session=publisher.session_id, id="ask2", **board_source_fields())

    output = TutorCaptionOutput(
        publisher, scheduled.append, write_board=write_board, speak_notes=False
    )

    async def drain():
        queued = list(scheduled)
        scheduled.clear()
        for coroutine in queued:
            await coroutine

    async def exercise():
        await output.capture_text("[[ask]] How are you? ")
        output.flush()
        await drain()
        await output.capture_text("[[ask]] ")
        await drain()  # this question is drawn before its whole sentence is audible
        await output.capture_text("Which article fits? ")
        output.flush()
        await drain()

    asyncio.run(exercise())
    ledger = _ledger_from(_brain_lines(caplog), publisher.session_id)
    assert [(entry.token, entry.said) for entry in ledger.entries] == [
        ("ask2", "Which article fits?"),
    ]


@pytest.mark.parametrize("boundary", ["clear", "restore"])
def test_a_delayed_caption_callback_does_not_restore_old_speech_after_a_replacement(
    caplog, boundary,
):
    from tutor_agent.lesson.brain_log import brain

    caplog.set_level(logging.INFO, logger=BRAIN)
    publisher = Publisher()
    document = ContinuousBoard(publisher)
    scheduled = []

    async def write_board(token):
        await document.write("An old queued note.")
        brain("draw", session=publisher.session_id, id=token, **board_source_fields())

    output = TutorCaptionOutput(
        publisher, scheduled.append, write_board=write_board, speak_notes=False
    )

    async def exercise():
        await output.capture_text("[[k1]] The old turn. ")
        output.flush()
        if boundary == "clear":
            await document.clear()
        else:
            document._brain("restore", commands=0, blocks=0)
        for coroutine in scheduled:
            await coroutine
        # The queued marker's context is scoped to its callback.
        assert board_source_fields() == {}

    asyncio.run(exercise())
    ledger = _ledger_from(_brain_lines(caplog), publisher.session_id)
    assert ledger.entries[-1].token == "k1" and ledger.entries[-1].said == ""


def test_the_caption_sink_calls_receipt_handlers_before_queued_board_work():
    publisher = Publisher()
    scheduled = []
    captured = []
    drawn = []

    def write_board(token):
        captured.append((token, board_source_fields()))

        async def draw():
            drawn.append(board_source_fields())

        return draw()

    output = TutorCaptionOutput(
        publisher, scheduled.append, write_board=write_board, speak_notes=False
    )

    async def exercise():
        await output.capture_text("A useful hint. [[supported]] ")
        assert len(captured) == 1 and drawn == []
        assert board_source_fields() == {}
        output.flush()
        for coroutine in scheduled:
            await coroutine

    asyncio.run(exercise())
    assert captured[0][0] == "supported"
    assert captured[0][1] == drawn[0]


def test_the_speech_trace_names_why_each_segment_stopped():
    S = "brain event=speech session=s "
    lines = [
        S + "turn=1 t=0.5 what=created handle=h1 source=say",
        S + 'turn=1 t=0.6 what=started seg=1 first="Hello and welcome"',
        S + "turn=1 t=4.0 what=finished seg=1 chars=120 frames=40 audio_s=3.4",
        S + 'turn=2 t=9.0 what=started seg=2 first="Articles come before"',
        S + 'turn=2 t=10.2 what=barge_in heard="wait what" final=no trigger=transcript '
        "agent_state=listening",
        S + "turn=2 t=10.2 what=interrupted seg=2 chars=300 frames=12 audio_s=1.1",
        S + 'turn=3 t=15.0 what=started seg=3 first="Let me say that"',
        S + "turn=3 t=15.4 what=provider_error type=tts_error recoverable=no "
        "error=APIConnectionError lost_turns=0",
        S + "turn=3 t=15.4 what=error seg=3 chars=40 frames=0 audio_s=0.0 error=APIConnectionError",
        S + 'turn=4 t=20.0 what=started seg=4 first="One more time"',
        S + "turn=4 t=21.0 what=empty seg=4 chars=30 frames=0 audio_s=0.0",
    ]
    trace = SpeechTrace("s")
    for line in lines:
        trace.feed(parse_brain_line(line))
    stops = [(s.seg, s.stop.split(" ")[0], s.cause) for s in trace.segments]
    assert stops == [
        ("1", "finished", ""),
        ("2", "INTERRUPTED", 'barge-in (transcript) heard "wait what"'),
        ("3", "ERROR", ""),
        ("4", "EMPTY:", ""),
    ]
    rendered = trace.render()
    assert (
        'seg 2 [t=9.0s turn 2 chars=300 audio=1.1s] [say] "Articles come before"'
        " -> INTERRUPTED <- barge-in"
    ) in rendered
    assert "Stops: finished 1, INTERRUPTED 1, ERROR 1, EMPTY: 1" in rendered
