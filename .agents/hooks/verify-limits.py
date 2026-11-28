#!/usr/bin/env python3
"""Fail if packages/contracts/limits.json drifts from the code that must obey it.

Three checks:
  (a) every top-level section of limits.json is named by limits.ts and limits.py;
  (b) no distinctive value from limits.json is retyped as a bare numeric literal;
  (c) every enum in limits.json matches its Zod / Literal counterpart, where one exists.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIMITS_JSON = ROOT / "packages" / "contracts" / "limits.json"
TS = ROOT / "packages" / "contracts" / "src" / "limits.ts"
PY = ROOT / "workers" / "agent" / "src" / "tutor_agent" / "limits.py"

# (b) Directories walked for retyped constants. limits.ts / limits.py are where the
# values are *allowed* to appear, so they are skipped.
SCAN_DIRS = [
    ROOT / "apps" / "web",
    ROOT / "workers" / "agent" / "src",
    ROOT / "packages" / "contracts" / "src",
]
SCAN_EXTS = {".ts", ".tsx", ".py"}
SKIP_DIRS = {"node_modules", ".next", ".venv", "__pycache__", "dist", "build", ".turbo"}
SKIP_FILES = {TS.resolve(), PY.resolve()}

# (b) Only values this large are distinctive enough to be worth flagging. Small numbers
# (4, 5, 6, 12, 20, 25, 40, 60, 80) collide with indices, retry counts and so on.
MIN_FLAGGED_VALUE = 100

# (b) Values that clear MIN_FLAGGED_VALUE but are still too common to flag. A hook that
# cries wolf gets deleted, so anything ambiguous belongs here.
ALLOWLIST = {
    100,  # percentages and ratios
    120,  # also the JWT TTL bound spelled out in apps/web/lib/auth/verifyPlatformJwt.ts
    200,  # HTTP status
    500,  # HTTP status
    1000,  # s <-> ms <-> us conversions (Date.now() / 1000, time_ns() // 1000)
    2048,  # power-of-two byte windows (ISO 32000 linearization window in pdfInspect.ts)
    3000,  # dev server port
}

# (c) Files whose enum-shaped lists must agree with limits.json "enums".
ENUM_FILES = [
    ROOT / "packages" / "contracts" / "src" / "envelopes.ts",
    ROOT / "packages" / "contracts" / "src" / "session.ts",
    TS,
    ROOT / "workers" / "agent" / "src" / "tutor_agent" / "envelopes.py",
]
# (c) A list counts as an enum's counterpart only if it overlaps this much. Below the
# threshold the list is a different concept and is left alone.
COUNTERPART_OVERLAP = 0.5

NUMBER_RE = re.compile(r"(?<![\w.$])(\d+)(?![\w.])")


def fail(msg: str) -> None:
    print(f"verify-limits: {msg}", file=sys.stderr)
    sys.exit(1)


def strip_literals(text: str, lang: str) -> str:
    """Blank out strings and comments, keeping newlines so line numbers survive.

    Deliberately conservative: when in doubt it erases more, which can only cause a
    missed magic number, never a false alarm.
    """
    out: list[str] = []
    i, n = 0, len(text)

    def blank(chunk: str) -> None:
        out.append("".join(ch if ch == "\n" else " " for ch in chunk))

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if (lang == "py" and ch == "#") or (lang == "ts" and ch == "/" and nxt == "/"):
            end = text.find("\n", i)
            end = n if end < 0 else end
            blank(text[i:end])
            i = end
            continue
        if lang == "ts" and ch == "/" and nxt == "*":
            end = text.find("*/", i + 2)
            end = n if end < 0 else end + 2
            blank(text[i:end])
            i = end
            continue
        if ch in "\"'" or (lang == "ts" and ch == "`"):
            quote = ch * 3 if lang == "py" and text[i : i + 3] == ch * 3 else ch
            j = i + len(quote)
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text.startswith(quote, j):
                    j += len(quote)
                    break
                if len(quote) == 1 and quote != "`" and text[j] == "\n":
                    break
                j += 1
            end = min(j, n)
            blank(text[i:end])
            i = end
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def numeric_values(node: object, sink: set[int]) -> None:
    if isinstance(node, bool):
        return
    if isinstance(node, int | float):
        if float(node).is_integer() and node >= MIN_FLAGGED_VALUE:
            sink.add(int(node))
        return
    if isinstance(node, dict):
        for value in node.values():
            numeric_values(value, sink)
    elif isinstance(node, list):
        for value in node:
            numeric_values(value, sink)


def source_files() -> list[Path]:
    found: list[Path] = []
    for base in SCAN_DIRS:
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix not in SCAN_EXTS:
                continue
            if SKIP_DIRS.intersection(path.parts):
                continue
            if path.resolve() in SKIP_FILES:
                continue
            found.append(path)
    return found


def quoted_lists(text: str) -> list[list[str]]:
    """Every flat ["a", "b", ...] list of plain strings (Literal[...] included)."""
    lists: list[list[str]] = []
    for start, ch in enumerate(text):
        if ch != "[":
            continue
        items: list[str] = []
        ok = True
        j = start + 1
        while j < len(text):
            cur = text[j]
            if cur == "]":
                break
            if cur in "\"'":
                end = text.find(cur, j + 1)
                if end < 0:
                    ok = False
                    break
                items.append(text[j + 1 : end])
                j = end + 1
                continue
            if not cur.isspace() and cur != ",":
                ok = False
                break
            j += 1
        if ok and items:
            lists.append(items)
    return lists


def overlap(a: list[str], b: list[str]) -> float:
    sa, sb = set(a), set(b)
    return len(sa & sb) / len(sa | sb) if sa | sb else 0.0


def check_sections(limits: dict) -> None:
    if not TS.is_file():
        fail(f"missing {TS}")
    if not PY.is_file():
        fail(f"missing {PY}")
    ts = TS.read_text(encoding="utf-8")
    py = PY.read_text(encoding="utf-8")
    for key in limits:
        if key.startswith("$"):
            continue
        if f'"{key}"' not in ts:
            fail(f'section "{key}" of limits.json is not reachable from {TS}')
        if f'"{key}"' not in py:
            fail(f'section "{key}" of limits.json is not reachable from {PY}')


def check_magic_numbers(limits: dict) -> None:
    values: set[int] = set()
    numeric_values(limits, values)
    flagged = values - ALLOWLIST
    if not flagged:
        return
    for path in source_files():
        lang = "py" if path.suffix == ".py" else "ts"
        stripped = strip_literals(path.read_text(encoding="utf-8"), lang)
        for lineno, line in enumerate(stripped.splitlines(), start=1):
            for match in NUMBER_RE.finditer(line):
                if int(match.group(1)) not in flagged:
                    continue
                rel = path.relative_to(ROOT).as_posix()
                fail(
                    f"{rel}:{lineno} retypes {match.group(1)}, which limits.json owns; "
                    "import it from @tutor/contracts or tutor_agent.limits"
                )


def check_enums(limits: dict) -> None:
    by_file = [
        (path, quoted_lists(path.read_text(encoding="utf-8")))
        for path in ENUM_FILES
        if path.is_file()
    ]
    for name, expected in limits.get("enums", {}).items():
        for path, lists in by_file:
            near = [lst for lst in lists if overlap(lst, expected) >= COUNTERPART_OVERLAP]
            if not near:
                continue  # no counterpart in this file yet — nothing to drift from
            if any(lst == expected for lst in near):
                continue
            rel = path.relative_to(ROOT).as_posix()
            fail(f'enum "{name}" in {rel} is {near[0]}, limits.json says {expected}')


def main() -> None:
    if not LIMITS_JSON.is_file():
        fail(f"missing {LIMITS_JSON}")
    limits = json.loads(LIMITS_JSON.read_text(encoding="utf-8"))
    check_sections(limits)
    check_magic_numbers(limits)
    check_enums(limits)
    print("verify-limits: ok")


if __name__ == "__main__":
    main()
