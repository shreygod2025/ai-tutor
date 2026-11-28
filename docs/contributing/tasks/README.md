# Delivery tasks

What is being built, in what order, and what is still open. `docs/` says what is true now; this folder says what was planned and what remains.

## The files

| File | Answers | Changes when |
|---|---|---|
| [open.md](open.md) | **What is still open**, grouped by what unblocks it | A task lands: tick it on its week board and delete its line here |
| [requirements.md](requirements.md) | **What** must be true, as 45 numbered requirements, each with its state | Scope changes, or a requirement's state changes |
| `week-N/tasks.md` | **Do this**: the numbered tasks of each week, with a ticked box for each that is done | Continuously, as work lands |
| [allocation.md](allocation.md) | Which week owned each deliverable in the original calendar, and how the PDF scope amendment related to it | The plan as written; kept as the record |
| [design.md](design.md) | The build order and the cross-cutting decisions as planned | The plan as written; kept as the record |
| [tcy-pdf-tutor-plan.md](tcy-pdf-tutor-plan.md) | The PDF tutor implementation baseline from September, whose core landed as ADR-033 and ADR-040 | The plan as written; kept as the record |

The three plan pages describe the plan at the time it was written and cite a blueprint directory that no longer exists. They are not a statement of the code. For the code, read [architecture.md](../../architecture.md); for the gaps, [debt.md](../../debt.md).

## The weeks

Six weeks, 31 August to 9 October 2026. Features froze at the end of Week 5; Week 6 is load, proof and handover.

| Week | Built | Checks reached |
|---|---|---|
| [1](week-1/tasks.md) | Board and voice on a phone: the walking skeleton | none by design |
| [2](week-2/tasks.md) | Planner launch, real lesson plan, uploads | 1, 7 |
| [3](week-3/tasks.md) | Full lesson, English and Hindi, interruptions, grounded, first real cost | 4, 5, 8 |
| [4](week-4/tasks.md) | Writing in step with the voice, the character, hints and retries, the production stack | 2, 3, 6 |
| [5](week-5/tasks.md) | Caps, notes, the administrator's view. Features stop | 9, 10 |
| [6](week-6/tasks.md) | Load, service-level proof, handover | proof, not new checks |

Week 1 also holds its [demo runbook](week-1/DEMO.md), its [build report](week-1/HANDOFF.md) and the [Hindi bake-off](week-1/HINDI-BAKEOFF.md); Week 2 its [handoff](week-2/HANDOFF.md). They are the record of those weeks.

## The ID scheme

| Shape | Means |
|---|---|
| `P-Rnn` | A Phase 1 requirement, in [requirements.md](requirements.md) |
| `W<n>-T<kk>` | Week *n*, task *kk*, in `week-n/tasks.md` |

Every task cites at least one requirement. A task with no requirement is scope creep wearing a number.

## Precedence

1. [`packages/contracts/limits.json`](../../../packages/contracts/limits.json): every number, enum list and path template.
2. [`docs/architecture.md`](../../architecture.md) and the pages under `docs/`: what is true now.
3. [open.md](open.md) and the week boards: what remains.
4. The three plan pages: what was planned.

Where a plan page disagrees with the code or `limits.json`, the plan page is stale.

## Writing rules

Same as the rest of the repository ([rule-taxonomy.md](../agentic/rule-taxonomy.md)).

- Never write a number `limits.json` owns. Write the symbol.
- Never restate a rule. Link to the `CLAUDE.md` "Never" list or the owning `docs/` page.
- A decision goes in [architecture.md](../../architecture.md) as an `ADR-nnn` row, not here.
- A ticked box names where the work lives and what proves it. An unticked box names what it waits on.
- Out-of-scope work is routed to the project lead, not absorbed.

The `tutor-week-task` skill drives one task through this folder, the scope gate and the verify gates.
