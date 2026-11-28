# Privacy

What the tutor keeps about a learner, for how long, and how it is erased. The threats and the controls are in [security.md](security.md); this page is about the data.

## What is stored

The system stores a session record, not a replay (architecture invariant 9). There is no audio recording, no video, and no replayable board log.

| Learner data | Where | Erased |
|---|---|---|
| Who the learner was: TCY's `student.id` and the planner's `sid` | `sessions.user_id`, `sessions.host_session_id` | yes: the id becomes `LIMITS.privacy.erasedStudentId`, the planner id is cleared |
| The lesson's written summary: the files shared and every exchange with its verdict | `sessions.summary` | yes |
| The launch TCY sent, and the lesson the session was pinned to | `session_context`, `session_lessons` | yes |
| The lesson's saved progress and memory | `session_checkpoints`, `session_checkpoint_operations` | yes |
| Every turn of the lesson in full: what the learner said, typed or tapped, what the tutor said and what of it was heard | `session_turns` (the turn journal) | yes |
| The answers' judgements | `session_judgements` | yes |
| The files the learner uploaded | the object store, under `LIMITS.upload.storagePathTemplate` | yes, first |
| Dispatch intents and entry tickets | `session_dispatches`, `session_entry_tickets` | yes |
| The learner record: each lesson's target states and the learner's preferences, carried from one lesson to the next. Written only while `LIMITS.lesson.pedagogy.learnerRecord` is true (false by default) | `learner_profile`, one row per learner of a tenant | yes, by the learner erasure and by retention; erasing one session leaves it |

| Kept after erasure | Why |
|---|---|
| When the session started and ended, and how long it ran | The cost export still reconciles |
| The cost rows and the cap flag | The same |
| The tutor's reply latency | Service-level evidence names nobody |
| The lesson itself: the PDF's text, its recordings and images, the compiled plan | Curriculum, not learner data. Shared by every learner of that lesson |

A learner's spoken words are transcribed to drive the lesson; the transcript is kept in the turn journal and appears in the written summary as exchanges; the audio itself is never written anywhere. Prompts, transcripts and uploads reach the providers named in [architecture.md](../architecture.md#stack) during the lesson under those providers' terms.

## Erasure on request

TCY's backend calls with an administrator's token: the same JWT as a student's with `role` set to `admin`. Its `org` is the only tenant the call touches.

| Call | Erases | Answers |
|---|---|---|
| `DELETE /api/privacy/session/{sessionId}` | One session | `{ erased: 1 }`. `404` when the session is not this tenant's. `409 session_in_progress` while its lesson runs |
| `DELETE /api/privacy/student/{studentId}` | Every session of one learner in the tenant, and their learner record | `{ erased, inProgress }`. Sessions still running are counted and left; call again once they end |

Each token is good for one erasure of one target. Its `jti` is claimed with the target's name, so a replay or a different target is `409 token_used_for_another_action`. Mint a new token for every call.

Order matters for safety: the uploads are deleted first. If the object store fails, nothing is marked erased and the call can be repeated; erasing twice is the same as erasing once. The rows go in one transaction that first holds the session row `FOR UPDATE`; the worker's turn journal appends hold it `FOR SHARE` while their rows go in, so an append in flight finishes before the erasure deletes the journal, and one that arrives during the erasure waits and then finds the session erased: no turn is written after an erasure. A session with no end record counts as in progress until `LIMITS.privacy.abandonedAfterSeconds` after it started, so a crashed lesson becomes erasable without anyone's help.

The code is [`apps/web/lib/privacy/erase.ts`](../../apps/web/lib/privacy/erase.ts).

## Retention

Every session that started more than `LIMITS.privacy.retentionDays` ago is erased the same way, `LIMITS.privacy.sweepBatch` at a time, by a sweep that runs every `LIMITS.privacy.sweepIntervalSeconds`. The same sweep deletes every checkpoint operation receipt (`session_checkpoint_operations`) older than `LIMITS.materials.checkpoint.idempotencyRetentionSeconds`, `LIMITS.materials.checkpoint.receiptSweepBatch` at a time: a receipt only answers a worker sending the same operation again, so it is kept no longer than that, whatever the session's retention. It also deletes a learner record not written for `LIMITS.privacy.retentionDays`. In production the `retention` service is the clock: it calls `POST /api/internal/retention/sweep` with the worker secret and repeats while the answer says more remains. One log line a day reports how many sessions it erased and how many receipts it deleted. The Railway demo runs no sweep.

The retention period is Shiftora's default. TCY's policy sets the number ([debt 55](../debt.md)); changing it is an edit to `limits.json` and an upgrade.

## Backups

A backup taken before an erasure still holds what was erased. Restoring it brings that data back, so every erasure made since the backup has to be made again after a restore. Where backups go and how long they are kept is TCY's decision ([runbooks/README.md](runbooks/README.md#back-up-and-restore)).

## What is logged

An erasure writes one line to the web app's log with the tenant, the session id or the count, and the administrator's `sub`. Lesson publication, launches and admin reads are application log lines in the same way. There is no separate append-only audit record ([debt 52](../debt.md)). Container logs are bounded on the host, ten files of 20 MB per service, so a log line is not a permanent record.

## What TCY's backend never receives

Nothing is pushed to TCY when a session ends; delivery of the session record and the learning summary is an open item ([debt 29](../debt.md)). What TCY's backend can read is the cost export, scoped to its tenant. The learner's browser never receives a PDF address, a storage key, an answer key or a provider key.
