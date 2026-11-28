# Week 5 — Caps, notes, the administrator's view. Features stop

The student leaves with their notes; the administrator sees what each session cost; spend is bounded. Nothing new is built after this week: Week 6 is load, defects and handover.

Client checks reached: **9** (student downloads notes) and **10** (administrator sees and exports cost).

Scope: [`allocation.md`](../allocation.md) · Requirements: [`requirements.md`](../requirements.md) · Deviations: [`docs/debt.md`](../../../debt.md)

A ticked box is built and tested, or settled by a decision in force in [`docs/architecture.md`](../../../architecture.md). Each line states where the work lives.

---

## Spend is bounded

- [ ] **W5-T01 — Cost settings API.** *P-R33.* Not built: `tenant_cost_settings` has no reader or writer, and every tenant has the one cap in `LIMITS.cost` ([debt 56](../../../debt.md)).
- [x] **W5-T02 — Per-session cap.** *P-R34.* Before each model call the worker reserves the call's worst case against `LIMITS.cost.maxUsdPerSession`; a session that would pass it says goodbye and ends with `cost_cap`, and the record carries `cap_hit` (`livekit_session.py`). The cap counts priced meters only: speech out is unpriced ([debt 47](../../../debt.md)).
- [ ] **W5-T03 — Per-minute ceiling and strong-model share.** *P-R34.* Not built ([debt 25, 26](../../../debt.md)). The tutor runs one model.
- [ ] **W5-T04 — Rate limits and silence gate.** *P-R34.* Launches per address per minute and lessons in progress per tenant are both refused with `429 rate_limited` (`lib/auth/rateLimit.ts`, `countRunningSessions`). The silence gate is not built ([debt 24](../../../debt.md)); a learner who stays silent is waited for; only the room's own idle timeout ends a silent session.

## The student leaves with something

- [ ] **W5-T05 — Session record.** *P-R35.* The record holds the final cursor, the lesson's written summary (every exchange with its verdict, and the files shared), the metered cost and the reply time. It holds no stored notes ([Week 4, T14](../week-4/tasks.md)) and no separate judgement log: `session_judgements` is never written ([debt 57](../../../debt.md)).
- [x] **W5-T06 — Notes at the end of a lesson.** *P-R35, check 9.* "Lesson complete" offers **Download notes**: a PDF of the board, one section a page, then a summary page, built in the browser (`SessionShell.tsx`, `lib/notes/buildNotesPdf.ts`). The same download is in the lesson's toolbar throughout. Tests: `notes-pdf.test.ts`.
- [x] **W5-T07 — Reconnect.** *P-R42.* A dropped connection shows "Reconnecting to your lesson…", then **Rejoin lesson**; the lesson resumes from its saved position (`SessionShell.tsx`, `checkpoint.py`).

## The administrator's view

- [x] **W5-T08 — Session list and export.** *P-R33, check 10.* `/admin/costs`: each session's learner, topic, duration, tokens, speech units, cost in dollars and rupees, reply time and status, with a CSV export. No filters and no per-session detail. A session shows no total until speech out has a rate ([debt 47](../../../debt.md)).
- [ ] **W5-T09 — Cost settings view.** *P-R33.* Not built; waits on W5-T01.

## Steering the lesson

- [x] **W5-T10 — The learner steers.** *P-R20.* Pause and resume are buttons; "I'm confused" is a tap. Spoken, in the learner's own words: asking to repeat or to explain it another way is answered from the lesson; asking to skip a question gets the answer, kindly, and the lesson moves on (`LessonEngine`, `lesson/prompts.py`). The turn's length is held by code, not by a "slow down" intent.
- [x] **W5-T11 — A question mid-lesson returns to the lesson.** *P-R20.* The tutor answers, asks whether it is clear, and puts the pending question again; the cursor does not move (`LessonEngine`). Tests: `test_lesson_engine.py`.

## Freeze

- [ ] **W5-T12 — Board performance on a phone.** *P-R41.* Not measured: nothing records interaction latency against `LIMITS.slo.inpMs`.
- [ ] **W5-T13 — Browser beacon.** *P-R38.* Not built.
- [ ] **W5-T14 — Scenarios on a schedule.** *P-R40.* `eval/tutor_lab` has four scenarios and is run by hand, because it calls the model. Nothing runs it nightly.
- [ ] **W5-T15 — Accessibility pass.** *P-R42.* The lesson's controls carry labels; no audit is on record.
- [ ] **W5-T16 — Freeze: every gate, all ten checks on a phone.** Every gate passes. The ten checks have not been walked on the current build, on any host.
