# Cost

What a lesson costs is metered from the providers' own usage counters, priced at the tariffs in `LIMITS.cost`, capped in the worker, and written to the session record that the administrator reads and exports. An estimate is never presented as a cost. A meter with no confirmed tariff is shown as unpriced, never summed as zero. (ADR-018)

## The three meters

| Meter | Unit | Counted by | Priced from |
|---|---|---|---|
| `stt` | seconds of audio | Sarvam Saaras usage, realtime during the lesson and batch at preparation | `LIMITS.cost.calculator.sarvamInrPerAudioHour`, converted at `defaultInrPerUsd` |
| `llm` | tokens, split into input, cached input and output | DeepSeek usage as LiveKit reports it, one row per model | The matching row of `LIMITS.cost.modelRates`: input, cached input and output rates per million tokens. Output includes thinking tokens where the row says so |
| `tts` | characters | Rumik Mulberry, counted from the text sent | `LIMITS.cost.speechRates`. The Rumik row is marked `billingUnitUncertain`, so every session's speech-out row is `unpriced` |

With `STT_GATING=vad` only the learner's speech segments reach the recogniser, so speech-in bills speech seconds rather than the whole lesson.

The code is [`usage.py`](../../workers/agent/src/tutor_agent/usage.py) (pricing) and [`plugins/rates.py`](../../workers/agent/src/tutor_agent/plugins/rates.py) (which tariff applies to which provider). No vendor is named outside `plugins/`. Every row carries `rateVersion` (`LIMITS.cost.rateVersion`) so a later tariff change is visible in old records.

## Rupees

Sarvam publishes rupee tariffs and Rumik's row is in rupees. The record is kept in dollars, converted at `LIMITS.cost.calculator.defaultInrPerUsd`, and the admin view shows the rupee figure beside the dollar figure at that stated rate. The rate is a constant in `limits.json`, not a live exchange rate.

## Caps

| Control | Symbol | What happens |
|---|---|---|
| Per-session spend | `LIMITS.cost.maxUsdPerSession` | Before each model call the worker reserves the worst-case output cost of that call (`output_reservation`). When spent plus reserved would exceed the cap, the tutor says goodbye and the session ends with reason `cost_cap`; the record carries `capHit: true` |
| Unpriced model usage | none | A session whose model usage has no tariff ends at once with an error. A speech meter with no tariff does not end the session; it is recorded as unpriced |
| Launches per address | `LIMITS.rateLimit.sessionInitPerMinutePerIp` | A Redis limiter at session init; `429 rate_limited` |
| Lessons in progress per tenant | `LIMITS.rateLimit.maxConcurrentSessionsPerTenant` | Counted from session records at launch; `429 rate_limited`. The same cap for every tenant |

The cap is the same for every tenant and changing it is an edit to `limits.json` and an upgrade, not a setting. `tenant_cost_settings` exists in the schema with no reader or writer ([debt 56](../debt.md)). The per-minute ceiling and the strong-model share in `LIMITS.cost` are numbers with nothing behind them ([debt 25, 26](../debt.md)).

## What the learner's browser sees

The worker publishes a `SESSION_COST` envelope with the running metered spend and the cap, so the session page can show a cost indicator. The figure is the same metered one; no estimate reaches the browser.

## The session record

At close the worker posts the record to `POST /api/session/{sessionId}/end`: the end reason, the duration, the final cursor, `capHit`, the cost breakdown as one row per meter and model, the lesson's written summary, and the reply latency. Each cost row is `{ meter, provider, model, units, unitType, meteredUsd, pricingStatus, rateVersion }` plus the token split for `llm`. A row is either `priced` with a figure or `unpriced` with `meteredUsd: null`; the contract refuses any other combination.

The record is written to `sessions` and `session_cost_breakdown`. A session with no end record is in progress until `LIMITS.privacy.abandonedAfterSeconds` after it started.

## The administrator's view

`/admin/costs` is a page for a TCY administrator's token. It calls `GET /api/admin/session-costs` and shows the tenant's sessions, newest first, in pages of `LIMITS.billing.maxListRows`, and downloads a formula-safe CSV of up to `LIMITS.billing.maxExportRows` rows. The token's `org` is the only tenant it reads. A read reuses a valid token; no `jti` is consumed.

Each row:

| Column | Meaning |
|---|---|
| `sessionId`, `studentId`, `topic`, `startedAt`, `endedAt`, `durationSeconds` | The session. `studentId` is `LIMITS.privacy.erasedStudentId` after an erasure |
| `inputTokens`, `cachedInputTokens`, `outputTokens` | Summed over the `llm` rows |
| `sttSeconds`, `ttsCharacters` | The speech meters |
| `meteredUsd`, `meteredInr`, `inrPerUsd` | The session total, null while in progress or when any meter is unpriced, and its rupee twin at the stated rate |
| `pricedUsd`, `unpricedMeters` | When a meter is unpriced: the part that is priced, and which meters are missing. Never presented as the session's cost |
| `pricingStatus` | `priced`, `unpriced`, or `in_progress` |
| `capHit` | The session ended at the cap |
| `voiceLoopTurns`, `voiceLoopP50Ms`, `voiceLoopP95Ms` | How long the learner waited for the tutor to start answering, measured at the worker, against `LIMITS.slo.voiceLoopP95Ms` |

Today every session's `tts` row is unpriced, so the view shows the priced part and names the missing meter instead of a total. The total appears for every session once Rumik confirms its billing unit and `billingUnitUncertain` is cleared ([debt 47](../debt.md)).

## What is not metered

A lesson prepared by the publish job, before any learner opens it, spends on transcription, image description and compilation, and that spend is on no session and therefore on no record ([debt 37](../debt.md)). A lesson prepared by the first learner's session is metered on that session.

## Reconciliation

The export is the figure to reconcile against the three provider invoices. The reconciliation itself has not been done: it waits on the Rumik rate and on the preparation cost above, and is task W6-T07 on the [Week 6 board](../contributing/tasks/week-6/tasks.md). DeepSeek bills half its listed rate off-peak, so the `llm` figure is an upper bound.

## Diagnostics

[`cost_trace.py`](../../workers/agent/src/tutor_agent/cost_trace.py) is an opt-in, payload-free trace of every provider call and its priced usage, written as JSON lines to `LIMITS.paths.costTrace`. It is for debugging a disputed figure; the record above is authoritative.
