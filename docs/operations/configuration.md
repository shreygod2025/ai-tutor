# Configuration

Every setting the tutor reads, which service holds it, and where the value comes from. Each service has one module that reads the process environment and nothing else does: [`apps/web/lib/config.ts`](../../apps/web/lib/config.ts) and [`apps/web/lib/storage/storageConfig.ts`](../../apps/web/lib/storage/storageConfig.ts) for the web app, [`workers/agent/src/tutor_agent/config.py`](../../workers/agent/src/tutor_agent/config.py) for the agent worker. A new setting is added there, with a comment naming its consumer.

In production the settings are one file, `deploy/production/tutor.env`, copied from [`tutor.env.example`](../../deploy/production/tutor.env.example). The Compose file maps each line onto the services below and refuses to start while a required value is empty. Locally both services load the repository-root `.env`. Secrets are never logged: each service prints a startup line that says `present` or `missing` for every credential and never its value.

Numbers that are not deployment values, such as timeouts, caps and enum lists, are not settings. They live in [`limits.json`](../../packages/contracts/limits.json) and change with a commit.

## Values that must agree

| Setting | Must be the same on | Why |
|---|---|---|
| `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | web app, agent worker, LiveKit SFU (`LIVEKIT_KEYS`) | The web app mints room tokens, the worker registers, the SFU verifies both |
| `WORKER_SHARED_SECRET` | web app, agent worker, retention service | The worker and the sweep persist only through the web app's internal routes |
| `TUTOR_WEB_INTERNAL_URL` | agent worker, retention service | Where those internal routes are. On the Compose network it is `http://web:3000` |
| `LIVEKIT_AGENT_NAME` | web app, agent worker | The dispatch name. Both default to `LIMITS.livekit.agentName`; set it on both or neither |
| The tenant in `TCY_MATERIAL_CREDENTIALS` and the `org` claim of TCY's tokens | web app and TCY's backend | A lesson is published into the tenant the credential names and launched from the tenant the token names. They are one value |
| `PLATFORM_ALLOWED_ORIGIN` and the study planner's origin | web app and TCY | A launch from any other origin is refused before the handler runs |
| `PLATFORM_JWT_ISSUER`, `PLATFORM_JWT_AUDIENCE` and TCY's `iss` and `aud` | web app and TCY's backend | Verified on every token |

## The web app

Server-only. None of these reaches the browser.

