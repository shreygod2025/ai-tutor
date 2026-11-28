---
name: tutor-week-task
description: "Pick up and complete one numbered task from the delivery task boards, in the order the repo mandates, with the right verify gate and the box ticked. Use for: 'start W3-T05', 'what should I work on next', 'pick up the next task', 'is this in scope', 'which week owns this', 'tick off the task I just finished', or any work driven by docs/contributing/tasks/open.md or docs/contributing/tasks/week-<n>/tasks.md."
metadata:
  version: 3.0.0
---

# Tutor week task

The generic loop is [`docs/contributing/agentic/dev-loop.md`](../../../docs/contributing/agentic/dev-loop.md). **Read it; this skill does not replace it.** What this adds is the board-driven variant: which task is actually unblocked, what it waits on, which hook gates it, and what to tick when it lands.

The live board is [`docs/contributing/tasks/open.md`](../../../docs/contributing/tasks/open.md): every open task, grouped by what unblocks it. The six week boards under [`docs/contributing/tasks/`](../../../docs/contributing/tasks/README.md) are the record of each task and the place its box is ticked. The three plan pages there (`allocation.md`, `design.md`, `tcy-pdf-tutor-plan.md`) are the plan as written in September and are not a statement of the code.

> [!IMPORTANT]
> An unticked box is not evidence the work is outstanding. Before picking up a task,
> confirm against the code that it is not already built. If it is, tick it, delete its
> line from `open.md`, and say so rather than rebuilding it.

## Steps

1. **Find the task.** Open [`open.md`](../../../docs/contributing/tasks/open.md). The first two groups wait on TCY and nothing on this side moves them. The third group, "build it, or delete the symbol", is the work: each row is a decision and then a build or a deletion, and each closes a [`debt.md`](../../../docs/debt.md) row. The fourth needs a device, a schedule or a network tool.

2. **Read the task on its week board.** `docs/contributing/tasks/week-<n>/tasks.md`: what it is, which requirement it serves, what it waits on, and what proves it.

3. **Run the scope gate** ([`dev-loop.md`](../../../docs/contributing/agentic/dev-loop.md) §1):
   - Is this in Phase 1 at all? The `CLAUDE.md` "Never" list and the "Not Phase 1" section of [`requirements.md`](../../../docs/contributing/tasks/requirements.md).
   - Does it extend a path listed in `debt.md` for removal? Then do the debt item instead.

   Out-of-scope work is routed to the project lead, not absorbed. "It was small" is not a scope decision.

4. **Check the requirement trace.** Every task cites a `P-Rnn` from [`requirements.md`](../../../docs/contributing/tasks/requirements.md). If you cannot state which requirement the work serves, it is scope creep wearing a number: stop.

5. **Read before touching a file.** The task's own lines, then the hook traps in [`verification.md`](../../../docs/contributing/agentic/verification.md#hook-traps). Skipping them is how a task gets built twice.

6. **Locate the authority** ([`dev-loop.md`](../../../docs/contributing/agentic/dev-loop.md) §2). Numbers, enums and paths from `limits.json`; behaviour from `docs/`. Where a plan page disagrees with `limits.json` or `docs/`, the plan page is stale.

7. **Implement.** Import constants; never retype a value `limits.json` owns. Contract changes go through the `tutor-contract-change` skill. A new or changed HTTP route updates `docs/integration/openapi.yaml`, `api-reference.md` and `errors.md`.

8. **Verify**, in this order:
   ```
   npm run verify          # five hooks: fastest, catches the drift class
   npm run verify:openapi  # when a route changed
   npm run typecheck       # tsc + ruff
   npm run test            # vitest + pytest + verify
   ```
   The commit hook does **not** run `vitest` or `pytest`. Where a definition of done names `npm run test`, that command is the only thing enforcing it. A compiler, engine or prompt change is gated by `eval/tutor_lab` as well.

9. **Tick the box** on the week board and **delete the line** in `open.md`. The boards are the tracker; there is no second one.

10. **Keep the docs true** ([`dev-loop.md`](../../../docs/contributing/agentic/dev-loop.md) step 7): a decision is one row in "Decisions in force" in [`architecture.md`](../../../docs/architecture.md); a removed deviation deletes its row in [`debt.md`](../../../docs/debt.md); a requirement whose state changed is updated in `requirements.md`. State what is; do not narrate what changed.

11. **If a TCY dependency slipped**, record it the day it slipped on the task's line in `open.md`.

## Decision table

| Situation | Do this |
|---|---|
| Everything left is blocked on TCY | Work the "build it, or delete the symbol" group. Each row closes a debt row either way |
| A task is bigger than its description | Split it, keeping the requirement trace. Do not widen the requirement to fit the work |
| The work is not on any board | Scope gate first. If it belongs to Phase 1 and is genuinely missing, add it to the week whose checks it serves **with a requirement trace**, and to `open.md` |
| A task seems to need something not built | Say so, and name the debt row or add one. Do not silently pull unplanned work forward |
| A verify hook fails and you cannot see why | The hook traps in [`verification.md`](../../../docs/contributing/agentic/verification.md#hook-traps) |
| Someone wants a feature | Features froze at the end of Week 5. It is a defect, a measurement, a document, or it is Phase 2 |
| A complaint about what the tutor said, asked, wrote or did | The `tutor-behaviour-fix` skill: reproduce from the ledger or the lab first; the fix is the card or a deleted code rule, never a new quota or regex |

## Why this is a skill and not a docs line

The four-part test in [`skills.md`](../../../docs/contributing/agentic/skills.md), answered:

| Test | Verdict |
|---|---|
| a — multi-step procedure, not a fact | Pass. Eleven steps across the boards, the gates and the record |
| b — fires more than about three times | Pass. Forty-odd open tasks, and every debt row |
| c — saves more than the time it costs | Pass. It removes a re-derivation of "which task is unblocked, what it waits on, which hook gates it" on every pickup |
| d — not already covered by an imported constant or a verify hook | Pass. No hook knows about task ids or the boards |

**The redundancy risk is real.** `dev-loop.md` already describes the generic loop, and this skill must stay narrower: the board-driven variant that knows the id scheme and the open list. It links to `dev-loop.md` rather than restating it. If it drifts into a second copy of that loop, `skills.md` says delete it, and that stays true.
