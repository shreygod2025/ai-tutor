"""What one long tutor turn puts on the data channel beside its voice.

Where LiveKit's media is TCP only (Railway), the voice and every envelope share one ordered
connection to the learner: whatever a stall holds back arrives in a burst (ADR-056). This
replays a 240-word turn (about 1470 characters, 96 seconds at 150 words a minute) through
the worker's real publisher: every word released to ``TutorCaptionOutput`` as the
synchronizer releases it, and a speech window every ``session.streamSyncChunkMs`` of audio.

It also replays the same turn, and a learner's 30-word answer, through the transcription
output LiveKit's ``RoomIO`` builds when the room has a text output, to measure the copy of
both that the room no longer publishes (``tutor_room_options``: ``text_output=False``):
the tutor's words as a ``Transcription`` packet carrying the utterance so far at every word
plus an ``lk.transcription`` text stream, and the learner's every interim transcript as a
packet and a stream of its own. Those bytes are counted as LiveKit's wire messages
(``DataPacket``), ours as the envelope's payload.

``python workers/agent/tests/test_datachannel_budget.py`` (``PYTHONPATH`` at
``workers/agent/src``) prints the messages and bytes by kind.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
import uuid
from collections import Counter
from types import SimpleNamespace
from typing import Any

from tutor_agent.limits import SESSION
from tutor_agent.livekit_session import TutorCaptionOutput, tutor_room_options
from tutor_agent.publish import EnvelopePublisher

SESSION_ID = "11111111-1111-4111-8111-111111111111"
#: A caption's fields besides its text (kind, topic, session, utterance, speaker, offset).
ENVELOPE_FIELDS_MAX_BYTES = 256
WORDS = 240
WORDS_PER_MINUTE = 150
SENTENCE = (
    "When you describe an image, begin with what the picture shows overall, then name two "
    "or three details that stand out, saying what each suggests about the situation and "
    "why the examiner rewards organised descriptions. "
)


class _Counting:
    def __init__(self) -> None:
        self.sent: list[tuple[str, bytes]] = []

    async def publish_data(self, data: bytes, *, reliable: bool = True, topic: str = "") -> None:
        self.sent.append((topic, bytes(data)))


def turn_words(count: int = WORDS) -> list[str]:
    words: list[str] = []
    while len(words) < count:
        words.extend(SENTENCE.split())
    return words[:count]


async def replay_long_turn() -> tuple[list[dict[str, Any]], list[int]]:
    """The envelopes one long turn publishes, in order, and each one's size in bytes."""
    participant = _Counting()
    room = type("Room", (), {"local_participant": participant})()
    publisher = EnvelopePublisher(room, SESSION_ID)
    queued: list[Any] = []
    output = TutorCaptionOutput(publisher, queued.append)
    words = turn_words()
    window_ms = float(SESSION["streamSyncChunkMs"])
    windows = math.ceil(len(words) / WORDS_PER_MINUTE * 60 * 1000 / window_ms)
    owed, emitted = 0.0, 0

    async def drain() -> None:
        while queued:
            await queued.pop(0)

    for index, word in enumerate(words):
        owed += windows / len(words)
        while owed >= 1 and emitted < windows:
            await publisher.publish_speech_window(round(window_ms * 1000))
            owed, emitted = owed - 1, emitted + 1
        await output.capture_text(word + (" " if index < len(words) - 1 else ""))
        await drain()
    while emitted < windows:
        await publisher.publish_speech_window(round(window_ms * 1000))
        emitted += 1
    output.flush()
    await drain()
    return [json.loads(data) for _t, data in participant.sent], [
        len(data) for _t, data in participant.sent
    ]


def measure() -> dict[str, Any]:
    envelopes, sizes = asyncio.run(replay_long_turn())
    messages: Counter[str] = Counter()
    size: Counter[str] = Counter()
    for envelope, length in zip(envelopes, sizes, strict=True):
        messages[envelope["kind"]] += 1
        size[envelope["kind"]] += length
    return {
        "words": WORDS,
        "chars": len(" ".join(turn_words())),
        "messages": sum(messages.values()),
        "bytes": sum(size.values()),
        "by_kind": {kind: [messages[kind], size[kind]] for kind in sorted(messages)},
    }


