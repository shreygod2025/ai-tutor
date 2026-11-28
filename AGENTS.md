# AGENTS.md — AI Language Tutor (TCY)

Read this first. The architecture is [docs/architecture.md](docs/architecture.md). Code that deviates from it is [docs/debt.md](docs/debt.md).

**Every threshold, enum list and path template lives in `packages/contracts/limits.json`.** Import it (`LIMITS` from `@tutor/contracts`, `tutor_agent.limits` in Python). Never retype a number.

## Product

A 15–30 minute English tutor inside **TCY Online** (`tcyonline.com`). Not an LMS. Teach or solve a doubt. Phone-first. English, Hindi and Hinglish.

If it feels like a chat window, an uninterruptible video, or a tutor that praises a wrong answer, it is not built.

## Done means

The client checks these ten things. Nothing else counts, and nothing is faked to pass one.

1. Launches from the study planner with the right topic and lesson plan.
2. Teaches the lesson, writing progressively while speaking.
3. The character shows it is speaking: a blue ring runs around the portrait while the voice plays, a gold one while the tutor thinks.
4. Answers a follow-up question sensibly.
5. Can be interrupted and resumes without restarting.
6. Asks a question, judges the answer, corrects or hints or allows a retry.
7. Accepts an uploaded file and uses it.
8. Switches English to Hindi without losing the lesson.
9. Student downloads notes and summary.
10. Administrator sees and exports the session cost.

## Stack

- Transport: self-hosted **LiveKit SFU**, audio-only. No video publish.
- Worker: **LiveKit Agents** (`workers/agent`). It is the only voice orchestrator.
- STT: **Sarvam Saaras**. LLM: **DeepSeek** `deepseek-flash`. TTS: **Rumik** `mulberry`.
- App: **Next.js 15** (`apps/web`). The browser never holds a provider key.
- Data: PostgreSQL, Redis, S3-compatible storage.
- Host: TCY mints the JWT, `aud=ai-language-tutor`. Tenant is the JWT `org` claim.
- Production: Docker Compose on TCY's VM, with the SFU and the agent worker on one host.

## Invariants

1. Audio, ink and mouth share `syncEpochUs` and `audioSegmentId`.
2. Publish order: `TURN_STATE.speaking` → `AUDIO_SYNC_TAG` → `CHARACTER_CUE` → `STROKE_BATCH`.
3. Barge-in keeps the lesson cursor. The unit never restarts; only the learner's request to start again rewinds it, on a clean board.
4. Code owns progression and `praiseAllowed`, and picks the move after a verdict. The model grades, against the document's key on a private card. What the tutor says, asks and writes is the model's: no quota, threshold or regex in code shapes it.
5. The approved document is the authority. Its facts, numbers, rules, examples, questions, keys and tasks are taught as it states them, as closely as possible, and a key, a passage or an exam fact is never invented (`not_in_pack`). The tutor explains naturally from its own knowledge. A document with no teaching of its own (a question set, a poem, a story) is taught as a natural teacher would teach it, from that knowledge, never presented as the document's words. A learner's side question the document does not answer is answered from the model's own knowledge, said to be beyond today's material.
6. Answer keys, media bytes and provider keys never reach the browser over the DataChannel.

## Lesson flow

Publish → Prepare → Compile → Review → Launch → Enter → Teach → Recover → Record. Each stage and its code is in [docs/architecture.md](docs/architecture.md#lesson-flow).

## Where to go

| Task | File |
|---|---|
| System, stack, flow, decisions | `docs/architecture.md` |
| What to remove or restructure | `docs/debt.md` |
| Agent worker | `docs/reference/agent-worker.md` |
| A session, step by step | `docs/product/lesson-flow.md` |
| Model tools, learner actions, records | `docs/reference/learner-actions.md` |
| Board and three clocks | `docs/reference/board.md` |
| Auth, uploads, caps | `docs/operations/security.md` |
| TCY JWT and launch contract | `docs/integration/launch-and-jwt.md` |
| TCY lessons: publish, prepare, launch | `docs/integration/production-pipeline.md`, `docs/integration/launch-and-jwt.md` |
| Verification gates | `docs/quality/verification.md` |
| How to work here | `docs/contributing/agentic/README.md` |
| Commands | `CLAUDE.md` |

## Commands

`make bootstrap` · `make up` · `make web` · `make agent` · `make typecheck` · `make verify` · `make test`. Without `make`, use the `npm run` equivalents in `CLAUDE.md`.

## Local development

- `./dev.sh` on macOS or Linux installs missing dependencies, starts the four Docker services, migrates the database, and supervises Next.js and the agent worker.
- `./dev.sh --setup` prepares dependencies and models only. `Ctrl+C` stops the web app and worker. `./dev.sh --stop` stops the Docker services and keeps their volumes.
- Requirements: Node 22 (>=22.12), npm >=10.8, Python >=3.11 (prefer 3.12), Docker with Compose. Use `workers/agent/.venv/bin/python` for worker commands; do not install into system Python. On Windows, create the venv from a python.org CPython, not Anaconda: Anaconda's bundled `msvcp140.dll` crashes livekit's and onnxruntime's native modules (`docs/quality/verification.md`).
- The launcher is `dev.sh` plus `scripts/dev.mjs`. It sets local endpoints in the process environment and does not rewrite `.env`. Web `http://localhost:4173`; LiveKit `:7880`; worker health `:8081`; Redis `:6379`; Postgres `:5433` (`DEV_POSTGRES_PORT`); MinIO `:9000`, console `:9001`. Bare Compose uses Postgres `5432`.
- `.env`, `.env.local`, `.dev/`, dependency directories and generated logs stay untracked. Never print secret values, commit credentials, or use shell tracing around env loading. When diagnosing credentials, inspect variable names and presence only.

## Working agreements

- Keep the filename `AGENTS.md`; repository discovery depends on it.
- Inspect `git status` and the current branch before edits. Do not reset, clean, force-push or replace unrelated work.
- Read `docs/contributing/agentic/dev-loop.md` before implementation work, plus the relevant `docs/` page. Use the skills under `.agents/skills/` when their triggers apply.
- A change that alters the architecture updates `docs/architecture.md` in the same commit. State what is. Do not narrate what it replaced; git holds that.
- A change that removes a deviation deletes its row in `docs/debt.md`.
- After implementation, run `make verify`, then the relevant typechecks and tests. Use `make PYTHON=workers/agent/.venv/bin/python verify` when `python` is not on PATH. Report existing failures separately from regressions.
- Do not start paid tutor sessions, deploy or publish unless the task authorizes it.
