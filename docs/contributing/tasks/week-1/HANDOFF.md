# Week 1 — build report

## Revalidation — 4 Sep 2026

The complete software gate was rerun after the interaction and board-planning fixes:

- `npm run verify`, `npm run verify:docs`, and `npm run typecheck` pass.
- `npm run test` covers 24 contract tests, 46 web tests, and 185 worker tests.
  Three Windows-native LiveKit runtime tests are skipped locally and remain covered by
  the Linux Docker worker because `livekit-local-inference 0.2.7` crashes the Windows
  interpreter during import.
- `python -m eval` passes both Week 1 fixtures and `npm run build -w web` succeeds.
- Real-provider configuration resolves to Sarvam STT, Sarvam TTS, and Gemini with all
  credentials present. The phone endpoint was corrected to the current LAN address,
  `192.168.1.5`.
- The real-provider Docker image rebuilt successfully; its LiveKit worker is healthy and
  registered as `tutor`. The local Caddy edge obtained an internal certificate for the
  current LAN IP, but a direct TLS probe currently ends with an internal TLS alert. T04,
  T22, and T24 therefore remain open; use the documented ngrok fallback or repair/trust
  the Caddy edge before claiming handset completion.

The remaining unticked conditions are physical/human acceptance: start Docker Desktop,
run T04/T22/T24 on a real handset over the trusted HTTPS edge, obtain the native-Hindi
T15 decision, and send T16 to TCY. They must not be ticked from desktop evidence.

**Written 2026-08-29 by the integration pass (W1-T23 / W1-T25).** Status of every W1 task, what a human still has to do, and what Week 2 inherits.

> Migration note (2026-09-01): ADR-025 replaced the earlier speech experiment with Sarvam Saaras v3 Realtime + Bulbul v3. Use `DEMO.md` for the current runbook.

Read this with [`tasks.md`](tasks.md) open. A ticked box there means the done-condition was **verified**, not that the file exists.

## Gate state

All four gates pass on the tree as it stands:

```
npm run verify        verify-schemas · verify-praise-gate · verify-limits · verify-forbidden   4/4 ok
npm run verify:docs   verify-forbidden --docs                                                  ok (0.27 s)
npm run typecheck     tsc @tutor/contracts · tsc web · ruff                                    clean
npm run test          6 contract + 19 web + 87 worker tests · then verify 4/4                  all pass
```

Two things outside the gates also pass, and both exercise the real turn loop:

```
workers/agent/.venv/Scripts/python.exe -m eval    2/2 fixtures pass
npm run build -w web                              compiled, exit 0
```

---

## Task status

