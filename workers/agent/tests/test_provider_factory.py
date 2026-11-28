"""The worker starts on the configured stack (``LIMITS.session.providers``) and refuses
anything else; the environment supplies keys and model overrides, never the provider."""

from __future__ import annotations

from dataclasses import replace

import pytest

from tutor_agent import config
from tutor_agent.config import PROVIDERS, Settings, get_settings
from tutor_agent.limits import ENUMS
from tutor_agent.plugins.preferences import SessionPreferences, apply_preferences


def _settings(**overrides: object) -> Settings:
    return Settings(
        livekit_url="ws://127.0.0.1:7880",
        livekit_api_key="devkey",
        livekit_api_secret="secret",
        sarvam_api_key=str(overrides.get("sarvam_api_key", "")),
        deepseek_api_key=str(overrides.get("deepseek_api_key", "")),
        rumik_api_key=str(overrides.get("rumik_api_key", "")),
        database_url="",
        log_level="INFO",
        anthropic_api_key=str(overrides.get("anthropic_api_key", "")),
    )


def test_the_stack_is_configuration_not_environment(monkeypatch) -> None:
    monkeypatch.setattr(config, "_load_dotenv_once", lambda: None)
    for name in ("DEEPSEEK_MODEL", "DEEPSEEK_THINKING", "STT_GATING"):
        monkeypatch.delenv(name, raising=False)
    # Provider switches are not read: the provider per role is limits.json's to name.
    for retired_switch in ("LLM_PROVIDER", "TTS_PROVIDER", "STT_PROVIDER", "TUTOR_TTS_EXPERIMENT"):
        monkeypatch.setenv(retired_switch, "mock")
    settings = get_settings()
    assert (
        settings.provider_for("stt"), settings.provider_for("llm"), settings.provider_for("tts")
    ) == (
        PROVIDERS["speechIn"]["provider"],
        PROVIDERS["llm"]["provider"],
        PROVIDERS["speechOut"]["provider"],
    )
    assert settings.deepseek_model == PROVIDERS["llm"]["model"]
    assert settings.deepseek_thinking == PROVIDERS["llm"]["thinking"]
    assert settings.rumik_tts_speaker == PROVIDERS["speechOut"]["speaker"]
    assert settings.stt_gating == PROVIDERS["speechIn"]["gating"]["default"]
    assert PROVIDERS["llm"]["provider"] in ENUMS["llmProvider"]
    assert PROVIDERS["speechOut"]["speaker"] in ENUMS["rumikVoice"]
    for retired in ("tts_experiment", "tts_comparison_mode", "llm_provider", "tts_provider"):
        assert not hasattr(settings, retired)
    settings.validate_runtime()


def test_model_overrides_come_from_the_environment(monkeypatch) -> None:
    monkeypatch.setattr(config, "_load_dotenv_once", lambda: None)
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-test")
    monkeypatch.setenv("DEEPSEEK_THINKING", "ENABLED")
    settings = get_settings()
    assert settings.deepseek_model == "deepseek-test"
    assert settings.deepseek_thinking == "enabled"
    settings.validate_runtime()
    with pytest.raises(ValueError, match="DEEPSEEK_THINKING"):
        replace(settings, deepseek_thinking="low").validate_runtime()


