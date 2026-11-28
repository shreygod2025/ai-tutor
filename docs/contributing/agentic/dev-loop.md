# The development loop

Seven steps. Skipping step 1 is how out-of-scope work gets built; skipping step 7 is how the
docs start lying. Everything between them is ordinary.

## 1. Task intake → scope gate

Three questions before any code:

| Question | Authority |
|---|---|
| Is this in Phase 1 at all? | "Not in Phase 1" in [`../architecture.md`](../../architecture.md); the "Never" list in [`CLAUDE.md`](../../../CLAUDE.md) |
| Does it move the product along the lesson flow? | The lesson-flow table in [`../architecture.md`](../../architecture.md#lesson-flow) and the ten client checks in [`AGENTS.md`](../../../AGENTS.md) |
| Does it extend a path that is scheduled for removal? | [`../debt.md`](../../debt.md). If yes, do the debt item instead |

An out-of-scope ask is **routed to the project lead**, not quietly built. Several excluded items
are a day or two of work, and that is exactly why they get routed rather than absorbed. "It was
small" is not a scope decision.

## 2. Locate the authority

| You need | Go to |
|---|---|
| A number, an enum list, a path template | [`packages/contracts/limits.json`](../../../packages/contracts/limits.json) via `LIMITS` in [`limits.ts`](../../../packages/contracts/src/limits.ts) / [`limits.py`](../../../workers/agent/src/tutor_agent/limits.py) |
| The system, the stack, the flow, a decision | [`../architecture.md`](../../architecture.md) |
| How a component behaves | [`../../reference/agent-worker.md`](../../reference/agent-worker.md), [`../../product/lesson-flow.md`](../../product/lesson-flow.md), [`../../reference/learner-actions.md`](../../reference/learner-actions.md), [`../../reference/board.md`](../../reference/board.md), [`../security.md`](../../operations/security.md), [`../../integration/launch-and-jwt.md`](../../integration/launch-and-jwt.md) |

Where a doc and the code disagree, **the code plus `limits.json` wins** and the doc is fixed in
the same change.

## 3. Branch

`master` is the main branch. Branch off it. Do not commit to `master` directly.

## 4. Implement

Fast paths in [`CLAUDE.md`](../../../CLAUDE.md) are the order, not a hint:

| Change | Order |
|---|---|
| New envelope field | `packages/contracts` first → TS → Python → `verify-schemas.py` |
| What the tutor says, asks, writes or decides | The card in [`lesson/prompts.py`](../../../workers/agent/src/tutor_agent/lesson/prompts.py), in plain words. No quota, threshold or regex in code for it. Reproduce first (the session ledger or `eval/tutor_lab`): the `tutor-behaviour-fix` skill |
| `praiseAllowed` and the move after a verdict | Code: [`praise.py`](../../../workers/agent/src/tutor_agent/praise.py), [`pedagogy.choose_action`](../../../workers/agent/src/tutor_agent/lesson/pedagogy/feedback.py). The verdict itself is the model's, against the document's key |
| Compiler, engine or prompt | `eval/tutor_lab` is the gate |
| TCY claim | [`../../integration/launch-and-jwt.md`](../../integration/launch-and-jwt.md) + [`session.ts`](../../../packages/contracts/src/session.ts) |

Import constants. Never retype a value that `limits.json` already owns — see
[rule-taxonomy.md](rule-taxonomy.md) class A.

## 5. Verify

```bash
make verify      # five hooks: schemas, praise-gate, limits, forbidden, harness
make typecheck   # tsc (contracts + web) + ruff
make test        # contracts + web vitest, worker + eval pytest, verify
```

Run `make verify` first: it is the fastest and catches the drift class of failure. Detail and
failure interpretation: [verification.md](verification.md) and [`../../quality/verification.md`](../../quality/verification.md).

## 6. Commit

Pre-commit ([`scripts/git-hooks/pre_commit.py`](../../../scripts/git-hooks/pre_commit.py), installed
by `make hooks-install`) runs the secrets scan, the verify hooks, ruff, and both `tsc` passes.
It does not run the test suites — step 5 is not optional.

## 7. Keep the docs true

In the same commit:

- **The architecture changed** → edit [`../architecture.md`](../../architecture.md) so it states what is now true. A new decision is one row in "Decisions in force" with the next free `ADR-nnn`. A decision that stops being in force is **deleted**, along with every sentence that depended on it. Never annotate a row as superseded and never append a second entry that amends an earlier one.
- **A deviation was removed** → delete its row in [`../debt.md`](../../debt.md).
- **A deviation was introduced knowingly** → add a row to `debt.md` with the action that removes it.

Docs state what is. They do not narrate what was, what changed, or when; `git log` holds that.
The rejected alternative and the reason belong in the commit message.

## If you are an AI agent

- Read [`AGENTS.md`](../../../AGENTS.md), then the one `docs/` page your task names. Stop there.
- Import constants; never retype them.
- When a doc and the code disagree, the code plus `limits.json` wins. Fix the doc.
- Before proposing a new rule, read [rule-taxonomy.md](rule-taxonomy.md). Before writing a skill,
  read [skills.md](skills.md).
