# Sarvam, DeepSeek or Rumik is failing

`tutor` is the command in [README.md](README.md). The tutor has one provider per role and no second provider to fall back to (`LIMITS.session.providers`).

## What learners see

| Provider | Role | In a running lesson |
|---|---|---|
| DeepSeek | The tutor's words | Each request is retried. While it fails the tutor says "One moment, please. I am just thinking that over." After `LIMITS.session.llm.maxUnrecoverableErrors` failed turns the lesson ends |
| Rumik | The tutor's voice | A turn that was never heard is said again, up to `LIMITS.session.llm.lostTurnMaxRetries` times in a row. With the voice down the learner hears nothing; the board still fills |
| Sarvam | Hearing the learner | The learner's speech is not transcribed, so the tutor waits on its question; a typed message still reaches the tutor. A failure while the learner listens or types ends nothing. Once they have spoken and no words came back, `LIMITS.session.llm.maxUnrecoverableErrors` failures in a row end the lesson (`hearing_down`) with a line that tells them to rejoin. A paused, away or muted learner sends no audio, and the socket's quiet is never a failure |

A lesson that is published during an outage fails to prepare: `GET /api/lessons/{topicId}` shows `failed` and the reason. Lessons already prepared are not affected, because nothing is prepared again at launch.

## Find out

```bash
tutor logs --since 15m agent | grep -iE "llm error|tts_error|stt_error|rumik|sarvam"
```

| Log line | Meaning |
|---|---|
| `LLM error during session=… recoverable=…` | DeepSeek refused or timed out |
| `tts_error … ` or `rumik synthesis failed` | Rumik refused, timed out or cut a sentence |
| `stt_error … recoverable=False` | Sarvam's recogniser failed with the learner's words owed: it counts towards `hearing_down` |
| `stt_error … recoverable=True` | Sarvam's recogniser failed while the learner was not speaking: LiveKit opens it again, nothing counts |
| `speech-in socket closed: no audio for …` or `speech-in socket ended by the recogniser: …` | No audio reached the recogniser (paused, away, muted): not a failure; the next audio opens a new socket |
| A `401` or `403` status in any of them | The key in `tutor.env` is wrong, expired or out of credit |

Then check the provider's own status page and the account's balance.

## Do

- A wrong or expired key: correct it in `tutor.env`, then `tutor up -d agent`. This restarts the worker ([worker-crash.md](worker-crash.md)).
- The provider itself is down: there is nothing to restart. Tell TCY's support desk that lessons are affected, and watch the log for the errors to stop.

## Afterwards

Publish again each lesson that failed to prepare: sending the same PDF again puts it back in the queue. Sessions that ended early have their records in `/admin/costs`, with what was metered up to the end.
