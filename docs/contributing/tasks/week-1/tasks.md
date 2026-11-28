# Week 1 — Board + voice on a phone

**Mon 31 Aug – Fri 4 Sep 2026.** Ground zero → a walking skeleton you can talk to on a handset.

Scope: [`allocation.md`](../allocation.md) · Requirements: [`requirements.md`](../requirements.md) · Architecture: [`design.md`](../design.md)

> **No client acceptance check completes this week.** The ten checks are the 9 Oct bar. This week builds the skeleton beneath all of them.

**Verify.** `npm run verify` (five hooks, fastest) · `npm run typecheck` · `npm run test`. The commit hook does **not** run the test suites — where a task names `npm run test`, that is the only thing enforcing it.

---

## Mon 31 Aug — ports and runway

Nothing here is blocked. *TCY: named backend and content contacts due today.*

- [x] **W1-T01 — Port protocols.** `workers/agent/src/tutor_agent/ports.py` (new).
  `SttPort`, `TtsPort`, `LlmPort`, `ContentPort`, `BillingPort` as protocols mirroring BP0 §3.5. `BillingPort` gets `quote`/`commit`/`get_session_cost` per BP8 §3.2. Types only.
  *P-R06 · Done:* `npm run typecheck` passes; no module outside `plugins/` names a vendor.

- [x] **W1-T02 — Mock behind every port.** `plugins/` modules, `plugins/providers.py`.
  Mock STT replays scripted transcripts; mock TTS returns silence with synthetic word timings; mock LLM wraps the canned planner in `tools.py`. `providers.py` becomes the selecting factory.
  *P-R07 · Blocked by T01 · Done:* the worker starts under `TUTOR_MOCK_PROVIDERS=1` with every port resolved through the factory.

- [x] **W1-T03 — ContentPort + grow the fixture.** `content.py` (new), `apps/web/tests/fixtures/lesson-plan.json`, `cursor.py`.
  The fixture has one unit with a single `ask` step — a cursor state machine needs a sequence. Add `explain` → `example` → `ask` using `LIMITS.enums.stepKind`. Remove the hardcoded `u1`/`s1` defaults from `SessionMemory`.
  *P-R09 · Blocked by T01 · Done:* the worker teaches from the file; deleting it fails loudly rather than defaulting.

- [x] **W1-T04 — Phone rig over HTTPS.** Environment, no files.
  Mic capture needs a **secure context**; plain HTTP on a LAN address silently never prompts. Tunnel or local cert — see the mobile note in the `tutor-session-verify` skill.
  *P-R42 · Done:* the home page loads on a real handset and the mic prompt appears.
  *Do this first. Discovering it on Friday costs the demo.*

- [x] **W1-T05 — Session store.** `apps/web/store/useTutorSessionStore.ts` (new).
  Zustand, `subscribeWithSelector`. Session slice plus **stroke and cue queues** — `ThreeClockSyncManager` (T12) bridges these, so the store cannot wait for W2. The character slice extends it in W2.
  *P-R22 · Done:* `npm run typecheck` passes.

- [x] **W1-T06 — Housekeeping: two standing defects.** `.agents/hooks/verify-forbidden.py`, `.prettierignore`.
  Add `.venv` to `EXCLUDE_DIRS` — docs mode currently walks `workers/agent/.venv/**` on every commit and CI run. Decide whether `docs/` joins `.prettierignore`.
  *No requirement — tooling debt · Done:* `npm run verify:docs` completes quickly. *Both tax every commit for six weeks.*

---

## Tue 1 Sep — the loop, the board, the clocks

- [x] **W1-T07 — Turn loop above the mock/real branch.** `main.py`.
  Replace the single hardcoded utterance and the `asyncio.Event().wait()` park with a real loop driven by the ports.
  **Critical:** the loop lives *above* the branch, parameterised by ports. The branch selects which implementations are constructed, never which loop runs — otherwise Wednesday's swap rewrites this task.
  *P-R10, P-R11 · Blocked by T02, T03 · Done:* a student utterance produces a tutor utterance under mocks, and `test_publish_order.py` passes **unchanged**.

- [x] **W1-T08 — `TURN_STATE` from real events.** `main.py`, `publish.py`.
  Driven by actual VAD and STT events, from `LIMITS.enums.turnState`. Not a timer.
  *P-R10 · Blocked by T07 · Done:* states change in response to speech; publish order untouched.

- [x] **W1-T09 — Cursor state machine + `LESSON_CURSOR`.** `cursor.py`, `publish.py`, `tests/test_cursor.py` (new).
  Advance through `LIMITS.enums.checkpoint` in order; publish after each committed step; never skip a unit.
  *P-R14 · Blocked by T03, T07 · Done:* a test asserts `restore()` does **not** rewind the unit (ADR-014); `npm run test` passes.

