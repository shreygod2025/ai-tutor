# LiveKit stops or restarts

`tutor` is the command in [README.md](README.md).

## What learners see

LiveKit holds every room in memory. When it restarts, every running lesson disconnects: the learner's page shows "Reconnecting to your lesson…", then "You are disconnected from the lesson." with a **Rejoin lesson** button. The agent worker loses its rooms too and registers again by itself once LiveKit is back.

Nothing saved is lost. Each lesson's position and memory were saved after its last turn.

## Find out

```bash
tutor ps livekit
tutor logs --tail 200 livekit
curl -s -o /dev/null -w "%{http_code}\n" https://<TUTOR_DOMAIN>/rtc/validate   # 401 means LiveKit is answering
```

| Sign | Cause |
|---|---|
| Learners connect but hear nothing, or drop after a few seconds | Media cannot reach the host: TCP 7881 or UDP 7882 is closed, or the address LiveKit advertises is wrong (`deploy/production/livekit.yaml`, `use_external_ip`) |
| `secret is too short` in the log | `LIVEKIT_API_SECRET` is under 32 characters |
| The worker log repeats a refused connection | LiveKit is not healthy yet, or its key and secret differ from the worker's |

## Do

```bash
tutor up -d livekit
tutor logs -f agent | grep "registered worker"
```

LiveKit is stateless: starting it again is the whole repair.

## Afterwards

A learner taps **Rejoin lesson**. The web app creates the room again and asks for the tutor; the worker resumes the lesson from where it was saved. A session whose time ran out while LiveKit was down is over: its record is written with what was metered up to the last saved turn.

LiveKit and the agent worker stay on this one host (ADR-017). Moving either away adds a network hop to every interruption.