def test_missing_provider_keys_lists_each_credential(monkeypatch) -> None:
    monkeypatch.setattr(config, "_load_dotenv_once", lambda: None)
    for name in ("SARVAM_API_KEY", "DEEPSEEK_API_KEY", "RUMIK_API_KEY", "ANTHROPIC_API_KEY",
                 "PREPARE_LLM_PROVIDER", "PREPARE_LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    # The generic port names are not read either; one key per provider.
    monkeypatch.setenv("STT_API_KEY", "not-read")
    monkeypatch.setenv("TTS_API_KEY", "not-read")
    monkeypatch.setenv("LLM_API_KEY", "not-read")
    # Every lesson is prepared on Claude, so its key is one the stack needs.
    assert get_settings().missing_provider_keys() == [
        "SARVAM_API_KEY", "RUMIK_API_KEY", "DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY",
    ]
    monkeypatch.setenv("SARVAM_API_KEY", "stt")
    monkeypatch.setenv("RUMIK_API_KEY", "tts")
    get_settings.cache_clear()
    assert get_settings().missing_provider_keys() == ["DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY"]
    # Lessons prepared on DeepSeek need no Claude key.
    monkeypatch.setenv("PREPARE_LLM_PROVIDER", "deepseek")
    get_settings.cache_clear()
    assert get_settings().missing_provider_keys() == ["DEEPSEEK_API_KEY"]
    complete = _settings(
        sarvam_api_key="a", deepseek_api_key="b", rumik_api_key="c", anthropic_api_key="d"
    )
    assert complete.missing_provider_keys() == []
    keys = (complete.api_key_for("stt"), complete.api_key_for("llm"), complete.api_key_for("tts"))
    assert keys == ("a", "b", "c")


def test_describe_names_the_stack_and_never_a_secret() -> None:
    settings = _settings(
        sarvam_api_key="secret-stt", deepseek_api_key="secret-llm", rumik_api_key="secret-tts",
        anthropic_api_key="secret-claude",
    )
    described = settings.describe()
    for secret in ("secret-stt", "secret-llm", "secret-tts", "secret-claude"):
        assert secret not in described
    prepare = PROVIDERS["prepare"]
    assert f"prepare={prepare['provider']}:{prepare['model']}/present" in described
    speech_in, llm, speech_out = (
        PROVIDERS["speechIn"], PROVIDERS["llm"], PROVIDERS["speechOut"]
    )
    assert f"stt={speech_in['provider']}:{speech_in['realtimeModel']}/present" in described
    assert f"llm={llm['provider']}:{llm['model']}/present" in described
    assert f"llm_thinking={llm['thinking']}" in described
    assert (
        f"tts={speech_out['provider']}:{speech_out['model']}:{speech_out['speaker']}/present"
        in described
    )
    assert "/missing" in _settings().describe()


@pytest.mark.parametrize("port", ["stt", "tts", "llm"])
def test_a_provider_outside_the_stack_fails_before_worker_registration(
    port, monkeypatch, capsys
) -> None:
    from tutor_agent import health

    role = {"stt": "speechIn", "tts": "speechOut", "llm": "llm"}[port]
    stack = {key: dict(value) for key, value in PROVIDERS.items() if isinstance(value, dict)}
    stack[role]["provider"] = "mock"
    monkeypatch.setattr(config, "PROVIDERS", stack)
    settings = _settings(sarvam_api_key="a", deepseek_api_key="b", rumik_api_key="c")
    monkeypatch.setattr(health, "get_settings", lambda: settings)
    with pytest.raises(SystemExit) as error:
        health.check_or_exit()
    assert error.value.code == 2
    assert "FATAL" in capsys.readouterr().err


def test_a_missing_key_fails_before_worker_registration(monkeypatch, capsys) -> None:
    from tutor_agent import health

    settings = _settings(sarvam_api_key="a", deepseek_api_key="", rumik_api_key="c")
    monkeypatch.setattr(health, "get_settings", lambda: settings)
    with pytest.raises(SystemExit) as error:
        health.check_or_exit()
    assert error.value.code == 2
    assert "DEEPSEEK_API_KEY" in capsys.readouterr().err


def test_a_launch_speaker_replaces_the_configured_one_for_that_session_only() -> None:
    settings = _settings()
    provider = PROVIDERS["llm"]["provider"]
    chosen = apply_preferences(settings, SessionPreferences(provider, ENUMS["rumikVoice"][3]))
    assert chosen.rumik_tts_speaker == ENUMS["rumikVoice"][3]
    assert settings.rumik_tts_speaker == PROVIDERS["speechOut"]["speaker"]
    assert apply_preferences(settings, SessionPreferences(provider)) is settings


def _dispatch(lesson: dict | None):
    from types import SimpleNamespace

    launch = SimpleNamespace(lesson=None if lesson is None else SimpleNamespace(**lesson))
    return SimpleNamespace(session_id="session-1", tenant_id="tenant-1", launch=launch)


def test_a_dispatch_without_a_lesson_is_refused_before_the_room_is_joined(monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from tutor_agent import launch, livekit_session, main
    from tutor_agent.lesson import central

    settings = _settings()
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(central, "prepare_job", lambda metadata: None)
    monkeypatch.setattr(launch, "resolve_job_handoff", AsyncMock(return_value=_dispatch(None)))
    run_session = AsyncMock()
    monkeypatch.setattr(livekit_session, "run_livekit_agent_session", run_session)
    context = SimpleNamespace(
        job=SimpleNamespace(metadata=""), connect=AsyncMock(), shutdown=Mock()
    )
    asyncio.run(main.entrypoint(context))
    run_session.assert_not_awaited()
    context.connect.assert_not_awaited()
    context.shutdown.assert_called_once_with("launch names no lesson")


def test_a_lesson_dispatch_runs_the_session(monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from tutor_agent import launch, livekit_session, main
    from tutor_agent.lesson import central

    settings = _settings()
    handoff = _dispatch({"lesson_id": "lesson-1", "version": "a" * 64})
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(central, "prepare_job", lambda metadata: None)
    monkeypatch.setattr(launch, "resolve_job_handoff", AsyncMock(return_value=handoff))
    run_session = AsyncMock()
    monkeypatch.setattr(livekit_session, "run_livekit_agent_session", run_session)
    context = SimpleNamespace(job=SimpleNamespace(metadata=""), shutdown=Mock())
    asyncio.run(main.entrypoint(context))
    run_session.assert_awaited_once()
    assert run_session.call_args.kwargs["handoff"] is handoff
    context.shutdown.assert_not_called()


def test_a_session_may_pick_claude_and_it_is_priced_and_shaped_for_the_lesson() -> None:
    """The model switch: ``anthropic`` builds Claude behind the same prompts, needs its key,
    reports the host the rate table prices, and sends the card last with caching."""
    import pytest
    from livekit.agents import llm as lk_llm

    from tutor_agent.config import LLM_ALTERNATIVES
    from tutor_agent.plugins.anthropic_llm import ANTHROPIC_HOST, tutor_messages
    from tutor_agent.plugins.llm_selection import build_llm_chain, provider_models
    from tutor_agent.plugins.rates import provider_name
    from tutor_agent.usage import model_rate

    settings = _settings(sarvam_api_key="a", deepseek_api_key="b", rumik_api_key="c")
    assert provider_models(settings, "anthropic") == [LLM_ALTERNATIVES["anthropic"]["model"]]
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        build_llm_chain(settings, "anthropic")
    keyed = replace(settings, anthropic_api_key="k", anthropic_workspace_id="wrkspc_1")
    model = build_llm_chain(keyed, "anthropic")
    assert model.model == LLM_ALTERNATIVES["anthropic"]["model"]
    assert provider_name(model.provider) == "anthropic" and model.provider == ANTHROPIC_HOST
    assert model_rate(model.provider, model.model) is not None  # the switch is priced

    ctx = lk_llm.ChatContext()
    ctx.add_message(role="system", content="LESSON: prepositions")
    ctx.add_message(role="assistant", content="Hello, ready?")
    ctx.add_message(role="user", content="yes")
    ctx.add_message(role="system", content="TURN CARD: teach step one")
    system, messages = tutor_messages(ctx)
    assert system == [
        {"type": "text", "text": "LESSON: prepositions", "cache_control": {"type": "ephemeral"}}
    ]
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "system"]
    assert messages[-1] == {"role": "system", "content": "TURN CARD: teach step one"}
    assert messages[2]["content"][0]["cache_control"] == {"type": "ephemeral"}
    # A beat chained after the tutor's own turn: the card rides in a user message.
    chained = lk_llm.ChatContext()
    chained.add_message(role="system", content="LESSON")
    chained.add_message(role="assistant", content="That's it.")
    chained.add_message(role="system", content="TURN CARD: quick check")
    _system, chained_messages = tutor_messages(chained)
    assert [m["role"] for m in chained_messages] == ["user", "assistant", "user"]
    assert chained_messages[-1]["content"] == "TURN CARD: quick check"


def test_preparation_and_picture_descriptions_run_on_opus_whatever_the_session_picks() -> None:
    """The lesson compiler and the image describer run on the preparation model (Claude
    Opus 5.5) and are billed under its rate, whichever model a session teaches on; without
    the Claude key no lesson is prepared."""
    import pytest

    from tutor_agent.lesson.compiler import CompileError
    from tutor_agent.plugins.compiler_llm import AnthropicCompilerModel, build_compiler_model
    from tutor_agent.plugins.media_understanding import MediaUnderstanding

    settings = _settings(sarvam_api_key="a", deepseek_api_key="b", rumik_api_key="c")
    with pytest.raises(CompileError, match="ANTHROPIC_API_KEY"):
        build_compiler_model(settings)
    keyed = replace(settings, anthropic_api_key="k")
    model = build_compiler_model(keyed)
    assert isinstance(model, AnthropicCompilerModel)
    assert (model.provider, model.model) == ("anthropic", PROVIDERS["prepare"]["model"])
    describer = MediaUnderstanding(keyed)
    assert describer.provider == "anthropic"
    describer.usage["describePromptTokens"] = 10
    row = describer.describe_row()
    assert row is not None and row["provider"] == "anthropic"
    assert row["model"] == PROVIDERS["prepare"]["model"]
    assert MediaUnderstanding(keyed).describe_row() is None
    # Fast prepares on DeepSeek only when the deployment says so.
    fast = replace(keyed, prepare_provider="deepseek")
    assert MediaUnderstanding(fast).provider == "deepseek"
    assert MediaUnderstanding(fast)._describe_model() == PROVIDERS["llm"]["model"]


def test_lessons_are_prepared_on_the_configured_model_whatever_the_session_picks(
    monkeypatch,
) -> None:
    """Preparation has its own provider and model (``LIMITS.session.providers.prepare``,
    Claude Opus 5.5), which PREPARE_LLM_PROVIDER and PREPARE_LLM_MODEL override; a provider
    with no adapter is refused before the worker registers."""
    from tutor_agent.plugins.compiler_llm import (
        AnthropicCompilerModel,
        CompilerModel,
        build_compiler_model,
    )

    monkeypatch.setattr(config, "_load_dotenv_once", lambda: None)
    for name in ("PREPARE_LLM_PROVIDER", "PREPARE_LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    settings = get_settings()
    assert (settings.prepare_provider, settings.prepare_model) == (
        PROVIDERS["prepare"]["provider"], PROVIDERS["prepare"]["model"],
    )
    assert PROVIDERS["prepare"]["model"] == "claude-opus-5-5"
    model = build_compiler_model(replace(settings, anthropic_api_key="k"))
    assert isinstance(model, AnthropicCompilerModel)
    assert (model.provider, model.model, model.thinking) == ("anthropic", "claude-opus-5-5",
                                                             "adaptive")
    monkeypatch.setenv("PREPARE_LLM_MODEL", "claude-sonnet-5-5")
    get_settings.cache_clear()
    assert build_compiler_model(
        replace(get_settings(), anthropic_api_key="k")
    ).model == "claude-sonnet-5-5"
    monkeypatch.setenv("PREPARE_LLM_PROVIDER", "deepseek")
    get_settings.cache_clear()
    fast = build_compiler_model(replace(get_settings(), deepseek_api_key="k"))
    assert isinstance(fast, CompilerModel) and fast.provider == "deepseek"
    with pytest.raises(ValueError, match="PREPARE_LLM_PROVIDER"):
        replace(get_settings(), prepare_provider="mock").validate_runtime()


def test_a_photo_the_learner_shares_reaches_expert_as_an_image_beside_their_words() -> None:
    """Expert sees a shared photo or page itself, not only its description: the image block
    rides in the learner's message, before their words, and the cache breakpoint stays on
    that message's last block."""
    from livekit.agents import llm as lk_llm
    from livekit.agents.llm import ImageContent

    from tutor_agent.plugins.anthropic_llm import tutor_messages

    ctx = lk_llm.ChatContext()
    ctx.add_message(role="system", content="LESSON")
    ctx.add_message(role="assistant", content="Show me your working.")
    ctx.add_message(role="user", content=[
        "here it is",
        ImageContent(image="data:image/png;base64,QUJD", mime_type="image/png"),
        ImageContent(image="https://example.invalid/not-sent.png"),
    ])
    ctx.add_message(role="system", content="RESPOND card")
    _system, messages = tutor_messages(ctx)
    shared = messages[2]
    assert shared["role"] == "user"
    assert shared["content"][0] == {
        "type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}
    }
    assert shared["content"][1]["text"] == "here it is"
    assert shared["content"][-1]["cache_control"] == {"type": "ephemeral"}
    assert len(shared["content"]) == 2  # a remote URL is not what the lesson shares


def test_expert_is_sonnet_with_thinking_off_and_every_claude_model_is_priced() -> None:
    from tutor_agent.config import LLM_ALTERNATIVES
    from tutor_agent.usage import model_rate

    expert = LLM_ALTERNATIVES["anthropic"]
    assert expert["model"] == "claude-sonnet-5-5"
    # Sonnet 5.5 rejects "disabled"; between_tools is thinking off, at effort high or below.
    assert expert["thinking"] == "between_tools"
    assert expert["effort"] in ("low", "medium", "high")
    for model in (expert["model"], PROVIDERS["prepare"]["model"]):
        assert model_rate("api.anthropic.com", model) is not None


def test_a_preparation_call_streams_with_adaptive_thinking_its_stage_effort_and_fallbacks():
    """Opus 5.5 cannot turn thinking off and takes no temperature: a compile call streams
    with adaptive thinking at the stage's effort, its whole output budget, and the API's
    default fallback for a declined request. A reply cut off at the budget is truncated, a
    reply every model declined refuses the call, and only the reply's text is kept."""
    import asyncio
    from types import SimpleNamespace

    from tutor_agent.lesson.compiler import COMPILE, CompileReport, ReplyTruncated
    from tutor_agent.plugins.compiler_llm import AnthropicCompilerModel, ModelDeclined
    from tutor_agent.plugins.llm_selection import FALLBACK_BETA

    seen: list[dict[str, object]] = []
    replies: list[tuple[str, str]] = []

    class Stream:
        async def __aenter__(self) -> Stream:
            return self

        async def __aexit__(self, *_: object) -> bool:
            return False

        async def get_final_message(self) -> object:
            stop, text = replies.pop(0)
            usage = SimpleNamespace(input_tokens=10, output_tokens=5,
                                    cache_read_input_tokens=3, cache_creation_input_tokens=2)
            return SimpleNamespace(stop_reason=stop, usage=usage, content=[
                SimpleNamespace(type="thinking", thinking=""),
                SimpleNamespace(type="text", text=text),
            ])

    def stream(**request: object) -> Stream:
        seen.append(request)
        return Stream()

    model = AnthropicCompilerModel(api_key="k", model=PROVIDERS["prepare"]["model"])
    model._client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))
    report = CompileReport()
    messages = [{"role": "user", "content": "plan this"}]
    replies.append(("end_turn", 'Here: {"ok": true}'))
    assert asyncio.run(model("SYSTEM", messages, stage="plan", report=report)) == {"ok": True}
    request = seen[-1]
    assert "temperature" not in request
    assert request["thinking"] == {"type": "adaptive"}
    assert request["output_config"] == {"effort": COMPILE["effort"]["plan"]}
    assert request["max_tokens"] == COMPILE["maxOutputTokens"]["plan"]
    assert request["fallbacks"] == "default" and request["betas"] == [FALLBACK_BETA]
    assert messages[-1] == {"role": "assistant", "content": 'Here: {"ok": true}'}
    assert (report.calls[-1].prompt_tokens, report.calls[-1].cached_tokens) == (15, 3)

    replies.append(("max_tokens", '{"cut'))
    with pytest.raises(ReplyTruncated):
        asyncio.run(model("SYSTEM", [{"role": "user", "content": "x"}], stage="author",
                          report=report))
    assert seen[-1]["output_config"] == {"effort": COMPILE["effort"]["author"]}
    replies.append(("refusal", ""))
    with pytest.raises(ModelDeclined):
        asyncio.run(model("SYSTEM", [{"role": "user", "content": "x"}], stage="review",
                          report=report))


def test_an_error_inside_a_preparation_stream_is_tried_again_or_refused_by_its_type():
    """The API sends an error that happens after a stream opened as an event inside it, with
    the stream's HTTP 200 (12 Nov 2026, a lab compile: "credit balance is too low" arrived so
    and was reported as "refused the call (HTTP 200)"). Its type decides: an overloaded or
    failing API is tried again, a refused request stops the compile at once."""
    import asyncio
    from types import SimpleNamespace

    import anthropic
    import httpx

    from tutor_agent.lesson.compiler import _transient
    from tutor_agent.plugins.compiler_llm import AnthropicCompilerModel, StreamError

    def in_stream(kind: str) -> anthropic.APIStatusError:
        response = httpx.Response(200, request=httpx.Request("POST", "https://api.invalid"))
        return anthropic.APIStatusError(
            "stream error", response=response,
            body={"type": "error", "error": {"type": kind, "message": "not reported"}},
        )

    model = AnthropicCompilerModel(api_key="k", model=PROVIDERS["prepare"]["model"])
    raised: list[BaseException] = []

    class Stream:
        def __init__(self, error: BaseException) -> None:
            self.error = error

        async def __aenter__(self) -> Stream:
            raise self.error

        async def __aexit__(self, *_: object) -> bool:
            return False

    for kind, transient in (("overloaded_error", True), ("api_error", True),
                            ("invalid_request_error", False), ("billing_error", False)):
        error = in_stream(kind)
        model._client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(
            stream=lambda error=error, **_: Stream(error)
        )))
        with pytest.raises(StreamError) as caught:
            asyncio.run(model._reply("SYSTEM", [{"role": "user", "content": "x"}], "plan"))
        raised.append(caught.value)
        assert caught.value.kind == kind
        assert _transient(caught.value) is transient, kind
        assert "not reported" not in str(caught.value)
