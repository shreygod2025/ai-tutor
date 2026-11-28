# Week 2 — Planner launch, uploads, backend contract

**Mon 7 – Fri 11 Sep 2026.** It opens from TCY's study planner with a real lesson plan, and it accepts a file.

Scope: [`allocation.md`](../allocation.md) · Requirements: [`requirements.md`](../requirements.md) · Architecture: [`design.md`](../design.md)

> **The heaviest and most exposed week.** Planner API docs and the approved content set were both due Wed 2 Sep — *before* this week began. If either slipped, the damage lands here. Every TCY-blocked task below states its fallback.

Client checks reached: **1** (launches from the planner) and **7** (accepts an uploaded file).

---

## Mon 7 Sep — the real launch contract

- [ ] **W2-T01 — Real JWKS verification.** `apps/web/lib/auth/verifyPlatformJwt.ts`.
  Replace local HS256 with JWKS in production, keeping HS256 for local. Issuer and `aud` per the agreed values. The verification order in [`docs/operations/security.md`](../../../operations/security.md) does not change — reordering it is a vulnerability, not a refactor.
  *P-R01 · Blocked by **TCY JWKS URL / agreed `iss`** · Fallback:* keep HS256 and mark ADR-022 open, dated. The rest of the week proceeds.
  *Done:* a token signed by the staging key verifies; a wrong-`aud` token is rejected.

- [x] **W2-T02 — CORS locked to the exact TCY origin.** `apps/web` middleware.
  Exact origin. No `*`, no wildcard suffix. There is **no CORS layer today** — this builds one.
  *P-R03 · Blocked by **TCY's exact web address** · Fallback:* build it configurable and set the value the day the address lands.
  *Done:* a request from an unlisted origin is refused.

- [x] **W2-T03 — Redis `jti` cache.** `verifyPlatformJwt.ts`.
  The replay guard is a process-local map today, so protection does not survive a restart or hold across instances. Move it to Redis for `LIMITS.jwt.jtiCacheTtlMs`. Redis is already in Compose with no consumer.
  *P-R04 · Done:* a replayed `jti` is refused after a process restart.

- [x] **W2-T04 — Typed error contract.** `route.ts`, `packages/contracts`.
  401, 403, 409, 413, 429, 503, each with a reason, per BP2a §8. `launch.mode` and `launch.lessonPlanId` must match the claims.
  *P-R05 · Done:* each status is reachable by a test.

- [ ] **W2-T05 — Observability containers.** `docker-compose.yml`.
  Add `otel-collector`, `langfuse`, `langfuse-db` from BP6's inventory. They are absent today, and **W3's metering gate cannot run without them** — see [`allocation.md`](../allocation.md) I2.
  *P-R37 · Done:* `docker compose up -d` brings all eight services healthy; Langfuse is reachable.

---

## Tue 8 Sep — the real lesson plan

- [x] **W2-T06 — `ContentPort` retrieves from the pack.** `content.py`, pack loader.
  Move from the single fixture to a content pack. `retrieve(RetrievalQuery)` returns approved snippets per BP12 §8.1.
  *P-R09 · Blocked by **TCY approved content set** · Fallback:* build pack v0 from the fixture plus two authored lessons; the interface is what matters, and W3's grounding tests against whatever pack exists.
  *Done:* a lesson loads from the pack, not from a hardcoded path.

- [x] **W2-T07 — All four step kinds.** `cursor.py`, `tools.py`, `main.py`.
  `explain`, `example`, `ask`, `practice` from `LIMITS.enums.stepKind`. Full checkpoint progression per BP12 §2.2.
  *P-R15 · Blocked by T06 · Done:* a plan with all four kinds teaches end to end; `npm run test` passes.

- [x] **W2-T08 — Cursor persists on session end.** `cursor.py`, session-records writer.
  Final position written to the `sessions` row created in W1-T17. In-session the cursor stays in job memory (ADR-014).
  *P-R15 · Blocked by T07 · Done:* the final cursor is readable from Postgres after a session closes.

- [x] **W2-T09 — Inline `LessonPlan` on launch.** `packages/contracts/src/session.ts`, `route.ts`.
  BP2a's launch carries an inline plan of ≥3 steps including one `ask`. Use the `tutor-contract-change` skill for the schema change.
  *P-R05 · Blocked by **TCY planner API docs** · Fallback:* implement BP2a's *proposed* contract and expect rework when the real payload lands. That rework is the cost of the docs slipping — record it.
  *Done:* a teach launch with an inline plan reaches the worker; `npm run verify` passes.
  TCY's snake-case launch can now reference an HTML lesson; the authenticated web boundary securely fetches, extracts, compiles and dispatches the validated inline plan.

---

## Wed 9 Sep — uploads