def test_a_long_turn_sends_its_words_twice_not_once_per_word() -> None:
    """The captions carry the turn's text once as it is heard and once in the final caption,
    and the browser's caption is the exact text at the end."""
    envelopes, sizes = asyncio.run(replay_long_turn())
    text = " ".join(turn_words())
    captions = [e for e in envelopes if e["kind"] == "CAPTION"]
    assert len(captions) == WORDS + 1
    assert captions[-1]["final"] and captions[-1]["text"] == text and "offset" not in captions[-1]
    assert sum(len(c["text"]) for c in captions) == 2 * len(text)
    # Linear in the turn: each caption is its words and one envelope's fields, never the
    # utterance so far.
    for envelope, length in zip(envelopes, sizes, strict=True):
        if envelope["kind"] == "CAPTION":
            assert length - len(envelope["text"].encode()) < ENVELOPE_FIELDS_MAX_BYTES


def test_a_long_turn_says_speaking_once_and_keeps_every_window_clock() -> None:
    envelopes, _ = asyncio.run(replay_long_turn())
    kinds = Counter(e["kind"] for e in envelopes)
    windows = math.ceil(WORDS / WORDS_PER_MINUTE * 60 * 1000 / SESSION["streamSyncChunkMs"])
    assert kinds["TURN_STATE"] == 1
    assert kinds["AUDIO_SYNC_TAG"] == kinds["CHARACTER_CUE"] == windows
    assert envelopes[0]["kind"] == "TURN_STATE" and envelopes[0]["state"] == "speaking"


def test_a_long_turn_stays_within_its_measured_budget() -> None:
    """Measured on this replay: 409,132 bytes in 1,201 messages with every window's own
    ``TURN_STATE`` and every caption whole, 170,671 in 882 now. The budget is that figure
    with a little room, so a change that grows it again is seen here."""
    measured = measure()
    assert measured["messages"] <= 882
    assert measured["bytes"] <= 175_000
    assert measured["chars"] >= 1400


# -- LiveKit's own transcription, which the room no longer publishes ----------------------

AGENT_IDENTITY = "agent-tutor"
LEARNER_IDENTITY = "student_learner"
#: A learner's answer, its interim transcripts one word longer each, as the realtime
#: recogniser sends them.
ANSWER_WORDS = 30


class _Writer:
    """``rtc.TextStreamWriter`` on the wire: a header, a chunk per write, a trailer."""

    def __init__(self, room: _LiveKitRoom, topic: str, sender: str, attributes: dict) -> None:
        from livekit.protocol import models

        self._room, self._sender, self._index = room, sender, 0
        self._id = str(uuid.uuid4())
        header = models.DataStream.Header(
            stream_id=self._id, timestamp=int(time.time() * 1000), topic=topic,
            mime_type="text/plain", attributes=attributes,
            text_header=models.DataStream.TextHeader(),
        )
        room.sent("lk.transcription", models.DataPacket(
            participant_identity=sender, stream_header=header,
        ))

    async def write(self, text: str) -> None:
        from livekit.protocol import models

        chunk = models.DataStream.Chunk(
            stream_id=self._id, chunk_index=self._index, content=text.encode(),
        )
        self._index += 1
        self._room.sent("lk.transcription", models.DataPacket(
            participant_identity=self._sender, stream_chunk=chunk,
        ))

    async def aclose(self, *, attributes: dict | None = None, **_: Any) -> None:
        from livekit.protocol import models

        self._room.sent("lk.transcription", models.DataPacket(
            participant_identity=self._sender,
            stream_trailer=models.DataStream.Trailer(stream_id=self._id, attributes=attributes),
        ))