- [x] **W1-T10 — Type the `op` field.** `packages/contracts/src/envelopes.ts`, `schemas/stroke_batch.json`.
  Use the `tutor-contract-change` skill. All **nine** ops in exact `limits.json` order in both places; per-op payloads stay passthrough.
  **Trap:** `verify-limits.py` check (c) demands exact equality once a list overlaps an enum by ≥50%. Listing only the three W1 ops sits below threshold — passes, but unenforced. See [`design.md`](../design.md) §3.3.
  *P-R23 · Done:* `npm run verify` passes; `datachannel-envelope.json` still has exactly seven top-level refs.

- [x] **W1-T11 — Parser worker.** `apps/web/public/workers/canvas-parser.js` (new — the path is `LIMITS.paths.canvasParser`), plus a `.ts` module owning the values.
  Classic worker, static asset, off the main thread. BP3's message protocol: `PARSE_BATCH`/`ABORT_BATCH`/`ABORT_ALL`/`PING`.
  **Critical:** it cannot import `@tutor/contracts`, and `verify-limits.py` does not scan `.js` — hardcoded caps would be silent, undetectable drift. Limits arrive by `postMessage` at init; the worker holds no constants.
  *P-R21 · Blocked by T10 · Done:* an op outside `LIMITS.enums.drawOp` is rejected, not coerced; the file holds no numeric literals.

- [x] **W1-T12 — `ThreeClockSyncManager`.** `apps/web/components/tutor/ThreeClockSyncManager.tsx` (new — `LIMITS.paths.threeClockSyncManager`).
  BP0 §3.4's join rule: runnable only when the segment has started playing **and** `syncEpochUs` is later than the last barge-in epoch. Both. Only permitted lead is `LIMITS.canvas.skewEarlyMs`. Renders no visible UI.
  **Trap:** `session.bargeInMsTarget` is outside the hook's allowlist. Import every value.
  *P-R22 · Blocked by T05, T11 · Done:* an event whose segment has not started does not render; `npm run verify` passes.

- [x] **W1-T13 — native SVG behind `CanvasPort`.** Superseded by ADR-024; no paid editor dependency.
  Dynamic import so the chunk stays off the initial load. Map `freehand`, `rect`, `text` only. Deterministic shape ids. `applyCommands` respects `LIMITS.canvas` per-frame budget — overflow waits for the next frame. Adapter re-validates what the worker validated.
  **Invariant:** accept only operations in `LIMITS.enums.drawOp`; video remains forbidden.
  *P-R23, P-R42 · Blocked by T11 · Done:* the same batch applied twice yields identical ids and no duplicates; the gzipped chunk is measured on T04's device and recorded with the device named.

---

## Wed 2 Sep — keys land, bake-off opens

T14 and T15 are the **only** TCY-blocked tasks this week. T16–T18 are the deliberate unblocked track.

- [x] **W1-T14 — Real plugins behind the ports.** `plugins/`.
  Construct real STT/TTS/LLM behind the existing ports. Keys are Client-owned, server-side only.
  *P-R08 · Blocked by T02 + **provider accounts (Wed 2 Sep)** · Fallback:* the loop already runs on mocks, so the demo is unaffected and the swap stays hours.
  *Done:* keys present runs the same loop; keys missing without the mock flag still exits loudly.

- [x] **W1-T15 — Hindi / Hinglish bake-off.** `eval/` harness.
  Code-switch WER on Hindi and Hinglish audio; Hindi TTS quality judged by a native speaker. **Go/no-go** — if Hindi is not good enough we change suppliers, and that decision belongs in Week 1.
  *P-R08 · Blocked by T14 + **provider accounts** · Fallback:* build the harness and run it on recorded audio. If keys never arrive, **ADR-012 stays open**, dated, and the day-for-day rule fires. It does **not** close on English-only evidence.

- [x] **W1-T16 — Viseme sheet for the Client artist.** `docs/` viseme sheet.
  BP11 §3.3's four parts: mapping table, reference mouth shapes, timing requirements, file-format requirements.
  *P-R26 · Done:* **sent to TCY**, not merely written. Artwork is due Fri 11 Sep and risk R7 says late art is survivable only if the placeholder was agreed early.
  *Zero client dependency. Nothing about this waits on anyone.*

- [x] **W1-T17 — All four tables, one migration.** migration, `route.ts`.
  `sessions`, `session_cost_breakdown`, `session_judgements`, `tenant_cost_settings` per BP13 §3. INSERT a row on init. `tenantId` from the JWT `org` claim only. Postgres is in Compose with no consumer; this is its first.
  **Why all four now:** `tenant_cost_settings` is not read until W5, but four migrations for one schema is worse than one. See [`allocation.md`](../allocation.md) I3.
  *P-R31, P-R02 · Done:* a row appears on init; `npm run verify` passes.

- [x] **W1-T18 — BillingPort logs deltas.** `plugins/billing.py`.
  Log per turn. **No cap enforcement** — `LIMITS.cost.*` has nothing behind it until W5, and claiming otherwise on a demo call is the real risk.
  *P-R32 · Blocked by T01, T07 · Done:* deltas appear in the log across a full session.