- [x] **W2-T10 — Upload endpoint + validation pipeline.** `apps/web/app/api/session/[sessionId]/assets/route.ts` (new).
  The order is fixed and each step precedes the next: size against `LIMITS.upload.maxBytes` → **MIME sniffed from bytes**, never the header, against `LIMITS.upload.allowedMimeTypes` → pages against `LIMITS.upload.maxPdfPages` → encrypted PDF rejected → stored under `LIMITS.upload.storagePathTemplate` → **never a public URL**.
  MinIO is in Compose with no consumer; this is its first.
  *P-R29 · Done:* each rejection path has a test; an 8 MB+1 byte file is refused before the body is read further.

- [x] **W2-T11 — Remaining six draw ops.** parser worker, adapter.
  `polyline`, `ellipse`, `arrow`, `highlight`, `erase`, `image` — completing `LIMITS.enums.drawOp`. Asset validation for images.
  *P-R23 · Done:* every op in the enum renders; an unknown op is still rejected.
  *Order inside this week: the `image` op precedes T12.*

- [x] **W2-T12 — Upload reaches the board and the tutor.** `publish.py`, adapter.
  `STROKE_BATCH` carries an `image` op referencing an `assetId`. The worker fetches server-side — **never a public bucket URL in the browser**.
  *P-R30 · Blocked by T10, T11 · Done:* an uploaded photo appears on the board and the tutor refers to it. **Client check 7.**

- [x] **W2-T13 — Camera follow.** adapter.
  The board follows what is being written, per BP5 W2.
  *P-R23 · Blocked by T11 · Done:* new ink stays in view on a phone viewport.

---

## Thu 10 Sep — the client, and the envelope hardening

- [x] **W2-T14 — `SessionProvider`, `Board`, `UploadButton`.** `apps/web/components/tutor/`.
  Three of BP9's seven components. `SessionProvider` owns the store and the LiveKit lifecycle; `Board` is the native SVG surface; `UploadButton` is picker, progress and error display.
  *P-R30, P-R42 · Blocked by T05 (W1 store), T10 · Done:* BP9's W2 bar — board with tutor ink, upload button functional.

- [x] **W2-T15 — Character slice + viseme gating.** store, `ThreeClockSyncManager.tsx`.
  Extend W1's store with BP11's character slice. Gate visemes to the audio playhead using the same join rule as ink. Character profile loads per tenant.
  *P-R28 · Done:* a cue whose segment has not started does not apply.

- [x] **W2-T16 — Envelope hardening.** `packages/contracts`, client and worker validators.
  Size cap at `LIMITS.datachannel.maxEnvelopeBytes`, `sessionId` must match the connection, prototype-polluting keys stripped on parse. A malformed envelope is **dropped, not repaired**.
  *P-R43 · Done:* an oversized envelope and a `__proto__` payload are both refused by a test, at both ends.

---

## Fri 11 Sep — prove the contract

- [ ] **W2-T17 — Integration eval adapter + upload fixtures.** `eval/`.
  BP7 §7.3: start the worker with mocked ports, connect a headless client, play framed audio, collect real envelope ordering. Add `upload/` fixtures, plus BP3's `barge-in-drop-pending` and `main-thread-budget`.
  *P-R40 · Blocked by T12 · Done:* one fixture runs against a live LiveKit room.

- [ ] **W2-T18 — BP2a Week 2 checklist.** joint with TCY.
  JWKS or HS256 in staging · `aud`/`iss` agreed · one `teach` launch with ≥3 steps including an `ask` · one `doubt` launch with an image upload · webhook receiver stub returning 200 · content pack v0 · CORS origin locked.
  **Doubt here is the *launch path* only** — free-form pack-grounded Q&A with no side-quest cursor. Doubt pedagogy is W5 ([`allocation.md`](../allocation.md) conflict 4).
  *P-R05 · Blocked by T01, T02, T09, T12 · Done:* all seven ticked, or each unticked item has a named TCY owner and a date.

- [x] **W2-T19 — Cost breakdown recording.** `plugins/billing.py`, `session_cost_breakdown` writer.
  Rows per meter — `stt`, `tts`, `llm`, `compute` — accumulating `metered_usd` on the session. Structure only; the numbers become real in W3.
  *P-R32 · Done:* a completed session has breakdown rows summing to its `metered_usd`.

- [ ] **W2-T20 — Gate + demo.**
  `npm run verify` · `verify:docs` · `typecheck` · `test`, then a planner-shaped launch on the phone, with an upload.
  *P-R05, P-R30 · Done:* **client checks 1 and 7 both demonstrable.**

---

## Cut order

1. **`barge-in-drop-pending` fixture** (part of T17) — W3 needs it more than W2 does
2. **T13** camera follow — the board works without it on a small viewport

**Never cut:** T01 · T02 · T10 · T14 · T18. The backend contract is the week's whole point.
