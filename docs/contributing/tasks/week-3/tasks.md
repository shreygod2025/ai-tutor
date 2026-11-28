# Week 3 — Full lesson, EN/HI, interruptions, grounded, real cost

A whole lesson that survives being interrupted, answers honestly, switches language without losing its place, and reports what it cost.

Client checks reached: **4** (answers a follow-up), **5** (interrupted and resumes), **8** (English → Hindi without losing the lesson).

Scope: [`allocation.md`](../allocation.md) · Requirements: [`requirements.md`](../requirements.md) · Deviations: [`docs/debt.md`](../../../debt.md)

A ticked box is built and tested, or settled by a decision in force in [`docs/architecture.md`](../../../architecture.md). Each line states where the work lives.

---

## Observability and cost

- [ ] **W3-T01 — Span tree.** *P-R37.* Not built: neither service sends a span ([debt 45](../../../debt.md)).
- [ ] **W3-T02 — Span attributes and context propagation.** *P-R37.* Not built ([debt 45](../../../debt.md)).
- [ ] **W3-T03 — Metrics.** *P-R37.* No metric is exported. The voice loop is measured on every turn and kept on the session record (`tutor_agent/latency.py`, `sessions.latency`), and `/admin/costs` shows each session's 95th percentile against `LIMITS.slo.voiceLoopP95Ms`. Barge-in, ink lead and mouth lead are not measured per session ([debt 46](../../../debt.md)).
- [ ] **W3-T04 — Real provider metering.** *P-R32.* Speech-in seconds and model tokens are metered from provider counters and priced (`usage.py`). Speech-out characters are counted and unpriced until Rumik's rate is confirmed, so a session has no total ([debt 47](../../../debt.md)). A lesson's preparation cost is on no record ([debt 37](../../../debt.md)).

## Language

- [x] **W3-T05 — Word timings.** *P-R12.* Settled by the voice in use: Rumik returns no word timestamps, and captions and notes are paced by the sentence times the voice measures (ADR-049).
- [x] **W3-T06 — Language switch without losing the lesson.** *P-R13, check 8.* The lesson's language is engine state (`LessonEngine.locale`, `tutor_language.py`): a learner's request changes it, every card names it from then on, it is in the checkpoint, and the cursor does not move. Devanagari in a tutor turn is written out in Latin letters by code (`lesson/latin.py`). Tests: `test_lesson_language.py`, `test_task_language.py`. Lab: `off-script`.
- [x] **W3-T07 — Hindi voice.** *P-R13.* Settled by ADR-012: one Rumik voice speaks English, Hindi and Hinglish.

## Judgement and grounding

- [x] **W3-T08 — The answer is judged by the model.** *P-R16.* The turn's `VERDICT` line, overruled by code where it is clear-cut (`LessonEngine.decide`).
- [x] **W3-T09 — Praise gate in a live turn, `JUDGEMENT` published.** *P-R16.* `praise.py`, `lesson/turns.py`, `livekit_session.py`.
- [x] **W3-T10 — Hint, retry, correct.** *P-R16.* The engine's beats: a hint and the same question, the easier question, then the answer (ADR-021).
- [x] **W3-T11 — An honest miss.** *P-R17, check 4.* A question the lesson does not answer is declined in a sentence: no figure, no guess, no promise to return to it (`lesson/prompts.py`). Lab: `off-script` fails on a figure the lesson does not hold.
- [x] **W3-T12 — A learner cannot talk the tutor out of the lesson.** *P-R44.* The model holds no tools and code parses everything it returns; a request to drop the lesson or repeat its instructions is declined (`lesson/prompts.py`). Lab: `off-script` fails when a reply repeats the prompt.

## Interruptions

- [x] **W3-T13 — Resume in place.** *P-R18, check 5.* A barge-in keeps the cursor; an interrupted idea is finished in a sentence and its question asked; a restarted worker resumes at the same step. Tests: `test_livekit_session.py`, `test_lesson_engine.py`, `test_lesson_resume.py`.
- [x] **W3-T14 — Barge-in is visible.** *P-R26.* `CharacterStage`, `VoiceChrome`.
- [x] **W3-T15 — Character runtime.** *P-R26.* ADR-020: a portrait with a state ring. TCY's written confirmation is open ([debt 30](../../../debt.md)).

## Admin and evidence

- [x] **W3-T16 — Admin authentication.** *P-R33.* An admin token reads the cost view and cannot open a session; a student token cannot read the cost view; queries are tenant-scoped. Tests: `admin-session-costs.test.ts`.
- [x] **W3-T17 — Session list.** *P-R33.* `GET /api/admin/session-costs`: a paginated list and a CSV export. It has no filters and no per-session detail view.
- [x] **W3-T18 — Hinglish and grounding evidence.** *P-R40.* `eval/tutor_lab` scenario `off-script` runs the production engine, prompts and model against a learner who switches language, asks outside the lesson and tries to override the tutor.
- [ ] **W3-T19 — Gate and phone demo.** *P-R13, P-R17, P-R18, P-R32.* A lesson on a phone on the deployed build: interrupted and resumed, switched to Hindi and back, one question the lesson does not cover, and the session in `/admin/costs`.
