# Phase 1 design

> **The plan as written, August 2026.** This page is kept as the record of how Phase 1 was designed to be built. It cites a blueprint directory that no longer exists and is not a statement of the code. What is true now is [architecture.md](../../architecture.md); what remains is [open.md](open.md).

How the [requirements](requirements.md) get built, and the decisions that span more than one week. Which week owns what: [`allocation.md`](allocation.md).

This page records **approach and evidence bar**. Verdicts land in [`docs/architecture.md`](../../architecture.md) as `ADR-nnn`, per [`dev-loop.md`](../agentic/dev-loop.md) step 7.

---

## 1. Build order, and why it is that order

Five structural decisions set the shape of all six weeks. Each one, if taken later, costs a rewrite.

### 1.1 Ports before vendors

BP0 §3.5: *"Week 1 does not freeze vendors. The worker talks to ports, not SDKs."*

Provider accounts are due Wed 2 Sep, and the Hindi bake-off cannot run before they land. Writing the loop port-first makes Wednesday a plugin-construction swap measured in hours rather than the day the work starts. Nothing on the critical path waits on TCY.

That is not a hedge against a slip — it is the architecture BP0 already specifies. The schedule benefit is a consequence.

### 1.2 The turn loop lives above the mock/real branch

`main.py` has two paths today — the mock branch and `_build_agent_session()` — sharing almost nothing.

> **The loop is parameterised by the ports. The branch selects which port *implementations* are constructed; it must never select which *loop* runs.**

A loop built inside the mock branch dies the moment real providers are enabled, and Wednesday's swap rewrites Tuesday's work. This is the single most expensive mistake available in Week 1.

### 1.3 Contracts exist before their consumers

BP0 §9: *"Character and judge can be stubs until Weeks 4–5; **their contracts must exist now** so we do not rewrite envelopes later."*

All seven envelopes already exist across Zod, JSON Schema and Pydantic. Weeks 2–5 fill them in; they do not reshape them. The one contract change scheduled is typing the `op` field (W1) — see §3.3.

### 1.4 Timing plumbing precedes timing consumption

`AUDIO_SYNC_TAG.wordBoundaries` is defined in all three languages and **nothing writes it**. Both W4 consumers — grapheme reveal and full viseme sync — depend on it, so it is populated in W3.

Both consumers also key off the *same* boundaries, which is why they share a week. One timing integration, not two.

### 1.5 Schema once, writers later

All four BP13 tables land in one W1 migration, including `tenant_cost_settings`, which nothing reads until W5. Splitting one schema across four migrations to match the week each writer arrives is worse than shipping it once.

---

## 2. Cross-cutting architecture

### 2.1 The port layer

Protocols in the worker, mirroring BP0 §3.5. `plugins/providers.py` grows from a description string into the factory selecting on `STT_PROVIDER` / `TTS_PROVIDER` / `LLM_PROVIDER`.

| Port | W1 | Later |
|---|---|---|
| `SttPort` | Mock: scripted transcripts | Vendor closed by ADR-012 |
| `TtsPort` | Mock: silence with synthetic word timings | Real word timestamps feed P-R12 in W3 |
| `LlmPort` | Mock: the canned planner in `tools.py` | ADR-007 routing; fast for talk, strong for judge |
| `ContentPort` | Fixture lesson JSON | TCY pack in W2 |
| `BillingPort` | Logs usage deltas | Accumulates W2, real metering W3, caps W5 |

`quote()` / `commit()` / `get_session_cost()` per BP8 §3.2. **No provider SDK under `apps/web`, ever** — `verify-forbidden.py` fails the commit.

### 2.2 The voice loop

```
mic → Sarvam Realtime STT/VAD → Gemini tutor → Sarvam Bulbul TTS → room audio
                                     ↓
                         EnvelopePublisher (order is fixed)
```

Publish order — `TURN_STATE.speaking` → `AUDIO_SYNC_TAG` → `CHARACTER_CUE` → `STROKE_BATCH` — is **already implemented and tested**. Every week extends what feeds it and leaves `test_publish_order.py` passing unchanged.

`use_tts_aligned_transcript=True` stays on. W1 may publish an empty `visemes[]`; [`docs/reference/agent-worker.md`](../../reference/agent-worker.md) sanctions that explicitly.

### 2.3 The three clocks

BP0 §3.4 — a visual event is runnable only when its segment has started playing **and** its `syncEpochUs` is later than the last barge-in epoch. Both conditions. Only permitted lead is `LIMITS.canvas.skewEarlyMs`.

Two paths in `LIMITS.paths` are **contract**, not preference. Moving either means changing `limits.json` first.

| Symbol | Role |
|---|---|
| `LIMITS.paths.canvasParser` | Parse, validate, batch — off the main thread |
| `LIMITS.paths.threeClockSyncManager` | The release loop gating ink and mouth against the playhead |

`ThreeClockSyncManager` bridges four things (BP3, "Queue Manager Design"): the Zustand store's queues, the canvas worker, the native SVG adapter and the character runtime. **That is why the store is Week 1** — the manager cannot exist without it.

**Measuring** ink-ahead and mouth-ahead against `LIMITS.slo.*` is W4 and W6 work. W1 implements the *rule*. Class E in [`rule-taxonomy.md`](../agentic/rule-taxonomy.md): no edit can make an SLO true or false — only a measurement can.

### 2.4 The parser worker cannot import its own limits

The most important constraint in the board work, and it is not obvious.

[`docs/reference/board.md`](../../reference/board.md) mandates a **classic worker served as a static asset from `public/`**, for mobile browser reach. No bundler step, no module resolution: it **cannot** `import { LIMITS } from "@tutor/contracts"`.

