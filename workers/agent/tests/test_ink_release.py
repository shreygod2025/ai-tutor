"""Ink keeps pace with the voice: a marker's board operation runs on the board's own queue,
is drawn when the learner hears its sentence, is written over what is left of that
sentence, never waits on a checkpoint save, and is never drawn for a sentence the voice
was stopped before (ADR-049)."""

from __future__ import annotations

import asyncio
import gc
import logging
import time

import pytest

from support import BRAIN, PUBLISH_BUDGET_SECONDS, InkPublisher, Word, _lines, _timeline
from tutor_agent.checkpoint import CheckpointWriter
from tutor_agent.continuous_board import ContinuousBoard
from tutor_agent.livekit_session import SessionTaskOwner, TutorCaptionOutput
from tutor_agent.speech_markers import (
    UNHEARD_BEFORE_SENTENCE,
    SpeechMarkerTimeline,
)

#: The checkpoint save the board must not wait on.
SLOW_SAVE_SECONDS = 1.0

@pytest.fixture(autouse=True)
def _no_collection_due() -> None:
    """These tests time ink against the wall clock within ``PUBLISH_BUDGET_SECONDS``. A
    full garbage collection the tests before them left due (about 100 ms on the whole
    suite's heap) runs here, never inside a measured span."""
    gc.collect()


def test_ink_is_published_at_once_while_its_checkpoint_save_takes_a_second(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)
    publisher = InkPublisher()
    board = ContinuousBoard(publisher)
    saves: list[float] = []

    async def save(_full):
        await asyncio.sleep(SLOW_SAVE_SECONDS)
        saves.append(time.monotonic())

    async def write(token):
        await board.write(f"The note for {token}")

    async def run():
        lesson, ink = SessionTaskOwner(), SessionTaskOwner()
        # As the session wires it: the board asks the one writer for a save, never waits.
        writer = CheckpointWriter(save)
        board.on_change = writer.request
        output = TutorCaptionOutput(
            publisher, lesson.enqueue, write_board=write, speak_notes=False,
            board_schedule=ink.enqueue, playout_lead_s=0.0,
        )
        timeline = SpeechMarkerTimeline()
        timeline.feed("[[a]]Heat lifts water. [[b]]Then it cools. [[c]]And it rains.")
        timeline.finish()
        output.set_timeline(timeline)
        heard = []
        for words in ("Heat ", "lifts water. Then ", "it cools. And "):
            heard.append(time.monotonic())
            await output.capture_text(words)
            await asyncio.sleep(0.1)
        await ink.after(asyncio.sleep(0))
        published = [at for at, _commands in publisher.boards]
        await lesson.close()
        await writer.flush()
        return heard, published

    heard, published = asyncio.run(run())
    # Each note left within the budget of its marker, though every save took a second.
    assert len(published) == 3
    for at_heard, at_published in zip(heard, published, strict=True):
        assert at_published - at_heard < PUBLISH_BUDGET_SECONDS
    runs = _lines(caplog, "ink_run")
    assert [r["token"] for r in runs] == ["a", "b", "c"]
    assert all(int(r["queue_ms"]) < PUBLISH_BUDGET_SECONDS * 1000 for r in runs)
    # The operation waited on no save: it asked the writer for one.
    assert all("save_ms" not in r and r["saves_queued"] == "1" for r in runs)
    # The writer saved after the ink; a burst shares writes.
    assert saves and saves[0] > published[-1]
    assert len(saves) <= 3


