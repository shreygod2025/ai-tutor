"""The worker's only door to the process environment.

**This is the ONLY module in `workers/agent/src/tutor_agent/` allowed to call
`os.getenv` / `os.environ`.** Everything else — `health.py`, `main.py`,
`plugins/*`, `publish.py` — imports `get_settings()` and reads fields off it, so
one variable has one default.

The provider per role is configuration, not environment: `LIMITS.session.providers`
names the speech-in, model and speech-out providers and their models, and this
module maps each one to the environment variable that authenticates it. Vendor
names are allowed here and in `plugins/` and nowhere else. `health.py` must not
name a vendor directly — it asks this module which keys are missing (see
`Settings.missing_provider_keys`).

Numbers and enums still come from `tutor_agent.limits`, never from here. This
module owns *environment wiring* only.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from tutor_agent.limits import LIVEKIT, SESSION

# ---------------------------------------------------------------------------
# The stack
# ---------------------------------------------------------------------------

#: ``LIMITS.session.providers``: one provider per role, with its models.
PROVIDERS = SESSION["providers"]

#: The provider each port is served by. The names are what ``plugins/`` has an
#: adapter for; ``validate_runtime`` refuses a configuration that names any other.
ADAPTERS = {"stt": ("sarvam",), "llm": ("deepseek", "anthropic"), "tts": ("rumik",)}

#: The environment variable that authenticates each port's provider.
KEY_VARS = {"stt": "SARVAM_API_KEY", "llm": "DEEPSEEK_API_KEY", "tts": "RUMIK_API_KEY"}

#: The environment variable that authenticates Claude: Expert, and every lesson's
#: preparation (``LIMITS.session.providers.prepare``).
ANTHROPIC_KEY_VAR = "ANTHROPIC_API_KEY"

#: The environment variable that authenticates Google Gemini (optional drop-in for DeepSeek/Anthropic).
GEMINI_KEY_VAR = "GEMINI_API_KEY"

#: The environment variable that authenticates Groq (optional drop-in for DeepSeek/Anthropic).
GROQ_KEY_VAR = "GROQ_API_KEY"

#: ``LIMITS.session.providers.llm.alternatives``: the other models a session may pick.
LLM_ALTERNATIVES = PROVIDERS["llm"]["alternatives"]

#: ``LIMITS.session.providers.prepare``: the model that prepares every lesson, whatever
#: model a session teaches on.
PREPARE = PROVIDERS["prepare"]

#: Truthy spellings accepted for the boolean environment flags (`TUTOR_DEV_TRACE`).
TRUTHY = frozenset({"1", "true", "TRUE", "yes"})

#: The levels LiveKit's worker takes (``WorkerOptions.log_level``), and Python's own names
#: for two of them: ``LOG_LEVEL=warning`` runs the worker at LiveKit's ``WARN``.
WORKER_LOG_LEVELS = ("TRACE", "DEBUG", "INFO", "WARN", "ERROR", "CRITICAL")
PYTHON_LOG_LEVELS = {"WARNING": "WARN", "FATAL": "CRITICAL"}

#: The model's ``thinking.type`` values DeepSeek accepts. The lesson runs with
#: ``LIMITS.session.providers.llm.thinking``; DEEPSEEK_THINKING overrides it.
DEEPSEEK_THINKING_MODES: tuple[str, ...] = tuple(PROVIDERS["llm"]["thinkingModes"])


def _repo_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "AGENTS.md").is_file():
            return parent
    return Path.cwd()


def _load_dotenv_once() -> None:
    """Pull the repo-root `.env` into the process, without overriding real env.

    `main.py` also does this, but tests and one-off scripts import `config`
    directly, so the loader belongs next to the reader.
    """
    try:
        from dotenv import load_dotenv
    except ImportError:  # dotenv is a runtime dep; absence must not be fatal
        return
    load_dotenv(_repo_root() / ".env")


def _get(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


@dataclass(frozen=True, slots=True)
class Settings:
    """One immutable snapshot of every environment variable the worker reads.

    Construct it with `get_settings()`; never instantiate it ad hoc in app code
    (tests may, to simulate a deployment).
    """

    # -- Transport ----------------------------------------------------------
    #: Consumed by: livekit-agents `cli.run_app` (via the worker's own env
    #: lookup) and by `check_or_exit()`, which refuses to start without it.
    livekit_url: str
    #: Consumed by: livekit-agents worker registration. Pairs with the key the
    #: Next.js side uses in `apps/web/lib/config.ts` — they MUST match.
    livekit_api_key: str
    #: Consumed by: livekit-agents worker registration. Never logged.
    livekit_api_secret: str

    # -- Provider credentials ----------------------------------------------
    #: Speech in: the realtime recogniser and the batch transcription of lesson
    #: recordings (`plugins/tts_selection.py`, `plugins/media_understanding.py`).
    #: From SARVAM_API_KEY.
    sarvam_api_key: str
    #: Fast, the session's DeepSeek model (`plugins/llm_selection.py`), and the lesson's
    #: preparation when PREPARE_LLM_PROVIDER is deepseek. From DEEPSEEK_API_KEY.
    deepseek_api_key: str
    #: Speech out (`plugins/tts_selection.py`). From RUMIK_API_KEY.
    rumik_api_key: str

    # -- Infrastructure -----------------------------------------------------
    #: Consumed by: the session-record writer (W1-T17). Optional in W1 — the
    #: worker starts without Postgres.
    database_url: str
    #: The worker's log level, handed to LiveKit's CLI (`main.worker_options`), which owns
    #: the process's one log handler.
    log_level: str

    # -- Speech in ----------------------------------------------------------
    #: Sarvam Saaras realtime transcription options. From SARVAM_STT_LANGUAGE,
    #: SARVAM_STT_MODE and SARVAM_STT_STREAM_TYPE.
    sarvam_stt_language: str = "auto"
    sarvam_stt_mode: str = "codemix"
    sarvam_stt_stream_type: str = "fast"
    #: How learner audio reaches STT: "stream" keeps the realtime socket open for the
    #: whole lesson (metered continuously); "vad" gates it with a local VAD so only
    #: speech segments are transcribed and billed. From STT_GATING.
    stt_gating: str = PROVIDERS["speechIn"]["gating"]["default"]
    #: How the end of the learner's turn is decided. "auto" (the default) is the
    #: lesson's own detector, which knows what was asked (lesson/turn_taking.py).
    #: "model" is LiveKit's multilingual end-of-utterance transformer; it judged
    #: nearly every learner turn unfinished and so held each one for the full
    #: max delay. "stt" is silence alone. From TURN_DETECTION.
    turn_detection_mode: str = "auto"

    # -- Model --------------------------------------------------------------
    #: The chat model. From DEEPSEEK_MODEL, default ``LIMITS.session.providers.llm.model``.
    deepseek_model: str = PROVIDERS["llm"]["model"]
    #: ``thinking.type`` ("disabled" | "enabled"). From DEEPSEEK_THINKING, default
    #: ``LIMITS.session.providers.llm.thinking``.
    deepseek_thinking: str = PROVIDERS["llm"]["thinking"]
    #: Expert, the Claude model a session that picks ``anthropic`` runs
    #: (`plugins/anthropic_llm.py`). From ANTHROPIC_API_KEY, ANTHROPIC_WORKSPACE_ID (a key
    #: made at organisation level needs one) and ANTHROPIC_MODEL. The same key prepares
    #: every lesson (``prepare_provider``). Without it a session that picks Expert, and
    #: every lesson's preparation, fails loudly.
    anthropic_api_key: str = ""
    anthropic_workspace_id: str = ""
    anthropic_model: str = LLM_ALTERNATIVES["anthropic"]["model"]
    #: Google Gemini: can replace DeepSeek for tutoring and Anthropic for preparation.
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    #: Groq: can replace DeepSeek for tutoring and Anthropic for preparation (14,400 free req/day).
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    #: The provider and model that prepare a lesson: the compile, the document's picture
    #: descriptions and chart naming, and a picture a learner shares
    #: (`plugins/compiler_llm.py`, `plugins/media_understanding.py`). From
    #: PREPARE_LLM_PROVIDER (an ``enums.llmProvider`` member) and PREPARE_LLM_MODEL, default
    #: ``LIMITS.session.providers.prepare``. ``deepseek`` prepares on DEEPSEEK_MODEL.
    prepare_provider: str = PREPARE["provider"]
    prepare_model: str = PREPARE["model"]

    # -- Speech out ---------------------------------------------------------
    #: The Rumik speaker. ``LIMITS.session.providers.speechOut.speaker`` for the
    #: process; a launch's ``preferences.rumikVoice`` replaces it for one session
    #: (`plugins/preferences.py`). No environment variable sets it.
    rumik_tts_speaker: str = PROVIDERS["speechOut"]["speaker"]

    # -- Worker capacity ----------------------------------------------------
    #: Operator override for livekit-agents' `num_idle_processes` (pre-warmed
    #: job processes). `None` means "decide from context" — see
    #: `worker_idle_processes`. Parsed from LIVEKIT_IDLE_PROCESSES.
    idle_processes: int | None = None
    #: The dispatch name this worker registers under; the web app dispatches to the
    #: same name. From LIVEKIT_AGENT_NAME, default ``LIMITS.livekit.agentName``.
    livekit_agent_name: str = LIVEKIT["agentName"]
    #: Optional health HTTP port; the SDK keeps its default when unset.
    #: From LIVEKIT_WORKER_PORT (or PORT), also used by the local launcher's
    #: readiness check.
    livekit_worker_port: int | None = None
    #: Operator override for livekit-agents' `load_threshold` (CPU fraction
    #: above which the SFU stops dispatching jobs here). `None` means "decide
    #: from context" — see `worker_load_threshold`. Parsed from
    #: LIVEKIT_LOAD_THRESHOLD; "inf" is accepted.
    load_threshold: float | None = None

    # -- Web callbacks and development aids --------------------------------
    #: Internal Next.js origin used only for authenticated session-end callbacks.
    #: From TUTOR_WEB_INTERNAL_URL.
    web_internal_url: str = ""
    #: From WORKER_SHARED_SECRET; the same value the web app holds.
    worker_shared_secret: str = ""
    #: Development-only observation log (ADR-041): publish ``DEV_TRACE`` envelopes that show
    #: what was extracted from the lesson document and what each turn is grounded in.
    #: Off unless TUTOR_DEV_TRACE is truthy; set it locally and on the Railway demo only.
    dev_trace: bool = False
    #: Development-only: a folder for Markdown transcripts of what was actually said
    #: (``dev_transcript``). Empty, and so off, unless TUTOR_DEV_TRANSCRIPT_DIR is set.
    dev_transcript_dir: str = ""

    # -- The single authority ----------------------------------------------

    @property
    def worker_load_threshold(self) -> float | None:
        """The `load_threshold` handed to `WorkerOptions`, or `None` for the
        library default.

        A single laptop running the SFU, Next.js and this worker sits above the
        library's default CPU threshold most of the time, so the SFU reports
        `no worker is available` and the student never gets a tutor. There is
        no fleet to shed load to locally, so a loopback SFU disables the gate.
        A real deployment keeps the default unless the operator sets
        LIVEKIT_LOAD_THRESHOLD explicitly.
        """
        if self.load_threshold is not None:
            return self.load_threshold
        if _is_loopback(self.livekit_url):
            return math.inf
        return None

    @property
    def worker_idle_processes(self) -> int | None:
        """The `num_idle_processes` handed to `WorkerOptions`, or `None` for the
        library default.

        Each pre-warmed job process costs real memory before any student joins.
        A laptop running the SFU, Next.js and this worker has one student at a
        time, so a loopback SFU keeps one warm process; on cloud instances (e.g. Render 512MB free tier),
        default to 0 to avoid out-of-memory crashes on startup.
        """
        if self.idle_processes is not None:
            return self.idle_processes
        if _is_loopback(self.livekit_url):
            return 1
        return 0

    def validate_runtime(self) -> None:
        """Reject a runtime selection that is not the tutor's, before a room is opened.

        A provider in ``LIMITS.session.providers`` with no adapter in ``plugins/`` fails
        here, as does an option outside its list: the worker teaches with real speech
        and a real model or not at all.
        """
        for port, provider in (
            ("stt", PROVIDERS["speechIn"]["provider"]),
            ("llm", PROVIDERS["llm"]["provider"]),
            ("tts", PROVIDERS["speechOut"]["provider"]),
        ):
            if provider not in ADAPTERS[port]:
                raise ValueError(f"no {port} adapter for the configured provider {provider!r}")
        if self.stt_gating not in PROVIDERS["speechIn"]["gating"]["modes"]:
            raise ValueError("STT_GATING must be 'stream' or 'vad'")
        if self.deepseek_thinking not in DEEPSEEK_THINKING_MODES:
            raise ValueError("DEEPSEEK_THINKING must be 'disabled' or 'enabled'")
        if self.prepare_provider not in ADAPTERS["llm"]:
            raise ValueError(
                f"PREPARE_LLM_PROVIDER must be one of {', '.join(ADAPTERS['llm'])}"
            )
        if self.log_level not in WORKER_LOG_LEVELS:
            raise ValueError(f"LOG_LEVEL must be one of {', '.join(WORKER_LOG_LEVELS)}")

    @property
    def prepare_model_name(self) -> str:
        """The model that prepares lessons: DEEPSEEK_MODEL when DeepSeek prepares them."""
        if self.groq_api_key:
            return self.groq_model
        if self.gemini_api_key and not self.anthropic_api_key:
            return self.gemini_model
        if self.prepare_provider == "deepseek":
            return self.deepseek_model
        return self.prepare_model

    @property
    def prepare_api_key(self) -> str:
        """The credential of the provider that prepares lessons ("" when unset)."""
        if self.groq_api_key:
            return self.groq_api_key
        if self.gemini_api_key and not self.anthropic_api_key:
            return self.gemini_api_key
        if self.prepare_provider == "anthropic":
            return self.anthropic_api_key
        return self.deepseek_api_key

    def provider_for(self, port: str) -> str:
        """The provider NAME configured for "stt" | "tts" | "llm"."""
        return {
            "stt": PROVIDERS["speechIn"]["provider"],
            "tts": PROVIDERS["speechOut"]["provider"],
            "llm": PROVIDERS["llm"]["provider"],
        }[port]

    def api_key_for(self, port: str) -> str:
        """The credential for "stt" | "tts" | "llm" ("" when unset)."""
        return {
            "stt": self.sarvam_api_key,
            "tts": self.rumik_api_key,
            "llm": self.groq_api_key or self.gemini_api_key or self.deepseek_api_key,
        }[port]

    # -- Startup validation -------------------------------------------------

    def missing_provider_keys(self) -> list[str]:
        """Names of the credentials the stack needs but lacks.

        `health.py` calls this instead of naming vendors itself. Empty list
        means "safe to start". The provider that prepares lessons needs its own key when
        it is not the session's default model's: no lesson is taught unprepared.
        """
        missing = [
            KEY_VARS[port] for port in ("stt", "tts", "llm") if not self.api_key_for(port)
        ]
        if self.prepare_provider == "anthropic" and not (self.anthropic_api_key or self.gemini_api_key or self.groq_api_key):
            missing.append(ANTHROPIC_KEY_VAR)
        return missing

    def missing_transport(self) -> list[str]:
        """LiveKit settings the worker cannot register without."""
        missing: list[str] = []
        if not self.livekit_url:
            missing.append("LIVEKIT_URL")
        if not self.livekit_api_key:
            missing.append("LIVEKIT_API_KEY")
        if not self.livekit_api_secret:
            missing.append("LIVEKIT_API_SECRET")
        return missing

    # -- Logging ------------------------------------------------------------

    def describe(self) -> str:
        """Redacted, log-safe one-liner. NEVER prints a secret's value.

        Credentials appear only as `present` / `missing`. Safe to write to
        stdout, a log aggregator, or a screen-shared terminal in a demo.
        """
        speech_in = PROVIDERS["speechIn"]
        speech_out = PROVIDERS["speechOut"]
        parts = [
            f"stt={speech_in['provider']}:{speech_in['realtimeModel']}"
            f"/{_presence(self.sarvam_api_key)}",
            f"stt_gating={self.stt_gating}",
            f"llm={PROVIDERS['llm']['provider']}:{self.deepseek_model}"
            f"/{_presence(self.deepseek_api_key)}",
            f"llm_thinking={self.deepseek_thinking}",
            f"prepare={self.prepare_provider}:{self.prepare_model_name}"
            f"/{_presence(self.prepare_api_key)}",
            f"tts={speech_out['provider']}:{speech_out['model']}:{self.rumik_tts_speaker}"
            f"/{_presence(self.rumik_api_key)}",
            f"livekit_url={self.livekit_url or '(unset)'}",
            f"livekit_key={_presence(self.livekit_api_key)}",
            f"livekit_secret={_presence(self.livekit_api_secret)}",
            f"database={_presence(self.database_url)}",
            f"log_level={self.log_level}",
        ]
        return " ".join(parts)


def _presence(value: str) -> str:
    """`present` / `missing` — the only thing a secret is ever allowed to say."""
    return "present" if value else "missing"


def _is_loopback(livekit_url: str) -> bool:
    """Does the SFU URL point at this machine (a `docker compose up` SFU)?"""
    host = urlparse(livekit_url).hostname or ""
    return host in {"localhost", "127.0.0.1", "::1"}


def _optional_int(raw: str | None) -> int | None:
    """An integer setting that may be absent; blank means absent."""
    if raw is None or not raw.strip():
        return None
    return int(raw)


def _optional_float(raw: str) -> float | None:
    return float(raw) if raw else None


def _worker_log_level(configured: str) -> str:
    """LiveKit's name for the configured level (``WARNING`` is its ``WARN``)."""
    name = configured.strip().upper()
    return PYTHON_LOG_LEVELS.get(name, name)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """The process-wide `Settings` snapshot. Cached; call it freely.

    Tests that mutate `os.environ` must call `get_settings.cache_clear()`.
    """
    _load_dotenv_once()
    return Settings(
        livekit_url=_get("LIVEKIT_URL"),
        livekit_api_key=_get("LIVEKIT_API_KEY"),
        livekit_api_secret=_get("LIVEKIT_API_SECRET"),
        sarvam_api_key=_get(KEY_VARS["stt"]),
        deepseek_api_key=_get(KEY_VARS["llm"]),
        rumik_api_key=_get(KEY_VARS["tts"]),
        database_url=_get("DATABASE_URL"),
        log_level=_worker_log_level(_get("LOG_LEVEL", "INFO")),
        sarvam_stt_language=_get("SARVAM_STT_LANGUAGE", "auto"),
        sarvam_stt_mode=_get("SARVAM_STT_MODE", "codemix"),
        sarvam_stt_stream_type=_get("SARVAM_STT_STREAM_TYPE", "fast"),
        stt_gating=_get("STT_GATING", PROVIDERS["speechIn"]["gating"]["default"]).lower(),
        turn_detection_mode=_get("TURN_DETECTION", "auto").lower(),
        deepseek_model=_get("DEEPSEEK_MODEL", PROVIDERS["llm"]["model"]),
        deepseek_thinking=_get("DEEPSEEK_THINKING", PROVIDERS["llm"]["thinking"]).lower(),
        anthropic_api_key=_get(ANTHROPIC_KEY_VAR),
        anthropic_workspace_id=_get("ANTHROPIC_WORKSPACE_ID"),
        anthropic_model=_get("ANTHROPIC_MODEL", LLM_ALTERNATIVES["anthropic"]["model"]),
        gemini_api_key=_get(GEMINI_KEY_VAR),
        gemini_model=_get("GEMINI_MODEL", "gemini-2.5-flash"),
        gemini_base_url=_get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"),
        groq_api_key=_get(GROQ_KEY_VAR),
        groq_model=_get("GROQ_MODEL", "llama-3.3-70b-versatile"),
        groq_base_url=_get("GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
        prepare_provider=_get("PREPARE_LLM_PROVIDER", PREPARE["provider"]).lower(),
        prepare_model=_get("PREPARE_LLM_MODEL", PREPARE["model"]),
        idle_processes=_optional_int(_get("LIVEKIT_IDLE_PROCESSES")),
        livekit_agent_name=_get("LIVEKIT_AGENT_NAME", LIVEKIT["agentName"]),
        livekit_worker_port=_optional_int(_get("LIVEKIT_WORKER_PORT") or _get("PORT")),
        load_threshold=_optional_float(_get("LIVEKIT_LOAD_THRESHOLD")),
        web_internal_url=_get("TUTOR_WEB_INTERNAL_URL"),
        worker_shared_secret=_get("WORKER_SHARED_SECRET"),
        dev_trace=_get("TUTOR_DEV_TRACE") in TRUTHY,
        dev_transcript_dir=_get("TUTOR_DEV_TRANSCRIPT_DIR"),
    )


__all__ = [
    "ADAPTERS",
    "ANTHROPIC_KEY_VAR",
    "DEEPSEEK_THINKING_MODES",
    "GEMINI_KEY_VAR",
    "KEY_VARS",
    "PREPARE",
    "PROVIDERS",
    "Settings",
    "get_settings",
]
