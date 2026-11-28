# The allocation matrix

> **The plan as written.** The original six-week partition and the September scope amendment, kept as the record. It cites a blueprint directory that no longer exists and is not a statement of the code. What is true now is [architecture.md](../../architecture.md); what remains is [open.md](open.md).

## PDF and exam-tutor scope amendment — 13 September 2026

The user has requested one shared PDF per lesson, linked audio, personalized student JSON, exam-specific teaching and an engaging voice/board experience. The [consolidated implementation plan](tcy-pdf-tutor-plan.md) defines the build sequence for this increment: contracts/profiles, preparation, review/launch, core coaching, pilot reliability, compound tasks and subsequent productive coaching. That sequence is the current PDF execution baseline; it does not change the runtime status or silently promote draft contracts.

The original weekly allocation below predates this increment and contains historical assumptions. Existing Phase 1 acceptance criteria and exclusions remain binding. Preparation jobs/registry, PDF provenance/review, v3 admission and task-profile expansion are additional work that must be allocated explicitly against team capacity and TCY dependencies before making a revised calendar commitment. Core PDF milestones are S1-S5; compound families S6 and productive coaching S7 are separate expansion gates. No new deadline is inferred from the old calendar, and no Phase 2 scoring or replay capability is admitted through this amendment.

Earlier ground-zero or implementation-status statements below are original planning evidence; current behavior lives in the short system-of-record docs and the handoff status registry. This amendment records scope and precedence now so the PDF plan is not an untracked alternative to the allocation process.

## Original calendar allocation

Every deliverable in the original Phase 1 calendar was assigned to **exactly one** week. This file records that partition and the scope amendment above. If two weeks appear to claim the same thing, this is where it gets settled — not in a week folder.

Requirements: [`requirements.md`](requirements.md). Architecture: [`design.md`](design.md).

**Precedence.** `limits.json` → `docs/` → **BP0 §6 (master for what a week contains)** → per-blueprint checklists (detail, not authority).

The per-blueprint checklists in BP5, BP7, BP9, BP11, BP12 and BP13 were written independently and **do disagree with each other**. Twelve disagreements are recorded below with one answer each.

---

## 1. Conflicts, resolved