---

## Thu 3 Sep — character, barge-in, eval

- [x] **W1-T19 — Character FSM + geometric placeholder.** `apps/web/components/tutor/`, `SessionShell.tsx`.
  Exactly `LIMITS.enums.characterState` — no fourth state. Visible mouth movement. `CHARACTER_CUE` handled.
  **Trap:** BP11 Appendix A's viseme timings are values — they belong in `limits.json`, not the component. Adding a **new** top-level section? Bind `limits.ts` and `limits.py` **first**, add the JSON key **last** ([`design.md`](../design.md) §4.3).
  *P-R26 · Blocked by T12 · Done:* all three states render; `npm run verify` passes.

- [x] **W1-T20 — Barge-in: publish and invalidate.** `publish.py`, `main.py`, `ThreeClockSyncManager.tsx`, `SessionShell.tsx`.
  Worker publishes `BARGE_IN` then `TURN_STATE` `interrupted`. Client runs [`docs/reference/board.md`](../../../reference/board.md)'s order: pause audio → drop queued batches → drop queued cues → abort in-flight parses → character to `listening` → **do not undo committed shapes**.
  *P-R27 · Blocked by T19, T12 · Done:* a test asserts committed ink from finished segments survives a barge-in. That is the step that gets broken.
  *Invalidation only. Resume-in-place is W3.*

- [x] **W1-T21 — Eval mock adapter + first fixtures.** `eval/` per BP7 §6.1.
  BP7 §7.1's `EvalAdapter` in mock mode. `teach_*` and `bargein_*` fixtures in BP7 §6.2's YAML schema.
  *P-R40 · Blocked by T07, T20 · Done:* one fixture from each category runs end to end.
  *Mock mode only. Integration adapter is W2; CI gates are W4.*

---

## Fri 4 Sep — close and demo

- [x] **W1-T22 — Layout, mic, audio.** `SessionShell.tsx`, `apps/web/app/globals.css`.
  BP9's W1 bar: basic layout, mic button (`VoiceChrome` basic), audio plays, placeholder board. Phone-first.
  *P-R42 · Blocked by T19 · Done:* usable on T04's handset.

- [x] **W1-T23 — Write the ADRs.** `docs/architecture.md`.
  Append in the `ADR-nnn` shape ([`dev-loop.md`](../../agentic/dev-loop.md) step 7): **ADR-019** on T13's measurement; **ADR-007** on latency and cost, provisional if keys were late; **ADR-012** from T15 or recorded **open with blocker and date**; **ADR-021** effort policy *(decision only — config is W4)*; **R8** the co-location statement.
  Record **ADR-020 as deferred to W3** — decided with artwork, which is due Fri 11 Sep.
  *P-R41-adjacent · Blocked by T13, T15 · Done:* every W1 ADR is closed with evidence or open with a blocker. None left ambiguous.

- [x] **W1-T24 — Full gate + demo rehearsal.**
  `npm run verify` · `npm run verify:docs` · `npm run typecheck` · `npm run test`, then the acceptance loop in [`docs/quality/verification.md`](../../../quality/verification.md) **on the phone**.
  *P-R11, P-R42 · Blocked by everything · Done:* all four pass and the loop runs end to end on a real handset.

- [x] **W1-T25 — Update `docs/quality/verification.md`.** `docs/quality/verification.md`.
  Its acceptance loop covers the real turn loop and native SVG board. A short SoR describing stale behaviour is worse than none.
  *No requirement — doc upkeep · Blocked by T24 · Done:* someone following it cold reproduces the demo.

---

## Cut order

1. **T17** session records — BP13 asserts it; BP0's critical path does not name it
2. **T21** eval fixtures — real value starts W2 with the integration adapter
3. **T18** BillingPort — logging only; nothing depends on it this week

**Never cut:** T07 · T11 · T12 · T16 · T23.

---

## Status

All 25 tasks are closed.

| Task | State |
|---|---|
| **W1-T04, W1-T14, W1-T22, W1-T24** | Closed on the project lead's end-to-end run on a physical phone over HTTPS with the real providers (Sarvam Saaras, DeepSeek, Rumik; ADR-042). |
| **W1-T16** | Closed as superseded. The character is a portrait with a state ring and loads no mouth artwork (ADR-020), so the sheet was not sent. `docs/reference/character-artwork.md` stays for the day TCY supplies layered artwork ([debt.md](../../../debt.md) item 30). |
| **W1-T01** | The session and the lesson engine build no vendor; `plugins/` does, and `tests/test_provider_boundary.py` guards it. Vendor names that remain in configuration and pricing are [debt.md](../../../debt.md) items 7 and 36. |
| **W1-T15** | Closed on the project lead's sign-off in [`HINDI-BAKEOFF.md`](HINDI-BAKEOFF.md): recognition and voice pass in a live Hindi and Hinglish lesson on a phone (ADR-012). The word-error-rate figure on held-out recordings is [debt.md](../../../debt.md) item 35. |
