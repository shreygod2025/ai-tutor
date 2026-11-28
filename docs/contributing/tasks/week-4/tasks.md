# Week 4 — Writing in step with the voice, on the Client's server

The board fills while the tutor speaks, a wrong answer gets a hint and another go, and the whole system runs on one host that TCY owns.

Client checks reached: **2** (writes progressively while speaking), **3** (the character speaks), **6** (hint, retry, correct).

Scope: [`allocation.md`](../allocation.md) · Requirements: [`requirements.md`](../requirements.md) · Deviations: [`docs/debt.md`](../../../debt.md)

A ticked box is built and tested, or settled by a decision in force in [`docs/architecture.md`](../../../architecture.md). Each line states where the work lives.

---

## Writing and the character

- [x] **W4-T01 — Writing tracks speech.** *P-R24, check 2.* A note is revealed by its id as its words become audible, and written along its line by a pen (`speech_markers.py`, `continuous_board.py`, `ThreeClockSyncManager.tsx`). The pace is the voice's measured sentence times (ADR-049).
- [x] **W4-T02 — Freehand strokes.** *P-R24.* Settled by the board in use: a lesson's board is written text, marks and images, and publishes no freehand stroke.
- [x] **W4-T03 — Diagrams release whole.** *P-R24.* [`docs/reference/board.md`](../../../reference/board.md): handwriting is revealed progressively, a diagram appears complete.
- [x] **W4-T04 — The character speaks.** *P-R28, check 3.* ADR-020: a portrait with a state ring, blue while speaking. TCY's written confirmation that the ring stands for the speaking character is open ([debt 30](../../../debt.md)).
- [ ] **W4-T05 — Ink and mouth lead measured.** *P-R38.* Neither is recorded per session; the voice loop is ([debt 46](../../../debt.md)).

## Hint, retry, effort

- [x] **W4-T06 — Hints.** *P-R19.* A miss earns a hint of at most `LIMITS.lesson.teach.hintSentencesMax` sentences and the same question; the last go asks the easier question (`LessonEngine`).
- [x] **W4-T07 — A miss met once.** *P-R19, check 6.* A miss is set right or completed, kindly, once, and the lesson moves on (`pedagogy.remediation.RESPONSE`). Tests: `test_lesson_engine.py`, `test_pedagogical_engine.py`. Lab: `weak-learner`, `partial-answers`.
- [x] **W4-T08 — Effort is configuration.** *P-R19.* ADR-021; every count is in `LIMITS.lesson.teach`.

## The Client's server

- [x] **W4-T09 — Container images.** *P-R39.* `apps/web/Dockerfile` and `workers/agent/Dockerfile`. CI builds both.
- [ ] **W4-T10 — Compose on the Client's host.** *P-R39.* The stack is built: `deploy/production/docker-compose.yml` runs the proxy, web app, worker, LiveKit, Postgres, Redis and the object store from one settings file, and has been run end to end on a development machine. It has not run on TCY's host: access is open with TCY ([debt 54](../../../debt.md)).
- [ ] **W4-T11 — Health checks and deployment.** *P-R39.* Every long-running service has a health check, and CI builds the images and validates the Compose file. Nothing deploys them: an upgrade is two commands on the host ([debt 53](../../../debt.md)).
- [x] **W4-T12 — Runbooks.** *P-R39.* [`docs/operations/runbooks/`](../../../operations/runbooks/README.md): install, upgrade, roll back, back up, and the four failures. Written from the code and a development machine; proving them on the host is W6.
- [ ] **W4-T13 — iOS Safari.** *P-R42.* Playback starts from a tap, which iOS requires (`JoinLessonOverlay`). A whole lesson on an iPhone is not on record.

## Export, write-back, watching

- [x] **W4-T14 — Notes export.** *P-R25.* The learner downloads the notes as a PDF built on the server from the lesson's plan and the session's checkpoint (`lib/notes/notesForSession.ts`). Nothing extra is stored: the inputs are already in Postgres, so `sessions.notes_snapshot_path` is not needed.
- [x] **W4-T15 — Admin export.** *P-R33.* The cost CSV is built (`GET /api/admin/session-costs?format=csv`), and an administrator downloads any session's notes from the same page (`GET /api/admin/sessions/{sessionId}/notes`).
- [ ] **W4-T16 — Session-completed webhook.** *P-R36.* Not built. Its contract is open with TCY ([debt 29](../../../debt.md)).
- [ ] **W4-T17 — Dashboards.** *P-R38.* Not built ([debt 45](../../../debt.md)). `/admin/costs` shows each session's cost and reply time.
- [ ] **W4-T18 — Alerts.** *P-R38.* Not built ([debt 45](../../../debt.md)).

## Privacy and gates

- [ ] **W4-T19 — Audit log.** *P-R45.* Not built ([debt 52](../../../debt.md)).
- [x] **W4-T20 — Deletion and retention.** *P-R45.* An administrator's token erases one session or every session of a learner (`/api/privacy/*`, `lib/privacy/erase.ts`); a daily sweep erases sessions older than `LIMITS.privacy.retentionDays` (`retention` service, `scripts/retention-sweep.mjs`). Erasing removes the learner, summary, launch context, checkpoint and uploads, and keeps timing, cost and latency. Tests: `privacy-routes.test.ts`, `privacy-erase.integration.test.ts`. The period itself is TCY's to set ([debt 55](../../../debt.md)).
- [x] **W4-T21 — Gates in CI.** *P-R40.* CI runs the hooks, both type checks, every test suite, the database tests against Postgres and both image builds. The praise gate has its own hook. `eval/tutor_lab` calls the model and is run by hand.
- [ ] **W4-T22 — Demo on the Client's server.** *P-R19, P-R24, P-R28.* Waits on W4-T10.