| # | Conflict | Resolution |
|---|---|---|
| 1 | **Board** — progressive tutor ink without a paid editor dependency | **W1/W2** native SVG behind `CanvasPort`, followed by full shape mapping and synchronized reveal (ADR-024) |
| 2 | **Character** — BP11 W1 FSM + placeholder vs BP9 W3 "character with states" | **W1** contract + FSM + geometric placeholder; **W3** artwork runtime + barge-in visual feedback. Forced by the calendar, not chosen: BP11 pins ADR-020 to W3 *because* artwork arrives Fri 11 Sep — the last day of W2 |
| 3 | **Judge** — BP12 W3 "judge tool + praise gate" vs BP0 W5 "Judge, hint, retry" | **W3** judge + praise gate + **degenerate dispatch**; **W4** hint ladder + retry; **W5** control intents + doubt. BP0's W5 row is the client-visible summary, not the build week for every part. See §2 for the hole this opens and how it is patched |
| 4 | **Doubt** — BP2a W2 "one doubt launch with image upload" vs BP12 W5 "Doubt mode" | **W2** doubt *launch* (`mode=doubt`), behaving as free-form pack-grounded Q&A with **no** side-quest cursor; **W5** doubt *pedagogy* (side-quest, return-to-teach). BP12 §10.1 lists three triggers; the speech trigger needs control intents, which are W5 |
| 5 | **Handwriting cadence** — BP5 W3 "grapheme/point reveal" vs BP0 + BP9 W4 | **W4.** This is the one place a blueprint checklist is **overruled outright**. Two structural reasons, not just BP0's authority: BP5 §4.3 specifies a step-gated fallback ("if no grapheme timing is provided, release all at once when the segment playhead starts"), so reveal is an enhancement over a path that works from W1; and it keys off the same word boundaries as BP11 W4's viseme sync, so both in W4 is one timing integration instead of two |
| 6 | **Notes** — BP5 W4 "PNG/PDF export" + BP13 W4 "notes download" vs BP0 + BP9 W5 | **W4** export mechanism, snapshot persistence, admin endpoint, webhook; **W5** student-facing download UX. `sessions.notes_snapshot_path` is written at session end, so the mechanism must precede the UX |
| 7 | **Cost** — four blueprints, four weeks | **W1** BillingPort logs deltas · **W2** breakdown + `metered_usd` accumulation · **W3** real provider metering (BP8's "Week 3 gate") · **W5** cap enforcement |
| 8 | **Security** — BP10 §12 is titled "Week 4 production" but contains cost caps (BP0/BP13 say W5) and a pen test (W6) | It is a **production-readiness gate spanning W4–W6**, not a W4 build list. It cannot be one without contradicting BP0. CORS + Redis `jti` + JWKS → **W2**; audit + deletion + retention → **W4**; rate limits + caps + silence gate → **W5**; pen test → **W6** |
| 9 | **Load test** — BP6 §11 W4 readiness includes "50 concurrent sessions tested" vs BP0 W6 | **W4** deploy, TLS, health; **W6** the run. BP6's line is a readiness assertion, not a build task |
| 10 | **Eval praise/grounding fixtures** — BP7 W4 vs BP12 W5 | **W4.** BP7 owns the eval corpus |
| 11 | **Runbooks** — BP6 §11 W4 "Runbooks documented for FM-1..FM-4" vs BP0 W6 critical path, which names "runbooks" | **W4 drafted, W6 validated.** BP0 has authority, and W6 is where they are proven against a real load run |
| 12 | **Admin surface** — `docs/operations/security.md` says "Week 4+" vs BP13 W3 "Admin authentication; session list API" | **BP13.** `docs/operations/security.md` is describing today's state loosely, not allocating weeks |

**Standing exclusion.** `.architecture_blueprint/superseded/4_pipecat_worker_design.md` carries its own W1–W6 checklist. It is historical and **must not be ticked** — ADR-023 superseded it, and it is not a fallback. The live worker plan is `docs/reference/agent-worker.md`.

**Decision week ≠ implementation week.** ADR-021 closes in **W1** (BP0 §4, "must close in Week 1 brainstorm") but its `EffortConfig` is implemented in **W4** (BP12 W4). The matrix keeps those separate.

---

## 2. The judge hole, and its patch

Worth stating on its own, because it is the one place the allocation would have shipped something broken.

`JudgeOutput.action` is `accept | hint | retry | correct`, and BP12 §6.2 dispatches all four in a single function. Ship the judge tool in W3 with the hint ladder in W4, and `action: "hint"` returns to **nothing** — a dead field in the week BP0 calls "full lesson; grounded; interruptions".

So W3 ships a **degenerate dispatch**: `accept` and `correct` behave fully; `hint` and `retry` collapse into one generic re-ask. W4 then adds only what BP12 W4 actually lists — the multi-level ladder from the lesson plan, `StepAttemptState`, and `EffortConfig`.

---

## 3. The matrix

Read a column as "what is true at the end of that week".

| Track | W1 | W2 | W3 | W4 | W5 | W6 |
|---|---|---|---|---|---|---|
| **Ports** | 5 protocols + mocks; real plugins Wed | pack retrieval | — | — | — | — |
| **Voice loop** | turn loop above the mock/real branch; `TURN_STATE` from events | — | Hinglish code-switch; resume-in-place; **populate `wordBoundaries`** | — | control intents | — |
| **Pedagogy** | cursor FSM; `LESSON_CURSOR`; teach flow; stub planner | 4 step kinds; checkpoint progression; cursor persistence | judge tool; praise gate; grounding; **degenerate hint/retry** | hint ladder; retry loop; `EffortConfig` | doubt pedagogy | — |
| **Board** | parser worker + message protocol; sync manager; native SVG; deterministic IDs; batching | remaining ops; camera follow; asset validation | — | grapheme + point reveal; PNG/PDF export; snapshot persistence | INP; frame budget; perf tuning | — |
| **Character** | contract; FSM; placeholder; barge-in freeze | viseme gating to playhead; profile loading; character slice | ADR-020; artwork runtime; barge-in visual feedback | full viseme sync; mouth-ahead SLO | low-end fallback; final artwork | — |
| **Host / launch** | mock HS256 JWT only | real JWKS; CORS; Redis `jti`; uploads; error contract | — | webhook fires + HMAC | — | — |
| **Records / cost** | **4 tables, one migration**; INSERT on init; BillingPort logs | breakdown + `metered_usd` | real provider metering; admin auth; list + detail API | CSV export; notes download endpoint | cost settings API; admin UI; **cap enforcement**; rate limits; silence gate | invoice reconciliation |
| **Observability** | — | otel-collector + langfuse + langfuse-db containers | span tree; attributes; propagation; metrics spec; Langfuse events | **6 dashboards; 5 alerts** | browser beacon | SLO proof |
| **Deployment** | Compose local | — | — | **Client staging**; `nextjs` + `agent` images; TLS; DNS; health; CI/CD; runbooks drafted | — | production; runbooks validated; handover |
| **Eval** | mock adapter; `teach_*` + `bargein_*` | integration adapter; upload fixtures | Hinglish + grounding fixtures; real adapter | judgement/praise + cost-cap fixtures; **CI gates on** | full corpus; nightly stable | SLOs on load profile; BP3 sync fixtures |
| **UI** | layout; mic; basic `VoiceChrome`; placeholder board; **store — session + queue slices** | `SessionProvider`; `Board`; `UploadButton`; character slice | `Character`; barge-in feedback | iOS Safari | `SessionEnd`; `ReconnectOverlay`; a11y | polish |
| **Security** | — | prototype guard; envelope size enforcement; upload validation | prompt-injection defenses; tool allowlist; sanitisation | audit logging; deletion endpoint; retention sweep; privacy defaults | rate limits; caps; silence gate | pen test |
| **ADRs closed** | 007, 012, 019, 021 *(decision)*, R8 | 022 | 020 | 021 *(config lands)* | — | — |

---

## 4. Dependency inversions, fixed

Four cases where a week needed something scheduled later. All verified against source.

| # | Inversion | Fix |
|---|---|---|
| **I1** | W4 grapheme reveal needs `AUDIO_SYNC_TAG.wordBoundaries` **populated**. The field is defined in `envelopes.ts`, `audio_sync_tag.json` and `envelopes.py` — and **nothing writes it**; the only repo hits are those three definitions | Populate in **W3** with the TTS/Hinglish work. W4 becomes pure consumption, and sheds load |
| **I2** | W3 real metering is BP8's "Week 3 gate" but needs Langfuse. `otel-collector`, `langfuse`, `langfuse-db` are in BP6's container inventory, **absent from `docker-compose.yml`** (which has only livekit, redis, postgres, minio, caddy), and assigned no week anywhere | All three containers in **W2** |
| **I3** | W5 cap enforcement references `tenant_cost_settings`, but that table has no creation week — BP13 W1 says only "Session records schema", ambiguously singular | **W1 creates all four tables in one migration.** Later weeks add writers and readers. Four migrations for one schema is worse than one |
| **I4** | The W6 pen test exercises the deletion endpoint and audit logging, both of which no blueprint scheduled | Both to **W4**, ahead of the test that needs them |

**Not inversions, though they look like it:** W2 uploads need the canvas `image` op — but BP5 puts `image` in W2 too, so it is an ordering constraint *inside* W2. W3 resume-in-place needs W2 cursor persistence — W2 precedes W3, and in-session `checkpoint()`/`restore()` already exists. W4 deploy needs W1 session records.

---

## 5. Orphans, given a home

Deliverables no blueprint scheduled.

| Orphan | Source | Week |
|---|---|---|
| `store/useTutorSessionStore.ts` — session + stroke/cue **queue** slices | BP2 file tree | **W1.** BP3's "Queue Manager Design" says `ThreeClockSyncManager` (W1) owns the release loop bridging *the store's queues*, the parser worker, the adapter and the character runtime. It cannot be W2 without inverting that. The **character slice** extends it in W2 per BP11 |
| `SessionProvider`, `Board`, `UploadButton` | BP9 §11 | W2 |
| `Character` | BP9 §11 | W3 |
| `VoiceChrome` | BP9 §11 | W1 basic (mic button) → W3 barge-in feedback |
| `SessionEnd`, `ReconnectOverlay` | BP9 §11 | W5 |
| Worker message protocol (`PARSE_BATCH`…`PONG`) | BP3 | W1 — it *is* the parser worker's interface |
| `barge-in-drop-pending`, `main-thread-budget` fixtures | BP3 | W2 |
| `fm4-cursor-restore` fixture | BP3 | W3 |
| `sync-handwriting-cadence`, `sync-viseme-alignment` | BP3 | W4 |
| Span tree, attributes, propagation, metrics spec | BP8 §2, §7 | W3 |
| Six dashboards, five alerts | BP8 §5, §6 | W4 |
| Browser beacon | BP8 §8 | W5 |
| Prototype-pollution guard, envelope size enforcement | BP10 §3 | W2 |
| Prompt-injection defenses, tool allowlist, sanitisation | BP10 §4 | W3 |
| Audit logging (8 events), deletion endpoint, retention sweep | BP10 §8, §9 | W4 |
| otel-collector, langfuse, langfuse-db | BP6 §1 | W2 |
| `nextjs` + `agent` images, CI/CD deploy | BP6 §1 | W4 — `apps/web` has no Dockerfile today |
| All four DB tables | BP13 §2.1 | W1, one migration |
| Admin auth + list + detail endpoints | BP13 §4 | W3 |
| Export CSV + notes download endpoints | BP13 §4 | W4 |
| Cost settings get/put | BP13 §4 | W5 |
| Error contract (401/403/409/413/429/503) | BP2a §8 | W2 |
| Webhook receiver + HMAC signature | BP2a §6 | W4 |

---

## 6. Load balance

| Week | Deliverables | Shape |
|---|---|---|
| W1 | 15 | Ground zero. Nothing blocked on TCY until Wednesday |
| W2 | 17 | **Heaviest, and most exposed** — planner API docs and content set both due Wed 2 Sep |
| W3 | 16 | The real-integration week |
| W4 | 17 | Deploy week; artwork lands |
| W5 | 12 | **Freeze week — deliberately the lightest build week** |
| W6 | 10 | Load, defects, handover. No features |

W5 started at 18 and was relieved on purpose. An overloaded freeze week is the worst possible shape: anything that slips has nowhere to go, because W6 is contractually load and handover only, so the overflow silently becomes a feature in W6 and breaks BP0's own rule.

Two moves fixed it, neither overruling a blueprint that had assigned the work — **dashboards + alerts → W4** (orphans; they depend on W3 metrics and are needed to prove W6 SLOs) and **audit + deletion + retention → W4** (orphans; they gate the W6 pen test). W4 was then relieved by moving **runbook validation to W6**, which BP0's W6 critical path already names.

One consistency signal worth noting: **BP5, BP11 and BP12 have no Week 6 entries at all.** W6 draws only from BP0, BP6, BP7, BP9, BP10 and BP13 — exactly the load, SLO and handover set BP0 describes. The blueprints agree about the shape of the last week even where they disagree about the middle.

---

## 7. Cut order

If a week compresses, cut from the top. Never cut whatever is merely nearest the deadline.

| Week | First to cut | Never cut |
|---|---|---|
| W1 | Session-records migration (BP13 asserts it; BP0's critical path does not name it) | Turn loop · parser worker · sync manager · viseme sheet · ADRs |
| W2 | `barge-in-drop-pending` fixture; camera follow | Real JWKS · CORS · uploads · store |
| W3 | Admin list API (W4 can absorb it) | Grounding · resume-in-place · `wordBoundaries` · metering gate |
| W4 | PDF export (PNG alone satisfies the snapshot) | Deploy to staging · CI gates · dashboards |
| W5 | a11y pass; low-end fallback | Cap enforcement · notes download · admin UI |
| W6 | Polish | Load run · SLO proof · runbooks · handover |
