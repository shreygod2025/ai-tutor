# Capacity

What one deployment holds at `LIMITS.slo.concurrentSessions` lessons at once, and what each part costs one lesson. Every figure says how it is known: **measured**, with what measured it, or **estimated**, with what it rests on. The load figures come from the stack run ([eval/load/README.md](../../eval/load/README.md#the-stack-run-free-local)); run it again after a change to what a session sends the web app or how the web app stores it.

## At the SLO

| Part | One lesson | `LIMITS.slo.concurrentSessions` lessons | What it meets | How known |
|---|---|---|---|---|
| Requests to the web app | 25 a minute | 1,503 a minute, 25 a second (31 in the busiest second); a save p50 10 ms, p95 20 ms, p99 41 ms | One replica, 20% of one core at p95 | **Measured** ([the load run](#the-load-run)) |
| Postgres connections | | One or two running a query; 8 during a half-second stall | `LIMITS.database.poolMaxClients` a replica; `max_connections` | **Measured** |
| Postgres writes | 24 commits a minute | 1,422 commits and 5.2 MB of WAL a minute | | **Measured** |
| Postgres storage | About 95 KB kept until erasure, up to 72 KB of receipts kept a day | | | **Measured** sizes, the journal's **estimated** |
| Agent worker CPU | 10% to 15% of a core | 6 to 9 cores: 9 to 13 vCPUs at LiveKit's load threshold | A replica's CPUs × 0.7 | Parts **measured**, the whole **estimated** |
| Agent worker memory | A job process: 8.5 MB of its own idle, 138 MB 20 s into a lesson; 150 to 250 MB for a whole lesson | 1.5 GB for the worker, then 9 to 15 GB for the lessons | A replica's memory | Idle and starting **measured**, a whole lesson **estimated** |
| LiveKit | One room, two participants, about 0.1 Mbit/s each way | About 6 Mbit/s each way | `LIMITS.livekit.maxParticipants` a room; on Railway, its TCP proxy | **Estimated** |

At the SLO the web app and Postgres are far from their limits on one replica each. The agent worker is the part to size: by the estimate, more CPU than the 8-vCPU host [deployment.md](deployment.md) names as the minimum.

## The load run

**Measured** on 3 Nov 2026 with the stack run (`node eval/load/stack.mjs`), on a laptop (Intel i5-11400H) whose Docker VM (4 vCPUs, 8 GB) held all three parts: Postgres 18.6 with its default settings, the web app's production image (`apps/web/Dockerfile`, one `next start`) and the sessions, on one Docker network. Each lesson is the worker's own session code with a fake LiveKit and a scripted model; the learner speaks 16 times over about five minutes, asks for the last words again twice and pauses the tutor twice, and the streaming speech-to-text reports usage every 0.75 s as it did live. The lessons start over 60 s and all run at once for about four minutes.

| Lessons at once | 10 | 30 | 60 | 120 |
|---|---|---|---|---|
| Lessons completed | 10 of 10 | 30 of 30 | 60 of 60 | 120 of 120 |
| All at once for | 236 s | 231 s | 231 s | 242 s |
| Requests a minute, all at once (peak a second) | 251 (9) | 753 (17) | 1503 (31) | 3009 (80) |
| Checkpoint save, ms: p50 / p95 / p99 / max | 10 / 17 / 48 / 142 | 10 / 18 / 36 / 923 | 10 / 20 / 41 / 576 | 11 / 31 / 95 / 245 |
| Saves | 850 | 2550 | 5100 | 10200 |
| Journal post, ms: p50 / p95 / p99 / max | 9 / 12 / 56 / 133 | 8 / 14 / 34 / 853 | 8 / 14 / 37 / 522 | 8 / 20 / 78 / 235 |
| Session record, ms: p50 / max | 9 / 13 | 10 / 38 | 9 / 42 | 8 / 24 |
| Lesson claim, ms: p50 / max | 11 / 20 | 11 / 24 | 11 / 75 | 16 / 984 |
| Checkpoint claim, ms: p50 / max | 10 / 17 | 11 / 31 | 12 / 44 | 18 / 864 |
| Failed requests | 0 | 0 | 0 | 0 |
| Lesson work waiting behind lesson work | never | never | never | never |
| Replays heard after the decision, ms: max (count) | 352 (20) | 353 (60) | 354 (120) | 355 (240) |
| Pauses handled after arriving, ms: max (count) | 1 (20) | 1 (60) | 1 (120) | 4 (240) |
| Lessons failing an SLO gate | 0 | 0 | 0 | 0 |
| Web app CPU, % of one core: p50 / p95 / max | 2.2 / 5.7 / 15.2 | 5.2 / 13.4 / 22.8 | 9.6 / 19.8 / 27.1 | 18.7 / 34.6 / 58.2 |
| Web app event loop busy, max | 10% | 90% | 20% | 80% |
| Web app event loop, longest delay | 22 ms | 30 ms | 19 ms | 69 ms |
| Web app memory, max | 269 MB | 276 MB | 277 MB | 323 MB |
| Postgres connections open, max (pool's `poolMaxClients`) | 3 | 10 | 10 | 10 |
| Postgres connections running a query, max of each second | 1 | 2 | 8 | 9 |
| Postgres commits a minute | 298 | 749 | 1422 | 2772 |
| Rows inserted / updated / deleted a minute | 522 / 174 / 291 | 1537 / 486 / 854 | 3056 / 956 / 1696 | 6098 / 1892 / 3382 |
| WAL a minute (the server's) | 1.03 MB | 2.66 MB | 5.23 MB | 9.63 MB |
| Postgres container CPU, % of one core: p95 / max | 1.6 / 8.6 | 3.1 / 8.5 | 5.5 / 70 | 13.4 / 92.9 |
| Lock waits | 0 | 0 | 0 | 0 |
| Harness event loop late, ms: p99 / max | 2.2 / 240 | 2.2 / 318 | 2.1 / 438 | 2.8 / 2133 |

The save and journal maxima at 30 and 60 lessons are one stall each, explained under [Connections and the pool](#connections-and-the-pool); without it, the slowest save at 30 lessons took 87 ms. The harness's own event loop was late by more than 50 ms only while each of its processes started its first lesson: at most 0.44 s up to 60 lessons, and 0.65 to 2.1 s at 120, when twelve processes started at once on the four CPUs that also ran the web app and Postgres. The claims' maxima at 120 lessons are those starts: the 32 requests over 200 ms in the first 18 s were all lesson claims, checkpoint claims and reads and a status; after them the slowest request took 245 ms. Lesson work never waited behind earlier lesson work at any load: the queue a lesson's turns run on depends on the lesson, not on how many run.

## The web app

A lesson sends the web app, **measured** in the load run (the same at every N): 17.7 checkpoint saves and 7.1 turn-journal posts a minute while it runs, and once each the lesson claim, the lesson status, the checkpoint read, claim and join, and the session record. The saves are the background writer's, at most one each `LIMITS.materials.checkpoint.minIntervalSeconds` while the streaming speech-to-text's usage keeps the lesson changing, and the turn boundaries' (about two a learner turn). A save carries the whole checkpoint, 8.6 KB of JSON at the median and 13 KB at most in the run (production's checkpoints: 10 KB on average, at most 47 KB). So `LIMITS.slo.concurrentSessions` lessons send about 1,500 requests a minute, 25 a second, which one replica served at 20% of one core at p95.

The worker opens a new connection for every request (Python's `urllib`, no keep-alive). Where `TUTOR_WEB_INTERNAL_URL` is the web app's public HTTPS address, every request also pays a TLS handshake through the host's edge; Railway's private network address avoids both the handshake and the edge, once the web app listens on its private (IPv6) interface.

The first request to each route after the web app starts loads that route's code and holds its event loop, 0.1 to 0.6 s in the production image. A deploy during lessons pays it once per route.

## Postgres

### Connections and the pool

Each web replica opens at most `LIMITS.database.poolMaxClients` connections ([`apps/web/lib/db/client.ts`](../../apps/web/lib/db/client.ts)), as it needs them, and closes one left idle (`IDLE_TIMEOUT_MS` there). A checkpoint save holds its connection for one transaction of four round trips; a journal append and the session record's statements hold one for a statement or a short transaction.

**Measured** in the load run: at `LIMITS.slo.concurrentSessions` lessons, 25 requests a second kept one or two queries running in a typical second. The pool fills when Postgres stalls. At 60 lessons a checkpoint's start (Postgres's own, every five minutes) held writes for about 0.6 s: 19 requests took 0.18 to 0.58 s, 8 queries were running in the second it cleared, and the pool had opened all `LIMITS.database.poolMaxClients`. At 30 lessons a 0.9 s stall did the same; it coincided with the measurer opening a session into the Postgres container. A request that finds every connection busy waits for one, at most the pool's connection timeout (`CONNECT_TIMEOUT_MS`), and the worker retries what fails. So one replica holds the SLO with its pool, and more lessons per replica make a stall's queue longer, not the steady state slower.

What bounds the replica count is Postgres's own limit: replicas × `LIMITS.database.poolMaxClients`, plus the migration runner's one connection at a deploy and an operator's `psql`, must stay under the server's `max_connections`. Railway's Postgres service runs the stock image, whose `max_connections` is 100 with 3 kept for superusers (`SHOW max_connections` on the database confirms the running value): room for eight web replicas. Past that, a transaction-mode pooler in front of Postgres lifts the ceiling ([PgBouncer](#pgbouncer)).

### PgBouncer

Every query the web app sends is safe behind PgBouncer in transaction mode. Each is one statement on a pooled client or a `BEGIN … COMMIT` on one client (`withTransaction`), and none leaves state on its server connection: no `SET` outside a transaction (the one setting, the migration runner's `lock_timeout`, is `set_config(…, true)` inside its transaction), no advisory lock, no `LISTEN`, no temporary table, no cursor held across statements, and no named prepared statement (`pg` sends every query as an unnamed statement, parsed, bound and executed before its `Sync`). The rule is in [`apps/web/lib/db/client.ts`](../../apps/web/lib/db/client.ts).

The migration runner (`scripts/migrate.mjs`, the web service's pre-deploy `npm run db:migrate`) is the one session-level client: it holds `pg_advisory_lock` across every file it applies, so it needs one server connection for its whole run. It connects with `DATABASE_DIRECT_URL` when that is set and `DATABASE_URL` otherwise. On Railway today there is no pooler: `DATABASE_URL` is Postgres itself, and so is the runner's connection. A deployment that puts PgBouncer in front of the web app sets `DATABASE_DIRECT_URL` on the web service to Postgres itself, or the runner's lock stays held on a pooled server connection after it exits and the next deploy's migration waits for it.

### Write volume

**Measured** in the load run, at `LIMITS.slo.concurrentSessions` lessons: 1,422 commits a minute; 3,056 rows inserted (a receipt per save, the journal's rows), 956 updated (the checkpoint row per save) and 1,696 deleted (the receipts each save prunes) a minute; 5.2 MB of WAL a minute. The WAL figure is the server's, which also held other databases; they committed 39 times a minute against this one's 1,422. Every figure scales with the lessons: at 10 lessons 298 commits and 1.0 MB of WAL a minute, at 30, 749 and 2.7 MB.

Each save rewrites its lesson's checkpoint row, and autovacuum keeps up with the dead rows that leaves: in the run it vacuumed `session_checkpoints` every minute and held its dead rows to about a hundred.

### Storage

What one lesson leaves in Postgres, **measured** in the 3 Nov production dump (159 sessions) unless the row says otherwise. Stored sizes are after Postgres's own compression.

| What | Size a lesson | Kept |
|---|---|---|
| The plan the session is pinned to | A reference (`session_lessons.plan_id`, 16 bytes). The plan is one `lesson_plans` row per prepared plan, shared by every session taught it: 21 KB stored (its text is 50 KB) | The pin with the learner's data; the plan always, since it is never changed |
| The checkpoint (`session_checkpoints.checkpoint`) | 4.4 KB, at most 19.5 KB (as text 10 KB, at most 47 KB) | The same |
| The launch (`session_context.handoff`) | 6.7 KB | The same |
| The written summary (`sessions.summary`) | 2.1 KB | The same |
| The turn journal (`session_turns`) | About 33 rows a five-minute stack-run lesson, 320 bytes a row with its scripted words; a lesson of real words, **estimated**, 60 KB for 20 minutes (100 rows of about 600 bytes) | The same |
| Checkpoint receipts (`session_checkpoint_operations`) | 359 bytes each, 120 a lesson on average and at most `LIMITS.materials.checkpoint.maxIdempotencyEntries` (72 KB) | `LIMITS.materials.checkpoint.idempotencyRetentionSeconds` |
| The session record and its cost rows (`sessions`, `session_cost_breakdown`) | About 1 KB, 2.9 cost rows | Always: erasure keeps them |

So every 1,000 lessons keep about 74 MB (**estimated**: the 95 MB a release that copied the 21 KB plan into each session kept, less that copy; chiefly the journal) until the retention sweep erases them, and add up to 72 MB of receipts that the sweep removes a day later. Lessons themselves (`lessons`: 17 rows, 464 KB in production) grow with TCY's publications, not with sessions.

### Indexes

**Measured** with `EXPLAIN (ANALYZE, BUFFERS)` on Postgres 18.6 with its default settings, warm, on a year of synthetic sessions shaped on the 3 Nov production dump's sizes: 366,000 sessions over 366 days (an estimated 1,000 a day), every child row a session has, 6 million checkpoint receipts (200 for each session of the newest 30 days) and 3 million journal rows (100 for each of the same sessions).

The lesson claim's two rows were measured on the plans the web keeps since migration `0015` (a session pins a `lesson_plans` row by reference), on 366,000 session pins over 300 topics, each topic's version with a plan of the earlier shape and one of the shape taught, 50 KB of text each.

| Query (code) | Runs | Before | After |
|---|---|---|---|
| The session's pin and its plan's shape (`claimLesson`) | Every lesson claim | `session_lessons_lesson`, then the text of each of the version's 1,219 pins compared (`session_id::text`), 2.7 ms | Primary key (the owner compared as a uuid), 0.08 ms |
| Pin the plan (`pinPlan`) | A session's first claim, and its move off a plan of an earlier shape | The same, 3.1 ms | Primary key, 0.17 ms |
| Lessons in progress for the tenant (`countRunningSessions`) | Every launch | Parallel seq scan of `sessions` (a volatile cutoff), 87.1 ms | `idx_sessions_tenant_date` range, 0.04 ms |
| Sessions due for erasure when fewer than a batch are (`sweepExpired`) | Every sweep's last call | All of `idx_sessions_unerased`, 18,434 blocks, 506 ms | Index range, 5 blocks, 0.04 ms |
| Receipts due when none are (`sweepReceipts`) | Every sweep call once the backlog is gone | Seq scan, 274,492 blocks, 363 ms | `idx_checkpoint_operations_created`, 4 blocks, 2.3 ms |

The rest already read by index and are unchanged: a claim's plans of the version (`lesson_plans_version`, 0.3 ms) and the plan itself (its primary key, 0.02 ms), a topic's current plan with its version and document (0.6 ms; `topic_current` is small enough to scan, and its key is used once it is not), a launch's version still preparing (`lessons_latest`, 0.05 ms), a checkpoint save's lock (0.2 ms) and write with its receipt and prune (2.5 ms), a claim with the learner's previous opening (5.3 ms), a join, a turn-journal append (3.6 ms), the session record, the admin cost list's first page and a page 20,000 sessions deep (2.8 ms each), and every statement of an erasure. `session_entry_tickets` and `session_materials` have no writer and hold four rows each in production, so the erasure's scans of them cost nothing and they have no index.

The receipts index costs the save nothing measurable: `pgbench` of the save's two statements over 60 hot sessions, 8 clients, ran 624 to 729 transactions a second before it and 610 to 716 after. The migration `0017_scale_indexes.sql` builds the receipts index and `idx_session_lessons_unpinned`, holding writes to each table while it builds: 9 s for both on this data, milliseconds at production's size. `0018_drop_unpinned_index.sql` drops the second: it served a claim that copied the plan into each session, and with plans pinned by reference every session's copy is null, so it would cover the whole table and no query reads it.

## The agent worker

LiveKit Agents (1.7.1 in the image) runs each lesson in its own job process. With no override (`LIVEKIT_LOAD_THRESHOLD`, `LIVEKIT_IDLE_PROCESSES`) a production worker keeps 4 job processes warm, stops taking new lessons once its CPU use passes 0.7 of the CPUs it has, warns when a job passes 1,000 MB and sets no memory limit. The SFU then offers the lesson to another worker; with none, the launch waits for a tutor that does not join.

**Measured**, the production image (`tutor-agent`, built from `workers/agent/Dockerfile`) registered with a local LiveKit and idle, in a 4-CPU container. Proportional set size shares a page among the processes that map it, so the processes add up to the container's own count:

| Process | Resident | Proportional | Private |
|---|---|---|---|
| The worker | 183 MB | 158 MB | 142 MB |
| The fork server the job processes start from | 428 MB | 110 MB | 33 MB |
| The inference process (models every job shares) | 1,096 MB | 853 MB | 803 MB |
| Each idle job process (4) | 368 MB | 71 MB | 8.5 MB |
| The container | 1.48 GiB | | |

A lesson's job process grows from there with what it touches: the lesson, the speech pipeline's buffers and every Python object whose reference count it writes (copy-on-write). **Measured**, the same worker given one real lesson (the stack run's lesson, through the web app's real routes) with a learner in the room sending audio: the job loaded the lesson, claimed its checkpoint and started its speech pipeline, and reached 138 MB of its own (193 MB proportional) in the 20 s before its fake provider keys ended it. A lesson that speaks, listens and generates for 20 minutes holds more than that; **estimated**, 150 to 250 MB. The session code's own state is small: about 1.5 MB a lesson in the stack run (a harness process, 158 MB with 2 lessons and 170 MB with 10).

CPU a lesson needs, by part:

| Part | One core's share per lesson | How known |
|---|---|---|
| Voice activity (Silero) over the learner's 48 kHz audio, resampled as a job does | 4.1% | **Measured**: 104 s of TCY's recordings through the worker's own `load_vad()`, 4.25 CPU-seconds, one CPU |
| Opus: the learner's audio decoded, the tutor's encoded, 20 ms frames at 32 kbit/s | 1.2% (encode 1.1%, decode 0.2%) | **Measured** with PyAV's libopus standing in for the one in LiveKit's SDK: 148 s of audio |
| The session code: the engine, the board, cards, checkpoints, the journal | 0.3% | **Measured** in the stack run: 0.19 CPU-seconds a session-minute, fake LiveKit included |
| WebRTC transport, the streams to the speech providers, the end-of-turn model, LiveKit's audio plumbing in Python | | **Not measured** |
| A lesson in all | 10% to 15% | **Estimated**: the measured 5.6% and the unmeasured parts, which handle the same 100 audio frames a second in each direction |

So one replica holds, **estimated**, 0.7 × its CPUs ÷ 0.10 to 0.15 lessons by CPU: 18 to 28 on 4 vCPUs, 37 to 56 on 8, and `LIMITS.slo.concurrentSessions` needs 9 to 13 vCPUs of worker in all. By memory it holds about (its memory − 1.5 GB) ÷ a lesson's job process: at the estimated 150 to 250 MB, 26 to 43 lessons in 8 GB. Both are the first numbers to replace with a measured lesson on the production host: `docker stats` (or the host's metrics) with a known number of lessons running, and the worker's own load, which it reports to LiveKit.

## LiveKit

A lesson is one room (`LIMITS.livekit.roomNameTemplate`, at most `LIMITS.livekit.maxParticipants` in it) with two participants, the learner and the tutor, each publishing one audio track the other subscribes to, and the DataChannel envelopes. `LIMITS.slo.concurrentSessions` lessons are as many rooms, twice as many participants and as many audio subscriptions as participants. No video is published (ADR-001).

| | Per lesson | At the SLO | How known |
|---|---|---|---|
| Audio through the SFU | Two Opus streams of about 32 kbit/s, about 0.1 Mbit/s each way with packet overhead | About 6 Mbit/s each way | **Estimated** from the codec's rate |
| SFU CPU | Forwarding two audio tracks; no transcoding | A small share of one core | **Estimated**: an SFU forwards packets, it does not decode them |

Neither SFU configuration sets LiveKit's `limit` block, so no per-node cap on tracks or bandwidth applies; `LIMITS.livekit.maxParticipants` is the only per-room cap. The production Compose file runs one SFU on the worker's host (ADR-017). On Railway LiveKit is one replica with no Redis, so every room is on that one node, and its media is TCP only, through Railway's public TCP proxy (`deploy/railway/livekit-entrypoint.py` sets `force_tcp` and the proxy's address as the node's): the learner's media and the tutor's both cross that proxy, and `socat` forwards each connection when the proxy's port differs from the container's. The proxy's throughput and connection limits are Railway's and are **not measured**; a lesson run at the SLO on Railway is the measure.

## What breaks first

Nothing failed at twice the SLO. At 120 lessons on the one laptop VM every lesson completed, no request failed, every SLO gate held and no lesson's work waited behind another's.

What reaches its limit first, in order:

1. **The agent worker's CPU** (**estimated**). At LiveKit's default threshold a worker stops taking lessons at 0.7 of its CPUs: by the per-lesson estimate, 18 to 28 lessons on 4 vCPUs. A lesson past it gets no tutor. It is the first number to measure on the production host.
2. **The web replica's pool** (**measured**). From 30 lessons a Postgres stall opens all `LIMITS.database.poolMaxClients` connections, and at 120 lessons 9 ran at once. Past it requests wait for a connection, up to the pool's connection timeout, and the worker retries what fails. A second replica, or a pooler, adds connections; `max_connections` caps the replicas.
3. **The web app's one Node thread** (**measured** to 120, **extrapolated** past it). Its CPU at p95 grew with the lessons, 6% of one core at 10, 20% at 60, 35% at 120: about one core near 340 lessons on this machine. A second replica halves it.
4. **Postgres** (**measured**). At 120 lessons its p95 CPU was 13% of one core. The one stall the measurer did not cause came as a Postgres checkpoint started, half a second on this machine's virtual disk.

The harness itself was the busiest part of the laptop at 120 lessons; a run past that needs a second machine for the sessions.
