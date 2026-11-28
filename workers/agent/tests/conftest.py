"""The worker tests read settings from their own environment, never a developer's `.env`."""

from __future__ import annotations

from collections.abc import Iterator

import dotenv
import pytest

from tutor_agent.config import get_settings

# `config.get_settings` and `tutor_agent.main` (on import) both load the repo-root `.env`
# through `dotenv.load_dotenv`. Pytest imports this file before any test module, so with the
# loader a no-op neither ever reads it.
dotenv.load_dotenv = lambda *args, **kwargs: False


@pytest.fixture(autouse=True)
def _no_compile_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed compile call is tried again at once in tests (``compile.callRetrySeconds``
    is the wait in a real compile)."""
    from tutor_agent.lesson import compiler

    monkeypatch.setattr(compiler, "_RETRY_SECONDS", 0.0)


@pytest.fixture(autouse=True)
def _fresh_settings() -> Iterator[None]:
    """`get_settings` is cached for the process: every test starts from an empty cache."""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
