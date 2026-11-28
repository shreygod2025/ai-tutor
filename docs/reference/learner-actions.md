# Learner actions, the praise gate and records

Everything here runs in the agent worker. The browser holds no provider key.

## Model-callable tools

A lesson session registers **no tools**: code owns progression, grading and the board ([livekit_agents.md](agent-worker.md#teaching-lessonengine)). The model voices one card at a time.

## Learner taps (`STUDENT_ACTION`, not a tool)

`make_student_action_handler` validates participant identity, topic, session, envelope size and shape before handing work to a lane (pause, resume and `leave` to the control lane, which never waits on lesson work or storage; everything else to the turn lane, [agent-worker.md](agent-worker.md#lanes-turns-and-failures)); an oversized envelope or one carrying a prototype key is dropped whole. `handle_student_action` handles `chat` (a typed line, with or without an upload), `confused` (a raised hand or a request to explain again), `pause` and `resume`, `leave` (Exit: the lesson ends as the learner's own, `student`, with nothing said), `drew`, and the `media_*` receipts for the current step's recordings: a recording that plays closes the microphone and stops the tutor; its end opens the microphone again and never grades or advances anything. A picture's `media_ready` (on the learner's screen) or `media_error` (not shown) is not lesson work: the data handler hands it to the lesson the moment it arrives, and it ends the wait of the turn whose first audio is held for that picture ([board.md](board.md#pictures)). A tap that belongs to no current step is inert.

## The praise gate

`praise.compute_praise_allowed` allows praise only when correctness is `correct`, relevance is `on_topic`, and completeness is `complete` or `partial`. The lesson's verdict is read from the model's header line and overruled by code where the answer is clear-cut (`LessonEngine.decide`); a turn that may not praise has its praise words removed sentence by sentence before they are spoken (`lesson/live.py`). `.agents/hooks/verify-praise-gate.py` fails the build when either path changes.

## Records

The session record (`POST /api/session/[id]/end`) carries the final cursor, the metered cost rows and the lesson's written summary (`SessionMemory.record`: the files the learner shared and every exchange). The checkpoint (`checkpoint.lesson_snapshot`) carries the engine's cursor and ledger, the lesson's memory, the board, the locale and the usage after every turn. Delivery of the record to TCY is [debt.md](../debt.md) item 29.

## Providers

Providers are constructed in `workers/agent/src/tutor_agent/plugins/` and handed to the session as LiveKit `STT`, `LLM` and `TTS` objects. The stack is `LIMITS.session.providers`; the environment holds only the keys (`SARVAM_API_KEY`, `DEEPSEEK_API_KEY`, `RUMIK_API_KEY`) and per-deployment model overrides.

| Role | Provider | Responsibility |
|---|---|---|
| Speech in | Sarvam Saaras (`tts_selection.live_stt`) | Streaming transcripts and speech boundaries; the batch model transcribes lesson recordings at preparation (`media_understanding.py`) |
| Model | Expert, Claude Sonnet 5.5, or Fast, DeepSeek `deepseek-flash` (`llm_selection.py`); Claude Opus 5.5 to prepare (`compiler_llm.py`, `media_understanding.py`) | The session's model voices beat cards and sees a shared photo (Expert); the preparation model compiles blueprints and describes lesson and shared images |
| Speech out | Rumik `mulberry` (`tts_selection.live_tts`) | Speech, one fixed voice description for the lesson |
| Tariffs | `rates.py` | The tariff of each provider and model, from `LIMITS.cost` |

The metered figure is the only cost that reaches `SESSION_COST`, the session record, the admin export and the cap. Usage the worker cannot price is recorded as unpriced and ends the session. Provider credentials are client-owned and stay in the worker. Do not call a provider SDK from `apps/web`.
