# Open tasks

Every unticked box on the six week boards, in one list, grouped by what unblocks it. This is the board to work from. The week boards stay the record of what each task is and when it was planned; tick the box there when a task lands, and delete its line here.

A task cites its week board and, where one exists, the [debt](../../debt.md) row that describes the gap in the code. The ten client checks are in [AGENTS.md](../../../AGENTS.md); how each is proven is [quality/acceptance.md](../../quality/acceptance.md).

## Blocked on access to TCY's host

Nothing has run on TCY's host ([debt 54](../../debt.md)). Every item here is built and rehearsed on a development machine, and waits on a staging host, DNS, TLS ownership and a firewall window.

| Task | What lands | Board |
|---|---|---|
| W4-T10 | The production Compose stack on TCY's host | [Week 4](week-4/tasks.md) |
| W4-T22 | The Week 4 demo on that host: hints, writing in step with the voice, the character | [Week 4](week-4/tasks.md) |
| W3-T19 | A lesson on a phone on the deployed build: interrupted and resumed, Hindi and back, one question outside the lesson, the session in `/admin/costs` | [Week 3](week-3/tasks.md) |
| W2-T20 | A planner-shaped launch on a phone with an upload: client checks 1 and 7 demonstrated | [Week 2](week-2/tasks.md) |
| W2-T17 | One eval fixture run against a live LiveKit room | [Week 2](week-2/tasks.md) |
| W5-T16 | The freeze walk: every gate, all ten checks on a phone on the current build | [Week 5](week-5/tasks.md) |
| W6-T01 | Production deploy | [Week 6](week-6/tasks.md) |
| W6-T02 | The load run at `LIMITS.slo.concurrentSessions`, with real provider keys and the spend it costs | [Week 6](week-6/tasks.md) |
| W6-T03 | Service levels under that load, against `LIMITS.slo` | [Week 6](week-6/tasks.md) |
| W6-T05 | Runbooks executed on TCY's host by someone who did not write them | [Week 6](week-6/tasks.md) |
| W6-T06 | Penetration test against a deployment; each attack's control already has a unit test | [Week 6](week-6/tasks.md) |
| W6-T10 | Operations handover: TCY does a deploy and a secret change themselves | [Week 6](week-6/tasks.md) |
| W6-T13 | Final acceptance: all ten checks on production, from a phone | [Week 6](week-6/tasks.md) |
| W6-T14 | Success metrics recorded, from the load run and the acceptance walk | [Week 6](week-6/tasks.md) |

## Blocked on a TCY decision or value

| Task | What is needed | Board | Debt |
|---|---|---|---|
| W2-T01 | TCY's JWKS URL, the agreed `iss`, and the allowed origin. The code's JWKS branch is built and tested; the three values are configuration | [Week 2](week-2/tasks.md) | [28](../../debt.md) |
| W2-T18 | The joint Week 2 checklist with TCY: signing in staging, one launch each way, the origin | [Week 2](week-2/tasks.md) | [28](../../debt.md) |
| W4-T16 | The session-completed webhook. Its contract (delivery, acknowledgement, return routing) is open with TCY; nothing is built until it is agreed | [Week 4](week-4/tasks.md) | [29](../../debt.md) |
| W3-T04 | Rumik's billing unit, so speech out can be priced and a session has a total. Speech in and the model are metered and priced | [Week 3](week-3/tasks.md) | [47](../../debt.md), [37](../../debt.md) |
| W6-T07 | Cost reconciled with the three provider invoices; waits on the Rumik rate and on recording the preparation cost | [Week 6](week-6/tasks.md) | [47](../../debt.md), [37](../../debt.md) |
| W6-T11 | Cost ownership handover: the cap is an edit to `limits.json`, and TCY has to accept that or ask for per-tenant settings | [Week 6](week-6/tasks.md) | [56](../../debt.md) |

## Build it, or delete the symbol