| Task | Status | Evidence |
|---|---|---|
| **W1-T01** Port protocols | **DONE** | `ports.py`: 5 `Protocol`s + 17 dataclasses, `BillingPort` verbatim from BP8 §3.2. `tsc`/`ruff` clean. Provider code remains worker-side. |
| **W1-T02** Mock behind every port | **DONE** | Mock TTS measured directly: 48 kHz, RMS **0.0900**, peak **0.3200**, 74.8 % non-zero samples, byte-identical across runs. **Audible, not silence** — the task text said silence; the build is better than the spec. 15 mock-TTS tests. |
| **W1-T03** ContentPort + fixture | **DONE** | Fixture is 2 units / 7 steps. `load_lesson_plan()` raises with the path when the pack is absent; no fallback plan exists. 18 content tests. |
| **W1-T04** Phone rig over HTTPS | **BLOCKED** | Needs a physical handset and an HTTPS tunnel or local cert. See *Cannot be done by an agent*. |
| **W1-T05** Session store | **DONE** | `useTutorSessionStore.ts`; `dropBefore`/`registerBargeIn` are what `SessionShell.handleBargeIn` actually calls — traced end to end this pass. BigInt epoch comparison. |
| **W1-T06** Two standing defects | **DONE** | `verify:docs` hook re-timed at **272 ms** (was 58.9 s) — `.venv` excluded *and* the walk pruned with `os.walk`. `docs/` is in `.prettierignore` with the reasoning written into the file. |
| **W1-T07** Turn loop above the branch | **DONE** | Ran the real `TurnLoop` end to end with wall-clock playout: **7 steps taught, 3 answers judged, 10 ordered publish quads, 0 order violations, ends at `u2/s7 done` in ~118 s.** `test_publish_order.py` passes **unchanged**. |
| **W1-T08** `TURN_STATE` from events | **DONE** | 24 `TURN_STATE` envelopes in that run, each a reaction (transcript, final, judgement, segment end, stream close). No timer in `main.py`. |
| **W1-T09** Cursor state machine | **DONE** | 19 cursor tests incl. the monotonic-`restore()` assertion (ADR-014). `publish.py`'s hardcoded `checkpoint="taught"` is gone. |
| **W1-T10** Type the `op` field | **DONE** | `StrokeCommandSchema` derives `op` from `LIMITS.enums.drawOp`; `stroke_batch.json` lists all nine in order; `datachannel-envelope.json` still has exactly **7** top-level refs (re-counted). |
| **W1-T11** Parser worker | **DONE** | Drove the real `canvas-parser.js` in a VM with the real INIT payload: `INIT_ACK opCount 9`; `spline`/`latex` → `unsupported_op:*`, **dropped not coerced**, siblings still applied; `maxCommandsPerBatch+1` → `commands_overflow`. The file holds no numeric literals. |
| **W1-T12** `ThreeClockSyncManager` | **DONE** | Its acceptance tests were archived outside the repo; **landed at `apps/web/tests/` and wired into `npm run test`** this pass. 19 assertions pass, including "an event whose segment has not started does not render" and the exact 40 ms `skewEarlyMs` lead. |
| **W1-T13** Native SVG board | **DONE** | ADR-024 removed the paid editor runtime. Deterministic IDs, per-frame budgets, parser validation, and the complete Phase 1 draw-op mapping are verified. |
| **W1-T14** Real plugins | **PARTIAL** | ADR-025 wires Sarvam Saaras v3 Realtime STT, Bulbul v3 streaming TTS, and Gemini through the official LiveKit AgentSession. Missing-key mode fails loudly. **Done-condition remainder:** real browser and phone evidence. Runbook: [`DEMO.md`](DEMO.md). |
| **W1-T15** Hindi / Hinglish bake-off | **BLOCKED** | Needs accounts **and** a native Hindi speaker. ADR-012 recorded **OPEN**, dated. |
| **W1-T16** Viseme sheet | **PARTIAL** | `docs/reference/character-artwork.md` exists (379 lines, 15 mapping rows, 15 inline SVGs, BP11 Appendix A timings, file-format section). The done-condition is **"sent to TCY"**. It has not been sent. |
| **W1-T17** Four tables, one migration | **DONE** | `migrations/0001_session_records.sql` (BP13 §2.1's MySQL-style inline indexes lifted out as valid Postgres). The W1-T17 owner applied it against real Postgres, re-applied it idempotently, got HTTP 200 + a row on init, and verified **P-R02 adversarially** — `tenantId` in the body and an `x-tenant-id` header both ignored, 0 rows for the attacker org. Postgres-down path returns 200 in ~450 ms. *I did not re-run Docker in this pass; that evidence is the lane's.* |
| **W1-T18** BillingPort logs deltas | **DONE** | `LoggingBilling` meters all four meters per turn, compute in a `finally` so abandoned turns are not free. **Closed the seam this pass:** `build_billing()` returned `None` and `main.py` compensated with `or LoggingBilling()`; the factory now returns the meter and the `or` is gone. No cap enforcement anywhere (W5). |
| **W1-T19** Character FSM + placeholder | **DONE** | Exactly the three `LIMITS.enums.characterState` members as property lookups. BP11 Appendix A timings landed as a new `character` section in `limits.json`, bound in `limits.ts` **and** `limits.py` — verified in lockstep (`verify-limits` check (a) passes, all 12 sections present both sides). |
| **W1-T20** Barge-in publish + invalidate | **DONE** | `bargein_during_explain` eval fixture passes with the hard half asserted both ways: **1 shape dropped from the cancelled segment (none reached the board) and 1 shape committed before the interruption still on the board**, cursor resumed without rewinding the unit. Plus 8 `test_bargein.py` tests. |
| **W1-T21** Eval mock adapter + fixtures | **DONE** | **The adapter did not exist** — `eval/` had fixtures, scoring, instrumentation and a docstring pointing at `python -m eval` and a README, but no `EvalAdapter`, no `__main__`, no README. Written this pass (`eval/adapter.py`, `eval/__main__.py`, `eval/README.md`). Both fixtures now run end to end: **2/2 pass, one from each of the two written categories.** |
| **W1-T22** Layout, mic, audio | **PARTIAL** | Phone-first CSS (`100dvh`, safe-area insets, 55/30/15 grid, 44 px taps, reduced-motion), gesture-gated mic, `playsInline` audio, camera never requested. Added `viewport-fit=cover` this pass — without it every `env(safe-area-inset-*)` resolves to 0 on iOS. **Done-condition is "usable on T04's handset". No handset.** |
| **W1-T23** Write the ADRs | **DONE** | `docs/architecture.md` now carries ADR-019 (Accepted, evidence + outstanding on-device note), ADR-007 (**Provisional**, blocker), ADR-012 (**OPEN**, blocker + date), ADR-021 (Accepted, decision-only), ADR-020 (**Deferred to W3**), and **R8** co-location. None ambiguous. |
| **W1-T24** Full gate + demo rehearsal | **PARTIAL** | Verify, docs, type checks, 6 contract tests, 19 web tests, 95 worker tests, 2 eval fixtures, and the production web compilation pass. Desktop browser + Docker worker + real STT/TTS reaches a live session. **The required rehearsal on a physical phone did not happen.** |
| **W1-T25** Update `docs/quality/verification.md` | **DONE** | Rewritten for the real turn loop, native SVG board, audible mock TTS and character; the old single-utterance description is gone. |

**Totals:** 17 DONE · 5 PARTIAL · 3 BLOCKED.

*(Updated 2026-08-31: W1-T14 real STT/TTS and Docker/desktop loop verified; phone and human-only evidence remain open.)*

---

## Cannot be done by an agent

These are not unfinished work. They need a human, a device, or a purchase order.

| Task | What it needs | Why an agent cannot |
|---|---|---|
| **W1-T04** Phone rig | A physical handset **and** an HTTPS tunnel or a locally-trusted cert | `getUserMedia` needs a secure context. On a plain-HTTP LAN address the mic prompt never appears — it does not error, it is silently absent. There is no device here to prove it on. |
| **W1-T14** Real plugins | Provider accounts and keys (were due **Wed 2 Sep 2026**) | You cannot authenticate to a vendor you have no account with. The code is written and every branch names its SDK; it fails at construction rather than mid-demo. |
| **W1-T15** Hindi/Hinglish bake-off | Provider keys **and a native Hindi speaker** | It is a **human go/no-go**, not a metric. Hindi TTS quality is judged by ear by someone who speaks the language. No harness returns this number, and English-only or mock evidence does not substitute (risk R1). |
| **W1-T24** Demo rehearsal | The handset from T04 | The done-condition is the acceptance loop **on a real phone**. |
| **W1-T13** (on-device half) | Closed by ADR-024 | Native SVG removed the third-party editor bundle and licensing risk. |
| **W1-T22** (on-device half) | The handset | Built to BP9's bar and verified by construction. "Usable on a phone" is a judgement made by holding one. |
| **W1-T16** (the send) | A person to email TCY | The sheet is written and ready. **Send it now, not on Friday** — artwork is due Fri 11 Sep and risk R7 says late art is survivable *only* if the placeholder was agreed early. The artist's questions need time to come back. |

One more, and it is a permission wall rather than a capability one:

- **`.env.example` could not be updated.** `.claude/settings.json` denies reads and writes on `.env*`, `.env.example` included. A finished replacement — placeholders only, no secrets, with the paid-provider block clearly fenced and commented out — is staged in the scratchpad at `…/scratchpad/env.example.staged`. It would **overwrite**, not merge, and neither the agent that wrote it nor this pass could read the existing 971-byte file to reconcile them. A human should diff the two. No workaround was attempted.

---

## Running the demo locally

**TCY live demo:** see [`DEMO.md`](DEMO.md).

**No vendor keys (mock mode).** Every port resolves to a mock and the mock TTS is a real synthesiser — the demo has sound.

```bash
docker compose up -d      # livekit, redis, postgres, minio
npm run bootstrap         # once
npm run web               # terminal 2 -> http://localhost:3000
npm run agent             # terminal 3 -> Agents worker, agent_name=tutor
```

Then: **Start mock teach session** → grant the mic → watch. Full walkthrough, including what should be on screen at each step, is [`docs/quality/verification.md`](../../../quality/verification.md).

What you get: **2 units, 7 steps, ~2 minutes.** The tutor speaks a different, pack-grounded sentence per step; the board writes while it talks; the mouth moves; the cursor advances and never rewinds; the scripted student answers the three answer-bearing steps and its answers are judged.

**The mock TTS is audible.** Measured: RMS 0.0900, peak 0.3200, 74.8 % non-zero samples, deterministic across runs and machines. It is a formant-ish synthesiser with falling intonation and real per-word boundaries — the same word map the three clocks sync to. If you hear silence, that is a bug.

**Two honest limits on the keyless demo:**

1. **Nothing can hear you.** `MockStt` replays a script; it does not transcribe your microphone. Live interruption cannot be demonstrated without real STT (W1-T14). Barge-in itself is real and covered by tests and the eval fixture — do not narrate it over the demo as though the tutor heard you.
2. **The scripted student's timing is open-loop.** `LEAD_IN_MS = 38 s` and `UTTERANCE_GAP_MS = 34 s` in `plugins/mock_stt.py` were **measured** against the checked-in fixture (per-step TTS durations are recorded in that file, with the command to re-measure). Change `apps/web/tests/fixtures/lesson-plan.json` and re-measure, or the student will talk over the tutor and produce an accidental barge-in mid-demo.

### Local blocker on this machine

`npm run agent` does not start here. `import livekit.agents` pulls the native `livekit.local_inference` extension, which **segfaults (exit 139)** on this Windows 11 box with `livekit-agents 1.7.1`:

```
python -c "import livekit.agents"   -> Segmentation fault
python -c "import livekit.rtc"      -> fine
python -c "import livekit.api"      -> fine
```

Transport and token paths are unaffected; only the Agents CLI runtime cannot start. Run the worker in the Compose container or under WSL/Linux, or pin a different `livekit-agents`. **Everything else runs without it** — gates, tests and `python -m eval` all pass, because `build_session` reads `AutoSubscribe` out of `sys.modules` rather than importing the Agents runtime.

**So: the full browser + LiveKit + worker demo has NOT been observed running on this machine.** What has been verified is the turn loop end to end in-process (real loop, real publisher, real cursor, real mock TTS, wall-clock playout), the eval harness, the parser worker driven with the real contract, and a clean `next build`. The gap is the transport and the browser.

---

## INTEGRATION POINT markers

Every vendor or later-week seam is marked with the greppable string `INTEGRATION POINT` plus a task id. `grep -rn "INTEGRATION POINT"` finds all 37.

| File | Task | What plugs in |
|---|---|---|
| `workers/agent/src/tutor_agent/config.py` | W1-T14 ×3 | Real STT / TTS / LLM: the selecting env var and the credential fallback chain for each |
| `workers/agent/src/tutor_agent/config.py` | W1-T14 | `main.py` migration note (now done — the snippet stays as the record) |
| `workers/agent/src/tutor_agent/livekit_session.py` | W1-T14 | Construct the official Sarvam speech and Gemini components for AgentSession. |
| `workers/agent/src/tutor_agent/plugins/providers.py` | W5 | Real prices and cap enforcement at `quote()` / `commit()` |
| `workers/agent/src/tutor_agent/plugins/mock_stt.py` | W1-T14 | Real streaming STT — must emit interims and code-switch within one utterance |
| `workers/agent/src/tutor_agent/plugins/mock_tts.py` | W1-T14 | Real streaming TTS — must return word timestamps |
| `workers/agent/src/tutor_agent/plugins/mock_llm.py` | W1-T14 | Real LLM. May propose the three labels; **may not propose `praiseAllowed`** |
| `workers/agent/src/tutor_agent/plugins/mock_content.py` | W1-T14 / ADR-022 (W2) | Host-supplied lesson plan from TCY, through the same validation |
| `workers/agent/src/tutor_agent/plugins/billing.py` | W5 | Cap enforcement. Week 1 meters and enforces nothing |
| `workers/agent/src/tutor_agent/main.py` | W1-T14 | Route all-real sessions to AgentSession; keep mocks in the deterministic TurnLoop |
| `apps/web/lib/config.ts` | W2-T01 | Real TCY JWKS — add `PLATFORM_JWT_JWKS_URL`, branch in `verifyPlatformJwt.ts` |
| `apps/web/lib/config.ts` | W1-T14 | Deliberate negative: vendor keys are **not** here and never will be |
| `apps/web/lib/db/client.ts` | W1-T17 ×2 | A migration runner; TLS for a non-local Postgres |
| `apps/web/lib/db/sessions.ts` | W1-T17 | The three writers the schema still needs (cost breakdown, judgements, session end) |
| `apps/web/lib/canvas/CanvasPort.ts` | W1-T13 | The canvas engine, and only here |
| `apps/web/lib/canvas/NativeSvgAdapter.tsx` | W1-T13 | Phase 1 draw operations and synchronized reveal |
| `apps/web/public/workers/canvas-parser.js` | W1-T11 | Real geometry expansion inside the worker |
| `apps/web/components/tutor/ThreeClockSyncManager.tsx` | W1-T12 | The two feeds it cannot open itself: the envelope router, and whoever calls `markPlaying()` |
| `apps/web/components/tutor/CharacterStage.tsx` | W1-T19 | The real character runtime replacing the placeholder SVG (ADR-020, W3) |
| `apps/web/components/tutor/Board.tsx` | W1-T22 | The engine decision, and what it does not change |
| `apps/web/components/tutor/VoiceChrome.tsx` | W1-T22 | What joins the control strip later |
| `apps/web/lib/ui/SessionShell.tsx` | W1-T22 | The per-segment playhead |
| `apps/web/lib/ui/SessionShell.tsx` | W1-T20 | Local barge-in, ahead of the server |
| `apps/web/store/useTutorSessionStore.ts` | W1-T05 | The character slice Week 2 extends |
| `eval/adapter.py` | W2-T17 | The integration adapter — same two methods, a real LiveKit room |
| `eval/adapter.py` | W1-T14 / W4-T21 | The rubric judge |
| `eval/judge/rubric_prompt.txt` | W4-T21 | The LLM-as-judge scorer |

---

## Seams closed in this pass

Nine agents built in parallel; these are the joins between them that were left open.

1. **`apps/web/lib/config.ts` was written but not adopted.** `verifyPlatformJwt.ts`, `mintRoomToken.ts` and `mockJwt.ts` still read `process.env` directly. All three migrated, every default byte-identical. `mockJwt.ts` also stopped hardcoding the audience — it tracks `serverEnv.PLATFORM_JWT_AUDIENCE`, so a deployment that overrides it no longer mints a mock token its own verifier rejects. The only remaining `process.env` reads in `apps/web` are `lib/env.ts` (the loader, which writes it) and a `NODE_ENV` check. **Smoke-tested at runtime**, because `tsc` cannot catch a misfiring Proxy: dev server up, `GET /api/healthz` 200, `POST /api/dev/mock-jwt` mints a token, `POST /api/session/initialize` returns **HTTP 200** with `livekitToken` and `roomName=tenant_tcy-local__sess_<uuid>` — tenant from the JWT `org` claim, as P-R02 requires.
2. **`build_billing()` returned `None`** and `main.py` compensated with `or LoggingBilling()`. The factory now returns the meter; the `or` is gone; `main.py` no longer imports `LoggingBilling` at all.
3. **The mock planner was cursor-blind.** `plan_tutor_turn` ignored the retrieved snippets and returned one hardcoded sentence about hometowns for every step of every lesson — the board advanced, the voice did not. It now takes `step_kind` and the approved snippets, speaks the pack text for the step it is on, and adds only framing. `PlanTurnInput` gained `step_kind`; `MockLlm` passes both through.
4. **The tutor read the answer key aloud.** `content.retrieve()` built its snippet text as `prompt + " " + expected`, so the tutor said *"Tell me one sentence about your hometown. hometown."* `expected` is now **scored but not returned**.
5. **The scripted student talked over the tutor** and ran out of script at step 3 of 7. Extended to one utterance per answer step, with a lead-in and gap **measured** against the fixture. End-to-end run now: 0 accidental barge-ins, all 7 steps taught.
6. **W1-T21's adapter did not exist.** Written, plus the CLI and README the package's own docstring already pointed at.
7. **W1-T12 and W1-T13's acceptance tests lived outside the repo.** Landed at `apps/web/tests/`, with `apps/web/vitest.config.mts`, and wired into `npm run test` — 19 assertions that now protect something.
8. **`viewport-fit=cover` was missing** from `app/layout.tsx`, which silently zeroes every `env(safe-area-inset-*)` on iOS.
9. **`numpy` was undeclared** in `workers/agent/pyproject.toml` despite `mock_tts.py` depending on it; it arrived transitively through livekit. A transitive dependency a supplier drops takes the demo with it.
10. **`BP13 §3` cited for the DDL** in `allocation.md` and `requirements.md`; the DDL is at §2.1. Fixed in both.

## Known open, and deliberately not papered over

- **`JUDGEMENT` is never published.** `envelopes.py` and the Zod/JSON schemas type `correctness` / `relevance` / `completeness` as numbers 0–1; `judge_student_answer` produces label strings (`correct`, `on_topic`, `partial`, …). Mapping a 3-value label to a fabricated score at the publishing edge would invent precision the product explicitly does not do (no band scoring in Phase 1). **This is a contracts decision for Week 2** — use the `tutor-contract-change` skill so TS, JSON Schema and Python move together. Consequence today: `SessionShell`'s `JUDGEMENT` branch is dead code, and the judgement is visible to the student as speech plus `TURN_STATE(judging)` plus `LESSON_CURSOR(judged)`.
- **BP3's illustrative worker code hardcodes `MAX_POINTS_PER_STROKE = 4000` and `MAX_COMMANDS_PER_BATCH = 500`**, which already disagree with `limits.json` (1000 / 100). The shipped worker holds neither. The blueprint is stale, as BP0's own rule allows — flagged so nobody copies from it.
- **`npm run format:check` reports ~46 failures outside `docs/`** (`package.json`, `packages/contracts/**`, root `README.md`, worker `CLAUDE.md`). Pre-existing, not a gate, not fixed here — a repo-wide reflow mid-week buys formatting at the price of conflicts.

---

## What Week 2 inherits

**Working, and safe to build on:**

- One turn loop written against ports, with no `if mock` inside it. W1-T14 is a construction change in `plugins/providers.py` and nothing above it moves — that property is asserted by a test that runs the same loop over four vendor-shaped stubs sharing no code with the mocks.
- The publish order and the shared `syncEpochUs` / `audioSegmentId`, asserted three ways: `test_publish_order.py`, the eval harness on every fixture, and an end-to-end run (10 quads, 0 violations).
- The praise gate, computed in code, enforced by a hook, with no parameter anywhere that lets an LLM set it.
- Centralised config on both sides: `tutor_agent.config` is the worker's only `os.getenv`; `apps/web/lib/config.ts` is now genuinely the app's only `process.env`.
- `limits.json` binding both sides across all 12 sections, including the new `character` timings.
- An eval harness that runs the **real** worker, so a regression in `publish.py` fails a fixture rather than a mock's memory of `publish.py`.

**Waiting on someone else:**

- **Provider accounts.** The top schedule risk. W1-T14 and W1-T15 are blocked, ADR-012 is open and dated, ADR-007 is provisional. Every day of delay moves the earliest safe supplier lock one day — and a supplier swap after Week 3 is a demo rewrite, not a config change.
- **TCY API docs** for the real JWKS and the host lesson-plan contract (ADR-022). Local auth is mocked HS256; the seam is marked `INTEGRATION POINT (W2-T01)`.
- **The handset.** W1-T04 gates the on-device halves of T13, T22 and T24, and ADR-019's R6 evidence.
- **The viseme sheet reaching TCY.** Artwork due Fri 11 Sep; ADR-020 is deferred to Week 3 and decided with it.

**First things Week 2 should pick up:**

1. Send `docs/reference/character-artwork.md` to TCY. It costs nothing and it is schedule insurance.
2. Put **R8** to TCY before the VM is provisioned — LiveKit SFU and the Agents worker must be on the same host, or the barge-in SLO is unreachable. That is an infrastructure conversation, not a Week 4 deployment task.
3. Resolve the `JUDGEMENT` score-vs-label contract mismatch.
4. Fix or route around the local `livekit.agents` segfault, so the full stack can actually be rehearsed.
