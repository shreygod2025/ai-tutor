#!/usr/bin/env python3
"""Fail when the web app's HTTP routes and docs/integration/openapi.yaml disagree.

Every `route.ts` under `apps/web/app/api` is one path; each exported `GET`, `POST`,
`PUT`, `PATCH` or `DELETE` handler is one operation. The OpenAPI file must list the
same paths with the same operations, and nothing else. A route documented but not
built, or built but not documented, fails the check.

The file is read without a YAML library: a path is a line `  /api/...:` under
`paths:`, and an operation is a line `    <method>:` under it. Keep that layout.

Run by `npm run verify:openapi`; `make verify-openapi` and CI call the same thing.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROUTES = ROOT / "apps" / "web" / "app" / "api"
SPEC = ROOT / "docs" / "integration" / "openapi.yaml"

METHODS = ("get", "post", "put", "patch", "delete")
HANDLER = re.compile(r"^export\s+(?:async\s+)?function\s+(GET|POST|PUT|PATCH|DELETE)\b", re.M)


def routes_in_code() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for route in sorted(ROUTES.rglob("route.ts")):
        relative = route.parent.relative_to(ROUTES).as_posix()
        path = "/api" + ("/" + relative if relative != "." else "")
        path = re.sub(r"\[([^\]]+)\]", r"{\1}", path)
        text = route.read_text(encoding="utf-8")
        methods = {match.lower() for match in HANDLER.findall(text)}
        if methods:
            found[path] = methods
    return found


def routes_in_spec() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    in_paths = False
    current: str | None = None
    for line in SPEC.read_text(encoding="utf-8").splitlines():
        if re.match(r"^paths:\s*$", line):
            in_paths = True
            continue
        if in_paths and re.match(r"^[A-Za-z]", line):  # the next top-level key
            break
        if not in_paths:
            continue
        path = re.match(r"^  (/[^:\s]*):\s*$", line)
        if path:
            current = path.group(1)
            found.setdefault(current, set())
            continue
        operation = re.match(r"^    ([a-z]+):\s*$", line)
        if operation and current and operation.group(1) in METHODS:
            found[current].add(operation.group(1))
    return found


def main() -> int:
    code = routes_in_code()
    spec = routes_in_spec()
    failures: list[str] = []
    for path in sorted(set(code) | set(spec)):
        built = code.get(path, set())
        documented = spec.get(path, set())
        for method in sorted(built - documented):
            failures.append(f"{method.upper()} {path} is built and not in openapi.yaml")
        for method in sorted(documented - built):
            failures.append(f"{method.upper()} {path} is in openapi.yaml and not built")
    if failures:
        for failure in failures:
            print(f"verify-openapi: {failure}", file=sys.stderr)
        return 1
    operations = sum(len(methods) for methods in code.values())
    print(f"verify-openapi: ok ({len(code)} paths, {operations} operations)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