def test_a_marker_heard_ahead_of_its_sentence_is_drawn_when_the_sentence_is_heard(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)
    publisher = InkPublisher()
    board = ContinuousBoard(publisher)
    long_note = (
        "Water vapour cools as it rises, condenses on dust into droplets, "
        "and the droplets gather into the clouds we see from the ground"
    )

    async def write(token):
        await board.write(long_note if token == "s1b2" else f"Note {token}")

    lead = 0.1
    second = (0.6, 1.0)  # the second sentence starts 0.6 s into the audio, ends at 1.0 s

    async def run():
        ink = SessionTaskOwner()
        output = TutorCaptionOutput(
            publisher, ink.enqueue, write_board=write, speak_notes=False,
            board_schedule=ink.enqueue, playout_lead_s=lead,
        )
        output.set_timeline(_timeline(
            "[[s1b1]]Heat lifts water up. [[s1b2]]Then it cools down.", [(0.0, 0.3), second]
        ))
        started = time.monotonic()
        await output.capture_text(Word("Heat ", 0.0))
        await output.capture_text(Word("lifts water up. ", 0.2))
        # The synchronizer lets the next word out across the silence before its sentence.
        await asyncio.sleep(0.3)
        await output.capture_text(Word("Then ", time.monotonic() - started))
        await output.capture_text(Word("it cools down.", time.monotonic() - started))
        output.flush()  # every word was heard: nothing is cut
        await ink.after(asyncio.sleep(0))
        return started

    started = asyncio.run(run())
    (first_at, first), (second_at, second_batch) = publisher.boards
    assert abs(first_at - (started + lead)) < PUBLISH_BUDGET_SECONDS
    # Held until its sentence is heard, not drawn as its first word was let out early.
    assert second_at - started >= second[0] + lead - 0.01
    assert second_at - started < second[0] + lead + PUBLISH_BUDGET_SECONDS
    # Written over its sentence's measured span, split across its rows by characters.
    rows = [command for command in second_batch if command["op"] == "text"]
    assert len(rows) >= 2
    span_ms = round((second[1] - second[0]) * 1000)
    assert abs(sum(row["revealMs"] for row in rows) - span_ms) <= len(rows)
    chars = sum(len(row["text"]) for row in rows)
    for row in rows:
        assert abs(row["revealMs"] - span_ms * len(row["text"]) / chars) <= 1
    # The board keeps the commands without it: a later redraw is not timed by this sentence.
    assert all("revealMs" not in command for command in board.commands)
    heard = {line["token"]: line for line in _lines(caplog, "ink_heard")}
    assert heard["s1b2"]["sentence"] == "1" and int(heard["s1b2"]["hold_ms"]) > 0
    runs = {line["token"]: line for line in _lines(caplog, "ink_run")}
    assert runs["s1b2"]["reveal"] == "measured" and runs["s1b2"]["reveal_ms"] == str(span_ms)


def test_ink_for_a_sentence_the_voice_was_stopped_before_is_never_drawn(caplog):
    caplog.set_level(logging.INFO, logger=BRAIN)
    publisher = InkPublisher()
    board = ContinuousBoard(publisher)

    async def write(token):
        await board.write(f"Note {token}")

    async def run():
        ink = SessionTaskOwner()
        output = TutorCaptionOutput(
            publisher, ink.enqueue, write_board=write, speak_notes=False,
            board_schedule=ink.enqueue, playout_lead_s=0.05,
        )
        output.set_timeline(_timeline(
            "[[s1b1]]Heat lifts water up. [[s1b2]]Then it cools down.",
            [(0.0, 0.3), (0.9, 1.3)],
        ))
        await output.capture_text(Word("Heat ", 0.0))
        await output.capture_text(Word("lifts water up. Then ", 0.35))
        output.flush()  # the learner spoke over the tutor in the silence before it
        await ink.after(asyncio.sleep(0))

    asyncio.run(run())
    assert [commands[0]["text"] for _at, commands in publisher.boards] == ["Note s1b1"]
    (cut,) = [u for u in _lines(caplog, "ink_unheard") if u["token"] == "s1b2"]
    assert cut["reason"] == UNHEARD_BEFORE_SENTENCE and cut["sentence"] == "1"


def test_a_parts_heading_and_its_first_note_go_out_in_one_batch():
    publisher = InkPublisher()
    board = ContinuousBoard(publisher)

    async def run():
        async with board.together():
            await board.heading("Thought groups")
            await board.write("A pause marks the end of a phrase")
        await board.write("Another note")

    asyncio.run(run())
    batches = [[c["text"] for c in commands] for _at, commands in publisher.boards]
    assert batches == [["Thought groups", "A pause marks the end of a phrase"], ["Another note"]]
    assert [c["text"] for c in board.commands] == [
        "Thought groups", "A pause marks the end of a phrase", "Another note",
    ]


#: The turn as the voice node hands it on: each sentence with the space after it, or each
#: as the lesson releases it, the space before (each then sent to the voice as it comes).
SPOKEN = {
    "spaced": [
        "[[s1b1]]Heat lifts water up. ",
        "[[s1b2]]Then vapour cools down. ",
        "[[s1b3]]Where does rain go next? ",
    ],
    "released": [
        "[[s1b1]]Heat lifts water up.",
        " [[s1b2]]Then vapour cools down.",
        " [[s1b3]]Where does rain go next?",
    ],
}


