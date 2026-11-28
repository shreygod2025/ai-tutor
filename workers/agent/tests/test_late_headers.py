"""A header block written partway through a turn is never spoken: not to the voice, not in
the journal, not beside the board's notes. The opening block's values stand.

Live, 3 Nov 2026, with Claude Haiku (run11, journal turn 15): the feedback on a correct
answer ran on into the next part, and the model wrote a second header block there. The
learner heard "...Let's move on to the next part. TONE: cheerful Fluency means keeping the
sentence moving.", and the journal kept "TONE: cheerful\\n[[s3b1]] Fluency means...": the
TONE line stood between two spans, after the opening block had been read and the stream
had gone on to the expression gate. Only the opening block was read for headers.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest

from support import ANSWER, _live, feedback_runs_on, judged, speak, to_check, unasked
from test_case_first import tried_first
from tutor_agent.lesson.response import accept_assessment
from tutor_agent.lesson.tone import LateHeaders, split_headers, without_late_headers
from tutor_agent.speech_markers import SpeechMarkerTimeline

FEEDBACK = (
    "Right, you've got it, Asha: skipping, adding or replacing a word lowers Content, and "
    "hesitating lowers Oral Fluency."
)
BRIDGE = "Let's move on to the next part."
IDEA = "Fluency means keeping the sentence moving."
PACE = "Fluency means a steady, natural pace."


def _ran_on() -> tuple[Any, str]:
    """A live lesson on a correct answer's feedback that goes straight on into an explain
    point that writes a note, and the id of that note: s2's first chunk, said in passing
    before s2 opens on its case (its check the document's own try-first, so a response
    goes on to it)."""
    live, _state, _waits = _live(plan=tried_first(feedback_runs_on()))
    engine = live.engine
    to_check(engine)
    for _ in range(40):
        beat = engine.on_learner(ANSWER)
        if beat.grades:
            live.current = beat
            selected = accept_assessment(engine, beat, judged(live, "correct"))
            then = selected.then
            if then is not None and then.board:
                assert selected.decision.action == "advance" and selected.decision.praise_allowed
                live.current = selected
                return live, then.board[0].id
            beat = selected
        turn = speak(engine, beat)
        while not engine.floor_open and turn.next_beat is not None:
            turn = speak(engine, turn.next_beat)
    raise AssertionError("no correct answer went on into a point that writes a note")


def _observed(note: str) -> str:
    """Run11's turn 15 as the journal kept it, with the spans the gate read."""
    return (
        f"<praise>{FEEDBACK}</praise> <speech>{BRIDGE}</speech>\n"
        f"TONE: cheerful\n<speech>[[{note}]] {IDEA}</speech> <speech>{PACE}</speech>"
    )


def _streamed(live: Any, chunks: list[str]) -> str:
    async def run() -> str:
        async def source():
            for chunk in chunks:
                yield chunk

        return "".join([piece async for piece in live.stream(source(), labelled=True)])

    return asyncio.run(run())


def _claude_chunks(text: str) -> list[str]:
    """The text in the small pieces Claude streams it in (a few characters each)."""
    sizes = (1, 6, 9, 4, 13, 7, 3, 11)
    chunks, at, turn = [], 0, 0
    while at < len(text):
        size = sizes[turn % len(sizes)]
        chunks.append(text[at : at + size])
        at, turn = at + size, turn + 1
    return chunks


def _words(text: str) -> str:
    return " ".join(text.split())


def test_the_observed_second_header_block_is_never_spoken_and_changes_nothing(caplog):
    live, note = _ran_on()
    with caplog.at_level(logging.INFO, logger="tutor-agent.brain"):
        out = _streamed(live, _claude_chunks(_observed(note)))
    assert "TONE" not in out and "TONE" not in live.generated_text
    assert _words(unasked(out)) == _words(f"{FEEDBACK} {BRIDGE} [[{note}]] {IDEA} {PACE}")
    # The board's note keeps its place before the sentence that says it, and the words the
    # caption timeline shows (what board_said reports beside the note) hold no header.
    assert f"[[{note}]] {IDEA}" in _words(out)
    shown = SpeechMarkerTimeline().feed(out)
    assert "TONE" not in shown and IDEA in shown
    # The opening's tone stands; the later value is logged and ignored.
    assert live.tone == "celebrate"
    late = [r.getMessage() for r in caplog.records if "header_late" in r.getMessage()]
    assert len(late) == 1 and "header=TONE" in late[0] and "value=cheerful" in late[0]


