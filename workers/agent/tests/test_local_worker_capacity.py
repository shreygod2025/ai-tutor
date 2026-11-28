from dataclasses import replace
from types import SimpleNamespace

import pytest

from tutor_agent import main
from tutor_agent.config import get_settings


def test_a_local_worker_advertises_lesson_occupancy_despite_a_busy_laptop():
    settings = replace(get_settings(), livekit_url="ws://127.0.0.1:7880")
    options = main.worker_capacity_options(settings)
    load = options["load_fnc"]
    assert load(SimpleNamespace(active_jobs=[])) == 0.0
    assert load(SimpleNamespace(active_jobs=[object()])) == 1.0


def test_a_remote_worker_keeps_the_cpu_load_policy():
    settings = replace(get_settings(), livekit_url="wss://livekit.example.com")
    assert "load_fnc" not in main.worker_capacity_options(settings)


def test_the_worker_logs_through_livekits_one_handler_at_the_configured_level(monkeypatch):
    """LiveKit's CLI owns the root logger's one handler; the worker adds none of its own,
    so no record is printed twice (once as JSON, once again on stderr read as an error)."""
    import logging

    started: dict[str, object] = {}
    monkeypatch.setattr(main, "check_or_exit", lambda: None)
    monkeypatch.setattr(
        main,
        "prepare_livekit_runtime",
        lambda: (
            lambda **opts: opts,
            SimpleNamespace(run_app=lambda opts: started.update(opts)),
        ),
    )
    root = logging.getLogger()
    before = list(root.handlers)
    settings = replace(get_settings(), log_level="WARN")
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    main.main()
    assert root.handlers == before
    assert started["log_level"] == "WARN"
    assert started["agent_name"] == settings.livekit_agent_name


@pytest.mark.parametrize(("configured", "worker"), [
    ("warning", "WARN"), ("WARN", "WARN"), ("info", "INFO"), ("fatal", "CRITICAL"),
])
def test_python_names_for_a_log_level_reach_livekit_as_its_own(monkeypatch, configured, worker):
    """LiveKit's WorkerOptions refuses WARNING at construction, which would stop the
    worker before it registers; the worker hands it LiveKit's name for the level."""
    from livekit.agents import WorkerOptions

    monkeypatch.setenv("LOG_LEVEL", configured)
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.log_level == worker
        settings.validate_runtime()
        WorkerOptions(entrypoint_fnc=main.entrypoint, log_level=settings.log_level)
    finally:
        get_settings.cache_clear()


def test_a_log_level_livekit_does_not_take_is_refused_before_a_room_opens(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "NOTSET")
    get_settings.cache_clear()
    try:
        with pytest.raises(ValueError, match="LOG_LEVEL"):
            get_settings().validate_runtime()
    finally:
        get_settings.cache_clear()
