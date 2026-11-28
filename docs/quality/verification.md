# Local verification

`make` is not present on every machine. Both columns run the same thing — the npm scripts call `scripts/checks.py`, which also resolves the project venv at `workers/agent/.venv` so `pytest` and `ruff` never depend on whichever `python` is first on `PATH`.

| make | npm | Runs |
|---|---|---|
| `make bootstrap` | `npm run bootstrap` | workspaces + editable agent install (`make` also creates the venv) |
| `make hooks-install` | — | `python scripts/install_hooks.py` |
| `make up` | — | `docker compose up -d` |
| `make verify` | `npm run verify` | the five verify hooks |
| `make verify-docs` | `npm run verify:docs` | forbidden scan over prose |
| `make typecheck` | `npm run typecheck` | `tsc` (contracts + web) + `ruff` over `workers/agent`, `eval`, `scripts` and `.agents/hooks`, with the rules in the root `ruff.toml` |
| `make test` | `npm run test` | contracts vitest + web vitest + worker pytest + tutor lab and load-run pytest (`eval/`, offline) + verify |
| `make format` / `make format-check` | `npm run format` / `npm run format:check` | Prettier over TypeScript, JSON and Markdown |
| `make web` / `make agent` | `npm run web` / `npm run agent` | dev server (terminal 2) and venv-aware worker launcher (terminal 3) |

| `make verify-tcy-handoff` | `npm run verify:tcy-handoff` | the worked examples in TCY's guide parse against the contract, and the launch digest matches |
| `make verify-openapi` | `npm run verify:openapi` | every `route.ts` under `apps/web/app/api` is an operation in `docs/integration/openapi.yaml`, and nothing is documented that is not built |

`eval/tutor_lab` is the gate for compiler, engine and prompt changes. Its offline tests run in `npm run test`; its harnesses make real model calls and are run by hand. See `eval/README.md`.

The web integration tests (`apps/web/tests/*.integration.test.ts`) need Postgres and run when `DB_INTEGRATION=1`; each file's header lists the variables it reads. CI runs every one of them against a fresh database (`npx vitest run integration` from `apps/web`).

## The five verify hooks

| Hook | Fails when |
|---|---|
| `.agents/hooks/verify-schemas.py` | An envelope `kind` drifts across TS, JSON Schema and Python |
| `.agents/hooks/verify-praise-gate.py` | `compute_praise_allowed` is removed, weakened, or fed from LLM output |
| `.agents/hooks/verify-limits.py` | A `limits.json` section is unbound on either side, or a value is retyped as a bare literal |
| `.agents/hooks/verify-forbidden.py` | A rejected orchestrator, OpenAI Realtime, a math feature, a video-publish path, or a provider SDK import inside `apps/web` |
| `.agents/hooks/verify-harness.py` | An agent harness drifting from `.agents/`: a stale `.claude/skills/` mirror, a hook with its own copy of the secret-deny pattern, or an absolute machine path in a hook config |

Detail and how to add one: `docs/contributing/agentic/verification.md`.

## The lesson-lane gates

Two gates are about one delivery, the lesson a TCY reviewer opens, rather than
about the whole repository.

| make | npm | Guards |
|---|---|---|
| `make verify-lesson-plan-lane` | `npm run verify:lesson-plan-lane` | The uploaded lesson-plan PDF: the document is identified by its bytes, nothing is written down, no question is invented |
| `make verify-lesson-journey` | `npm run verify:lesson-journey` | A **running** deployment, walked the way a reviewer will walk it |

The first two are offline and take `--live <base-url>` to add the third as a
final stage. The third is the only one that presses buttons:

```bash
npm run verify:lesson-journey                                   # localhost:3000
python scripts/verify-lesson-journey.py     --base-url https://<app>.up.railway.app     --demo-password "$TCY_DEMO_PASSWORD"                        # before sending TCY the link
```

Run it against the deployed URL **before** that URL goes to TCY. It checks the
page, the catalogue, every official material, the shared HTML lesson, two
different uploaded PDFs, a refusal message an uploader can act on, and — when
given the password — that an unauthenticated request is turned away. Each writes
a manifest under `output/verification/`.

None of the three says anything about speech, the board or teaching quality:
they stop where LiveKit takes over. The acceptance loop below is still the bar
for those.

## The task lanes

A document's tasks (ADR-048, [reference/tasks.md](../reference/tasks.md)) have two
lanes, both on the hand-built plans under `eval/tutor_lab/fixtures/tasks/` (one per
task kind, each with one teaching part before the practice, the catalogue's
instructions word for word, the media the tutor must not describe, and the keys,
transcripts and models that stay worker-side until the reveal).

