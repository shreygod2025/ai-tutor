# packages/contracts — envelopes, JWT claims, limits

The shared boundary. TypeScript (Zod), JSON Schema, and Python all agree because they are generated or checked against what lives here. `limits.json` is the single source of truth for every tunable value in the repo.

## Rules that bite here

- Nothing here is edited alone. A change lands in `limits.json` or `src/`, then TS, then JSON Schema, then Python — the order is in the root `CLAUDE.md` "Fast paths".
- `.agents/hooks/verify-schemas.py` fails on envelope `kind` drift across the three languages; `.agents/hooks/verify-limits.py` fails when a `limits.json` section is unbound on either side, when a value reappears as a bare literal in code, or when an enum drifts.
- Enums are derived from `limits.json`, not declared twice — see `src/limits.ts`.
- The Python side of the same values is `workers/agent/src/tutor_agent/limits.py`. Both, or neither.
- Adding a value here is class A in `docs/contributing/agentic/rule-taxonomy.md`; it does not also get prose in `docs/`.
- Behaviour tests live in `tests/`. A schema change with no test is an unverified schema change.

## Depth

`docs/architecture.md` for the envelope list and the decisions in force. `docs/integration/launch-and-jwt.md` for the host JWT and the launch contract.
