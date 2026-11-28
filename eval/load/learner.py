"""One simulated learner in a real lesson: joins the room, listens, and answers out loud.

The learner is audio only, like a phone with the screen off. It waits for the tutor to stop
speaking and hand over, plays a recorded sentence into its microphone track, and times how
long the tutor takes to start answering. What it says is one of TCY's sample recordings: the
load run measures the system, not the teaching, so a wrong answer is as good as a right one.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

#: The learner's microphone format, and the tutor audio the learner asks LiveKit for.
SAMPLE_RATE = 48000
FRAME_MS = 20
#: A received frame louder than this (int16 root mean square) is the tutor speaking.
VOICED_RMS = 250
#: The tutor has stopped when it has been quiet this long and has handed over the floor.
QUIET_SECONDS = 1.0
#: With no turn state seen, quiet alone hands over after this long.
QUIET_WITHOUT_STATE_SECONDS = 2.5
#: A turn the tutor has not started answering after this long is unanswered.
REPLY_TIMEOUT_SECONDS = 30.0
CONTROL_TOPIC = "tutor.control.v1"
LISTENING = "listening"


def load_clip(path: Path) -> bytes:
    """A recording as the microphone's format: 16-bit mono PCM at ``SAMPLE_RATE``."""
    import av

    pcm = bytearray()
    with av.open(str(path)) as container:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        for frame in container.decode(audio=0):
            for out in resampler.resample(frame):
                pcm += out.to_ndarray().tobytes()
        for out in resampler.resample(None):
            pcm += out.to_ndarray().tobytes()
    return bytes(pcm)


class Learner:
    def __init__(self, name: str, clips: list[bytes]) -> None:
        self.name = name
        self.clips = clips
        self.result: dict[str, Any] = {
            "learner": name,
            "firstTutorAudioSeconds": None,
            "replySeconds": [],
            "unanswered": 0,
            "envelopes": 0,
            "droppedEarly": False,
        }
        self._voiced_at: float | None = None
        self._voiced = asyncio.Event()
        self._turn_state: str | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._gone = asyncio.Event()

    async def run(self, url: str, token: str, seconds: float) -> dict[str, Any]:
        from livekit import rtc

        room = rtc.Room()
        source = rtc.AudioSource(SAMPLE_RATE, 1)
        deadline = time.monotonic() + seconds

        @room.on("track_subscribed")
        def subscribed(track: Any, publication: Any, participant: Any) -> None:
            agent = participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_AGENT
            if agent and track.kind == rtc.TrackKind.KIND_AUDIO:
                self._keep(asyncio.create_task(self._receive(rtc, track)))

        @room.on("data_received")
        def received(packet: Any) -> None:
            self.result["envelopes"] += 1
            if packet.topic != CONTROL_TOPIC:
                return
            try:
                envelope = json.loads(bytes(packet.data))
            except ValueError:
                return
            if envelope.get("kind") == "TURN_STATE":
                self._turn_state = envelope.get("state")

        @room.on("disconnected")
        def disconnected(*_reason: Any) -> None:
            self._gone.set()

        joined = time.monotonic()
        await room.connect(url, token)
        try:
            track = rtc.LocalAudioTrack.create_audio_track("load-learner", source)
            await room.local_participant.publish_track(
                track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
            )
            if await self._heard(since=joined, until=deadline):
                self.result["firstTutorAudioSeconds"] = self._voiced_at - joined
                await self._converse(rtc, source, deadline)
            self.result["droppedEarly"] = self._gone.is_set()
        finally:
            for task in self._tasks:
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)
            await source.aclose()
            await room.disconnect()
        return self.result

    def _keep(self, task: asyncio.Task[Any]) -> None:
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _receive(self, rtc: Any, track: Any) -> None:
        import numpy as np

        stream = rtc.AudioStream(track, sample_rate=SAMPLE_RATE, num_channels=1)
        try:
            async for event in stream:
                samples = np.frombuffer(bytes(event.frame.data), dtype=np.int16).astype(np.float64)
                if samples.size and np.sqrt(np.mean(samples * samples)) >= VOICED_RMS:
                    self._voiced_at = time.monotonic()
                    self._voiced.set()
        finally:
            await stream.aclose()

    async def _heard(self, *, since: float, until: float) -> bool:
        """Wait for tutor audio that arrived after ``since``; False at ``until`` or on a drop."""
        while time.monotonic() < until and not self._gone.is_set():
            if self._voiced_at is not None and self._voiced_at > since:
                return True
            self._voiced.clear()
            try:
                await asyncio.wait_for(self._voiced.wait(), timeout=0.25)
            except TimeoutError:
                continue
        return False

    def _handed_over(self) -> bool:
        """The tutor spoke and has stopped: quiet, with the floor given to the learner."""
        if self._voiced_at is None:
            return False
        quiet = time.monotonic() - self._voiced_at
        if self._turn_state is None:
            return quiet >= QUIET_WITHOUT_STATE_SECONDS
        return quiet >= QUIET_SECONDS and self._turn_state == LISTENING

    async def _converse(self, rtc: Any, source: Any, deadline: float) -> None:
        turn = 0
        while time.monotonic() < deadline and not self._gone.is_set():
            if not self._handed_over():
                await asyncio.sleep(0.1)
                continue
            await self._say(rtc, source, self.clips[turn % len(self.clips)])
            turn += 1
            spoke = time.monotonic()
            wait_until = min(deadline, spoke + REPLY_TIMEOUT_SECONDS)
            if await self._heard(since=spoke, until=wait_until):
                self.result["replySeconds"].append(self._voiced_at - spoke)
            elif time.monotonic() >= spoke + REPLY_TIMEOUT_SECONDS:
                self.result["unanswered"] += 1

    async def _say(self, rtc: Any, source: Any, pcm: bytes) -> None:
        step = SAMPLE_RATE * FRAME_MS // 1000 * 2  # bytes in one frame of 16-bit mono
        for start in range(0, len(pcm) - step + 1, step):
            chunk = pcm[start : start + step]
            await source.capture_frame(
                rtc.AudioFrame(
                    data=chunk,
                    sample_rate=SAMPLE_RATE,
                    num_channels=1,
                    samples_per_channel=len(chunk) // 2,
                )
            )
        await source.wait_for_playout()