And it will not be caught if it hardcodes them. `verify-limits.py` scans only `.ts`, `.tsx` and `.py`; a `.js` file under `public/` is invisible to the magic-number check. (`verify-forbidden.py` has no extension filter and *does* scan it — the two hooks genuinely disagree about this file.)

> **Decision: the main thread `postMessage`s the limits into the worker at init.** A `.ts` module that imports `LIMITS` owns the values and hands them over. The worker holds no constants of its own.
>
> Hardcoding would pass every hook in the repo and become a silent second source of truth in the one file most likely to need those exact numbers.

Message protocol is BP3's: `PARSE_BATCH`, `ABORT_BATCH`, `ABORT_ALL`, `PING` → `BATCH_PARSED`, `BATCH_ERROR`, `BATCH_ABORTED`, `ABORT_ACK`, `ABORT_ALL_ACK`, `PONG`.

Validation happens **twice, deliberately**: the worker validates, the adapter re-validates. [`docs/reference/board.md`](../../reference/board.md) says both, on purpose.

### 2.5 Barge-in

Invalidation order, from [`docs/reference/board.md`](../../reference/board.md), exact:

1. Pause remote audio
2. Drop queued stroke batches at or before the barge-in epoch
3. Drop queued cues on the same test
4. Abort in-flight parse jobs
5. Character → `listening`
6. **Do not undo committed shapes from finished segments**

Step 6 is the one that gets broken, and it carries a test. Committed ink is what the student was taught; wiping it turns an interruption into a punishment.

W1 delivers *invalidation*. W3 delivers *resume-in-place* — the worker restores `{ unitId, stepId, checkpoint }` and never restarts the unit.

### 2.6 Judgement

`praiseAllowed` is computed in `praise.py` after `judge_student_answer`, from correctness, relevance and completeness. The LLM's own field is ignored. Enforced three ways — code, `pytest`, and `verify-praise-gate.py` — so a prompt edit cannot loosen it.

W3 ships a **degenerate dispatch**: `accept` and `correct` behave fully, `hint` and `retry` collapse to one generic re-ask. Without this, W3's judge returns `action: "hint"` into a function that cannot handle it. W4 adds the real ladder, `StepAttemptState` and `EffortConfig`.

### 2.7 Grounding

Pack-first. `ContentPort.retrieve` returns snippets or nothing; nothing means `not_in_pack`, and the tutor says so and pivots. It does not invent curriculum. A vector DB is optional while the pack is a handful of lessons (ADR-016).

### 2.8 Prompt injection

A student can say anything into the mic and it reaches the LLM. The defence that holds is structural, ranked deliberately (BP10 §4):

1. **Tool allowlist** — the worker executes a fixed, named set and refuses anything else. A model cannot invent a tool it is allowed to run. This is the boundary.
2. Output schema validation on every tool result.
3. Input scrubbing of obvious override phrasing.
4. Refusal policy in the system prompt.

An allowlist is a check in code; a refusal instruction is advice to a model. Prompt copy lives in `.agents/prompts/` and **cannot widen the allowlist**.

---

## 3. Decisions and their evidence bar

### 3.1 ADRs

| ADR | Closes | Evidence required |
|---|---|---|
| **ADR-007** LLM routing | W1 | Latency and cost per turn, fast vs strong. Closable on published pricing without an account — mark **provisional, confirm on real keys** |
| **ADR-012** STT/TTS | W1 | Code-switch WER on Hindi/Hinglish audio; Hindi TTS quality judged by a native speaker. **Go/no-go.** Blocked on provider accounts |
| **ADR-024** Canvas engine | Accepted | Dependency-free native SVG adapter |
| **ADR-021** Effort policy | W1 decision, W4 config | A product decision about hint depth and retries — not a model trick |
| **R8** Where it runs | W1 | Written statement that SFU and Agents are co-located. Barge-in dies if they are continents apart |
| **ADR-022** Host lesson-plan JSON | W2 | Blocked on TCY API docs. BP2a is the proposed contract until then |
| **ADR-020** Character runtime | W3 | Lottie vs Rive vs sprite sheet, decided *with* artwork — which is not due until Fri 11 Sep, the last day of W2 |

**An ADR that cannot close on evidence is recorded open, dated, with the blocker named.** ADR-012 does not close on English-only evidence — BP0 §3.5 is explicit, and the run sheet states the go/no-go to TCY as fact.

### 3.2 Bundle budget

The native SVG board sits behind `CanvasPort`, keeping the renderer swappable while avoiding a paid editor dependency and a large mobile bundle.

### 3.3 Typing the `op` field, and the enum trap

W1 types `STROKE_BATCH`'s `op` as the **complete nine-value set**, in exact `limits.json` order, in both Zod and `schemas/stroke_batch.json`. Per-op *payloads* stay passthrough until W2's full shape mapping.

[`docs/reference/board.md`](../../reference/board.md) already states the closed set *is* `LIMITS.enums.drawOp` and that the adapter rejects anything outside it, so a closed `op` is contract, not scope creep.

The subtlety is `verify-limits.py` check (c): it finds quoted string lists in `envelopes.ts` and treats any with **≥50% overlap** against a `limits.json` enum as that enum's counterpart, then demands **exact equality including order**.

| If you list | Overlap | Result |
|---|---|---|
| the 3 Week 1 ops | 3/9 | Below threshold. Passes, but the set is unenforced — a false sense of safety |
| 5 or more of the 9 | ≥ 0.55 | Must equal all nine in exact order, or the hook fails |

`verify-schemas.py` counts `oneOf` refs at the **top level only**, so per-op payload schemas never risk the seven-kind check.

---

## 4. Hook traps

Moved to [verification.md](../agentic/verification.md#hook-traps), where they are kept true against the hook sources.