def test_every_chunk_boundary_drops_the_second_block():
    live, note = _ran_on()
    text = _observed(note)
    expected = _words(f"{FEEDBACK} {BRIDGE} [[{note}]] {IDEA} {PACE}")
    for chunks in [list(text), *([text[:at], text[at:]] for at in range(1, len(text)))]:
        live, _note = _ran_on()
        out = _streamed(live, chunks)
        assert _words(unasked(out)) == expected, chunks
        assert "TONE" not in live.generated_text, chunks


@pytest.mark.parametrize(
    ("text", "speech"),
    [
        # Inside a span, after the sentence before it ends.
        (f"{BRIDGE} TONE: cheerful [[s3b1]] {IDEA}", f"{BRIDGE} [[s3b1]] {IDEA}"),
        # At the start of a span.
        (f"<speech>{BRIDGE}</speech> <speech>TONE: cheerful {IDEA}</speech>", f"{BRIDGE} {IDEA}"),
        # A whole block on lines of its own, in any order, between two spans.
        (
            f"<speech>{BRIDGE}</speech>\nVERDICT: correct\nINTENT: goto s3\nTONE: excited\n"
            f"<speech>{IDEA}</speech>",
            f"{BRIDGE} {IDEA}",
        ),
        # After a marker that opens the sentence.
        (f"{BRIDGE} [[s3b1]] TONE: cheerful {IDEA}", f"{BRIDGE} [[s3b1]] {IDEA}"),
        # After a question, and a quoted full stop.
        (f'Ready? TONE: excited {IDEA}', f"Ready? {IDEA}"),
        (f'They said "stop." TONE: calm {IDEA}', f'They said "stop." {IDEA}'),
        # The stream ended inside the name or the value.
        (f"{BRIDGE} TON", BRIDGE),
        (f"{BRIDGE} TONE: chee", BRIDGE),
    ],
)
def test_a_header_further_on_is_dropped_wherever_it_starts(text, speech):
    assert _words(without_late_headers(text).replace("<speech>", "").replace("</speech>", "")) == (
        _words(speech)
    )
    found, rest = split_headers(f"TONE: celebrate\n{text}")
    assert found == {"TONE:": "celebrate"}  # the opening block's value stands
    assert "TONE" not in rest and "VERDICT" not in rest and "INTENT" not in rest


@pytest.mark.parametrize(
    "text",
    [
        # A header word inside a sentence, as the protocol does not write it.
        "Choose the right tone: polite and firm.",
        "Good. Tone: keep it polite and firm.",
        # The protocol's spelling, but not where a header line starts.
        "Write TONE: formal at the top of your plan.",
        # One capital letter at the end is a word, not a cut-off name.
        "That is the part. I",
    ],
)
def test_words_that_only_look_like_a_header_are_spoken(text):
    assert without_late_headers(text) == text


def test_a_value_held_across_chunks_is_released_whole_when_it_is_not_a_header():
    late = LateHeaders()
    out = "".join(late.feed(piece) for piece in ["Fine. I", " think", " so. T", "he end."])
    assert out + late.flush() == "Fine. I think so. The end."
    late = LateHeaders()
    out = "".join(late.feed(piece) for piece in ["Fine. ", "TO", "NE: c", "alm", " Go on."])
    assert out + late.flush() == "Fine. Go on."


def test_a_well_formed_turn_streamed_one_token_at_a_time_is_unchanged():
    """The DeepSeek shape: one token per chunk, one header block, several spans."""
    live, note = _ran_on()
    tokens = [
        "TONE", ":", " celebrate", "\n", "<", "praise", ">", "Right", ",", " Asha", ".",
        "</", "praise", ">", " <", "speech", ">", "Let", "'s", " move", " on", ".", "</",
        "speech", ">", " <", "speech", ">", "[[", note, "]]", " Fluency", " matters", ".",
        "</", "speech", ">",
    ]
    out = _streamed(live, tokens)
    assert _words(unasked(out)) == _words(
        f"Right, Asha. Let's move on. [[{note}]] Fluency matters."
    )
