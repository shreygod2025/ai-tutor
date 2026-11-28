# Verification

Every check that exists, what it catches, and where it is wired.

## The checks

| Check | Catches | Run |
|---|---|---|
| [`verify-schemas.py`](../../../.agents/hooks/verify-schemas.py) | Envelope kind drift across TS, JSON Schema, and Python; a missing schema file; a `kind` const mismatch; a TS union that is not discriminated on `kind` | `python .agents/hooks/verify-schemas.py` |
| [`verify-praise-gate.py`](../../../.agents/hooks/verify-praise-gate.py) | `compute_praise_allowed` or `strip_praise` removed; the gate no longer requiring correctness and relevance; `praiseAllowed` assigned from LLM output | `python .agents/hooks/verify-praise-gate.py` |
| [`verify-limits.py`](../../../.agents/hooks/verify-limits.py) | A section of `limits.json` not bound in `limits.ts` / `limits.py`; a distinctive value retyped as a bare literal; an enum that disagrees with its Zod or Python counterpart | `python .agents/hooks/verify-limits.py` |
| [`verify-forbidden.py`](../../../.agents/hooks/verify-forbidden.py) **code mode** | Pipecat / Vapi / Retell, OpenAI Realtime, KaTeX or math shapes, any LiveKit video-publish path, provider SDK imports inside `apps/web` | `python .agents/hooks/verify-forbidden.py` |
| [`verify-harness.py`](../../../.agents/hooks/verify-harness.py) | `.claude/skills/` drifting from its `.agents/skills/` source; the agent hook or the pre-commit scan defining its own secret pattern instead of importing `secret_policy.py`; an absolute machine path or a stale `.claude/hooks` path in a hook config | `python .agents/hooks/verify-harness.py` |
| `verify-forbidden.py` **docs mode** | The word "pipecat" anywhere, unless the line is stating the prohibition | `make verify-docs` |
| `ruff` | Python lint on `workers/agent`, `eval`, `scripts` and `.agents/hooks`, with the rules in the root `ruff.toml` | `python scripts/checks.py ruff` |
| `tsc` | Types in `@tutor/contracts` and `web` | `npm run typecheck` |
| `vitest` | Contract schema behaviour (`packages/contracts/tests`) and the web app (`apps/web/tests`) | `npm run test -w @tutor/contracts`, `npm run test -w web` |
| `pytest` | The worker (`workers/agent/tests`), and the tutor lab and load run offline (`eval/`) | `python scripts/checks.py pytest` |
| TCY guide check | The examples in `docs/integration/lesson-v1.md` no longer parse against the contract, or the launch digest in the guide no longer matches its example | `npm run verify:tcy-handoff` |
| Database tests | The lesson store or the session record behaving differently against a real Postgres than the unit tests assume; a migration that does not apply | `DB_INTEGRATION=1` with `DATABASE_URL` set to a migrated database, then `npx vitest run integration` in `apps/web` (every `*.integration.test.ts`) |
| Tutor lab | A compiler, engine or prompt change that breaks the conversation gates or a scenario's probes | [`eval/tutor_lab`](../../../eval/tutor_lab/README.md); the harnesses call the model, so they are run by hand; their offline tests run in `npm run test` |
| Load run | A deployment that cannot hold the pilot's concurrent lessons, or whose voice loop passes `LIMITS.slo.voiceLoopP95Ms` under them | [`eval/load`](../../../eval/load/README.md); opens real, billed sessions, so it is run by hand |
| End-to-end loop | The session actually starts: mock JWT, room join, envelopes published, board and mouth react | [`../../quality/verification.md`](../../quality/verification.md) |

Docs mode is a separate target because it covers prose that the code scan skips. It stays red
while a rejected orchestrator is still being purged from a live document.

`make` is not on every machine. [`scripts/checks.py`](../../../scripts/checks.py) is the
platform-independent runner the npm scripts call, so `npm run verify` and `make verify` cannot
drift apart. It also resolves the project venv, so `pytest` and `ruff` do not depend on
whichever `python` is first on `PATH`.

## Where each is wired

| Wiring | Runs |
|---|---|
| `make verify` ([`Makefile`](../../../Makefile)) | the five verify scripts, code mode |
| `make verify-docs` | `verify-forbidden.py --docs` |
| `make typecheck` | `tsc` (contracts + web) + `ruff` |
| `make test` | `vitest` (contracts + web) + `pytest` (worker + `eval/`) + `make verify` |
| [`scripts/git-hooks/pre_commit.py`](../../../scripts/git-hooks/pre_commit.py) (via `make hooks-install`) | secrets scan → all five verify scripts → docs mode → OpenAPI check → `ruff` → both `tsc` passes |
| Claude Code `PostToolUse` on `Edit`/`Write` ([`.claude/settings.json`](../../../.claude/settings.json)) | [`verify-contracts-on-edit.py`](../../../.agents/hooks/verify-contracts-on-edit.py), so contract drift surfaces at edit time not commit time |
| Claude Code `PreToolUse` on `Bash` | [`deny-secrets.py`](../../../.agents/hooks/deny-secrets.py), fail-closed |

Pre-commit deliberately does **not** run `vitest` or `pytest` — commit latency is the reason.
That makes `make test` a step you own, not one the tooling covers for you. See
[dev-loop.md](dev-loop.md) step 5.

## How to add a check

Copy the shape of `verify-schemas.py`.

