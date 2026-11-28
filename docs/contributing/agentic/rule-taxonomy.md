# Rule taxonomy

Rules are classified by **failure mode**, not by subsystem. A rule lives in exactly **one**
place. Two copies is one copy plus a future contradiction.

## The five classes

| Class | How it fails | Where it lives |
|---|---|---|
| A — Value | an agent picks a different number | [`limits.json`](../../../packages/contracts/limits.json), imported never retyped |
| B — Forbidden | an agent adds the thing | [`CLAUDE.md`](../../../CLAUDE.md) "Never" + [`verify-forbidden.py`](../../../.agents/hooks/verify-forbidden.py) |
| C — Structural | wrong place or wrong order | nested `CLAUDE.md` + a behavioural test |
| D — Procedure | an agent skips a step | a skill under `.agents/skills/`, mirrored to `.claude/skills/` |
| E — SLO | nothing at authoring time | `limits.json` for the Week 6 eval harness; prose in [`../architecture.md`](../../architecture.md) |

## Decision tree

I have a new rule.

1. **Is it a number, an enum list, or a path template?**
   → **A.** Add it to `limits.json`. Bind it in [`limits.ts`](../../../packages/contracts/src/limits.ts)
   and [`limits.py`](../../../workers/agent/src/tutor_agent/limits.py). Stop.
2. **Is it "never do X"?**
   → **B.** One line on the `CLAUDE.md` "Never" list, one pattern in `verify-forbidden.py`. Stop.
3. **Is it "X must be here / in this order"?**
   → **C.** Nested `CLAUDE.md` in the owning directory **plus** a test that fails when the order
   or location is wrong. The test is the rule; the prose is the signpost.
4. **Is it a multi-step procedure a person could half-do?**
   → **D.** A skill. First pass the four-part test in [skills.md](skills.md).
5. **Is it a measurement target that nothing at authoring time can violate?**
   → **E.** `limits.json` only, plus its row in `../architecture.md`. Nowhere else.

If none of the five fit, it is probably not a rule — it is a preference, and preferences do not
get enforcement.

## Tutor behaviour is not a rule class

How the tutor speaks, how long it talks, what it asks, how it reads the learner and how it
grades an answer are the model's, stated in plain words on its card
(`workers/agent/src/tutor_agent/lesson/prompts.py`). None of that is class A, B or C: a count,
a threshold, a word list or a regex that shapes it is a taste rule, and a taste rule is a bug
(owner's decisions, 8, 14 and 18 October 2026). Code holds only fidelity to the document
(verbatim questions, keys withheld until the reveal, headings in the document's words,
nothing drawn unspoken, praise gated on the verdict) and physical limits (transport,
providers, the renderer, audio timing). The procedure for a behaviour complaint is the
`tutor-behaviour-fix` skill.

## Worked examples

| Class | Rule | Home | Enforcement |
|---|---|---|---|
| A | Upload byte cap | `LIMITS.upload.maxBytes` | `verify-limits.py` flags the bare literal |
| A | Max points per stroke | `LIMITS.canvas.*` | same |
| A | MIME allowlist, storage path templates | `LIMITS.upload.*`, `LIMITS.paths.*` | same |
| B | No Pipecat / Vapi / Retell as default worker | `CLAUDE.md` "Never" (ADR-023) | `verify-forbidden.py` code mode |
| B | No LiveKit video publish | `CLAUDE.md` "Never" | `verify-forbidden.py` video patterns |
| B | No provider SDK import inside `apps/web` | `CLAUDE.md` "Never" | `verify-forbidden.py`, `apps/web` only |
| B | No quota, threshold, word list or regex over the learner's words or the tutor's speech for taste or pacing | `CLAUDE.md` "Never" | review; the `tutor-behaviour-fix` skill names what code may hold |
| C | DataChannel publish order | [`../../reference/agent-worker.md`](../../reference/agent-worker.md) + worker `CLAUDE.md` | [`test_publish_order.py`](../../../workers/agent/tests/test_publish_order.py) |
| C | Tenant comes from JWT `org` only | [`../../integration/launch-and-jwt.md`](../../integration/launch-and-jwt.md) + [`session.ts`](../../../packages/contracts/src/session.ts) | schema + typecheck |
| D | Envelope / JWT claim / limit change across TS + JSON Schema + Python | `tutor-contract-change` skill | `verify-schemas.py`, `verify-limits.py` |
| D | The local acceptance loop and how to read its failures | `tutor-session-verify` skill | the checks it drives |
| D | A behaviour complaint about the tutor: reproduce, locate, prompt or delete, gate, re-test live | `tutor-behaviour-fix` skill | `eval/tutor_lab` and the session ledger |
| E | Ink-ahead P95 | `LIMITS.slo.*` | Week 6 eval harness, not pre-commit |
| E | Voice loop P95 | `LIMITS.slo.*` | same |

## Why class E is separate

An agent editing a token-minting function **cannot violate a P95 target**. There is no edit that
makes an SLO true or false — only a measurement can. Putting SLO numbers in front of an author
at authoring time is pure token cost: every request pays for context that no request can act on.

So SLOs live where the thing that *can* act on them reads from: `limits.json`, for the Week 6
eval harness, with the human-readable table in `../architecture.md`. They do not appear in
`AGENTS.md`, in nested `CLAUDE.md`, in a skill, or in a verify hook.

## Anti-patterns

| Anti-pattern | Why it is wrong |
|---|---|
| Pasting rules into `AGENTS.md` | `AGENTS.md` gets read **because** it is short. Every added line lowers the odds any line is read. Growth destroys the property that makes it work. |
| Writing a skill for a fact | A skill is a procedure. A fact belongs in `limits.json` or a `docs/` line. A skill wrapping one constant is a worse constants file. |
| Restating a number in prose | Prose does not typecheck. The second copy drifts, and nothing catches it. Name the symbol — `LIMITS.upload.maxBytes` — never the value. |
| Cloning a rule into each harness dir | Four harness copies of one rule is four places to forget. See [harness-map.md](harness-map.md). |
| A rule with no failure mode | If you cannot say how an agent breaks it, no class fits and no enforcement is possible. |