Controls and measurements that are specified in `limits.json` or the schema and have no code behind them. Each needs a decision first: build it, or remove the symbol so the specification stops promising it. The decision is recorded in [debt.md](../../debt.md) by deleting the row either way.

| Task | What lands | Board | Debt |
|---|---|---|---|
| W2-T05, W3-T01, W3-T02, W3-T03, W4-T17, W4-T18 | Traces, metrics, dashboards and alerts. Neither service sends a span; the observability Compose profile receives nothing. Build the instrumentation, or delete the profile and its collector configuration | [Week 2](week-2/tasks.md), [Week 3](week-3/tasks.md), [Week 4](week-4/tasks.md) | [45](../../debt.md) |
| W4-T05 | Ink lead and mouth lead measured per session, beside the voice loop | [Week 4](week-4/tasks.md) | [46](../../debt.md) |
| W5-T12 | Interaction latency on a phone against `LIMITS.slo.inpMs` | [Week 5](week-5/tasks.md) | [46](../../debt.md) |
| W5-T13 | The browser beacon that would report it | [Week 5](week-5/tasks.md) | [46](../../debt.md) |
| W4-T19 | An audit trail: admin reads, erasures, publication and launches as an append-only record rather than log lines | [Week 4](week-4/tasks.md) | [52](../../debt.md) |
| W5-T01, W5-T09 | Per-tenant cost settings: a reader and writer for `tenant_cost_settings`, and the view | [Week 5](week-5/tasks.md) | [56](../../debt.md) |
| W5-T03 | The per-minute spend ceiling and the strong-model share | [Week 5](week-5/tasks.md) | [25](../../debt.md), [26](../../debt.md) |
| W5-T04 | The silence gate before speech-to-text; the two rate limits are built | [Week 5](week-5/tasks.md) | [24](../../debt.md) |
| W5-T05 | A judgement log: `session_judgements` is never written; verdicts live in the written summary | [Week 5](week-5/tasks.md) | [57](../../debt.md) |
| W4-T11 | Continuous deployment: CI builds both images and validates the Compose file; nothing deploys them | [Week 4](week-4/tasks.md) | [53](../../debt.md) |
| W3-T04 (part) | The preparation cost of a lesson published with no learner, stored on the lesson and shown in the admin view | [Week 3](week-3/tasks.md) | [37](../../debt.md) |

## Needs a run on a device we have

| Task | What lands | Board | Debt |
|---|---|---|---|
| W4-T13 | A whole lesson on an iPhone, on record | [Week 4](week-4/tasks.md) | |
| W5-T14 | The lab scenarios on a schedule, nightly, with the spend that costs | [Week 5](week-5/tasks.md) | |
| W5-T15 | An accessibility audit of the lesson's controls | [Week 5](week-5/tasks.md) | |
| W6-T04 | Timing under a bad network: dropped packets and interruptions on a tight repeat | [Week 6](week-6/tasks.md) | |
| W6-T08 | Defect burn-down. Open today: the all-correct learner misses one conversation gate by a few percent | [Week 6](week-6/tasks.md) | [48](../../debt.md) |
| W6-T09 | Polish. Cosmetic only; nothing on record | [Week 6](week-6/tasks.md) | |

## Documents

| Task | What lands | Board |
|---|---|---|
| W6-T12 | Evaluation handover: what each scenario covers and how to read a failure. [quality/evaluation.md](../../quality/evaluation.md) and the lab README now say this; the box is ticked when TCY has read it |  [Week 6](week-6/tasks.md) |
| W6-T15 | What is left for later: [debt.md](../../debt.md) and this page are the record | [Week 6](week-6/tasks.md) |

## Working the list

Work the first two groups when TCY unblocks them; nothing on this side moves them. Work the third group now: each row is a decision and then either a build or a deletion, and every one closes a debt row. The fourth group needs a phone, a schedule or a network tool, not TCY. A task not on any board goes through the scope gate in [dev-loop.md](../agentic/dev-loop.md) before it gets a number.
