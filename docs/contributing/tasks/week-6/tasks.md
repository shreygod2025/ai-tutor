# Week 6 — Load, proof, handover

No features: they froze at the end of Week 5. What arrives here is a measurement, a defect or a document. TCY operates the tutor without us at the end of this week.

Scope: [`allocation.md`](../allocation.md) · Requirements: [`requirements.md`](../requirements.md) · Deviations: [`docs/debt.md`](../../../debt.md)

A ticked box is done and on record. Each line states where the work lives and what it waits on. Most of this week waits on one thing: access to TCY's host ([debt 54](../../../debt.md)).

---

## Production and the load run

- [ ] **W6-T01 — Production deploy.** *P-R39.* The stack and its runbook are ready (`deploy/production`, [`docs/operations/runbooks/`](../../../operations/runbooks/README.md)). Nothing has run on TCY's host.
- [ ] **W6-T02 — Load run at pilot scale.** *P-R41.* The run is built: `eval/load` opens `LIMITS.slo.concurrentSessions` real lessons with simulated learners who listen and answer aloud ([README](../../../../eval/load/README.md)). It has not been run: it needs a deployment with real provider keys and the spend it costs.
- [ ] **W6-T03 — Service levels under that load.** *P-R41.* The voice loop is measured on every session and the load run compares each session's 95th percentile with `LIMITS.slo.voiceLoopP95Ms`. Barge-in, ink lead, mouth lead and interaction latency have no measurement ([debt 46](../../../debt.md)).
- [ ] **W6-T04 — Timing under bad networks.** *P-R41.* Not built: no run drops packets or interrupts on a tight repeat. Publish order and barge-in are pinned by unit tests (`test_publish_order.py`, `test_livekit_session.py`).

## Safe and correct

- [ ] **W6-T05 — Runbooks proven.** *P-R39.* Written, and rehearsed on a development machine. Not executed on TCY's host by someone who did not write them.
- [ ] **W6-T06 — Penetration test.** *P-R45.* Not run against a deployment. Each attack on the list meets a control with its own test:

  | Attack | Control | Test |
  |---|---|---|
  | Forged signature, expired token | The configured verifier, never the token's `alg` | `verifyPlatformJwt.test.ts` |
  | Token replay | The `jti` is claimed once in Redis | `jtiReplayStore.test.ts` |
  | Another tenant's session or lesson | The tenant comes only from the token's `org` | `lesson-launch.test.ts`, `sessionBootstrapRoute.test.ts`, `media-asset-routes.test.ts` |
  | Malformed or oversized DataChannel payload | Both ends validate every envelope | `envelope-hardening.test.ts`, `test_inbound_envelope.py`, `test_envelope_hardening.py` |
  | Prompt injection by speech | Code owns progression; the model holds no tools | `eval/tutor_lab` scenario `off-script` |
  | Admin call with the wrong `org`, or a student's token | The admin role, scoped to its `org` | `admin-session-costs.test.ts`, `privacy-routes.test.ts` |
  | Launch spam | Launches per address per minute; lessons in progress per tenant | `sessionInitializeRoute.test.ts`, `lesson-launch.test.ts` |
  | Microphone held open | The tutor waits on its question; the room's own idle timeout ends a silent session. Speech-in is billed until then ([debt 24](../../../debt.md)) | `test_lesson_engine.py` (`test_a_silent_room_schedules_nothing_and_the_next_words_answer_the_open_question`) |

- [ ] **W6-T07 — Cost reconciled with provider invoices.** *P-R32.* Cannot be done yet: speech out has no confirmed rate, so no session has a total ([debt 47](../../../debt.md)), and a lesson's preparation cost is on no record ([debt 37](../../../debt.md)).

## Defects

- [ ] **W6-T08 — Defect burn-down.** Open today: a learner who answers every check correctly gets turns long enough to miss one conversation gate by a few percent ([debt 48](../../../debt.md)). Whatever the load run, the runbooks and a phone find joins it.
- [ ] **W6-T09 — Polish.** *P-R42.* Cosmetic only. Nothing on record.

## Handover

- [ ] **W6-T10 — Operations handover.** *P-R39.* The documents exist: [`docs/operations/deployment.md`](../../../operations/deployment.md) and [`docs/operations/runbooks/`](../../../operations/runbooks/README.md) cover install, upgrade, roll back, back up, changing a secret and the four failures. TCY has not yet done a deploy and a secret change themselves.
- [ ] **W6-T11 — Cost ownership handover.** *P-R34.* The cap is `LIMITS.cost.maxUsdPerSession`: changing it is an edit and an upgrade, not a setting ([debt 56](../../../debt.md)). The export is `/admin/costs`.
- [ ] **W6-T12 — Evaluation handover.** *P-R40.* [`eval/tutor_lab/README.md`](../../../../eval/tutor_lab/README.md) says what each scenario covers and how to read a failure. It runs by hand; nothing runs it nightly.

## Ship

- [ ] **W6-T13 — Final acceptance: all ten checks on production, from a phone.** Waits on W6-T01.
- [ ] **W6-T14 — Success metrics recorded.** *P-R41.* Waits on the load run and the acceptance walk.
- [ ] **W6-T15 — What is left for later.** [`docs/debt.md`](../../../debt.md) is the record of everything open, and [`requirements.md`](../requirements.md) lists what Phase 1 excludes.
