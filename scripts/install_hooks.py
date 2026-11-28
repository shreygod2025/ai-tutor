#!/usr/bin/env python3
"""Install versioned git hooks into .git/hooks (do not copy .git/hooks as source of truth)."""
from __future__ import annotations

import shutil
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "scripts" / "git-hooks" / "pre-commit"
DST = ROOT / ".git" / "hooks" / "pre-commit"


def main() -> None:
    if not (ROOT / ".git").is_dir():
        print("install_hooks: not a git repo", file=sys.stderr)
        raise SystemExit(1)
    if not SRC.is_file():
        print(f"install_hooks: missing {SRC}", file=sys.stderr)
        raise SystemExit(1)
    DST.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SRC, DST)
    mode = DST.stat().st_mode
    DST.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"installed {DST}")


if __name__ == "__main__":
    main()
