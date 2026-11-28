# The DataChannel protocol

Everything that is not audio travels between the worker and the browser as JSON **envelopes** on LiveKit's reliable data channel. The schemas are [`packages/contracts/src/envelopes.ts`](../../packages/contracts/src/envelopes.ts) (Zod), mirrored as JSON Schema under [`packages/contracts/schemas/`](../../packages/contracts/schemas/) and as Pydantic in [`workers/agent/src/tutor_agent/envelopes.py`](../../workers/agent/src/tutor_agent/envelopes.py). `verify-schemas.py` fails the commit when the kinds drift. A new kind is a decision recorded in [architecture.md](../architecture.md#envelopes); the `tutor-contract-change` skill walks a change through all three.

## Shape

Every envelope carries `kind`, `topic`, `sessionId` and, except captions, `syncEpochUs`. The browser drops any envelope whose `sessionId` is not the connection's, whose size is over `LIMITS.datachannel.maxEnvelopeBytes`, or that carries a prototype-polluting key; the worker also checks the sender identity and the topic. A malformed envelope is dropped, not repaired.

Time is `syncEpochUs`: Unix-epoch microseconds as a decimal string, because the value exceeds `Number.MAX_SAFE_INTEGER`. Audio, ink and mouth share it and `audioSegmentId`, which is how the browser knows when a note or a cue belongs on screen (ADR-004).

| Topic | Carries |
|---|---|
| `tutor.audio.sync.v1` | `AUDIO_SYNC_TAG` |
| `tutor.canvas.v1` | `STROKE_BATCH` |
| `tutor.character.v1` | `CHARACTER_CUE` |
| `tutor.control.v1` | Everything else from the worker, and `STUDENT_ACTION` from the browser |
| `LIMITS.datachannel.captionTopic` | `CAPTION` |

## Publish order

For every tutor utterance the worker publishes `TURN_STATE.speaking`, then `AUDIO_SYNC_TAG`, then `CHARACTER_CUE`, then `STROKE_BATCH`, then `LESSON_CURSOR`. `workers/agent/tests/test_publish_order.py` proves it. The live voice is published in windows of `LIMITS.session.streamSyncChunkMs`, each an `AUDIO_SYNC_TAG` and a `CHARACTER_CUE`; `TURN_STATE` goes out when the state changes, so `speaking` leads only the first window of a stretch of speech (`test_speech_window_state.py`). The browser releases a visual only when its audio segment has started playing and its `syncEpochUs` is later than the last barge-in; the only permitted lead is `LIMITS.canvas.skewEarlyMs` ([board.md](board.md)).

## Worker to browser

