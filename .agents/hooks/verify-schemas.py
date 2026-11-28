#!/usr/bin/env python3
"""Fail if DataChannel kinds drift across TS, JSON Schema, and Python."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KINDS = [
    "AUDIO_SYNC_TAG",
    "STROKE_BATCH",
    "CHARACTER_CUE",
    "BARGE_IN",
    "TURN_STATE",
    "LESSON_CURSOR",
    "JUDGEMENT",
    "CAPTION",
    "SESSION_COST",
    "QUIZ_PROMPT",
    "STUDENT_ACTION",
    # ADR-041 development-only observation log.
    "DEV_TRACE",
]
TS = ROOT / "packages" / "contracts" / "src" / "envelopes.ts"
PY = ROOT / "workers" / "agent" / "src" / "tutor_agent" / "envelopes.py"
SCHEMA_DIR = ROOT / "packages" / "contracts" / "schemas"


def fail(msg: str) -> None:
    print(f"verify-schemas: {msg}", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    if not TS.is_file():
        fail(f"missing {TS}")
    ts = TS.read_text(encoding="utf-8")
    py = PY.read_text(encoding="utf-8") if PY.is_file() else ""
    for kind in KINDS:
        if f'"{kind}"' not in ts and f"'{kind}'" not in ts:
            fail(f"{kind} missing from {TS}")
        if PY.is_file() and kind not in py:
            fail(f"{kind} missing from {PY}")
        schema = SCHEMA_DIR / f"{kind.lower()}.json"
        if not schema.is_file():
            fail(f"missing JSON Schema {schema}")
        data = json.loads(schema.read_text(encoding="utf-8"))
        const = (
            data.get("properties", {}).get("kind", {}).get("const")
            or data.get("properties", {}).get("kind", {}).get("enum")
        )
        if const != kind and const != [kind]:
            fail(f"{schema} kind const mismatch: {const!r}")

    union = SCHEMA_DIR / "datachannel-envelope.json"
    if not union.is_file():
        fail(f"missing {union}")
    union_data = json.loads(union.read_text(encoding="utf-8"))
    refs = union_data.get("oneOf") or union_data.get("anyOf") or []
    if len(refs) != len(KINDS):
        fail(f"union should list {len(KINDS)} kinds, got {len(refs)}")

    if "DataChannelEnvelopeSchema" not in ts:
        fail("DataChannelEnvelopeSchema missing from envelopes.ts")
    if not re.search(r"discriminatedUnion\(\s*[\"']kind[\"']", ts):
        fail("TS union must be discriminated on kind")

    print("verify-schemas: ok")


if __name__ == "__main__":
    main()
