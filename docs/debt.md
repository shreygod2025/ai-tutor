# Structure debt

Code that deviates from [architecture.md](architecture.md). Each row names the deviation and the action that removes it. A row is deleted when its action lands. Nothing here is a feature request.

Work the list in order: the stack rows first, then removal.

## Backbone

| # | Deviation | Where | Action |
|---|---|---|---|
| 37 | A lesson prepared by the publish job, with no learner, is metered on no session: its compile, transcription and description cost is on no record | `main.prepare_lesson_job` | Store the prepare usage on the lesson row and show it in the admin cost view |
| 48 | A learner who answers every check correctly gets turns of 75 to 100 words (a reaction, then the next step), and the lab reports `learnerTurnsPerMinute` under `LIMITS.lesson.gates.minLearnerTurnsPerMinute` on such runs of `tcy-feedback` and `expert` | `lesson/prompts.py` move-on branches, `LIMITS.lesson.teach.turnBodyWordsMax` | The engine's teaching policy sizes a turn to the learner; re-run `expert` and compare the reported measure with fb83ee8's |
| 62 | Without roles from the document reader, `block_role` reads today's paragraph kinds: a block of a practice run that asks something is a question, and the plan confirms it by citing it as practice | `lesson/blueprint.py` `block_role` | The reader gives each block its role (SPEC C); delete the fallback |
| 58 | A graded answer is read by the private assessment and then expressed, one call after the other, so its voice loop is above `LIMITS.slo.voiceLoopP95Ms`. Each stage is logged per turn (`turn_metrics`: the end of turn, the assessment, the expression's first token, the first sentence, the voice's first byte and whether its socket was opened again). Measured on 32 graded turns of live runs (typed, Haiku and DeepSeek), from the end of turn to the worker's first audio: p50 3.5 s, p90 4.7 s, of which the assessment is 1.42 s at p50 (about 1 s of it fixed, whatever the reply's length), the expression's first token 0.99 s, the first sentence 0.16 s and the voice's first audio 0.73 s; the end-of-turn wait while an answer is open (`lesson.turns.answerDelaySeconds`) comes before all of it. The voice keeps its socket open for a reply: one quiet for `session.providers.speechOut.idleRefreshSeconds` is replaced in the background when the learner's turn ends or its assessment starts (`rumik_tts.refresh_if_idle`), and each sentence goes to the voice as the lesson releases it (`spoken_text.markdown_as_released`). In a live session on DeepSeek with both, every learner turn found its socket open, the voice's first byte came in 0.28–0.33 s, and graded first audio was p50 3.4 s, p95 4.2 s. Speech the tutor starts on its own (a presence line, the next beat after a long reply) can still find a socket Rumik closed | `lesson/response.py`, `livekit_session.py`, `plugins/rumik_tts.py`, `eval/tutor_lab` | Speculate the expression of the likely card while the assessment runs, kept only when the decided card is the same; slim the assessment, stream it and cache its fixed instructions; start the private reading at the final transcript; keep the socket open for the tutor's own speech too. Then measure the live room against the voice SLO |
| 65 | The first answer's turn (`place`) reads the opening answer privately before it is expressed (`LessonEngine.place_reading`, through `_assessed_lesson_response`): one serial model call more than a reply's turn, once per session. The real-path harness puts its loop at about 1.1 s more than a reply's; no live-room percentile is established for it | `lesson/engine.py` `place_reading`, `livekit_session.py` `_assessed_lesson_response` | Start the reading at the final transcript, before the end of turn, as for a graded answer (row 58), and measure the live place turn against `LIMITS.slo.voiceLoopP95Ms` |

## Dead and legacy code

