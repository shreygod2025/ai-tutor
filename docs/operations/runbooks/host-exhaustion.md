# The host is out of CPU, memory or disk

`tutor` is the command in [README.md](README.md).

## What learners see

| Short of | Effect |
|---|---|
| CPU | The agent worker stops taking new lessons above its load threshold: a new launch waits for a tutor that does not join. Running lessons answer more slowly; `/admin/costs` shows it as a reply time over target |
| Memory | The kernel kills a container, most often the agent worker: [worker-crash.md](worker-crash.md) |
| Disk | Postgres stops accepting writes: launches fail and session records are not saved. The object store refuses lesson files and uploads |

## Find out

```bash
docker stats --no-stream        # CPU and memory of each container
df -h /var/lib/docker           # disk left where Docker keeps its data
docker system df                # what images, containers and volumes take
tutor logs --tail 100 postgres  # "No space left on device" when the disk is full
```

## Do

CPU or memory:

- Count the lessons running: each is one job process in the agent worker. The host is sized for the pilot's concurrency in [deployment.md](../deployment.md); more lessons than that need a larger host. What one lesson costs each part is in [capacity.md](../capacity.md).
- `LIVEKIT_LOAD_THRESHOLD` and `LIVEKIT_IDLE_PROCESSES` in `tutor.env` change how much load the worker accepts and how many job processes it keeps warm. Raising the threshold admits more lessons and makes every one of them slower.

Disk:

```bash
docker image prune -f           # images left behind by earlier upgrades
docker builder prune -f         # the build cache
```

Container logs are bounded at ten files of 20 MB a service and are never the cause. If the two data volumes themselves have filled the disk, the disk is too small: take a backup ([README.md](README.md)), then grow it. Do not delete from a volume by hand.

## Afterwards

Restart whatever was killed: `tutor up -d`. Check `tutor ps`, then that a new lesson gets its tutor.
