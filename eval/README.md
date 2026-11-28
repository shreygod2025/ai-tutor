# Eval

`eval/tutor_lab` is the gate for any change to the lesson compiler, the engine or a prompt.
It runs the production code (the web ingest, `tutor_agent.lesson`, the session's own model
client) and measures one layer per command; see [tutor_lab/README.md](tutor_lab/README.md).

Use the worker's interpreter: the package imports `tutor_agent`.

```bash
workers/agent/.venv/Scripts/python.exe -m eval.tutor_lab pipeline --pdf lesson.pdf --runs 3
workers/agent/.venv/Scripts/python.exe -m pytest eval -q
```

The offline tests under `eval/` (no provider, no room) run in `npm run test` and CI. Shared
pieces for the lab tests are in `tutor_lab/tests/support.py`; `tests/test_scenarios.py` checks
that every scenario names moments, probes, tasks and items the harness can play.

`eval/load` has two runs. `node eval/load/stack.mjs` runs many real sessions at once against a
web app and Postgres on this machine, with a fake LiveKit and a scripted model, and costs
nothing. `python -m eval.load` opens many real lessons at once on a running deployment and
times the tutor against `LIMITS.slo`; every session it opens is billed. See
[load/README.md](load/README.md).

`eval/__init__.py` makes `tutor_agent` importable from a clean checkout; `tutor_lab/runtime.py`
loads `livekit.agents` with the native end-of-turn module stubbed where it cannot load.
