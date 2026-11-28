# Runbooks

How to run the tutor on one host with `deploy/production/docker-compose.yml`, and what to do when part of it fails. The stack and its sizing are in [deployment.md](../deployment.md).

These steps have been run on a development machine with the production Compose file. None has been run on TCY's host.

Every command below is run from the repository root on the host. `tutor` stands for:

```bash
docker compose -f deploy/production/docker-compose.yml --env-file deploy/production/tutor.env
```

| When | Read |
|---|---|
| The agent worker stops or restarts | [worker-crash.md](worker-crash.md) |
| LiveKit stops or restarts | [livekit-restart.md](livekit-restart.md) |
| Sarvam, DeepSeek or Rumik is failing | [provider-outage.md](provider-outage.md) |
| The host is out of CPU, memory or disk | [host-exhaustion.md](host-exhaustion.md) |
| An upgrade changed the lesson plan's shape, or its compiler: plan every existing lesson again | [prewarm-lessons.md](prewarm-lessons.md) |
| Deploying, or rolling back, a release that changes the lesson plan's shape | [release-lesson-plans.md](release-lesson-plans.md) |
| The demo catalogue changed, or a new deployment: prepare the home page's demo lessons ahead | [deploy/railway/README.md](../../../deploy/railway/README.md#demo-lessons) |

## First install

1. Point the tutor's DNS name at the host. Open inbound TCP 80 and 443, TCP 7881 and UDP 7882.
2. Copy `deploy/production/tutor.env.example` to `deploy/production/tutor.env` and fill every value. The comments in the file say where each comes from.
3. Start the stack:

   ```bash
   tutor up -d --build
   ```

   The first start builds two images, applies the database schema, creates the storage bucket and obtains a TLS certificate.
4. Check it, in this order:

   ```bash
   tutor ps -a                               # every service "healthy" or "up"; migrate and storage-init "exited (0)"
   curl -s https://<TUTOR_DOMAIN>/api/healthz   # {"ok":true,"service":"web"}
   tutor logs agent | grep "registered worker"  # the worker is known to LiveKit
   ```

5. Publish one lesson and open it from the study planner ([production-pipeline.md](../../integration/production-pipeline.md)). A healthy stack does not prove speech: only a lesson on a phone does.

## Everyday commands

```bash
tutor ps                       # state of every service
tutor logs -f --tail 200 agent # the tutor: turns, latency, provider errors
tutor logs -f --tail 200 web   # launches, lesson publication, session records
tutor restart agent            # restart one service
```

Each service keeps at most ten log files of 20 MB.

## Upgrade

```bash
git pull
tutor up -d --build
```

The schema is migrated before the new web app starts, one migration per transaction. Each waits at most `LIMITS.database.migrationLockTimeoutSeconds` for a lock a live transaction holds; one that would wait longer is not applied at all, `migrate` exits with `Not applied <file>: ... run the migrations again`, and the new web app does not start. Run `tutor up -d` again. Restarting the agent worker interrupts the lessons running on it; each resumes as in [worker-crash.md](worker-crash.md). Upgrade when few lessons are running. An upgrade that changes `LIMITS.lesson.blueprintSchemaVersion` is followed at once by the pre-warm ([prewarm-lessons.md](prewarm-lessons.md)).

## Roll back

Check out the previous commit and run `tutor up -d --build` again. Migrations only add to the schema, so the previous web app and worker run against the newer schema. A migration is never reversed by hand.

## Back up and restore

The data is two volumes: Postgres (lessons, sessions, costs) and the object store (lesson recordings and images, learner uploads).

```bash
tutor exec -T postgres pg_dump -U tutor -Fc tutor > tutor-$(date +%F).dump
docker run --rm -v tutor_minio_data:/data:ro -v "$PWD":/backup alpine tar czf /backup/tutor-files-$(date +%F).tgz -C /data .
```

Restore into an empty stack, before starting the web app:

```bash
tutor up -d postgres minio
tutor exec -T postgres pg_restore -U tutor -d tutor --clean --if-exists < tutor-<date>.dump
docker run --rm -v tutor_minio_data:/data -v "$PWD":/backup alpine tar xzf /backup/tutor-files-<date>.tgz -C /data
tutor up -d
```

Where the backups go and how long they are kept is TCY's decision.

## Erase a learner's data

TCY's backend does this through the API ([tcy_integration.md](../../integration/launch-and-jwt.md#erasing-a-learners-data)); nothing is done on the host. Sessions older than `LIMITS.privacy.retentionDays` are erased by the `retention` service once a day:

```bash
tutor logs --tail 20 retention   # "retention sweep: N sessions erased", one line a day
```

A backup taken before an erasure still holds what was erased. Restoring it brings that data back, so an erasure made since the backup is made again after a restore.

## Change a secret

Edit `deploy/production/tutor.env`, then `tutor up -d`. Compose restarts only the services whose settings changed.

- `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` and `WORKER_SHARED_SECRET` are each held by more than one service; one edit changes all of them together.
- A provider key is held by the agent worker only.
- Changing `POSTGRES_PASSWORD` in the file does not change the password inside an existing database. Change it in Postgres first (`ALTER ROLE tutor PASSWORD ...`), then in the file.
