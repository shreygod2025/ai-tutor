# AI Language Tutor — TCY Online embed

15–30 minute English tutor **inside** [TCY Online](https://www.tcyonline.com/). Not a new LMS.

Start at [`AGENTS.md`](AGENTS.md). Commands: [`CLAUDE.md`](CLAUDE.md). Architecture: [`docs/architecture.md`](docs/architecture.md).

TCY's backend registers one PDF per lesson. The tutor prepares and reviews it once, then opens a private session for each student through a single-use entry ticket. The tutor teaches the approved lesson on a continuous board while it speaks; code owns progression, grading and praise. Exact formats and integration status: [TCY handoff index](docs/integration/README.md).

## Local loop

On macOS or Linux, run the project from one terminal:

```bash
./dev.sh                 # uses the provider keys/models in .env
```

Prerequisites: Node 22 (>=22.12), npm >=10.8, Python >=3.11 (3.12 preferred), and a running
Docker daemon with Compose. The first run installs the locked npm dependencies, creates
the worker venv, downloads its models, starts LiveKit/Redis/Postgres/MinIO, applies database
migrations, and starts Next.js plus the worker. Later runs reuse the dependency/model caches.
Open http://localhost:4173 after the readiness message. The manual `npm run web` command below uses `3000`.

`Ctrl+C` stops both application processes. Docker services stay running for quick restarts;
`./dev.sh --stop` stops those four services without deleting data. `./dev.sh --setup` installs
dependencies/models without starting services. Logs and install stamps are ignored under `.dev/`.

The launcher preserves `.env` and uses localhost service URLs for the current process, including
`NEXT_PUBLIC_LIVEKIT_URL=ws://127.0.0.1:7880`. Local Postgres is published on `5433` to avoid the
usual system Postgres port; set `DEV_POSTGRES_PORT` to change it. A real session needs
`SARVAM_API_KEY` (STT), `DEEPSEEK_API_KEY` (LLM) and `RUMIK_API_KEY` (TTS) in `.env`.
Use the manual commands below for a customized stack or phone/HTTPS demo.

If another app uses the worker health port `8081`, set `LIVEKIT_WORKER_PORT=8082` in `.env`.
`TCY_DEV_STUDENT_NAME` personalizes the local demo.

`make` is absent on plain Windows. The `npm run` line does the same work — both go through [`scripts/checks.py`](scripts/checks.py), which also resolves the agent venv at `workers/agent/.venv`.

```bash
cp .env.example .env          # Windows: copy .env.example .env
make bootstrap                # or: npm run bootstrap
make hooks-install            # or: python scripts/install_hooks.py
make up                       # or: docker compose up -d
make verify                   # or: npm run verify      (five hooks)
make typecheck                # or: npm run typecheck
make web                      # or: npm run web         terminal 2
make agent                    # or: npm run agent       terminal 3
```

Configure the provider keys, then open http://localhost:3000, upload a lesson PDF (the sample in `content/tcy/pte-mock-test-1/instructions/` with its recordings) and select **Start lesson**. The registered LiveKit agent is named `tutor`. Full verification: [`docs/quality/verification.md`](docs/quality/verification.md).

The worker fails if required credentials are missing; there is no keyless mode.

## Stack

Sarvam Saaras STT, DeepSeek `deepseek-flash` and Rumik `mulberry` TTS, orchestrated by one LiveKit `AgentSession` in the agent worker. Provider and voice settings belong to the worker deployment; the browser holds no provider key. See [architecture](docs/architecture.md).

## Layout

| Path | Role |
|---|---|
| `apps/web` | Next.js 15: session UI, launch and entry, materials review, admin cost |
| `workers/agent` | LiveKit Agents worker: speech pipeline and `LessonEngine` |
| `packages/contracts` | Envelope + JWT schemas, and [`limits.json`](packages/contracts/limits.json) — the single source of truth for every number |
| `docs/` | System of record. Start at [`architecture.md`](docs/architecture.md); code that deviates from it is [`debt.md`](docs/debt.md) |
| `docs/contributing/agentic/` | How to work here: dev loop, rule taxonomy, verification, harness parity |

Every number, enum list and path template lives in `packages/contracts/limits.json`. Import it; never retype it.

Phase 1 does not include maths OCR, KaTeX, session replay, band scoring, CEFR, or languages beyond English and Hindi.
