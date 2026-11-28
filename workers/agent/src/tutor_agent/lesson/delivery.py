"""What the voice detector measured of a timed spoken attempt, for its feedback turn.

The worker hears the learner through speech-to-text, so the verdict is judged on their
words alone (``response._task_assessment_card``). The voice detector that ends a task's
monologue (``turn_taking.TaskListener``) also knows when the voice ran: each voice
segment's start and end in the task's own seconds, and when each transcript landed.
``measure`` turns that timeline into a few facts the feedback turn may use, at most one and
only when it serves the one fix (user decision, 26 Oct 2026: "you used about 31 of your 40
seconds", "a long pause after 'the chart shows'"). They are approximate, for feedback only,
and never reach the verdict or the private assessment.

A late start and a pause are named only at ``LIMITS.lesson.tasks.taskTurns.longPauseSeconds``
or more, a physical silence. No rule here reads the learner's words: the only words kept
are the transcript that landed just before the longest pause, which says where it came.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from tutor_agent.limits import LESSON

_TASK_TURNS = LESSON["tasks"]["taskTurns"]

#: A voice segment, ``(start, end)``, and a transcript, ``(landed at, words)``, in seconds
#: since the respond window opened, the lesson's pauses taken out.
Segment = tuple[float, float]
Landed = tuple[float, str]


def _whole(seconds: float) -> int:
    """Seconds to the nearest whole second, halves up, never below zero."""
    return int(max(0.0, seconds) + 0.5)


@dataclass(frozen=True, slots=True)
class Delivery:
    """A spoken attempt's timing, in seconds. ``spoke``: first voice to last; ``allowed``:
    the task's respond time (0 when it has none); ``start``: the window opening to the
    first voice (0 when the voice began before it); ``pause``: the longest silence between
    voice segments; ``pause_after``: the transcript that landed inside that silence, their
    words up to it, "" when no transcript did; ``time_ran_out``: the task's clock ended the
    attempt, not their silence."""

    spoke: float
    allowed: float
    start: float
    pause: float = 0.0
    pause_after: str = ""
    time_ran_out: bool = False

    def facts(self) -> dict[str, Any]:
        """What the feedback card is given, in whole seconds: what was spoken against the
        time allowed and how the attempt ended, with a late start and the longest pause
        only when each reaches ``longPauseSeconds``."""
        long = float(_TASK_TURNS["longPauseSeconds"])
        data: dict[str, Any] = {"spokeSeconds": _whole(self.spoke)}
        if self.allowed > 0:
            data["allowedSeconds"] = _whole(self.allowed)
        data["ended"] = "the time ran out" if self.time_ran_out else "they stopped"
        if self.start >= long:
            data["startSeconds"] = _whole(self.start)
        if self.pause >= long:
            data["longestPauseSeconds"] = _whole(self.pause)
            if self.pause_after:
                data["pauseAfter"] = self.pause_after
        return data


def measure(
    voice: Sequence[Segment],
    landed: Sequence[Landed],
    *,
    allowed: float,
    time_ran_out: bool,
) -> Delivery | None:
    """The attempt's delivery from its voice timeline.

    A transcript carries the voice segments that ended before it landed. A segment no
    transcript followed is not counted (a cough, a chair) unless the clock ended the
    attempt: then it is speech the clock cut off before its words were final. None when
    no segment counts: there is nothing measured to say."""
    segments = sorted((start, end) for start, end in voice if end > start)
    heard = sorted(
        (at, " ".join(text.split())) for at, text in landed if text and text.strip()
    )
    timeline: list[tuple[Segment, float | None, str]] = []
    taken = 0
    for at, text in heard:
        while taken < len(segments) and segments[taken][1] <= at:
            timeline.append((segments[taken], at, text))
            taken += 1
    if time_ran_out:
        timeline.extend((segment, None, "") for segment in segments[taken:])
    if not timeline:
        return None
    first, last = timeline[0][0][0], timeline[-1][0][1]
    pause, after = 0.0, ""
    for (before, at, text), (following, _at, _text) in zip(timeline, timeline[1:], strict=False):
        gap = following[0] - before[1]
        if gap > pause:
            pause = gap
            # The transcript that carries the segment before the silence landed inside it:
            # its words end where the pause began.
            after = text if at is not None and at <= following[0] else ""
    return Delivery(
        spoke=last - first,
        allowed=max(0.0, float(allowed)),
        start=max(0.0, first),
        pause=pause,
        pause_after=after,
        time_ran_out=time_ran_out,
    )


__all__ = ["Delivery", "Landed", "Segment", "measure"]