| # | What | Size | Reached by | Action |
|---|---|---|---|---|
| 12 | What the slide system left behind: the optional `slideId` on `QUIZ_PROMPT` and `STUDENT_ACTION`, `LessonUnit.slide_id`, `SessionHeader`, the `overlay` prop of `Board`, and the `.rail`, `.frame`, `.stage`, `.slide*` and `.quiz-card` rules in `globals.css` | — | tests only | Delete. The CSS needs a visual check of the session page |
| 19 | In-memory redispatch registry | `lib/livekit/dispatchRegistry.ts` | a launch with no pinned lesson (local bench) | A lesson launch already uses the durable dispatch intent (`session_dispatches`); move the last launch shape to it and delete the registry |
| 51 | The repository-root `docker-compose.yml` opens with a history of the observability containers and cites the deleted blueprint | `docker-compose.yml` | development | Rewrite the header to state what the file is |
| 63 | `session_lessons.compiled_lesson` is still a column: every pin moved to `plan_id` in `migrations/0015`, and nothing writes the copy; it stays readable so the release before plans can be rolled back to | `migrations/0015_documents_and_plans.sql`, `lib/lessons/repository.ts` `SESSION_LESSON` | Once the plans release is settled, a migration drops the column and the fallback in `SESSION_LESSON` |
| 42 | The material tables (`migrations/0003`–`0006`) have no writer; `TCY_MATERIAL_CREDENTIALS` and `enums.materialServiceScope` still name the publisher credential after the material lane | `migrations/`, `lib/lessons/publisherAuth.ts`, `lib/config.ts` | A migration that drops the tables; rename the credential setting and its scope with the deployment |

## Heuristics to replace

| # | What | Where | Action |
|---|---|---|---|
| 20 | Legacy scripted decoded-speech harness seams still use word-list praise stripping; real provider and tutor-lab expression use model-labelled channels and code-owned permission | `praise.py` `strip_praise`, `lesson/turns.py` decoded-speech compatibility | Migrate the remaining scripted fixtures to labelled provider output and remove the legacy matcher |
| 22 | A normaliser accepts single-bracket note ids (`[s2b1]`) | `lesson/live.py` `_normalised` | Keep as a guard. Track how often it fires |
| 43 | A learner's request for a language is recognised by a regex of English, Hindi and Hinglish phrasings | `tutor_language.py` `response_locale` | Collect the requests it missed from live transcripts and extend it from evidence |
| 44 | Devanagari in a tutor turn is written out by a letter table with one rule for the silent vowel | `lesson/latin.py` | Keep as a guard. The log line counts how often it fires; a count that stays above zero is a prompt defect |

## Controls specified and not built

| # | Control | Symbol |
|---|---|---|
| 24 | Silence gating before STT pauses | `LIMITS.rateLimit.silenceGateSeconds` |
| 25 | Per-minute spend ceiling | `LIMITS.cost.maxCostPerMinuteUsd` |
| 26 | Strong-model share of turns | `LIMITS.cost.maxStrongModelPct` |
| 52 | An audit trail. Admin reads, erasures, lesson publication and session launches are application log lines; there is no separate append-only record | — |
| 53 | Continuous deployment. CI builds both images and validates the production Compose file; nothing deploys them. An upgrade is `git pull` and `up -d --build` on the host | `.github/workflows/ci.yml`, `docs/operations/runbooks/README.md` |
| 56 | Per-tenant cost settings. `tenant_cost_settings` has no reader or writer; every tenant has the cap in `LIMITS.cost.maxUsdPerSession` | `migrations/0001_session_records.sql` |
| 57 | A judgement log. `session_judgements` and `insertJudgement` are never called; a session's verdicts are in its written summary | `apps/web/lib/db/sessions.ts` |
| 45 | Traces and metrics. Neither service sends a span or a metric, so the collector and Langfuse in the `observability` Compose profile receive nothing | `docker-compose.yml`, `deploy/otel-collector-config.yaml` |
| 46 | Barge-in and mouth-lead have no per-session measurement. Ink lead is measured from a session's two ledgers by `scripts/ink-sync-measure.py`, after the session and by hand; only the voice loop is on the session record | `LIMITS.slo.bargeInP95Ms`, `inkAheadP95Ms`, `mouthAheadP95Ms` |
| 59 | The browser is not told a task's clock (ADR-048): no envelope carries a prepare or respond window (`TURN_STATE` carries a state and whose turn it is, never seconds; `LESSON_CURSOR.presentation` is a reading-offset span; `QUIZ_PROMPT` has no seconds field), so the learner sees no countdown: the session page shows that it is their turn (`learnerTurn`), not whether the tutor is waiting through a preparation or listening for a monologue, nor for how long. The worker's `listen_armed`, `prepare_started` and `listen_paused` log lines carry the information. Build a control envelope `TASK_CLOCK` (or a `taskClock` object on `LESSON_CURSOR`) with `taskId`, `phase` (`prepare` or `perform`), `mode` (`listenMode`), `seconds`, `startedAtUs`, `paused` and an optional `item`, through the `tutor-contract-change` skill | `lesson/live.py`, `packages/contracts` |

