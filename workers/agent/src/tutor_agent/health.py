"""Fail loud when production providers are missing.

This module reads NO environment variables of its own and names NO vendor.
Everything comes from `tutor_agent.config`, which is the single door to the
environment.
"""

from __future__ import annotations

import sys

from tutor_agent.config import get_settings


def check_or_exit() -> None:
    """Exit before registration if selected runtime or credentials are invalid."""
    settings = get_settings()
    try:
        settings.validate_runtime()
    except ValueError as error:
        print(f"FATAL: {error}", file=sys.stderr)
        raise SystemExit(2) from error

    missing = settings.missing_provider_keys()
    if settings.missing_transport():
        missing.append(" / ".join(settings.missing_transport()))

    if missing:
        print(
            "FATAL: required worker configuration missing: "
            + ", ".join(missing)
            + ". Supply Client-owned provider keys for learner sessions.",
            file=sys.stderr,
        )
        raise SystemExit(2)
