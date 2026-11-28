# CLAUDE.md — repo map and shortcuts

The Shiftora **AI Language Tutor** for **TCY Online**. Agents start at `AGENTS.md`. Humans start at `README.md`. The architecture is `docs/architecture.md`; code that deviates from it is `docs/debt.md`.

**Numbers, enum lists and path templates come from `packages/contracts/limits.json`** — `LIMITS` in TS, `tutor_agent.limits` in Python. Never retype a literal; `.agents/hooks/verify-limits.py` fails the commit.

## Layout

```
apps/web              Next.js 15: session UI, launch and entry, lesson registration, admin cost
workers/agent         LiveKit Agents worker: speech pipeline, LessonEngine, envelopes
packages/contracts    Envelope, JWT and launch schemas + limits.json (Zod, JSON Schema)
content/tcy           TCY's sample lesson PDFs and recordings: the lesson lane's fixtures
content/shiftora-demo The demo lessons the home page offers: catalogue.json and its PDFs
migrations/           PostgreSQL schema
eval/                 tutor_lab: the gate for compiler, engine and prompt changes
docs/                 System of record. Start at docs/architecture.md
docs/contributing/agentic/         How to work here: dev loop, rule taxonomy, verification
.agents/              Verify hooks and skills (the source `.claude/` mirrors)
.claude/              Permissions, hook wiring, byte-identical mirror of .agents/skills
scripts/              checks.py runner, verify gates, git hooks
deploy/               Production Compose stack, Railway demo, OpenTelemetry
```

## Make

`make` is absent on plain Windows; use the `npm run` column there. Both call `scripts/checks.py`. Every npm script has a `make` target, and adding one means adding the other.

| Target | npm equivalent | What |
|---|---|---|
| `make bootstrap` | `npm run bootstrap` | npm install (workspaces) + editable agent install. The `make` target also creates `workers/agent/.venv`, which `scripts/checks.py` resolves |
| `make up` / `make down` | — | LiveKit + Redis + Postgres + MinIO |
| `make web` | `npm run web` | Next.js dev on :3000 |
| `make agent` | `npm run agent` | Agent worker (needs Compose up) |
| `make typecheck` | `npm run typecheck` | `tsc` (contracts + web) + `ruff` (rules in the root `ruff.toml`) |
| `make verify` | `npm run verify` | Five hooks: schemas, praise-gate, limits, forbidden, harness |
| `make verify-docs` | `npm run verify:docs` | Forbidden scan over prose the code scan skips |
| `make verify-openapi` | `npm run verify:openapi` | Every HTTP route is in `docs/integration/openapi.yaml` and the reverse |
| `make test` | `npm run test` | contracts vitest + web vitest + worker pytest + tutor lab and load-run pytest (offline) + verify |
| `make format` / `make format-check` | `npm run format` / `npm run format:check` | Prettier over TypeScript, JSON and Markdown |
| `make db-migrate` | `npm run db:migrate` | Apply `migrations/` |
| `make lessons-prewarm` | `npm run lessons:prewarm` | Re-plan every topic whose current plan has an old shape, after a compiler upgrade; `ARGS="--dry-run"` first. Each re-plan is a paid compile (`docs/operations/runbooks/prewarm-lessons.md`) |
| `make lessons-rollback-plans` | `npm run lessons:rollback-plans` | Before rolling back to a release that teaches an earlier plan shape: make each version's plan of that shape current again, so it is taught without a recompile; a dry run unless `ARGS="--to-schema <shape> --to-compiler <version> --apply"` (`docs/operations/runbooks/release-lesson-plans.md`) |
| `make lessons-prepare-demos` | `npm run lessons:prepare-demos` | Prepare on the server every demo lesson of the catalogue (`content/shiftora-demo`) that is not ready, so each starts at once from the home page; `ARGS="--dry-run"` first. Each one started is a paid compile (`deploy/railway/README.md`) |
| `make hooks-install` | — | Copy pre-commit into `.git/hooks` |

Local TCY fixtures are synthetic. The TCY issuer, JWKS, origin and staging acceptance are configured and verified jointly with TCY; `docs/integration/integration-status.json` records their state.

## Never

- Commit `.env`, `*.pem`, provider keys or LiveKit secrets.
- Put a Sarvam, DeepSeek, Rumik or any other provider key in the browser.
- Add a second voice orchestrator — Pipecat, Vapi or Retell are forbidden (ADR-023). Do not add one.
- Congratulate a student when `praiseAllowed` is false.
- Teach against the document, or invent an exam fact, a key or a passage. The approved document is the authority. Its facts, numbers, rules, examples, questions, keys and tasks are taught as it states them, as closely as possible, and the tutor explains them naturally from its own knowledge. A document with no teaching of its own (a question set, a poem, a story) is taught as a natural teacher would teach it, from the tutor's own knowledge, never presented as the document's words. A side question the document does not answer is answered from the model's knowledge, marked as beyond today's material (`not_in_pack`).
- Add a quota, word count, similarity threshold, word list or regex over the learner's words or the tutor's speech for taste or pacing. Behaviour is the prompt's; code guards fidelity to the PDF and physical limits only (`tutor-behaviour-fix` skill).
- Enable LiveKit video publish. The character is 2D (`CHARACTER_CUE`).
- Add CEFR, SRS, band scoring, session replay or maths OCR in Phase 1.
- Cross the upload boundary. **In:** photo, screenshot, short PDF, text as session input. **Out:** handwritten-question OCR, student-ink or drawing interpretation, maths extraction.
- Add a teaching path beside `LessonEngine`, or extend a path listed in `docs/debt.md`.
- Write history into a doc. State what is; git holds what was.

## Fast paths

- New limit or threshold → `packages/contracts/limits.json` first, then both sides (`packages/contracts/src/limits.ts`, `workers/agent/src/tutor_agent/limits.py`), then `npm run verify`.
- New envelope field → `packages/contracts` first, then TS + Python, then `python .agents/hooks/verify-schemas.py`. Use the `tutor-contract-change` skill.
- New or changed HTTP route → the handler, then `docs/integration/openapi.yaml`, `docs/integration/api-reference.md` and `docs/integration/errors.md`, then `npm run verify:openapi`.
- What the tutor says, asks, writes or decides → `workers/agent/src/tutor_agent/lesson/prompts.py`, in plain words; a complaint about it → the `tutor-behaviour-fix` skill (reproduce from the session ledger or `eval/tutor_lab` first). `praiseAllowed` → `workers/agent/src/tutor_agent/praise.py`.
- Compiler, engine or prompt change → `eval/tutor_lab` is the gate.
- TCY claims and launch fields → `docs/integration/launch-and-jwt.md` and `packages/contracts`.
- Full engineering harness → `npm run verify:tutor-core`. On Windows build the agent Docker `verification` target first, then `npm.cmd run verify:tutor-core -- --docker-image sha256:<immutable-image-id> --docker-context default`. It writes `output/verification/tutor-core.json`.
- The lesson a TCY reviewer opens → `npm run verify:lesson-plan-lane` (an uploaded lesson). Add `--live <url>`, or run `npm run verify:lesson-journey`, to walk a running deployment. See [docs/quality/verification.md](docs/quality/verification.md#the-lesson-lane-gates).
- TCY's own flow (publish a topic's PDF, launch by `categoryId` and `topicId`) → `docs/integration/production-pipeline.md`; `npm run verify:tcy-handoff` checks its examples against the contract.