| Lane | Runs | Guards |
|---|---|---|
| `eval/tutor_lab/tests/test_tasks.py` (offline, in `npm run test`) | The fixtures validate and cover every kind; the private assessment card for an attempt carries the document's key, focus, checklist and stimulus and never asks the tutor to tell the learner what a transcript cannot show; the lab's task gates count what the contract forbids on synthetic runs; the engine walked into each task: the present card holds the instruction verbatim and none of the secret, the preparation beat is silent and never re-asked, a monologue is assessed once and recorded under the task, the transcript appears only at the reveal, a worked example's model is demonstrated after the attempt, next / again / skip move within the task, a practice request lands on the first practice task | The contract's shapes, by code, with no provider |
| `python -m eval.tutor_lab lesson --blueprint eval/tutor_lab/fixtures/tasks/<kind>.json --scenario tasks/<kind>` (real model, run by hand) | The whole task with the session's model in the tutor's seat and a scripted learner performance (a sixty-word description, the passage read whole, the letters, the order, each gap spelled) | `LIMITS.lesson.gates.taskGates`: `maxTutorDescribedStimulus`, `maxPrepareNotSilent`, `maxMonologueCut`, `maxKeyShownEarly`, `maxModelSpokenEarly`, each `0`; the `task:<phase>` probe; the `graded:<verdict>` probe reports the model's verdict beside the scenario's expected one (`gradeDisagreements`) and fails nothing |

Run the second lane before merging a change to the task cards, the task beats or the
assessment card; `eval/tutor_lab/README.md` has the scenario table.

## The teaching redesign's lab gate

