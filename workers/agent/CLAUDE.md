# workers/agent — LiveKit Agents voice worker

One job per room. Runs the speech pipeline (Sarvam STT → DeepSeek → Rumik TTS), teaches with `LessonEngine`, owns the lesson cursor, and publishes every envelope the browser reacts to. Audio in, audio out, no video.

## Rules that bite here

- Publish order is proven by `tests/test_publish_order.py` — change it there first, or the change is not real.
- `praiseAllowed` is computed in `src/tutor_agent/praise.py`, never taken from LLM output — `.agents/hooks/verify-praise-gate.py` and `tests/test_praise.py` both enforce it.
- The lesson cursor survives barge-in; the unit never restarts.
- Code decides every transition. In a `LessonEngine` session the model holds no tools.
- Approved content first, `not_in_pack` on a miss.
- Numbers and enums come from `src/tutor_agent/limits.py`, never literals — `.agents/hooks/verify-limits.py` enforces.
- This worker has no database, Redis or storage client. It persists through the web app's authenticated internal routes.
- Prompts are built in code: `src/tutor_agent/lesson/prompts.py`. `eval/tutor_lab` gates every change to the compiler, the engine or a prompt.
- Do not extend a path listed in `docs/debt.md`.

## Depth

`docs/reference/agent-worker.md`, then `docs/product/lesson-flow.md` and `docs/reference/learner-actions.md`.