class _LiveKitRoom:
    """A connected room in which the tutor and the learner each publish a microphone track,
    counting every message LiveKit's transcription output sends into it, by kind."""

    def __init__(self) -> None:
        from livekit import rtc

        microphone = rtc.TrackSource.SOURCE_MICROPHONE
        self.messages: Counter[str] = Counter()
        self.bytes: Counter[str] = Counter()
        voice = SimpleNamespace(sid="TR_tutor", source=microphone, track=None)
        self.local_participant = SimpleNamespace(
            identity=AGENT_IDENTITY, track_publications={"TR_tutor": voice},
            publish_transcription=self._publish_transcription, stream_text=self._stream_text,
        )
        learner = SimpleNamespace(
            identity=LEARNER_IDENTITY, attributes={},
            track_publications={"TR_learner": SimpleNamespace(sid="TR_learner", source=microphone)},
        )
        self.remote_participants = {LEARNER_IDENTITY: learner}

    def on(self, *_args: Any) -> None: ...

    def off(self, *_args: Any) -> None: ...

    def isconnected(self) -> bool:
        return True

    def sent(self, kind: str, packet: Any) -> None:
        self.messages[kind] += 1
        self.bytes[kind] += packet.ByteSize()

    async def _publish_transcription(self, transcription: Any) -> None:
        from livekit.protocol import models

        self.sent("Transcription", models.DataPacket(
            participant_identity=AGENT_IDENTITY,
            transcription=models.Transcription(
                transcribed_participant_identity=transcription.participant_identity,
                track_id=transcription.track_sid,
                segments=[
                    models.TranscriptionSegment(
                        id=s.id, text=s.text, start_time=s.start_time, end_time=s.end_time,
                        final=s.final, language=s.language,
                    )
                    for s in transcription.segments
                ],
            ),
        ))

    async def _stream_text(self, *, topic: str, sender_identity: str, attributes: dict,
                           **_: Any) -> _Writer:
        return _Writer(self, topic, sender_identity, attributes)


async def replay_livekit_transcription() -> dict[str, _LiveKitRoom]:
    """What LiveKit's room transcription output sends for the long tutor turn (its words as
    the synchronizer releases them) and for a learner's answer (an interim transcript a
    word longer each time, then the final), each into its own room."""
    from livekit.agents.voice.room_io._output import _ParticipantTranscriptionOutput

    tutor_room, learner_room = _LiveKitRoom(), _LiveKitRoom()
    tutor = _ParticipantTranscriptionOutput(
        room=tutor_room, is_delta_stream=True, participant=AGENT_IDENTITY,
    )
    words = turn_words()
    for index, word in enumerate(words):
        await tutor.capture_text(word + (" " if index < len(words) - 1 else ""))
    tutor.flush()
    learner = _ParticipantTranscriptionOutput(
        room=learner_room, is_delta_stream=False, participant=LEARNER_IDENTITY,
    )
    answer = turn_words(ANSWER_WORDS)
    for count in range(1, ANSWER_WORDS + 1):
        await learner.capture_text(" ".join(answer[:count]))
    learner.flush()
    await tutor.aclose()
    await learner.aclose()
    return {"tutor": tutor_room, "learner": learner_room}


def measure_livekit_transcription() -> dict[str, Any]:
    rooms = asyncio.run(replay_livekit_transcription())
    return {
        who: {
            "messages": sum(room.messages.values()),
            "bytes": sum(room.bytes.values()),
            "by_kind": {kind: [room.messages[kind], room.bytes[kind]] for kind in room.bytes},
        }
        for who, room in rooms.items()
    }


def test_the_room_no_longer_sends_livekits_own_copy_of_the_turn() -> None:
    """Measured on the same replay: LiveKit's room output sent the long tutor turn again in
    241 ``Transcription`` packets (193,677 bytes, each the utterance so far) and 242
    ``lk.transcription`` stream messages (15,582 bytes), 209,259 bytes in all beside our
    170,671, and a learner's 30-word answer in 31 packets and 93 stream messages (17,532
    bytes). With ``text_output=False`` ``RoomIO`` builds neither output, so a long turn's
    data channel carries our envelopes alone: 170,671 bytes where it carried 379,930."""
    assert tutor_room_options().get_text_output_options() is None
    measured = measure_livekit_transcription()
    tutor, learner = measured["tutor"], measured["learner"]
    # What is no longer sent: more than the turn's whole budget of our own again.
    assert tutor["bytes"] >= 200_000 and tutor["messages"] >= 2 * WORDS
    assert tutor["by_kind"]["Transcription"][1] > 10 * tutor["by_kind"]["lk.transcription"][1]
    assert learner["messages"] >= 4 * ANSWER_WORDS and learner["bytes"] >= 10_000


if __name__ == "__main__":
    print(json.dumps({
        "envelopes": measure(), "livekit_transcription_not_sent": measure_livekit_transcription(),
    }, indent=2))