@pytest.mark.parametrize("pieces", sorted(SPOKEN))
def test_a_marker_is_drawn_within_a_word_of_its_sentences_start_on_livekits_clock(
    caplog, pieces,
):
    """End to end on LiveKit's own synchronizer: the voice's measured sentences pace the
    released words, and each marker's ink is drawn when its sentence starts playing, within
    one word, whatever silence comes before the sentence, and however the text reached the
    voice."""
    from livekit.agents import APIConnectOptions, tokenize
    from livekit.agents.types import USERDATA_TIMED_TRANSCRIPT
    from livekit.agents.voice.transcription._speaking_rate import SpeakingRateDetector
    from livekit.agents.voice.transcription.synchronizer import (
        _SegmentSynchronizerImpl,
        _TextSyncOptions,
    )

    from support import ScriptedSocket, _pooled, event, make_tts, pcm
    from tutor_agent.voice_pauses import PAUSES

    caplog.set_level(logging.INFO, logger=BRAIN)
    #: About a third of a second a word, as Mulberry speaks.
    words_seconds = 0.3
    spoken = SPOKEN[pieces]
    drawn: dict[str, float] = {}

    async def run():
        engine = make_tts()
        rate = engine.sample_rate
        timeline = SpeechMarkerTimeline()
        visible = [timeline.feed(text) for text in spoken]
        timeline.finish()
        audio = [
            b"\x01\x00" * int(rate * words_seconds * len(text.split())) for text in visible
        ]
        ws = ScriptedSocket([[pcm(data), event({"type": "done"})] for data in audio])
        _pooled(engine, ws)
        PAUSES.clear()
        PAUSES.before(visible[2])  # the question is owed its pause
        stream = engine.stream(conn_options=APIConnectOptions(max_retry=0))
        for text in visible:
            stream.push_text(text)
            await asyncio.sleep(0)  # the voice takes each piece as it comes
        stream.end_input()
        frames = [item.frame async for item in stream]
        await stream.aclose()
        await engine.aclose()

        ink = SessionTaskOwner()
        finished = asyncio.get_running_loop().create_future()

        async def write(token):
            drawn[token] = time.monotonic()

        class Output(TutorCaptionOutput):
            def flush(self):
                super().flush()
                if not finished.done():
                    finished.set_result(None)

        output = Output(
            InkPublisher(), ink.enqueue, write_board=write, speak_notes=False,
            board_schedule=ink.enqueue, playout_lead_s=0.0,
        )
        output.set_timeline(timeline)
        impl = _SegmentSynchronizerImpl(
            _TextSyncOptions(
                speed=1.0,
                hyphenate_word=tokenize.basic.hyphenate_word,
                word_tokenizer=tokenize.basic.WordTokenizer(
                    retain_format=True, ignore_punctuation=False, split_character=True
                ),
                speaking_rate_detector=SpeakingRateDetector(),
            ),
            next_in_chain=output,
        )
        sentences = []
        for frame in frames:
            for record in frame.userdata.get(USERDATA_TIMED_TRANSCRIPT, []):
                timeline.place(record)
                if str(record) != " ":
                    sentences.append(record.tutor_sentence)
                impl.push_text(record)
            impl.push_audio(frame)
        impl.end_text_input()
        impl.end_audio_input()
        started = time.monotonic()
        impl.on_playback_started(time.time())
        await asyncio.wait_for(finished, timeout=30)
        await ink.after(asyncio.sleep(0))
        await impl.aclose()
        return started, sentences, visible

    started, sentences, visible = asyncio.run(run())
    assert len(sentences) == 3 and sentences[2].start_s > sentences[1].end_s + 0.5
    for token, sentence, text in zip(("s1b1", "s1b2", "s1b3"), sentences, visible, strict=True):
        one_word = sentence.length_s / len(text.split())
        late = drawn[token] - (started + sentence.start_s)
        assert -0.02 <= late <= one_word, (token, late, one_word)


