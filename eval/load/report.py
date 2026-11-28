"""What a load run found, against the targets in ``LIMITS.slo``.

Two clocks are reported and never mixed. The learner's: from the end of what the learner
said to the first tutor audio it received, which includes the tutor deciding the learner has
finished and the network both ways. The worker's: the voice loop on each session's record
(``tutor_agent/latency.py``), which is what ``LIMITS.slo.voiceLoopP95Ms`` is a target for.
"""

from __future__ import annotations

import math
from typing import Any

from eval.load.launch import LIMITS

SLO = LIMITS["slo"]
_MS = 1000


def percentile(values: list[float], share: float) -> float | None:
    """The value ``share`` of ``values`` are at or under (nearest rank); None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def _ms(seconds: float | None) -> int | None:
    return None if seconds is None else round(seconds * _MS)


def summarise(
    learners: list[dict[str, Any]], records: list[dict[str, Any]] | None, *, planned: int
) -> dict[str, Any]:
    """``learners``: one result per simulated learner. ``records``: this run's rows from the
    admin session list, or None when the run could not read them."""
    launched = [one for one in learners if one.get("sessionId")]
    heard = [one for one in launched if one.get("firstTutorAudioSeconds") is not None]
    replies = [seconds for one in launched for seconds in one.get("replySeconds", [])]
    unanswered = sum(one.get("unanswered", 0) for one in launched)
    summary: dict[str, Any] = {
        "planned": planned,
        "launched": len(launched),
        "launchRefused": [one["error"] for one in learners if one.get("error")],
        "tutorHeard": len(heard),
        "learnerTurns": len(replies) + unanswered,
        "unanswered": unanswered,
        "droppedEarly": sum(bool(one.get("droppedEarly")) for one in launched),
        "learnerClock": {
            "firstTutorAudioP95Ms": _ms(
                percentile([one["firstTutorAudioSeconds"] for one in heard], 0.95)
            ),
            "replyP50Ms": _ms(percentile(replies, 0.5)),
            "replyP95Ms": _ms(percentile(replies, 0.95)),
        },
    }
    failed = []
    if len(launched) < planned:
        failed.append("launch")
    if len(heard) < len(launched):
        failed.append("tutorHeard")
    if unanswered:
        failed.append("unanswered")
    if summary["droppedEarly"]:
        failed.append("droppedEarly")
    if records is not None:
        measured = [row for row in records if row.get("voiceLoopP95Ms") is not None]
        loops = [float(row["voiceLoopP95Ms"]) for row in measured]
        over = [
            row["sessionId"] for row in measured if row["voiceLoopP95Ms"] > SLO["voiceLoopP95Ms"]
        ]
        summary["workerClock"] = {
            "targetP95Ms": SLO["voiceLoopP95Ms"],
            "sessionsRecorded": len(records),
            "sessionsMeasured": len(measured),
            "voiceLoopP95MsMedian": percentile(loops, 0.5),
            "voiceLoopP95MsWorst": max(loops, default=None),
            "sessionsOverTarget": len(over),
        }
        if len(records) < len(launched):
            failed.append("recordsMissing")
        if over:
            failed.append("voiceLoopP95Ms")
    summary["failed"] = failed
    return summary


def lines(summary: dict[str, Any]) -> list[str]:
    learner = summary["learnerClock"]
    out = [
        f"sessions  planned {summary['planned']}, launched {summary['launched']}, "
        f"tutor heard in {summary['tutorHeard']}, dropped early {summary['droppedEarly']}",
        f"turns     learner turns {summary['learnerTurns']}, unanswered {summary['unanswered']}",
        f"learner   first tutor audio p95 {learner['firstTutorAudioP95Ms']} ms; "
        f"reply p50 {learner['replyP50Ms']} ms, p95 {learner['replyP95Ms']} ms",
    ]
    worker = summary.get("workerClock")
    if worker:
        out.append(
            f"worker    voice loop p95 per session: median {worker['voiceLoopP95MsMedian']} ms, "
            f"worst {worker['voiceLoopP95MsWorst']} ms, target {worker['targetP95Ms']} ms; "
            f"{worker['sessionsOverTarget']} of {worker['sessionsMeasured']} sessions over target"
        )
    else:
        out.append("worker    session records not read: no signing secret for an administrator")
    for refusal in summary["launchRefused"][:5]:
        out.append(f"refused   {refusal}")
    verdict = "PASS" if not summary["failed"] else "FAIL " + ", ".join(summary["failed"])
    out.append(f"result    {verdict}")
    return out
