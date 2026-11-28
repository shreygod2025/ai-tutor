# The agent worker stops or restarts

`tutor` is the command in [README.md](README.md).

## What learners see

Every lesson running on the worker loses its tutor at once. The page stays open and the board stays as it was. When no tutor has been in the room for `LIMITS.session.tutorJoinTimeoutSeconds`, the page asks the web app for the tutor again, up to `LIMITS.session.tutorRedispatchMaxAttempts` times.

A lesson's position and memory are saved after every turn. The replacement worker loads them, welcomes the learner back and asks the pending question again. Nothing already taught is repeated, and the lesson's end time does not move. The replacement can take up to `LIMITS.materials.checkpoint.leaseSeconds` to start teaching: it waits for the dead worker's lease on the saved lesson to run out rather than failing.

New launches get no tutor until the worker has registered again.

## Find out

```bash
tutor ps agent                          # restarting, unhealthy, or exited
tutor logs --tail 300 agent             # the last lines before it stopped
docker inspect tutor-agent-1 --format '{{.State.OOMKilled}} {{.State.ExitCode}}'
```

| Sign | Cause |
|---|---|
| `OOMKilled` is `true` | The host ran out of memory: [host-exhaustion.md](host-exhaustion.md) |
| The log ends with a missing key or a refused LiveKit connection | A setting in `tutor.env` is empty or wrong |
| The worker restarts in a loop right after `registered worker` | LiveKit's key or secret differs between services: all three read the same lines of `tutor.env` |

## Do

The worker restarts by itself (`restart: unless-stopped`). If it has not come back:

```bash
tutor up -d agent
tutor logs -f agent | grep "registered worker"
```

It is ready when that line appears and `tutor ps agent` says `healthy`.

## Afterwards

A learner whose page did not get its tutor back taps **Rejoin lesson**, or reopens the lesson from the study planner while its session is still running. Check `/admin/costs`: each interrupted session still has its record once it ends.
