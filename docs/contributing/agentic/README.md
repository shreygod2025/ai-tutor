# Agentic development guide

`AGENTS.md` says what the rules **are**. This folder says what the development **loop is**.

Scope: process only. No numbers, no rule text — pointers and procedure. Numbers live in
[`packages/contracts/limits.json`](../../../packages/contracts/limits.json); the architecture and
the decisions in force live in [`../architecture.md`](../../architecture.md); code that deviates
from it lives in [`../debt.md`](../../debt.md).

## Read in this order

| # | File | Answers |
|---|---|---|
| 1 | [dev-loop.md](dev-loop.md) | How a task goes from ask to commit |
| 2 | [rule-taxonomy.md](rule-taxonomy.md) | I have a new rule — where does it go? |
| 3 | [verification.md](verification.md) | What checks exist, how to run and add one |
| 4 | [skills.md](skills.md) | Which procedures are packaged, and the bar for a new one |
| 5 | [harness-map.md](harness-map.md) | What the Claude Code harness wires, and where the rules live |

Entry points: [`AGENTS.md`](../../../AGENTS.md) for agents, [`CLAUDE.md`](../../../CLAUDE.md) for
commands, [`README.md`](../../../README.md) for humans.

## What the harness has

| Capability | Where |
|---|---|
| Project instruction files | `AGENTS.md`, `CLAUDE.md`, one nested `CLAUDE.md` per package |
| Short system of record | `docs/`, routed from the table in `AGENTS.md` |
| Permissions | [`.claude/settings.json`](../../../.claude/settings.json) |
| Hooks | [`.agents/hooks/`](../../../.agents/hooks/), wired by `.claude/settings.json` |
| Skills | `.agents/skills/`, mirrored byte-for-byte into `.claude/skills/` — see [skills.md](skills.md) |
| Machine-checked invariants | Five verify hooks in pre-commit and CI — see [verification.md](verification.md) |

`praiseAllowed` is the model case: computed in
[`praise.py`](../../../workers/agent/src/tutor_agent/praise.py), asserted by `pytest`, and
independently checked by
[`verify-praise-gate.py`](../../../.agents/hooks/verify-praise-gate.py). A prompt edit cannot
loosen it.

## Gaps

- The local pre-commit hook does not run the test suites; CI (`.github/workflows/ci.yml`) does.
- `format:check` is reported and not enforced.
- The rule set has no negative tests.
