"""Only ``plugins/`` builds a vendor client; the session and the lesson engine name none."""

from __future__ import annotations

import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "tutor_agent"

#: A vendor SDK or a LiveKit vendor plugin being imported.
VENDOR_IMPORT = re.compile(
    r"^\s*(?:from|import)\s+(?:openai|sarvamai)\b"
    r"|^\s*from\s+livekit\.plugins\s+import\s+[^\n]*\b(?:openai|rumik_ai|sarvam|silero)\b"
    r"|^\s*(?:from|import)\s+livekit\.plugins\.(?:openai|rumik_ai|sarvam|silero)\b",
    re.MULTILINE,
)

def test_no_module_outside_plugins_imports_a_vendor() -> None:
    offenders = sorted(
        str(path.relative_to(PACKAGE))
        for path in PACKAGE.rglob("*.py")
        if "plugins" not in path.relative_to(PACKAGE).parts
        and VENDOR_IMPORT.search(path.read_text(encoding="utf-8"))
    )
    assert offenders == []


def test_the_session_and_the_lesson_engine_branch_on_no_vendor_name() -> None:
    vendor = re.compile(r"""["'](?:deepseek|gemini|openai|cartesia|rumik|wavenet)["']""")
    modules = [PACKAGE / "livekit_session.py", *sorted((PACKAGE / "lesson").glob("*.py"))]
    offenders = [
        f"{path.name}:{number}"
        for path in modules
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if vendor.search(line)
    ]
    assert offenders == []
