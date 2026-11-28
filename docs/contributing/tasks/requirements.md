# Phase 1 requirements

Everything that must be true for the client to accept Phase 1, as 45 numbered requirements with the state of each. The week that owned each one is in [allocation.md](allocation.md); what is still open is in [open.md](open.md).

**Numbers are symbols.** `LIMITS.slo.voiceLoopP95Ms`, never the value. `packages/contracts/limits.json` owns every number, enum and path template.

**State** is one of: **built** (in the code, with the test or gate that proves it named); **built, waits on TCY** (the code is there, a value or an acceptance is TCY's); **partly built** (what is missing is named); **not built** (with the debt row); **superseded** (a decision in [architecture.md](../../architecture.md) replaced it, and the replacement is named).

## The bar

The ten client acceptance checks. Nothing else counts for the demo, and nothing is faked to pass one. How each is proven is [quality/acceptance.md](../../quality/acceptance.md).

| # | Check |
|---|---|
| 1 | Launches from the study planner with the right topic and lesson plan |
| 2 | Teaches the lesson, writing progressively while speaking |
| 3 | The character shows it is speaking |
| 4 | Answers a follow-up question sensibly |
| 5 | Can be interrupted and resumes without restarting |
| 6 | Asks a question, judges the answer, corrects or hints or allows a retry |
| 7 | Accepts an uploaded file and uses it |
| 8 | Switches English to Hindi without losing the lesson |
| 9 | Student downloads notes and summary |
| 10 | Administrator sees and exports the session cost |

The code for all ten is built. None has been walked on a phone on the current build, on any host.

## Platform and launch

**P-R01. The host JWT is verified in the mandated order.** Signature, then `aud` and issuer, then age against `LIMITS.jwt.maxTtlSeconds` with `LIMITS.jwt.clockToleranceSeconds`, then the claims against the schema, then `jti` replay, then the tenant from `org`, then the launch against the claims, then the role, then the LiveKit token. Reordering these is a vulnerability, not a refactor. [security.md](../../operations/security.md#session-init-in-order).
*State: built, waits on TCY.* `verifyPlatformJwt.ts`, `verifyPlatformJwt.test.ts`. The JWKS branch exists and is chosen by `PLATFORM_JWT_JWKS_URL`; TCY's key set, issuer and origin are not configured ([debt 28](../../debt.md)).

**P-R02. `tenantId` comes from the JWT `org` claim only.** Never from the body, a query string, a header or document text. Room names and storage keys are tenant-prefixed by construction; every query filters on it.
*State: built.* `lesson-launch.test.ts`, `sessionBootstrapRoute.test.ts`, `media-asset-routes.test.ts`.

**P-R03. CORS accepts the exact TCY origin.** No `*`, no suffix match. An unlisted origin is refused before the handler runs.
*State: built, waits on TCY.* `middleware.ts`, `middlewareCors.test.ts`. The value of `PLATFORM_ALLOWED_ORIGIN` is TCY's planner origin.

**P-R04. Replay protection survives a restart.** The `jti` claim is atomic in Redis for `LIMITS.jwt.jtiCacheTtlMs`, shared across instances. A Redis failure refuses admission.
*State: built.* `jtiReplayStore.test.ts`.

**P-R05. The launch contract answers with a typed error.** One body shape, a code that fixes the status, a message safe for a screen. The launch must agree with the signed claims.
*State: built.* `SESSION_ERROR_CODES` in `packages/contracts`; [integration/errors.md](../../integration/errors.md).

## Ports and providers

**P-R06. The worker talks to its providers through one module each.** Every provider is constructed under `plugins/`; the session and the engine receive LiveKit's `STT`, `LLM` and `TTS` objects and name no vendor. No provider SDK is imported under `apps/web`.
*State: built.* `verify-forbidden.py` fails the import; `test_provider_boundary.py`, `test_provider_factory.py`.

**P-R07. Every port has a mock behind it.**
*State: superseded.* The worker has no keyless mode: it fails to start without all three provider keys, and a real session rejects mock providers. The harness that runs without a room is `eval/tutor_lab`, which calls the real model.

**P-R08. Real vendors are selected by configuration and owned by the client.** Keys live on the server. Without them the worker exits loudly.
*State: built.* `config.py`, `health.py`; [operations/configuration.md](../../operations/configuration.md).

**P-R09. Content is retrieved, not invented.** The tutor teaches the supplied lesson; on a miss the answer is `not_in_pack`.
*State: built.* The compiled blueprint (ADR-033, ADR-040); lab scenario `off-script` fails on an invented figure.

## Voice loop

**P-R10. The student speaks and the tutor answers.** One `AgentSession` with speech in, turn detection, the model and speech out. `TURN_STATE` follows real session events, never a timer.
*State: built.* `livekit_session.py`, `test_livekit_session.py` in the Linux image.

**P-R11. Publish order is invariant.** `TURN_STATE.speaking`, `AUDIO_SYNC_TAG`, `CHARACTER_CUE`, `STROKE_BATCH`, sharing one `audioSegmentId` and `syncEpochUs`.
*State: built.* `test_publish_order.py`.

**P-R12. `AUDIO_SYNC_TAG.wordBoundaries` carries real word timings.**
*State: superseded.* The voice in use returns no word timestamps; captions and notes are paced by the sentence times the voice measures (ADR-049). The field stays optional in the contract.

**P-R13. English and Hindi switch mid-session without losing the lesson.** The locale is engine state; the cursor does not move on a switch.
*State: built.* `tutor_language.py`, `lesson/latin.py`, `test_lesson_language.py`, `test_task_language.py`; lab scenario `off-script`.

## Pedagogy

**P-R14. The lesson cursor is a state machine, and it is published.** It advances through `LIMITS.enums.checkpoint` in order, never skips a unit, and publishes `LESSON_CURSOR` after each committed step.
*State: built.* `cursor.py`, `test_cursor.py`.

**P-R15. Every kind of step teaches.**
*State: superseded.* The four step kinds of the original plan became the blueprint's teaching steps, engagements, re-teach angles, examples and mastery checks (ADR-040, ADR-043). [product/teaching.md](../../product/teaching.md).

**P-R16. Judgement precedes praise, and code owns the gate.** `praiseAllowed` is computed in `praise.py` from correctness, relevance and completeness; a prompt cannot override it; `JUDGEMENT` carries the result.
*State: built.* `test_praise.py`, `verify-praise-gate.py`, `test_lesson_engine.py`.

**P-R17. Pack-first. On a miss, say so.** No invented IELTS or PTE content.
*State: built.* `lesson/prompts.py`; lab scenario `off-script`.

**P-R18. An interruption resumes in place.** A barge-in keeps the cursor; the unit never restarts; committed ink is never undone.
*State: built.* `test_livekit_session.py`, `test_lesson_engine.py`, `test_lesson_resume.py`.

**P-R19. A wrong answer gets a correction.** The response is code (`pedagogy.remediation.RESPONSE`): a miss is met once and the lesson goes on, an answer in the right direction completed, any other set right and its idea taught, one off the point put once in fresh words; the same question is never asked again for a better answer.
*State: built.* `lesson/engine.py`; lab scenario `weak-learner` (ADR-021).

**P-R20. The student can steer, and can ask a question mid-lesson.** Stop, start again, move on, go to the example, ask me a question, and a question that returns to the pending one without moving the cursor.
*State: built.* `lesson/intents.py`, `test_lesson_intents.py`; lab scenario `steering`. Pause and resume are buttons; "I'm confused" is a tap.

## Board

**P-R21. Parsing is off the main thread.** A classic worker parses, validates and batches; it cannot import `@tutor/contracts` and receives limits by message.
*State: built.* `LIMITS.paths.canvasParser`, `canvasParserClient.ts`, `board-pipeline.test.ts`.

**P-R22. Ink and mouth never lead the voice.** A visual runs only when its segment has started playing and its epoch is later than the last barge-in; the only permitted lead is `LIMITS.canvas.skewEarlyMs`.
*State: partly built.* The rule is built (`ThreeClockSyncManager.tsx`, `clock.test.ts`). Ink lead and mouth lead are not measured per session ([debt 46](../../debt.md)).

**P-R23. The draw-op set is closed.** An unknown op is rejected; shape ids are deterministic; the per-frame budget in `LIMITS.canvas` is respected.
*State: built.* `envelope-hardening.test.ts`, `canvas-layout.test.tsx`.

**P-R24. Writing tracks speech.** A note is revealed as its words become audible and written along its line by a pen; a diagram releases whole.
*State: built.* `speech_markers.py`, `continuous_board.py`; the pace is the voice's measured sentence times (ADR-049).

**P-R25. The board can be exported.** A static snapshot, not a stroke replay.
*State: built.* The learner downloads a study sheet built on the server from the lesson's plan and the session's checkpoint (`lib/notes/`, `notes-model.test.ts`, `notes-render.test.ts`, `notesRoute.test.ts`); an administrator downloads the same sheet for any session in their tenant.

## Character

**P-R26. The character has three states and a moving mouth.**
*State: superseded, waits on TCY.* The character is a portrait with a state ring, blue while speaking and gold while thinking, in exactly `LIMITS.enums.characterState` (ADR-020). No mouth artwork is loaded. TCY's written confirmation that this satisfies check 3 is open ([debt 30](../../debt.md)). No video is ever published.

**P-R27. Barge-in invalidates queued visuals but never committed ink.**
*State: built.* [reference/board.md](../../reference/board.md#barge-in-invalidation-in-order), `clock.test.ts`.

**P-R28. Visemes are gated to the audio playhead.**
*State: superseded.* The viseme track in `CHARACTER_CUE` is carried and ignored (ADR-020). Mouth-ahead is not measured ([debt 46](../../debt.md)).

## Uploads

**P-R29. Uploads are validated in a fixed order.** Size, sniffed type, encrypted PDF, page count, storage under `LIMITS.upload.storagePathTemplate`, never a public URL.
*State: built.* `upload-validation.test.ts`; [security.md](../../operations/security.md#upload-validation-in-order).

**P-R30. An uploaded file reaches the board and the tutor.** The board references an `assetId`; the worker fetches server-side and places the content in the lesson's memory.
*State: built.* `test_lesson_upload.py`, `test_upload_attention.py`, `upload-button.test.tsx`.

## Records, cost and admin

**P-R31. Every session is recorded from the moment it starts.** The four tables in one migration; a row at init.
*State: partly built.* `sessions` and `session_cost_breakdown` are written. `session_judgements` is never written ([debt 57](../../debt.md)); `tenant_cost_settings` has no reader or writer ([debt 56](../../debt.md)).

**P-R32. Cost is metered, not estimated.** From provider usage, at the tariffs in `LIMITS.cost`; an estimate never reaches the record.
*State: partly built.* Speech in and the model are metered and priced (`usage.py`). Speech out is unpriced until Rumik confirms its billing unit, so no session shows a total ([debt 47](../../debt.md)). A lesson prepared with no learner is on no record ([debt 37](../../debt.md)). [operations/cost.md](../../operations/cost.md).

**P-R33. An administrator can see and export session cost.** Tenant-scoped, with `role` `admin`.
*State: partly built.* `/admin/costs`, the list and the CSV (`admin-session-costs.test.ts`). No filters, no per-session detail beyond the notes download, and no cost settings API or view ([debt 56](../../debt.md)).

**P-R34. Spend is capped, and the cap ends the session.**
*State: partly built.* The per-session cap and both rate limits are built (`livekit_session.py`, `rateLimit.ts`). The per-minute ceiling, the strong-model share and the silence gate are numbers with nothing behind them ([debt 24, 25, 26](../../debt.md)).

**P-R35. The student leaves with something.**
*State: built.* The notes PDF at the end of the lesson and in the toolbar; the session record with the final cursor, the written summary, the metered cost and the reply time. There is no separate judgement log ([debt 57](../../debt.md)).

**P-R36. The host is told when a session ends.** A signed, retried, idempotent webhook.
*State: not built.* The contract is open with TCY ([debt 29](../../debt.md)).

## Observability

**P-R37. Every session emits a trace.**
*State: not built.* Neither service sends a span or a metric ([debt 45](../../debt.md)). The voice loop is measured on every turn and kept on the session record (`latency.py`).

**P-R38. The SLOs are watched.** Dashboards, alerts and a browser beacon.
*State: not built.* ([debt 45, 46](../../debt.md)). `/admin/costs` shows each session's voice-loop 95th percentile against `LIMITS.slo.voiceLoopP95Ms`.

## Deployment

**P-R39. It runs on the Client's VM.** Compose, with the SFU and the worker on one host.
*State: built, waits on TCY.* `deploy/production` has run end to end on a development machine; CI builds both images. Nothing has run on TCY's host ([debt 54](../../debt.md)); nothing deploys automatically ([debt 53](../../debt.md)).

## Quality

**P-R40. Behaviour is proven by fixtures, not by demo.**
*State: partly built.* The unit suites and the database tests gate CI. `eval/tutor_lab` runs the production engine against the model with seven scenarios and fails on `LIMITS.lesson.gates`; it is run by hand, not nightly (W5-T14). [quality/evaluation.md](../../quality/evaluation.md).

**P-R41. The SLOs hold under load.**
*State: not proven.* The load run is built (`eval/load`) and has not been run; it needs a deployment and the spend (W6-T02).

**P-R42. It works on a real phone.** Mid-range Android on cellular; iOS Safari.
*State: partly built.* Playback starts from a tap (`JoinLessonOverlay`); reconnect resumes the lesson. A whole lesson on an iPhone is not on record (W4-T13), and the current build has not been walked on any phone (W5-T16).

## Security and privacy

**P-R43. Every envelope is validated at both ends.** Discriminated on `kind`, session-bound, size-capped, no prototype keys.
*State: built.* `envelope-hardening.test.ts`, `test_inbound_envelope.py`, `test_envelope_hardening.py`.

**P-R44. A student cannot talk the tutor out of its instructions.**
*State: built.* The model holds no tools; code owns progression, grading and praise; learner content is data. Lab scenario `off-script` fails when a reply repeats the prompt.

**P-R45. Data can be deleted, and access is logged.**
*State: partly built.* Erasure on request and the retention sweep are built (`privacy-routes.test.ts`, `privacy-erase.integration.test.ts`; [operations/privacy.md](../../operations/privacy.md)). The audit trail is log lines, not a separate record ([debt 52](../../debt.md)). The retention period is TCY's to set ([debt 55](../../debt.md)).

## Not Phase 1

Maths and subject-specific extraction, handwritten-question upload, student-ink interpretation, quiz generation and adaptive difficulty beyond the plan's branches, personalisation from earlier sessions, practice and remedial modes, mistake analytics, any language beyond English and Hindi, dashboards beyond cost, student drawing tools, session replay and video export, band scoring, deeper platform integration, native apps, CEFR, spaced repetition, pronunciation phoneme scoring. Several are a day or two of work; that is exactly why they are routed to the project lead, not absorbed.

Also forbidden by [CLAUDE.md](../../../CLAUDE.md): a second voice orchestrator (ADR-023), LiveKit video publish, and provider keys in the browser.

## Open with TCY

Each item is a [debt](../../debt.md) row. Nothing on this side moves them.

| Item | Debt |
|---|---|
| Access to TCY's staging and production hosts | 54 |
| The production issuer, JWKS URL, allowed origin, the publishing credential's tenant, and the host lesson files are served from | 28 |
| TCY's sample PDFs draw "Play Audio N" as text with no link; TCY's authoring has to add the links | 41 |
| The contract for delivering the session record back to TCY | 29 |
| Written confirmation that the state ring satisfies check 3, or layered artwork | 30 |
| The Describe Image task in the PTE bundle ships with no image | 31 |
| The retention period | 55 |
| Rumik's billing unit | 47 |
| A held-out audio set for a Hindi and Hinglish word-error-rate figure | 35 |