def test_markers_side_by_side_before_one_sentence_are_written_one_after_another(caplog):
    # Live, 9 Nov 2026, session 7185fde0: five notes of a part said in passing were heard
    # at offset 0 of one sentence and went up at one instant, each written over the whole
    # sentence, the pen on the last; so did a list's seven lines. Each is now written in
    # turn over its share of what is left of the sentence.
    caplog.set_level(logging.INFO, logger=BRAIN)
    publisher = InkPublisher()
    board = ContinuousBoard(publisher)

    async def write(token):
        await board.write(f"Note {token}")

    lead = 0.05
    sentence = (0.0, 0.9)

    async def run():
        ink = SessionTaskOwner()
        output = TutorCaptionOutput(
            publisher, ink.enqueue, write_board=write, speak_notes=False,
            board_schedule=ink.enqueue, playout_lead_s=lead,
        )
        output.set_timeline(_timeline(
            "[[a]] [[b]] [[c]] Heat lifts water, then it cools, and it rains.", [sentence],
        ))
        started = time.monotonic()
        await output.capture_text(Word("Heat ", 0.0))
        await output.capture_text(Word("lifts water, then it cools, and it rains.", 0.1))
        await asyncio.sleep(sentence[1] + lead + PUBLISH_BUDGET_SECONDS)
        output.flush()
        await ink.after(asyncio.sleep(0))
        return started

    started = asyncio.run(run())
    heard = _lines(caplog, "ink_heard")
    assert [line["token"] for line in heard] == ["a", "b", "c"]
    assert len({(line["sentence"], line["offset"]) for line in heard}) == 1
    at = [moment - started for moment, _commands in publisher.boards]
    assert len(at) == 3
    slot = (sentence[1] - sentence[0]) / 3
    for place, moment in enumerate(at):
        assert moment >= lead + place * slot - 0.01
        assert moment < lead + place * slot + PUBLISH_BUDGET_SECONDS
    runs = {line["token"]: line for line in _lines(caplog, "ink_run")}
    assert all(runs[token]["reveal_ms"] == str(round(slot * 1000)) for token in "abc")


def test_each_note_of_a_sentence_is_written_over_its_own_words_up_to_the_next(caplog):
    # Local, 10 Nov 2026, session cc1fbcd4 on 969098e: "That visual can be a graph, a
    # chart, a table, a map, a diagram or a photograph." had a token before each item, and
    # each row was written over the whole rest of the sentence (5252, 4502, 3752, 3001, 2501
    # and 1251 ms). Every row was still being written when the next was due, so the board
    # squeezed it into penCatchUpMs: a word went up slowly, then snapped whole. Each row is
    # now written over its own words, up to where the next one is due.
    caplog.set_level(logging.INFO, logger=BRAIN)
    publisher = InkPublisher()
    board = ContinuousBoard(publisher)

    async def write(token):
        await board.write(f"Note {token}")

    sentence = (0.0, 1.2)
    timeline = _timeline("That visual can be [[a]]a graph, [[b]]a chart or [[c]]a map.", [sentence])

    async def run():
        ink = SessionTaskOwner()
        output = TutorCaptionOutput(
            publisher, ink.enqueue, write_board=write, speak_notes=False,
            board_schedule=ink.enqueue, playout_lead_s=0.0,
        )
        output.set_timeline(timeline)
        for words, played in (
            ("That visual can be ", 0.0), ("a graph, ", 0.4), ("a chart or ", 0.7), ("a map.", 1.0),
        ):
            await output.capture_text(Word(words, played))
        await asyncio.sleep(sentence[1] + PUBLISH_BUDGET_SECONDS)
        output.flush()
        await ink.after(asyncio.sleep(0))

    asyncio.run(run())
    offsets = {line["token"]: int(line["offset"]) for line in _lines(caplog, "ink_heard")}
    assert len(set(offsets.values())) == 3
    reveal = {line["token"]: int(line["reveal_ms"]) for line in _lines(caplog, "ink_run")}
    placed = timeline.sentence_of(offsets["a"])
    at = {token: placed.at(offset)[0] for token, offset in offsets.items()}
    assert reveal["a"] == round((at["b"] - at["a"]) * 1000)
    assert reveal["b"] == round((at["c"] - at["b"]) * 1000)
    assert reveal["c"] == round(placed.at(offsets["c"])[1] * 1000)
    # One after another over the rest of the sentence: no two rows claim the same words.
    assert abs(sum(reveal.values()) - round(placed.at(offsets["a"])[1] * 1000)) <= 2
    rows = [command["revealMs"] for _at, batch in publisher.boards for command in batch
            if command["op"] == "text"]
    assert rows == [reveal["a"], reveal["b"], reveal["c"]]
