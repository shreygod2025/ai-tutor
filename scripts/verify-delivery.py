"""Reproducible automated delivery gates. Does not certify manual client acceptance."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NPM = "npm.cmd" if os.name == "nt" else "npm"


def source_digest() -> str:
    paths = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"],
                           cwd=ROOT, capture_output=True, check=True).stdout.decode().split("\0")
    digest = hashlib.sha256()
    for name in sorted(set(paths)):
        path = ROOT / name
        if not name or name.startswith("artifacts/") or not path.is_file():
            continue
        digest.update(name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def main() -> int:
    initial_digest = source_digest()
    gates = [
        ("invariants", [NPM, "run", "verify"]),
        ("types", [NPM, "run", "typecheck"]),
        ("contracts", [NPM, "run", "test", "-w", "@tutor/contracts"]),
        ("web", [NPM, "run", "test", "-w", "web"]),
    ]
    if os.name == "nt":
        # Compose's images command follows the old container after a rebuild. Resolve
        # the configured build tag, then pin the audit to that immutable image ID.
        # Capture config internally: its environment must never be printed.
        config = json.loads(subprocess.check_output(
            ["docker", "compose", "--profile", "*", "config", "--format", "json"],
            cwd=ROOT, text=True))
        tag = config["services"]["agent"].get("image", f"{config['name']}-agent")
        image = subprocess.check_output(
            ["docker", "image", "inspect", tag, "--format", "{{.Id}}"],
            cwd=ROOT, text=True).strip()
        if not image:
            raise RuntimeError("Build the agent image before running Linux worker gates")
        command = ["docker", "run", "--rm"]
        mounted = (
            "workers/agent", "packages/contracts", "AGENTS.md", "apps/web/tests/fixtures",
            "content", "eval",
        )
        for relative in mounted:
            command += [
                "--mount", f"type=bind,source={ROOT / relative},target=/audit/{relative},readonly"
            ]
        command += ["--workdir", "/audit", "--entrypoint", "sh", image, "-c",
                    "pip install --quiet --target /tmp/test-deps pytest && "
                    "PYTHONPATH=/audit/workers/agent/src:/tmp/test-deps "
                    "python -m pytest workers/agent/tests -q -p no:cacheprovider"]
    else:
        command = ["python", "scripts/checks.py", "pytest"]
    gates.append(("worker", command))
    results = []
    for name, command in gates:
        started = time.monotonic()
        print(f"Delivery gate: {name}", flush=True)
        result = subprocess.run(command, cwd=ROOT, check=False)
        results.append({"gate": name, "exitCode": result.returncode,
                        "elapsedSeconds": round(time.monotonic() - started, 2)})
    final_digest = source_digest()
    results.append({"gate": "source_unchanged_during_checks",
                    "exitCode": int(initial_digest != final_digest)})
    report = {"timestamp": datetime.now(UTC).isoformat(), "gates": results,
              "sourceSha256": final_digest,
              "productionAccepted": False,
              "manualAcceptance": "Pending all ten client checks on TCY staging; synthetic "
                                  "tests do not replace these."}
    output = ROOT / "artifacts" / "delivery-verification.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Evidence: {output}")
    return int(any(result["exitCode"] for result in results))


if __name__ == "__main__":
    raise SystemExit(main())
