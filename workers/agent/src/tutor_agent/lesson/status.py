"""Tell the web app whether the lesson is ready to start.

An uploaded document is compiled by this worker after it is dispatched, before the
learner joins. The browser shows "Start lesson" only once the compile has succeeded
(TCY demo feedback: a new PDF left the learner on a silent slide while the compile ran),
and shows the failure when it has not. The web keeps the status next to the session
context; this worker has no database and reports through the authenticated internal
route, like the checkpoint.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any
from urllib.parse import quote
from urllib.request import Request, urlopen

from tutor_agent.limits import ENUMS, LIMITS, SESSION

log = logging.getLogger("tutor-agent")

LESSON_STATUSES: tuple[str, ...] = tuple(ENUMS["lessonStatus"])


def lesson_status_url(settings: Any, session_id: str) -> str:
    base = str(getattr(settings, "web_internal_url", "") or "").rstrip("/")
    if not base:
        return ""
    path = LIMITS["paths"]["sessionLesson"].replace("{sessionId}", quote(session_id, safe=""))
    return base + path


async def report_lesson_status(
    settings: Any,
    *,
    session_id: str,
    tenant_id: str,
    status: str,
    error: str = "",
) -> bool:
    """POST the lesson's status; ``False`` when the web could not be told (logged, never
    raised: the lesson must not fail because a status line did not land)."""
    if status not in LESSON_STATUSES:
        raise ValueError("unsupported lesson status")
    url = lesson_status_url(settings, session_id)
    secret = getattr(settings, "worker_shared_secret", "") or getattr(
        settings, "livekit_api_secret", ""
    )
    if not url or not secret:
        log.info("lesson status not reported (no internal web origin) session=%s", session_id)
        return False
    body = {"tenantId": tenant_id, "status": status}
    if error:
        body["error"] = error[: int(SESSION["lessonStatus"]["maxErrorChars"])]
    payload = json.dumps(body).encode("utf-8")

    def post() -> bool:
        request = Request(
            url,
            data=payload,
            method="POST",
            headers={
                "Authorization": "Bearer " + secret,
                "Content-Type": "application/json",
            },
        )
        timeout = SESSION["htmlIngestion"]["fetchTimeoutMs"] / 1000
        with urlopen(request, timeout=timeout) as response:
            return int(response.status) // 100 == 2

    try:
        return await asyncio.to_thread(post)
    except Exception as failure:  # noqa: BLE001 - a status line never stops the lesson
        log.warning("lesson status %s not reported session=%s: %s", status, session_id, failure)
        return False
