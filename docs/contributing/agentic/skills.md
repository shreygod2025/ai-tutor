# Skills

A skill is a **procedure loaded on demand** — class D in [rule-taxonomy.md](rule-taxonomy.md).
It is not documentation, not a constants file, and not a summary of an RFC.

`.agents/skills/` is the source of truth. Claude Code only discovers skills under
`.claude/skills/`, so that directory is a **byte-identical mirror**, not a second
copy to edit — [`verify-harness.py`](../../../.agents/hooks/verify-harness.py) fails the
commit if the two diverge.
Runtime tutor task profiles are a different concept: they do not execute these contributor
skills. See [harness-map.md](harness-map.md).

## Catalogue

| Skill | Trigger phrasing | What it does |
|---|---|---|
| `tutor-contract-change` | "add a field to `STROKE_BATCH`", "new JWT claim", "change a limit" | Walks an envelope / JWT claim / limit change across TypeScript, JSON Schema, and Python in one pass, in the order `CLAUDE.md` mandates, then runs `verify-schemas.py` and `verify-limits.py` |
| `tutor-session-verify` | "run the acceptance loop", "the worker won't join", "verify the session end to end" | Drives authenticated reviewed PDF launch with real providers and separates learner acceptance from synthetic transport checks; see the [shared skill](../../../.agents/skills/tutor-session-verify/SKILL.md). |
| `tutor-behaviour-fix` | "the tutor repeats the heading", "it skipped the method", "it asked that four times", "TCY point 7", any complaint about what the tutor said, asked, wrote or did | Reproduces the complaint from the session ledger or the lab, names the mechanism, decides whether the card or a code rule is at fault, changes the prompt or deletes the rule (never adds a quota or a regex), gates it, re-tests live |
| `tutor-week-task` | "start W3-T05", "what should I work on next", "is this in scope" | Drives one numbered task from [`open.md`](../tasks/open.md) and its week board: picks an unblocked task, runs the scope gate, points at the [hook traps](verification.md#hook-traps), and ticks the box and deletes the open line when it lands. The board-driven variant of [dev-loop.md](dev-loop.md), not a second copy of it |

## The four-part test

A proposed skill must pass **all four**. Three out of four is a `docs/` line.

| # | Test | Fails when |
|---|---|---|
| a | It is a multi-step **procedure**, not a fact | The whole content is one value or one rule |
| b | It fires more than about three times | It is a one-time job |
| c | It saves more than the ~45 min it costs to write and maintain | The procedure is short enough to just do |
| d | It is not already covered by an imported constant or a verify hook | A hook already fails the commit |

Test (d) is the one that kills most proposals. If a verify hook already fails the commit, the
skill adds a second, weaker copy of an enforcement that already works.

## Considered and rejected

Recorded so they are not re-proposed. Each was a real suggestion.

| Proposed | Rejected because |
|---|---|
| `three-clock-sync` | [`../../reference/board.md`](../../reference/board.md) and `ThreeClockSyncManager.tsx` already state the rule. A skill restating them is a copy with a new drift surface. Fails (d). |
| `praise-gate` | Already triple-covered: code in [`praise.py`](../../../workers/agent/src/tutor_agent/praise.py), `pytest`, and [`verify-praise-gate.py`](../../../.agents/hooks/verify-praise-gate.py). Fails test (d). |
| `tcy-jwt` | [`packages/contracts/src/session.ts`](../../../packages/contracts/src/session.ts) **is** the rule. A skill restating a schema is a schema copy. Fails (a) and (d). |
| `canvas-budgets` | Pure class A. Once the values are imported from `limits.json`, a skill is a worse constants file. Fails (a) and (d). |
| `livekit-token` | One function. Fails (a) and (c). |
| `cost-attribution`, `observability` | Post-freeze subjects. Nothing to encode before Week 6, and by then features are frozen. Fails (b). |
| `deploy-compose` | One-time and human-operated. That is a runbook, not an agent procedure. Fails (b). |

## Adding one

1. Check it passes all four tests. Write down which.
2. Check it is class D — not a number (A), a prohibition (B), a location (C), or an SLO (E).
3. Write it under `.agents/skills/`, then copy it to `.claude/skills/` so Claude Code can
   discover it. Name the symbols and files it touches; do not restate their values.
   `npm run verify` fails if the mirror is missing or stale.
4. Add a row to the catalogue above, with trigger phrasing.

If it later stops firing, delete it. A stale skill is worse than no skill: it is confidently
wrong in a place agents are trained to trust.