```python
def fail(msg: str) -> None:
    print(f"verify-x: {msg}", file=sys.stderr)
    sys.exit(1)
```

1. One file, `.agents/hooks/verify-x.py`, with a module docstring saying what it catches.
2. Resolve the repo root from `__file__`. Never assume the working directory.
3. `fail(msg)` prints `verify-x: <msg>` to **stderr** and exits `1`. On success print
   `verify-x: ok` and exit `0`. Nothing else on stdout.
4. Wire it into the `verify` target in [`Makefile`](../../../Makefile), into `VERIFY_HOOKS` in
   [`scripts/checks.py`](../../../scripts/checks.py), and into the `run(...)` sequence in
   [`pre_commit.py`](../../../scripts/git-hooks/pre_commit.py). All three, or it drifts.
5. Keep it allowlist-friendly. A hook that cries wolf gets deleted — `verify-limits.py` carries
   an explicit allowlist for exactly this reason.

Before adding one, confirm the rule is class B or class A in
[rule-taxonomy.md](rule-taxonomy.md). Class C wants a behavioural test instead; class E wants
nothing at authoring time at all.

## Negative-test discipline

**A check you have never watched fail is not a check.**

Three steps, every new hook and every hook you edit:

1. Break the rule on purpose in a scratch edit.
2. Run the check. Confirm it fails, with a message that names the file and the problem.
3. Revert.

A hook with an unreachable `fail()` branch, a wrong path, or a regex that never matches passes
every commit and protects nothing — and looks identical to a working one in green output. Step
2 is the only thing that distinguishes them.

This is level 8 of the maturity model in [README.md](README.md), applied one hook at a time.
The repo has no systematic negative-test suite yet.

## CI

`.github/workflows/ci.yml` runs on push to `master` and on every pull request. Steps are listed
separately rather than folded into one command so a failure names the thing that broke.

| Job | Runs |
|---|---|
| `checks` | `npm run verify`, `npm run verify:docs`, `npm run verify:tcy-handoff`, `npm run verify:openapi`, `npm run typecheck`, `npm run test`, a non-blocking Prettier check |
| `database` | `npm run db:migrate` twice against a Postgres service, then every `*.integration.test.ts` |
| `images` | Builds the web image and the agent worker image, and validates `deploy/production/docker-compose.yml` |

No job calls a speech or model provider, so none proves a lesson: `eval/tutor_lab` and a lesson
on a phone do.

CI is the gate that holds for everyone. The local pre-commit hook is the fast signal, but it is
installed per-machine (`make hooks-install`) and it does **not** run `vitest` or `pytest` — so a
contributor who skips it still gets caught, just later.

On Windows the worker's tests that import LiveKit run in the agent image's `verification`
target, not in the local venv; a native crash is not a passing suite.

## Hook traps

Each of these fails a commit, or, worse, silently does not. Verified against the hook sources.

**`verify-limits.py` and retyped constants.** The hook keeps a short allowlist of integers too common to flag (HTTP statuses, percentages, unit conversions; the set is `ALLOWLIST` in the hook). Every other `limits.json` value fails when retyped as a bare literal in `apps/web`, `workers/agent/src` or `packages/contracts/src`, so ordinary-looking numbers that happen to equal a limit (a timeout, a `viewBox` width, a latency assertion, a batch size) are the ones that bite. The inverse trap: a limit whose value is inside the allowlist can be retyped without the hook noticing. Import it anyway; the hook is a backstop, not the rule. Strings and comments are blanked before the scan, so a value in a quoted string passes and a numeric JSX prop does not.

**`verify-forbidden.py` reads raw lines.** Its patterns match raw source with no comment stripping. A comment under `apps/web` that mentions a video track or a provider SDK import fails the hook, as does a commented-out import. Invariants belong in `docs/`, not in inline comments.

**A new `limits.json` section has an inverted edit order.** `CLAUDE.md`'s fast path says `limits.json` first. For a new top-level section that fails: the hook demands each JSON key be bound in both `limits.ts` and `limits.py`, and `.claude/settings.json` runs the contract hooks on every edit under `packages/contracts/`, so the failure lands mid-sequence. For a new section, bind `limits.ts` and `limits.py` first and add the JSON key last. For a new value inside an existing section, the documented order is fine.

**Docs prose.** `verify-forbidden.py --docs` walks the tree and fails on the name of a rejected orchestrator unless the same line states the prohibition. Write "rejected: Vapi, Retell, Pipecat (ADR-023)", never a bare mention.

**Tests are not gated by the commit hook.** `pre_commit.py` runs the secrets scan, the verify hooks, the OpenAPI check, `ruff` and both `tsc` passes, and not `vitest` or `pytest`. A behavioural test is enforced only by `npm run test` and CI, which is why a definition of done names it.

## Gaps

The consolidated core runner is `npm run verify:tutor-core`, implemented in `scripts/verify-tutor-core.py`. Windows requires the immutable ID of the agent Docker `verification` target. It fails on the first failed stage and records each executed stage, source commit/dirty state and explicit acceptance exclusions in `output/verification/tutor-core.json`. It reuses existing checks rather than creating another test framework.

| Gap | Consequence |
|---|---|
| Pre-commit does not run the test suites | Test breakage surfaces in CI, not at commit |
| `format:check` is non-blocking in CI | Formatting drift is reported, not enforced, until a baseline `npm run format` pass lands |
| No systematic negative-test suite | Each check's negative test is run by hand when it is written |