Build each one or delete its symbol from `limits.json`. For row 45, build it or delete the profile and its configuration.

## Open with TCY

| # | Item |
|---|---|
| 54 | Access to TCY's staging and production hosts. `deploy/production` has run on a development machine only: TLS issuance for the real name, LiveKit media over UDP from a phone network, and the runbooks are unproven on TCY's host |
| 28 | Production issuer, JWKS URL, allowed origin, the publishing credential's tenant (the token's `org`), and the host lesson files are served from. `docs/integration/integration-status.json` holds `jointProductionAccepted: false` |
| 41 | TCY's sample lesson PDFs draw "Play Audio N" as text with no link, so they publish with no recordings. `scripts/link-lesson-pdf.mjs` adds the links; TCY's authoring has to |
| 60 | A task whose stimulus is a recording (Repeat Sentence, Answer Short Question, every listening chapter; `docs/reference/task-catalogue.md` edge case 1) has nothing to play while row 41 stands: the engine presents it, the live session arms its listening only after a play that never comes (`listen_waits_media`), and the transcript the tutor holds is never heard. The fixtures under `eval/tutor_lab/fixtures/tasks/` carry media ids for these kinds so the lane is testable; a published TCY lesson does not. Link the recordings before publishing, or decide with TCY whether the tutor may voice a short script (a sentence, a question) when no recording is linked |
| 29 | The contract for delivering the session record and learning summary back to TCY: delivery, acknowledgement and return routing. No webhook is sent when a session ends; TCY's backend has no way to learn a lesson finished |
| 30 | Character artwork and lip-sync. The session shows a portrait with a state ring (ADR-020). TCY's written confirmation that the ring stands for the speaking character in acceptance check 3 is not on file; layered mouth artwork or a viseme feed from TCY would reopen the runtime choice |
| 31 | The Describe Image task in TCY's PTE bundle ships with no image |
| 55 | The retention period. `LIMITS.privacy.retentionDays` is our default; TCY's policy sets the number. The Railway demo runs no sweep: only `deploy/production` has the `retention` service |
| 47 | The rate and billing unit Rumik charges for speech. `LIMITS.cost.speechRates` marks it `billingUnitUncertain`, so every session's speech-out meter is `unpriced` and the admin view shows the priced part and the missing meter instead of a total |
| 35 | Word-error-rate figure for Hindi, Hinglish and English (ADR-012). The native-speaker sign-off is in `docs/contributing/tasks/week-1/HINDI-BAKEOFF.md`; there is no measured figure for Saaras on held-out learner audio, and `eval/fixtures/hinglish/` holds no recordings. Needs the held-out audio set from TCY and a measurement script in `eval/` |

## Pedagogy not yet in the plan

| # | What | Action |
|---|---|---|
| 33 | Nobody at TCY sees a prepared lesson before students do: publication is the approval (ADR-033) | A read-only view of a prepared lesson for the publisher |
| 34 | Twelve worker test files load livekit's native modules, which crash in an Anaconda-based Windows venv (`docs/quality/verification.md`); the other worker and lab tests run anywhere | Build `workers/agent/.venv` from a python.org CPython on Windows; until then run `npm run verify:tutor-core` with the agent `verification` image before merging a change to `livekit_session.py` |

## Stale references in code comments

About 190 comments in 48 source files cite blueprint sections (`BP2a`, `BP7`, `BP9`, `BP11`, …) and comments cite decisions that are no longer in force (`ADR-019`, `ADR-025`, `ADR-028`). The blueprint directory is deleted; the decisions in force are the table in [architecture.md](architecture.md). Rewrite each comment to state the rule it relies on, or delete it, when the file is next touched. `docker-compose.yml`, `deploy/otel-collector-config.yaml`, `migrations/0001_session_records.sql`, `apps/web/middleware.ts`, `apps/web/lib/config.ts` and `apps/web/public/workers/canvas-parser.js` carry the same citations. `publish.py` lines 22–31 say `JUDGEMENT` is not published; it is, from `livekit_session.py`. `eval/README.md` and the `eval/fixtures/*/README.md` files cite `BP7`.

## Task boards

`docs/contributing/tasks/open.md` lists every open task by what unblocks it, and `requirements.md` states each requirement's state. `allocation.md`, `design.md` and `tcy-pdf-tutor-plan.md` are the plan as written and cite the deleted blueprint; each carries a header saying so. Rewrite each to state only what is still true, or fold that into `requirements.md`, when it is next touched.