| Kind | Fields beyond the common ones | Meaning |
|---|---|---|
| `TURN_STATE` | `state` from `LIMITS.enums.turnState`: `listening`, `thinking`, `speaking`, `drawing`, `interrupted`, `judging`, `ended`; with `ended`, `reason?` from `LIMITS.enums.endReason` and `resumable?`; with `listening`, `learnerTurn?` | Who has the floor and what the tutor is doing, published when it changes. Drives the ring around the portrait and the microphone. `listening` carries `learnerTurn`, whether the tutor has handed the floor to the learner (a question of its own open for their answer, or a task listening for their attempt: `livekit_session.floor_is_learners`); it is sent with the agent's own `listening` and again once a turn's end has settled, and the mic says "Your turn" while it is true. `ended` says why the lesson ended and whether the learner can rejoin and carry on where it stopped; the browser shows a card for each reason, with Rejoin when `resumable` |
| `AUDIO_SYNC_TAG` | `audioSegmentId`, `durationUs`, `wordBoundaries?` (each `{ word, startUs, endUs }`) | One segment of tutor audio is about to play. `durationUs` of `0` marks a board-only segment. Word boundaries are optional and the voice in use returns none; captions and notes are paced by the sentence times the voice measures (ADR-049) |
| `CHARACTER_CUE` | `audioSegmentId`, `state` from `LIMITS.enums.characterState` (`idle`, `listening`, `speaking`), `visemes?` | The character's state for this segment. The viseme track is carried and ignored: the character is a portrait with a ring (ADR-020) |
| `STROKE_BATCH` | `batchId`, `audioSegmentId`, `sequence`, `commands[]` each with `op` from `LIMITS.enums.drawOp` and an optional `revealMs` | Ordered draw commands for the board. A `text` command drawn as its sentence is heard carries `revealMs`, a whole number of milliseconds: its share of the words it is written with (from its marker to the sentence's next marker, or to the sentence's end), as the voice measured them, so the pen finishes with those words; text put up whole before the words about it carries its share of `LIMITS.canvas.showRevealMs`; without it the browser estimates ([board.md](board.md)). An unknown `op` is rejected. An `image` command names an `assetId` the browser fetches same-origin; bytes never travel here (ADR-024) |
| `BARGE_IN` | `reason`: `student_speech`, `client_cancel`, `server_guardrail` | Tutor speech was cancelled. The browser drops queued visuals at or before this epoch and keeps committed ink |
| `LESSON_CURSOR` | `unitId`, `stepId`, `checkpoint` from `LIMITS.enums.checkpoint`, `readingSources?`, `presentation?`, `media?`, `lessonTitle?`, `lessonSubtitle?` | Where the lesson is. `readingSources` are the learner-safe passages for this step, `presentation` the focus within one, `media` the recordings of this step, each with an `assetId` for a play button. No answer key |
| `JUDGEMENT` | `turnId`, `stepId?`, `correctness`, `relevance`, `completeness`, `action` from `LIMITS.enums.judgementAction`, `praiseAllowed` | Code's verdict on a learner's answer, published before the feedback is spoken |
| `CAPTION` | `utteranceId`, `speaker` (`tutor`, `student`), `text`, `final`, `offset?` | The words as they become audible or are heard. An interim tutor caption carries only the words added since the last caption of its utterance the browser was sent: `text` replaces the browser's caption of that utterance from `offset`, a count of Unicode code points. Without `offset`, `text` is the whole caption: the first caption of an utterance, the first after a pause or a failed send, the learner's, and every final caption, so the browser always ends on the exact words. A partial caption never rewinds a line or revives a finalized one, and one the browser cannot place (an offset past what it holds) is dropped until the final; the tutor's captions reveal board notes as their words arrive |
| `QUIZ_PROMPT` | `quizId`, `stepId`, `prompt`, `options[]` of `{ id, text }`, `inputType?` from `LIMITS.enums.questionInputType`, `attemptId?`, `passage?`, `media?` | The active question with tappable options. Correct ids never cross the channel; the worker grades |
| `SESSION_COST` | `meteredUsd`, `meteredInr`, `capUsd`, `sttUsd`, `ttsUsd`, `llmUsd`, `sttSeconds`, `ttsCharacters`, `llmInputTokens`, `llmOutputTokens`, `pricingComplete?` | Running metered spend against the cap, computed in the worker. The browser only renders it (ADR-026) |
| `DEV_TRACE` | `sequence`, `category` from `LIMITS.enums.devTraceCategory`, `title`, `detail?`, `refs[]?` | Development-only observation log of what was extracted and what each turn is grounded in, shown in the session page's "Reasoning" panel. Off unless the worker runs with `TUTOR_DEV_TRACE`. Never carries an answer key (ADR-041) |

## Browser to worker

One kind, `STUDENT_ACTION`, with `action` from `LIMITS.enums.studentActionKind`:

| Action | Fields | Meaning |
|---|---|---|
| `quiz_answer` | `quizId`, `optionId` or `optionIds[]`, `attemptId?`, `stepId?` | A tapped answer to the active question |
| `chat` | `text?`, `assetId?` | A typed line, with or without an upload. It stops the tutor at once and is answered as a learner turn |
| `confused` | | A raised hand: explain it again |
| `pause`, `resume` | | The pause button |
| `drew` | | The learner drew on their own device; informational |
| `media_ready`, `media_play`, `media_pause`, `media_ended`, `media_error` | `assetId` | Receipts for the current step's recordings. Playing one closes the microphone and stops the tutor; its end opens the microphone and grades nothing |
| `presentation_ready`, `presentation_error` | `presentationId` | The browser has shown a reading focus, or could not |
| `leave` | | Exit: the learner is leaving for good. The lesson ends as the learner's own (`student`) with nothing more said. A browser that goes without it (a reload, a dropped network) pauses the lesson until it comes back |

An action that belongs to no current step is inert. The worker validates participant identity, topic, session, size and shape before any of it reaches the lesson.

## Where each side handles them

The worker publishes through `publish.EnvelopePublisher`, one method per kind, and receives through `make_student_action_handler`. The browser parses in a Web Worker (`LIMITS.paths.canvasParser`) and applies budgeted operations on the main thread through `ThreeClockSyncManager` (ADR-003); the session store is one Zustand store (ADR-006). The board, the character and the captions are described in [board.md](board.md); learner actions in [learner-actions.md](learner-actions.md).