| Setting | Required | Default | Meaning |
|---|---|---|---|
| `LIVEKIT_URL` | production | `ws://127.0.0.1:7880` | The SFU as the web app reaches it to create rooms and dispatch the worker. `ws://livekit:7880` on the Compose network |
| `LIVEKIT_API_KEY` | production | `devkey` | LiveKit API key. The defaults are LiveKit's published development pair, usable only against a development SFU |
| `LIVEKIT_API_SECRET` | production | `secret` | LiveKit API secret. Also signs the session cookie |
| `LIVEKIT_AGENT_NAME` | no | `LIMITS.livekit.agentName` | The worker dispatch name |
| `PLATFORM_JWT_JWKS_URL` | one of the two | unset | TCY's published key set. When set, every token is verified against it with `PLATFORM_JWT_JWKS_ALGORITHM`, and the shared secret below is ignored. The verifier is chosen here, never by the token's own `alg` header (ADR-022) |
| `PLATFORM_JWT_JWKS_ALGORITHM` | no | `RS256` | The one algorithm accepted on the JWKS branch |
| `PLATFORM_JWT_HS_SECRET` | one of the two | unset | The shared HS256 secret for the testing setup, used only when the JWKS URL is unset. Also signs the development lane's own tokens |
| `PLATFORM_JWT_ISSUER` | production | `https://tcyonline.com` | The `iss` every token must carry |
| `PLATFORM_JWT_AUDIENCE` | no | `ai-language-tutor` | The `aud` every token must carry |
| `PLATFORM_ALLOWED_ORIGIN` | production | `http://localhost:3000` | The exact origin (scheme, host, port) a browser may call the API from. `*` is refused at startup |
| `DATABASE_URL` | production | unset | Postgres. Sessions, lessons, checkpoints, cost. Without it, lesson publication and the session record are unavailable. Each web replica opens at most `LIMITS.database.poolMaxClients` connections; every query is safe behind a transaction-mode pooler such as PgBouncer ([capacity.md](capacity.md#postgres)) |
| `DATABASE_DIRECT_URL` | where `DATABASE_URL` is a pooler | unset | Postgres itself, for the migration runner (`npm run db:migrate`) alone: it holds an advisory lock for its whole run, which a transaction-mode pooler would lose. Unset, the runner uses `DATABASE_URL` |
| `REDIS_URL` | production | `redis://127.0.0.1:6379` | Token replay claims and the launch rate limit. When Redis is down, admission is refused, never skipped |
| `WORKER_SHARED_SECRET` | production | falls back to `LIVEKIT_API_SECRET` | Authenticates the worker's and the sweep's calls. Set it explicitly in production so the LiveKit secret is held by fewer parties |
| `TCY_MATERIAL_CREDENTIALS` | production | unset | A JSON array of publisher identities: `{ id, tenantId, tokenSha256, scopes }`. Only the SHA-256 digest of each publishing key is stored; the key itself stays on TCY's server. `scopes` must include `prepare` (`LIMITS.enums.materialServiceScope`) to publish |
| `LESSON_ALLOWED_HOSTS` | no | unset | Hosts a lesson PDF and its linked files may be fetched from, comma-separated, beyond `LIMITS.session.htmlIngestion.allowedHosts` |
| `TCY_DEMO_PASSWORD_SHA256` | no | unset | SHA-256 of the team-demo password. When set, every page and the development lane demand HTTP Basic authentication as user `team`. A demo boundary, not student authentication (ADR-036). Never set on TCY's host |
| `TCY_DEV_STUDENT_NAME` | no | unset | The learner's name on the local upload lane |
| `STORAGE_DRIVER` | production | `fs` | `s3` for the object store; `fs` writes under `UPLOAD_FS_ROOT` and suits one laptop only. Production and any deployment with more than one web replica use `s3` |
| `UPLOAD_FS_ROOT` | no | `apps/web/.uploads` | The `fs` driver's root. Never served directly |
| `STORAGE_ENDPOINT` | with `s3` | `http://127.0.0.1:9000` | The S3-compatible endpoint. `http://minio:9000` on the Compose network |
| `STORAGE_BUCKET` | no | `tutor-uploads` | Lesson recordings and images, and learner uploads. `docker compose up` creates it (the `storage-init` service); the web app never creates a bucket, and a PDF with a picture is refused with `storage_unavailable` while it is missing |
| `STORAGE_REGION` | no | `us-east-1` | Signed into every request, so client and server must agree |
| `STORAGE_ACCESS_KEY_ID`, `STORAGE_SECRET_ACCESS_KEY` | with `s3` | unset | The bucket credentials. In the Compose file these are the MinIO root user and password |
| `STORAGE_FORCE_PATH_STYLE` | no | `true` | Path-style bucket addressing, which MinIO needs |
| `NEXT_PUBLIC_LIVEKIT_URL` | development only | unset | The SFU address the browser dials, inlined at build time. In production the browser dials the page's own origin and the proxy forwards `/rtc`, so the production image carries none |

Keys for Sarvam, DeepSeek and Rumik have no field here on purpose. The web app makes no provider call, and `verify-forbidden.py` fails a provider SDK import under `apps/web`.

## The agent worker

| Setting | Required | Default | Meaning |
|---|---|---|---|
| `LIVEKIT_URL` | yes | none | The SFU. The worker refuses to start without it |
| `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | yes | none | Worker registration |
| `SARVAM_API_KEY` | yes | none | Speech in: the realtime recogniser during the lesson and the batch model that transcribes lesson recordings at preparation |
| `DEEPSEEK_API_KEY` | yes | none | Fast, the session's DeepSeek model (and a launch that names no model); the lesson's preparation when `PREPARE_LLM_PROVIDER` is `deepseek` |
| `ANTHROPIC_API_KEY` | yes | none | Expert, Claude Sonnet 5.5, and every lesson's preparation on Claude Opus 5.5: the compile, the document's picture descriptions and chart naming, and a picture a learner shares. The worker refuses to start without it while `PREPARE_LLM_PROVIDER` is `anthropic` |
| `ANTHROPIC_WORKSPACE_ID` | with an organisation-level key | none | The workspace every Claude request names |
| `RUMIK_API_KEY` | yes | none | Speech out |
| `TUTOR_WEB_INTERNAL_URL` | yes | none | The web app's internal routes: lesson claim and completion, checkpoints, assets, the session record |
| `WORKER_SHARED_SECRET` | yes | none | The bearer for those routes |
| `LOG_LEVEL` | no | `INFO` | The worker's log level, one of LiveKit's `TRACE`, `DEBUG`, `INFO`, `WARN`, `ERROR`, `CRITICAL` (Python's `WARNING` and `FATAL` are taken as `WARN` and `CRITICAL`; any other value stops the worker before it registers). `DEBUG` logs the brain's cards, which carry lesson text and the learner's words: never in production |
| `LIVEKIT_AGENT_NAME` | no | `LIMITS.livekit.agentName` | The dispatch name the worker registers under |
| `LIVEKIT_WORKER_PORT` or `PORT` | no | the SDK's default | The health HTTP port. The Compose health check and the local launcher probe it |
| `LIVEKIT_LOAD_THRESHOLD` | no | the SDK's default; `inf` on a loopback SFU | The CPU share above which the SFU stops dispatching lessons to this worker. See [runbooks/host-exhaustion.md](runbooks/host-exhaustion.md) |
| `LIVEKIT_IDLE_PROCESSES` | no | the SDK's default; `1` on a loopback SFU | Pre-warmed job processes. Each costs memory before a learner joins |
| `STT_GATING` | no | `LIMITS.session.providers.speechIn.gating.default` | `stream` keeps the realtime socket open while the learner's audio reaches it and meters every second of that audio; a paused, away or muted learner sends none, and after `LIMITS.session.sarvam.sttQuietCloseSeconds` the socket is closed until audio comes again. `vad` sends only speech segments to the batch model, so speech-in bills speech seconds |
| `TURN_DETECTION` | no | `auto` | How the end of the learner's turn is decided. `auto` is the lesson's own detector: it holds a turn while the recogniser still owes words it heard, or its last segment closed mid-sentence, and runs no model. `model` is LiveKit's end-of-utterance transformer. `stt` is silence alone. In every mode a pause in an open answer is held `LIMITS.lesson.turns.answerDelaySeconds` |
| `SARVAM_STT_LANGUAGE`, `SARVAM_STT_MODE`, `SARVAM_STT_STREAM_TYPE` | no | `auto`, `codemix`, `fast` | The realtime recogniser's options |
| `DEEPSEEK_MODEL` | no | `LIMITS.session.providers.llm.model` | The chat model. A model with no row in `LIMITS.cost.modelRates` cannot be priced, and the worker ends a session it cannot price |
| `DEEPSEEK_THINKING` | no | `LIMITS.session.providers.llm.thinking` | `disabled` or `enabled`. Thinking spends seconds before the first spoken token |
| `ANTHROPIC_MODEL` | no | `LIMITS.session.providers.llm.alternatives.anthropic.model` | Expert's model. It needs a row in `LIMITS.cost.modelRates` |
| `PREPARE_LLM_PROVIDER` | no | `LIMITS.session.providers.prepare.provider` (`anthropic`) | The provider that prepares every lesson, a member of `LIMITS.enums.llmProvider`. `deepseek` prepares on `DEEPSEEK_MODEL` |
| `PREPARE_LLM_MODEL` | no | `LIMITS.session.providers.prepare.model` (`claude-opus-5-5`) | The Claude model that prepares lessons. It needs a row in `LIMITS.cost.modelRates` |
| `DATABASE_URL` | no | unset | Read into the settings snapshot. The worker holds no database client and persists only through the web app |
| `TUTOR_DEV_TRACE` | development only | off | Publishes `DEV_TRACE` envelopes showing what each turn is grounded in (ADR-041). Local and team demo only |
| `TUTOR_DEV_TRANSCRIPT_DIR` | development only | off | A folder for Markdown transcripts of what was said (`transcript-<session>.md`) and the board ledger of what was drawn, refused and said with it (`board-<session>.md`, rewritten on every board event; see [quality/verification.md](../quality/verification.md#reproducing-a-board-or-speech-complaint-from-the-files)) |

The provider per role is not a setting. `LIMITS.session.providers` names the stack, the worker refuses a configuration that names a provider it has no adapter for, and only the keys come from the environment. A launch's `preferences` may pick the speaker for one session.

## Production settings file

Lines in `tutor.env` that the Compose file consumes itself rather than passing through.

| Setting | Required | Meaning |
|---|---|---|
| `TUTOR_DOMAIN` | yes | The public name. It must resolve to the host; the proxy obtains a certificate for it |
| `TUTOR_TLS` | no | Empty for an automatic certificate. `tls internal` serves a self-signed one, for a rehearsal with no public DNS |
| `TUTOR_VERSION` | no | A label for the images this host builds, such as a commit |
| `POSTGRES_PASSWORD` | yes | Folded into `DATABASE_URL` for the web app and the migration step |
| `MINIO_ROOT_USER`, `MINIO_ROOT_PASSWORD` | yes | The object store's credentials, also handed to the web app as the storage keys and to the bucket-creation step |
| `STORAGE_BUCKET` | no | The bucket the init step creates and the web app writes to |

The Compose file fixes `LIVEKIT_URL`, `REDIS_URL`, `TUTOR_WEB_INTERNAL_URL`, the storage driver and endpoint, and derives `DATABASE_URL` and `LIVEKIT_KEYS`; those lines are not in the settings file. The LiveKit SFU's own configuration is [`livekit.yaml`](../../deploy/production/livekit.yaml): signalling on its port, one TCP and one UDP media port, and the public address found by STUN unless `node_ip` is set.

## Local development

`./dev.sh` (macOS and Linux) sets the localhost endpoints in the process environment and does not rewrite `.env`: the web app on its port, LiveKit on its, Redis, Postgres on `DEV_POSTGRES_PORT`, MinIO, and `NEXT_PUBLIC_LIVEKIT_URL` pointing the browser at the local SFU. `.env` holds the provider keys and anything else; a real session needs all three provider keys, since there is no keyless mode. `LIVEKIT_WORKER_PORT` moves the worker's health port when another program holds the default. The repository-root `docker-compose.yml` is the development stack with default passwords and is never run on TCY's host.

Changing a secret on the host is in [runbooks/README.md](runbooks/README.md#change-a-secret).