Whether the redesign (checks written live from compiled intents) ships is decided in the
lab, on the measures of what the owner heard in his own session (`eval/tutor_lab/
naturalness.py`) and the pass bar in `LIMITS.lesson.gates`
([evaluation.md](evaluation.md#the-teaching-redesigns-measures-and-its-pass-bar)).

| Lane | Runs | Guards |
|---|---|---|
| `eval/tutor_lab/tests/test_naturalness.py`, `test_audit.py`, `test_ab.py`, `test_scenarios.py`, `test_pipeline_score.py`, `test_lab_pictures.py` (offline, in `npm run test`) | Every measure computed on the owner's session 30b8ffda (`eval/tutor_lab/fixtures/session-30b8ffda`) with a fake judge and a fake guard, showing the echo check, the "because ___" frame and the reason invented after it, the teaching after his opening answer and the answer in three fragments; a v3 lab lesson read through the engine's checks and credits; an audit that writes and prints none of the learner's words; the A/B's plan of runs, estimate, balance floor, cap, resume and pass bar; every scenario loads; a v3 plan scored with `validate_v3`; a lab compile preparing the lesson as production does with a fake understanding: every picture described before the compile, once for all runs, an unreadable file refusing the compile and a failed description a media warning, and, where node is installed, the ingest writing each picture marked on its page as the file it is stored as | The measures' definitions, by code, with no provider |
| `python -m eval.tutor_lab.ab --round prototype --dry-run` | The A/B's every step with its estimate | Nothing is called |
| `python -m eval.tutor_lab.ab --round prototype --cap-usd <budget>` (real model, the owner's approval) | Both arms compiled and taught on Describe Image and Read Aloud, measured by one code; the owner's session replayed on arm B; the real-path scenarios; one report under `tmp/tutor-lab/ab/` | REDESIGN 6.4 gate by gate; exits non-zero unless every gate passes. It stops before a paid step under the balance floor or past the cap, and resumes where it stopped |
| `python -m eval.tutor_lab audit --session <dir>` (the judge model; the exports read-only) | The same measures over real sessions' turn journals | Reported per session and pooled; nothing the learner said is written or printed |

## The real path, offline

`eval/tutor_lab/realpath.py` runs `run_livekit_agent_session` as a lesson in a room runs
it: its `LiveLesson`, `TutorAgent.llm_node` and private assessment, task queue, checkpoint
writer, turn journal and turn metrics. LiveKit's `AgentSession`, the model and the web app
are fakes on a virtual-time event loop, slow where production is slow (`Latency`: a
checkpoint write takes 1.75 s, the 2 Nov median; the model's first token and endpointing are
set too). The voice is the session's own Rumik adapter (`rumik_tts.TTS`: its stream, pool
and socket keeper) on a fake Rumik (`RumikService`): a reply's text reaches it as it is
generated, through the session's text transforms and marker timeline, a sentence is audible
`voice_first_audio` after it is sent, opening a socket takes `voice_open`, and a socket quiet
for `voice_idle_close` is closed, so a sentence sent on it is sent again on a fresh one. As
in LiveKit, the fake session leaves the voice open when it closes; the session closes it. A
scenario may give the model a `reply` of its own, every spoken turn, to make the turns long. A
ninety-second wait reproduces in milliseconds, with no network and no provider, and the
order of events is the order the code makes.

| Lane | Runs | Guards |
|---|---|---|
| `workers/agent/tests/test_real_path.py` (the worker suite: the agent `verification` image, CI) | The harness on the real session (every turn heard, repeatable runs, the journal holding each turn whole with its answer in the same turn) with no lesson work waiting for a 1.75 s save, and the 2 Nov failures held to the SLO: a replay decided with a save in flight is heard within `LIMITS.slo.replayHeardP95Ms`, a replay the learner answered past is never said, "Hello" on an open question is answered with nothing crashing and no silent turn, a pause is processed within `LIMITS.slo.pauseAckP95Ms`. A control with 50 ms saves meets every target. The 4 Nov answer in three pieces (`say_in_pieces`: LiveKit 1.7's voice-detector ends of speech, the recogniser's segments and late finals through the agent's `stt_node`, the session's own turn detector and endpointing) is one turn, assessed whole, with feedback; with pauses longer than any hold it is three turns and still one answer; "Hello? Are you there?" still gets the presence line. At the voice timings the 4 Nov latency study measured from production's region (0.83 s first audio, 1.5 s to open a socket, closed after 25 s of quiet), every line said after a long quiet finds the voice's socket open, replaced by its keeper before Rumik closed it, with no sentence sent again and no request opening a socket (`voice_reopened=0`): the feedback to that answer, the listening line after `presenceQuietSeconds` on an open question, the reply to an answer given after 32 s more of quiet, and the tutor's next beat after a reply of about 75 s. With the keeper off each opens a socket first and is heard 1.5 s later. Two minutes after the learner leaves, no socket has been opened since the session closed (with the voice left open, the keeper goes on opening them) | Ordering and liveness under production latency; turn-taking and answer assembly; the voice's socket after a long quiet, whoever made the tutor speak |
| `python -m eval.tutor_lab realpath --scenario <name>` | A scenario from `eval/tutor_lab/scenarios/realpath/` on `eval/tutor_lab/fixtures/realpath-lesson.json`; writes `tmp/tutor-lab/realpath/<name>/result.json` | The `LIMITS.slo` turn targets below; exits non-zero on a breach |

## Turn metrics and service levels

Every learner turn the worker accepts ends in one `turn_metrics` log line
(`tutor_agent/turn_metrics.py`), measured from the brain lines the session writes; the
session's close logs `turn_metrics_summary` with its counters and percentiles. The open
turn's queue, save, decision and pause numbers also ride on each tutor row of the turn
journal (`latency_ms`). The worker
logs through LiveKit's one handler (JSON on stdout in production) at `LOG_LEVEL`, which must
be `INFO` or lower for these lines.

| Field | From | To |
|---|---|---|
| `queue_ms` | lesson work queued behind earlier work | it starts (`queue_wait`) |
| `decided_ms` | the learner's turn accepted (`learner_turn`) | the decision what to do with it (`llm` phase `expression`, `replay` or `wait`) |
| `heard_ms` | that decision | the tutor's voice audible (`speech what=state state=speaking`) |
| `pause_ack_ms` | a pause or resume arriving (`student_action_received`) | the session handling it (`student_action`) |
| `save_ms`, `saves` | a checkpoint write starting | its answer (`save`) |
| `silent` | the agent went from thinking back to listening with no speech and no deliberate wait, before the learner took the floor | |
| `superseded` | the learner took the floor (a typed line, a hand or a drawing arriving, `student_action_received`; their voice, `speech what=learner_speaking`) while the answer to their turn was being made: neither silent nor answered, whichever of the floor's return and their next turn was logged first | |

The stages of the voice loop ride on the same line, `-` where the turn had none:

| Field | From | To |
|---|---|---|
| `eot_ms`, `stt_ms` | the learner's voice stopping | the end of their turn, and the recogniser's final, as LiveKit measured them (`turn_ended`); every field below starts after this wait |
| `assess_ttft_ms`, `assess_ms` | the private assessment's request | its first token, and its last (`llm` phase `assessment`; a call cut short is left out) |
| `expr_ttft_ms` | the expression's request | its first token (`first_sentence`) |
| `released_ms` | the learner's turn accepted | its first sentence released to the voice (`first_sentence`) |
| `voice_ttfb_ms`, `voice_reopened` | that sentence's request to the voice | the voice's first byte, a socket opened on the way included; `yes` when the request had to open one (`speech what=first_byte`) |
| `first_audio_ms` | the learner's turn accepted | the tutor's voice audible (`speech what=state state=speaking`) |

`turn_metrics_summary` carries each stage's `_p50_ms` and `_p95_ms` and the first audio of
the graded turns alone (`graded_first_audio_p50_ms`, `graded_first_audio_p95_ms`). The voice's
socket is counted over the whole session, whoever made the tutor speak: `voice_reopened` is
every request, of any sentence of any turn, that had to open a socket before its sentence
could go (`speech what=request_opened`), and `voice_refreshes` and `voice_refresh_failed` the
sockets the voice's keeper replaced and failed to (`speech what=voice_refresh`).

| Service level (`LIMITS.slo`) | Measured by |
|---|---|
| `voiceLoopP95Ms` | the voice loop on the session record (`tutor_agent/latency.py`) |
| `pauseAckP95Ms` | `pause_ack_ms`; the real-path harness |
| `replayHeardP95Ms` | `heard_ms` of a replay turn; the real-path harness |
| `maxSilentTurns` per session | `silent`; the real-path harness and the lab lesson |
| `maxStaleSpoken` per session | the real-path harness: speech decided before a learner turn and heard after it |

Queue wait and save latency are measured and reported, with no target of their own: the
targets are what the learner meets.

**Where a session's waits went.** `python scripts/latency-breakdown.py worker.log`
reads the worker's log, as Railway prints it or as LiveKit's JSON handler writes it, and
prints each learner turn as the seconds from the learner's voice stopping to each stage:
the recogniser's final (`stt`), the end of the turn (`eot`), the lesson's decision (the
private assessor's reading of an answer), the speaking model's first token, the first
sentence released to the voice, the voice's first audio byte and the voice audible in the
room. The summary gives each stage's own share as p50 / p95 / max, beside the assessor's
call and LiveKit's own end-to-end figure for each reply (`turn latency e2e=`). The turns are
measured as `turn_metrics` measures them, replayed on the log's timestamps, so a session cut
off mid-lesson reads like one that closed. Startup is timed from the worker taking the job
to the lesson loaded and the session ready, and from the learner joining the room
(`speech what=learner_joined`) to the greeting audible. Without `--session` the latest
session is read; `--all` reads every one and adds a summary over them; `--json` writes the
numbers.

```bash
python scripts/latency-breakdown.py agent.log --all --json latency.json   # a Railway log
docker compose logs agent | python scripts/latency-breakdown.py --session 616c
```

---

## Acceptance loop

The session-flow criteria for the first six numbered TCY feedback items are in
[tcy-session-flow.md](tcy-session-flow.md). Deterministic tests cover accepted attempt
identity, delivered support and answer receipts, personal diagnostics, continued practice,
source headings and queued board attribution. Provider and lab expression share the
labelled speech/praise protocol; a successful scripted regression does not establish
semantic model accuracy or real audio delivery.

The current learner path is the approved PDF lesson through the real Sarvam, DeepSeek and Rumik providers. Follow [the session verification skill](../../.agents/skills/tutor-session-verify/SKILL.md) and [the TCY integration](../integration/launch-and-jwt.md). Verify each client acceptance check from `AGENTS.md`; launch success or visible captions alone do not prove speech, grounded teaching or assessment.

## Reproducing a board or speech complaint from the files

A complaint from a live session ("it wrote a heading and nothing under it", "it
highlighted the same words again", "it stopped speaking") is diagnosed from two files,
without running the lesson again.

**The turn journal.** `session_turns` holds every learner and tutor turn of the session in
full, in order (`ORDER BY turn_id, seq`): what the learner said, typed or tapped, what the
tutor generated and what of it was heard, and the beat, part, verdict, action and measured
latency of each. It is learner data, erased with the session.

**The worker log.** The `tutor-agent.brain` logger writes one `brain event=... key=value`
line per decision (`LOG_LEVEL` at least `INFO`). The board's lines are
`event=board_tool`, one per operation, each with `t=` (seconds since the board was
created), `turn=`, `beat=` (the beat kind), `segment=`, `step=` and `y=` (the document
position):

| `op=` | Fields | Refusal reasons (`written=no reason=...`) |
|---|---|---|
| `heading` | `title`, `lines`, `height` | `already on the board` |
| `write` | `role` (`note`, `own`, `question`), `text`, `col`, `beside`, `lines`, `words`, `marks`, `color` | `already on the board` |
| `diagram` | `kind`, `title`, `part`, `parts_drawn`, `parts_total`, `commands`, `asset_id` (an image) | `piece already drawn`, `restored from checkpoint` |
| `piece` | one per part drawn: `kind`, `part` (0 is the title), `parts_total`, `text`, `commands` | — |
| `mark` | `kind` (`highlight`, `circle`, `underline`), `phrase`, `on` (the line it landed on), `token`, `placed` | `no line holds it` |
| `visual` | `chars` | `markup not understood` |
| `capacity` | `reason` (`document height`, `shape count`), `what`, `height`, `shapes` | the item was not drawn |
| `clear`, `restore` | `shapes`; `commands`, `blocks` | — |

Refusals decided before the board are their own events: `board drawn=none
reason=...` (`not listed on this card`, `already revealed`), `note_refused reason=...`
(`too long`, `not latin letters`, `same as an earlier note`, `says what a lesson note
says`) and `withheld where=board` (a key or transcript before its reveal; only its id,
never its text). `draw id=...` names the token behind the lines just drawn, and
`board_said token=... text=...` is the sentence the learner heard around that token.

Caption markers also carry a unique `source_id` for their utterance and occurrence.
The queued draw retains that same identity, including when a generic marker is renamed
to a generated board id. The ledger joins speech and drawing in either arrival order;
it never borrows a sentence from an unrelated note. Session and clear/restore boundaries
isolate pending joins, so a reused marker cannot inherit stale speech attribution.

`event=speech` lines carry the voice: `what=created` (`source`, `handle`), `started`
(`seg`, `first`), then exactly one of `finished`, `interrupted`, `error`, `empty` per
segment (`chars`, `frames`, `audio_s`), plus `barge_in` (`heard`, `final`, `trigger`
`transcript` or `vad`), `false_interruption`, `provider_error` (`type`, `recoverable`),
`handle_done` (`interrupted`, `error`), `turn_end` and `session_close`. A stop is one
of three things, and the log says which: a barge-in and the transcript that took the
floor, the end of the segment, or a failure.

How a lesson ended is in its own lines: `recap_reason via=plan_end|learner_stop|offer`
(why the wrap-up came; `again=yes` when it was given again), `end_offer left=<part>
skipped=<parts> offers=go_back|another_go|ask via=<move>` (a request to go on reached
the end of the parts, and what the learner was offered instead of the wrap-up),
`recap_undone to_segment=<part> intent=<intent> via=<why the recap came> moved=<beat>`
(a request over the wrap-up moved the lesson from where the wrap-up found it, or the
turn ended on the end offer), `recap_owed after=reply heard=<yes|no>` (after a stop the
wrap-up carried on after their words), `goodbye via=stop_in_recap`, `ending_owed owed=<recap|goodbye>`
(a turn nobody heard while the lesson was ending) and `asked_after_stop token=<ask|followup>`
(the tutor reached a question marker while the lesson was ending: a measure, never acted
on; a session that ended on request should have none). "It ended after I asked for an
example" is read as: the `intent` line of that turn, then whether a `recap_reason` or an
`end_offer` followed it.

```bash
python scripts/brain-trace.py worker.log --board              # the board as the learner saw it
python scripts/brain-trace.py worker.log --speech             # every segment and its stop reason
python scripts/brain-trace.py worker.log --session 616c --board
docker compose logs agent | python scripts/brain-trace.py --speech
```

**The board ledger.** With `TUTOR_DEV_TRANSCRIPT_DIR` set (development only), the worker
writes `board-<session>.md` beside `transcript-<session>.md`: the same rendering as
`--board`, rewritten on every board event and flushed, so it is complete up to the
last thing drawn even after a crash. One line per drawn thing, top to bottom in draw
order, each with the clock, turn, beat, segment, step, the turn's accepted reading of the
learner's words (`intent=`, absent on a turn no learner words led to), `y`, the token and
the sentence it was written with; every refusal inline where the item would have
appeared; every clear and checkpoint restore. A list the voice stopped inside is a `LEFT`
line, a marker that never fired an `UNHEARD` line. A row written on a turn the learner
asked to hear again (`intent=again`) is a defect: that turn draws nothing. The summary
counts items by kind, refusals by reason, marks by kind, what was never drawn by reason,
and lists every heading with nothing drawn under it before the next heading.

```text
- [t=0.4s turn 1 teach seg=s1 step=s1 y=40] **heading** "Articles" `[[k1]]` -- said: "Let us start with articles."
- [t=1.2s turn 1 teach seg=s1 step=s1 y=108] **note** "A before a consonant sound." col 1 `[[k1]]` -- said: "Let us start with articles."
- [t=1.9s turn 1 teach seg=s1 step=s1 y=108] **REFUSED note** (already on the board) "A before a consonant sound." chars=0
```

Refused text appears only when it is already on the board; what the board never drew
is shown by its length and reason, so a task's key or a model response stays out of the
ledger (`tutor_agent/board_ledger.py`, `tutor_agent/dev_transcript.py`).

**Measuring the ink against the voice.** The worker logs `ink_heard` when a board marker's
word is heard (`at_ms`, the letter `offset`, the voice's `sentence` and the planned
`hold_ms`), `ink_run` once its ink is published (`hold_ms` from heard to the release for
its sentence, `queue_ms` from that release to the publish, `saves_queued` for the
checkpoint saves it asked for (none is waited on), `reveal_ms`
and whether it was `measured` or `estimated`, `segments`), `ink_unheard` for a marker that
never fired (`reason=cut` or `no following word`) or fired and was never drawn because the
voice stopped before its sentence (`cut before its sentence`), and `board_dropped
reason="beat changed"` for ink heard on a beat the lesson had left. The browser logs
`ink.arrive`, `ink.commit` (`startsAtMs`, `durationMs`, `waitMs` from arrival to the ink's
start, a text's `revealMs`), `ink.catch_up` (the windows of the ink the pen sped up to catch up) and
`voice.onset` / `voice.offset` from the voice meter,
which ends a stretch of voice after `LIMITS.character.returnToRestMs` of silence, less than
every sentence gap the voice keeps (`sentenceGapMs`, and each tone's in `paceByTone`), so each
sentence has its own onset. Every `t`, `startsAtMs`
and `at_ms` is wall time in epoch milliseconds. With the `[tutor]` console lines saved one
JSON object per line, `python -I scripts/ink-sync-measure.py --worker worker.log --browser
console.jsonl [--session <id>] [--json ink.json]` prints counts and p50 / p95 / max of the
worker's `hold_ms` and `queue_ms` (its delay before the browser can draw), the browser's
`waitMs` (the pen's queue), ink start minus the nearest voice onset and ink end minus the
nearest voice offset (negative: the ink led the voice), and the worker's publish to the
browser's arrival, which means something only when both run on one machine. The voice
edges are measured on the page's audio track, before the output device's own latency.

## Known local blocker: native modules crash in an Anaconda-based venv on Windows

`livekit.agents` imports the native `livekit.local_inference` extension, and the turn detector loads `onnxruntime`. In a worker venv created from Anaconda's Python on Windows, the first **segfaults** (exit 139) and the second fails with "DLL initialization routine failed":

```bash
workers/agent/.venv/Scripts/python.exe -c "import livekit.local_inference"   # -> Segmentation fault
workers/agent/.venv/Scripts/python.exe -c "import livekit.rtc"               # -> fine
```

Anaconda ships its own `msvcp140.dll` (14.27 in Anaconda's Python 3.11) beside `python.exe`, and that copy loads before the newer one in `System32`, which recent native wheels are built against. Create `workers/agent/.venv` from a python.org CPython 3.12 instead. Until then, the worker tests that load livekit (`test_cost_trace`, `test_lesson_context`, `test_lesson_upload`, `test_rumik_tts`, `test_upload_attention`, `test_voice_pauses`, `test_lesson_session`, `test_livekit_session`, `test_provider_factory`, `test_speech_markers`, `test_speech_provider_cost`, `test_tts_selection`) run only in the agent Docker `verification` image (`npm run verify:tutor-core`) or in CI. `livekit.rtc` and `livekit.api` are unaffected, so the transport and token paths work. Passing isolated mock tests on Windows does not validate the real AgentSession.

---

Pre-commit runs the secrets scan (the patterns in `.agents/hooks/secret_policy.py`), all five verify hooks, docs mode, `verify-openapi`, `ruff`, and both `tsc` passes. It does **not** run `vitest`, `pytest` or the eval harness — `npm run test` is yours to run.
