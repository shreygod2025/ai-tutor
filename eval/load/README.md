# Load run

Two runs. [The stack run](#the-stack-run-free-local) loads a web app and Postgres on this machine with the real session code and costs nothing. [The deployment run](#the-deployment-run-billed) opens real lessons on a deployment and is billed.

## The stack run (free, local)

`eval/load/stack.mjs` runs `--sessions` real sessions (`run_livekit_agent_session`) at once against a web app running locally. The session code is the worker's own; around it are the real-path harness's fake LiveKit and scripted model (`eval/tutor_lab/realpath.py`), on the wall clock. No provider is called and no room is opened. Everything a session sends the web app is real: the lesson claim and status, the checkpoint read, claim, join, saves and lease renewals, the turn journal and the session record.

It seeds a lesson and the sessions in the web app's database, warms the web app with two short sessions, runs `python -m eval.load.stack` in the agent worker's image, samples Postgres and the web app while it runs, and writes `tmp/load/<name>/report.json`:

| Measure | From |
|---|---|
| Each request's time, by kind (`checkpoint.save`, `journal`, `record`, ...), every attempt | The sessions, around `urlopen` |
| Lesson work waiting behind earlier lesson work (`queue_wait`), and the SLO gates of `eval/tutor_lab/realpath.py` | Each session's turn metrics |
| How late the harness's own event loop ran | Each harness process |
| Connections, commits, rows written and WAL a minute | `pg_stat_activity`, `pg_stat_database` and the WAL position (the server's: quiet its other databases first) |
| The web app's CPU, event-loop use and delay, memory | `eval/load/web-probe.cjs`, loaded into `next start` |
| The containers' CPU | `docker stats` |

The web app runs from its production image, on a Docker network with Postgres and the sessions, as on a host. (Run from `next start` on the host, the sessions would reach it through Docker Desktop's path from a container to the host, which drops new connections at a few dozen a second: a fault of that path, not of the web app.)

```bash
docker build -f apps/web/Dockerfile -t tutor-web:load .
docker network create load && docker network connect load <the Postgres container>
DATABASE_URL=<throwaway database, as this machine reaches it> npm run db:migrate
docker run -d --name load-web --network load -p 3200:3000 -e WORKER_SHARED_SECRET \
  -e DATABASE_URL=<the same database, as the network reaches it> -e STORAGE_DRIVER=fs -e UPLOAD_FS_ROOT=/tmp/uploads \
  -e NODE_OPTIONS=--require=/probe/web-probe.cjs -e LOAD_WEB_PROBE=/probe-out/web-probe.jsonl \
  -v "$PWD/eval/load:/probe:ro" -v "<probe folder>:/probe-out" tutor-web:load
# With the same DATABASE_URL (this machine's) and WORKER_SHARED_SECRET set:
node eval/load/stack.mjs --sessions 60 --image <the agent image's verification target> \
  --network load --worker-base-url http://load-web:3000 --web-container load-web \
  --web-probe "<probe folder>/web-probe.jsonl" --postgres-container <the Postgres container>
```

`--turns` (default 16) is how many times each learner speaks; in every six turns it asks for the last words again right after an answer, and pauses the tutor mid-sentence and resumes once. `--ramp-seconds` spreads the sessions' starts, `--processes` sets how many harness processes share them (default one for every ten) and `--docker-context` picks Docker's context. The run writes to the database, so use a throwaway one.

It does not measure the speech pipeline (audio, voice activity, speech in and out) or LiveKit. Their cost per session is in [docs/operations/capacity.md](../../docs/operations/capacity.md).

## The deployment run (billed)

Opens many real lessons at once on a running deployment and times the tutor. Each simulated learner launches a lesson the way TCY's backend does, joins the room with audio only, waits for the tutor to hand over, says one of TCY's sample recordings, and measures how long the tutor takes to start answering.

**Every session is real.** It calls the speech and model providers and is billed like a learner's. The run refuses to start without `--confirm-spend`.

### Run it

The learners need LiveKit's client and an audio decoder, which the agent worker's image has. From the repository root:

```bash
docker run --rm -v "$PWD":/repo -w /repo -e PLATFORM_JWT_HS_SECRET tutor-agent:<version> \
  python -m eval.load --base-url https://<tutor host> --topic-id <a ready topic> --category-id <its category> \
  --org <tenant> --issuer <token issuer> --sessions 60 --minutes 5 --confirm-spend
```

Without `--confirm-spend` it prints the plan and stops.

| Option | Meaning |
|---|---|
| `--topic-id`, `--category-id` | A topic that is already published and `ready`, and the category it was published under. Preparing it is not part of the run |
| `--sessions`, `--minutes` | How many learners, and how long each stays. The default count is `LIMITS.slo.concurrentSessions` |
| `--org`, `--issuer` | The tenant and issuer the deployment expects in a token |
| `--secret-env` | The **name** of the environment variable that holds the deployment's HS256 signing secret. The secret is never an argument |
| `--launches` | For a deployment whose tokens only TCY can sign: a file with one `{"platformToken": …, "launch": …}` a line, signed by TCY just before the run. A token lives `LIMITS.jwt.maxTtlSeconds`, so this suits a short ramp |
| `--per-minute` | Launches a minute. The default stays under `LIMITS.rateLimit.sessionInitPerMinutePerIp`, so sixty learners take a little over three minutes to arrive |
| `--livekit-url` | Dial LiveKit somewhere other than where a browser would |
| `--insecure` | Accept a self-signed certificate |

### What it reports

`tmp/load/<name>/report.json`, and a summary on the terminal. Two clocks, never mixed:

| Clock | Measures | Compared with |
|---|---|---|
| The learner's | From the end of what the learner said to the first tutor audio it received. Includes the tutor deciding the learner has finished, and the network both ways | Reported; no target |
| The worker's | The voice loop on each session's record, read from the administrator's session list after the learners leave | `LIMITS.slo.voiceLoopP95Ms` |

The run fails when a launch is refused, a learner never hears the tutor, a learner's turn goes unanswered for thirty seconds, a learner is dropped before its time, a session has no record, or a session's voice loop is over the target. With `--launches` and no signing secret the session records are not read and the worker's clock is not reported.

### What it does not measure

Barge-in, the board, and whether the teaching was any good. A learner here never interrupts and has no screen. `eval/tutor_lab` measures the teaching; a phone measures the rest.
