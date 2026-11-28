"""How a lesson ends: one path, whatever the cause.

``SessionEnding.end(cause, detail)`` is the only way the worker closes a lesson it is
teaching. It sets the session's ``ending`` flag, so no new turn starts and no learner turn
is answered; lets a sentence the tutor is in the middle of finish, for at most
``LIMITS.session.endGraceSeconds``; says a closing line that fits the cause; publishes
``TURN_STATE ended`` with the record's end reason and whether the learner can rejoin and
carry on; logs the brain event ``lesson_end``; and shuts the job down. Only a finished
lesson and the deadline say the lesson's own farewell. The cost cap, a model or a speech
recogniser that keeps failing, and an unpriced provider have scripted lines: the model is
never called to say goodbye. A learner who pressed Exit, and a voice that is gone, hear
nothing: there is nobody to say it to, or nothing to say it with.

``ProviderErrorRun`` counts unrecoverable provider errors in a row the way LiveKit's
``AgentSession`` does (``session.llm.maxUnrecoverableErrors``), and names the ending one
error before LiveKit would close the session on its own, so the learner hears why. The
recogniser never reports a quiet as an error, and reports a failure as unrecoverable only
while the learner's words are owed (``plugins.realtime_stt.ReopeningSTT``): a lesson paused,
away or muted, or a learner listening, never ends ``hearing_down``.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from tutor_agent.lesson.prompts import CLOSING_LINES
from tutor_agent.limits import ENUMS, SESSION

log = logging.getLogger("tutor-agent")

END_REASONS: tuple[str, ...] = tuple(ENUMS["endReason"])
#: The ends a session may be reopened from before its deadline (the web app's claim).
RESUMABLE_END_REASONS: frozenset[str] = frozenset(ENUMS["resumableEndReason"])
#: How long a sentence in progress may finish once the lesson is ending.
END_GRACE_S = float(SESSION["endGraceSeconds"])
#: How long the closing line is waited for before the room closes regardless.
CLOSING_TIMEOUT_S = float(SESSION["farewellTimeoutSeconds"])


def _end_reason(name: str) -> str:
    if name not in END_REASONS:
        raise KeyError(f"{name!r} is not a member of LIMITS.enums.endReason")
    return name


#: What the ending says before the room closes.
SAYS_FAREWELL = "farewell"  # the lesson's own goodbye, written when it was compiled
SAYS_TIME_UP = "time_up"  # a time's-up sentence, then the lesson's goodbye
SAYS_LINE = "line"  # a scripted line for the cause
SAYS_NOTHING = "nothing"


@dataclass(frozen=True)
class EndCause:
    """One way a lesson ends: the record's ``endReason``, whether the learner can rejoin
    and carry on (``TURN_STATE.resumable``), what is said, and whether a sentence in
    progress is let finish first."""

    reason: str
    resumable: bool
    says: str
    grace: bool = True


CAUSES: dict[str, EndCause] = {
    "completed": EndCause(_end_reason("completed"), False, SAYS_FAREWELL),
    "timeout": EndCause(_end_reason("timeout"), False, SAYS_TIME_UP),
    "cost_cap": EndCause(_end_reason("cost_cap"), False, SAYS_LINE),
    # A provider whose usage cannot be priced: rejoining would meet the same refusal.
    "unpriced": EndCause(_end_reason("error"), False, SAYS_LINE),
    "model_down": EndCause(_end_reason("error"), True, SAYS_LINE),
    "hearing_down": EndCause(_end_reason("error"), True, SAYS_LINE),
    # LiveKit closed the session itself: there is no session left to speak with.
    "error": EndCause(_end_reason("error"), True, SAYS_NOTHING, grace=False),
    "voice_unavailable": EndCause(
        _end_reason("voice_unavailable"), True, SAYS_NOTHING, grace=False
    ),
    # The learner pressed Exit: they are gone already.
    "student": EndCause(_end_reason("student"), False, SAYS_NOTHING, grace=False),
}



def closing_line(cause: str, locale: str, farewell: Callable[[], str] | None = None) -> str:
    """What the lesson says as it ends for ``cause``, in ``locale``; "" for nothing."""
    says = CAUSES[cause].says
    goodbye = (farewell() if farewell is not None else "").strip()
    if says == SAYS_FAREWELL:
        return goodbye
    if says == SAYS_NOTHING:
        return ""
    lines = CLOSING_LINES[cause]
    line = lines.get(locale) or lines["en"]
    return f"{line} {goodbye}".strip() if says == SAYS_TIME_UP else line


class ProviderErrorRun:
    """Unrecoverable provider errors in a row, counted as LiveKit's ``AgentSession``
    counts them: the model's and the voice's reset when the tutor is heard speaking, the
    recogniser's when a transcript arrives. ``failed`` names the ending once a count
    reaches ``limit``; LiveKit closes the session itself only on the error after that.
    Which recogniser errors are unrecoverable is the recogniser's to say
    (``ReopeningSTT``), so both counts take the same ones."""

    ENDINGS = {
        "llm_error": "model_down",
        "stt_error": "hearing_down",
        "tts_error": "voice_unavailable",
    }

    def __init__(self, limit: int) -> None:
        self.limit = int(limit)
        self.counts = dict.fromkeys(self.ENDINGS, 0)

    def failed(self, error_type: str, recoverable: Any) -> str | None:
        if recoverable or error_type not in self.counts:
            return None
        self.counts[error_type] += 1
        return self.ENDINGS[error_type] if self.counts[error_type] >= self.limit else None

    def spoke(self) -> None:
        self.counts["llm_error"] = 0
        self.counts["tts_error"] = 0

    def heard(self) -> None:
        self.counts["stt_error"] = 0


def _done(speech: Any) -> bool:
    done = getattr(speech, "done", None)
    try:
        return bool(done()) if callable(done) else False
    except Exception:  # noqa: BLE001 - a handle that cannot say is treated as finished
        return True


def _interrupt(session: Any) -> None:
    interrupt = getattr(session, "interrupt", None)
    if not callable(interrupt):
        return
    try:
        result = interrupt(force=True)
    except TypeError:
        result = interrupt()
    except Exception as error:  # noqa: BLE001 - nothing was being said
        log.debug("nothing to interrupt at the end: %s", error)
        return
    if inspect.iscoroutine(result):
        result.close()


class SessionEnding:
    """The one ending of one session. ``end`` runs once; later calls do nothing."""

    def __init__(
        self,
        *,
        session_id: str,
        state: Any,
        session: Any,
        publisher: Any,
        shutdown: Callable[[str], Any],
        on_reason: Callable[[str], None],
        speaking: Callable[[], bool] = lambda: False,
        scripted: Callable[[str, Any], None] | None = None,
        grace_s: float = END_GRACE_S,
        closing_timeout_s: float = CLOSING_TIMEOUT_S,
    ) -> None:
        self.session_id = session_id
        self._state = state
        self._session = session
        self._publisher = publisher
        self._shutdown = shutdown
        self._on_reason = on_reason
        self._speaking = speaking
        self._scripted = scripted
        self._grace_s = grace_s
        self._closing_timeout_s = closing_timeout_s
        #: The cause the lesson is ending for; None while it is not ending.
        self.cause: str | None = None
        #: ``TURN_STATE ended`` has been published (or tried once).
        self.sent = False

    @property
    def started(self) -> bool:
        return self.cause is not None

    @property
    def reason(self) -> str | None:
        return CAUSES[self.cause].reason if self.cause is not None else None

    @property
    def resumable(self) -> bool | None:
        return CAUSES[self.cause].resumable if self.cause is not None else None

    def _begin(self, cause: str, detail: str) -> EndCause:
        spec = CAUSES[cause]
        self.cause = cause
        self._state.ending = True
        self._on_reason(spec.reason)
        # Nothing the learner says now is a turn: speech-in stops with the lesson.
        set_enabled = getattr(getattr(self._session, "input", None), "set_audio_enabled", None)
        if callable(set_enabled):
            with contextlib.suppress(Exception):
                set_enabled(False)
        self._brain(
            cause=cause, reason=spec.reason, resumable=spec.resumable, detail=detail,
            speaking=self._speaking(), paused=bool(getattr(self._state, "paused", False)),
            away=bool(getattr(self._state, "away", False)),
        )
        log.info(
            "lesson ending cause=%s reason=%s resumable=%s session=%s: %s",
            cause, spec.reason, spec.resumable, self.session_id, detail,
        )
        return spec

    async def end(self, cause: str, detail: str) -> None:
        """End the lesson for ``cause`` (a key of ``CAUSES``); ``detail`` is the log's why."""
        if self.cause is not None:
            return
        spec = self._begin(cause, detail)
        if spec.grace:
            await self._grace()
        else:
            _interrupt(self._session)
        heard = not (getattr(self._state, "paused", False) or getattr(self._state, "away", False))
        if heard and spec.says != SAYS_NOTHING:
            await self._say(self._closing_line(cause))
        await self.publish_ended()
        self._shutdown(detail)

    def closed(self, error: str) -> Any:
        """LiveKit closed the session itself (``error`` names why). Without an ending of our
        own, it is an error the learner can rejoin from. Returns the publish of ``ended``
        to await, or None when it was already sent."""
        if self.sent:
            return None
        if self.cause is None:
            self._begin("error", f"the session closed after an error: {error}")
        return self.publish_ended()

    async def publish_ended(self) -> None:
        if self.sent or self.cause is None:
            return
        self.sent = True
        try:
            await self._publisher.publish_turn_state(
                "ended", reason=self.reason, resumable=self.resumable
            )
        except Exception as error:  # noqa: BLE001 - the browser may be gone already
            log.info("ended not published session=%s: %s", self.session_id, error)

    def _closing_line(self, cause: str) -> str:
        live = getattr(self._state, "live_lesson", None)
        farewell = getattr(live, "farewell", None)
        locale = str(getattr(self._state, "active_locale", "") or "en")
        return closing_line(cause, locale, farewell if callable(farewell) else None)

    async def _grace(self) -> None:
        """A sentence the learner is hearing is let finish, for at most the grace; a reply
        not yet heard (still being thought of) is never started."""
        speech = getattr(self._session, "current_speech", None)
        if speech is None or _done(speech):
            return
        if not self._speaking():
            _interrupt(self._session)
            return
        if not inspect.isawaitable(speech):
            return
        try:
            await asyncio.wait_for(asyncio.shield(speech), timeout=self._grace_s)
        except TimeoutError:
            _interrupt(self._session)
        except Exception as error:  # noqa: BLE001 - the ending goes on
            log.debug("speech before the ending failed: %s", error)

    async def _say(self, text: str) -> None:
        if not text:
            return
        try:
            handle = self._session.say(text, allow_interruptions=False)
            if inspect.iscoroutine(handle):
                handle = await handle
            if self._scripted is not None:
                self._scripted(text, handle)
            if inspect.isawaitable(handle):
                await asyncio.wait_for(asyncio.shield(handle), timeout=self._closing_timeout_s)
        except Exception as error:  # noqa: BLE001 - the lesson still ends
            log.warning("closing line not spoken session=%s: %s", self.session_id, error)

    def _brain(self, **fields: Any) -> None:
        from tutor_agent.lesson.brain_log import brain

        brain("lesson_end", session=self.session_id, **fields)


__all__ = [
    "CAUSES",
    "CLOSING_LINES",
    "END_GRACE_S",
    "RESUMABLE_END_REASONS",
    "EndCause",
    "ProviderErrorRun",
    "SessionEnding",
    "closing_line",
]
