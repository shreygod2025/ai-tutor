---
name: tutor-contract-change
description: "Add or change a DataChannel envelope field, a JWT claim, a shared limit/enum, or a new envelope kind, across TypeScript (Zod), JSON Schema, and Python (Pydantic) in one pass without drift. Use for: 'add a field to STROKE_BATCH', 'new envelope kind', 'change a limit', 'add a JWT claim', 'update the contract', or any edit under packages/contracts/."
metadata:
  version: 1.0.0
---

# Tutor Contract Change

`packages/contracts` is the shared envelope + JWT + limits contract, mirrored by hand into
`workers/agent/src/tutor_agent/{envelopes,limits}.py`. Nothing enforces the mirror except the
verify hooks below — drift ships silently unless you run them. Do every touchpoint in one pass.

## Order of operations

Work top to bottom. Skip a step only if the change genuinely does not touch that surface.

1. **`packages/contracts/limits.json`** — SSOT for every tunable number, path template, and
   enum. If your change involves a number, an enum, or a path, edit it here first. Nowhere else.
2. **`packages/contracts/schemas/<kind>.json`** — JSON Schema for an existing envelope kind
   (file name is the kind lowercased, e.g. `stroke_batch.json`). Add/rename the property,
   update `required`, keep `additionalProperties: false`. If the kind is new, also add its
   `$ref` to `packages/contracts/schemas/datachannel-envelope.json`'s `oneOf`/`anyOf`.
3. **`packages/contracts/src/envelopes.ts`** (or `session.ts` for JWT/launch claims, or
   `limits.ts` for a new limits-derived Zod enum/type) — the Zod schema. New envelope kind:
   add its `z.object` and append it to `DataChannelEnvelopeSchema`'s `discriminatedUnion` array
   and to `ENVELOPE_KINDS`.
4. **`workers/agent/src/tutor_agent/envelopes.py`** (or `limits.py`) — the Pydantic mirror.
   Field names are camelCase `Field(alias=...)` over snake_case attributes; new envelope kind
   gets its own `BaseModel` subclass plus an entry in the `ENVELOPE_KINDS` tuple.
5. **`.agents/hooks/verify-schemas.py`** — its `KINDS` list only needs
   editing when you add or remove a whole envelope kind, not for a field-level change.
6. **`packages/contracts/tests/envelopes.test.ts`** — add a parse test for a new kind or a
   rejection test for a new constraint.
7. Run, in order:
   ```
   npm run verify
   npm run typecheck
   npm run test
   ```
   (`make verify` / `make typecheck` / `make test` are equivalent if `make` exists; the npm
   scripts are the documented cross-platform path and are what CI/pre-commit call via
   `scripts/checks.py`.)

## Critical rules

- **Never retype a number, enum, or path that `limits.json` owns.** Import `LIMITS` from
  `@tutor/contracts` in TS, or `from tutor_agent.limits import LIMITS` (or the section
  constants `JWT`, `CANVAS`, `SLO`, etc.) in Python. `.agents/hooks/verify-limits.py` scans
  `apps/web`, `workers/agent/src`, and `packages/contracts/src` for bare literals >= 100 that
  match a `limits.json` value and fails the build.
- **TypeScript widens JSON imports** — `300` becomes `number`, `["idle","listening","speaking"]`
  becomes `string[]`. That breaks `z.literal()` / `z.enum()`, which need literal types.
  `packages/contracts/src/limits.ts` re-narrows exactly the sections that need it (`session`,
  `enums`) via the `Limits` type. If you add a new limits.json field that a Zod `z.literal` or
  `z.enum` will consume, add its narrowing there too — do not let it fall through as `number`
  or `string[]`.
- **Use the current envelope registry**, `ENVELOPE_KINDS` in contracts and `KINDS` in
  `.agents/hooks/verify-schemas.py`. Prefer extending an existing envelope for the same responsibility.
  A new kind requires a row in "Decisions in force" and in the envelope table of
  `docs/architecture.md`, plus mirrored
  schema/registry updates; implement that documentation within the authorized task.
- **All three surfaces must agree.** `.agents/hooks/verify-schemas.py` fails if a kind is
  missing from `envelopes.ts`, `envelopes.py`, or its JSON Schema file, or if the schema's
  `kind` const doesn't match, or if the union schema's references drift from the registry.
- **Character mouth states are `idle | listening | speaking` only.** Never add a fourth state,
  a video field, or anything that implies video — `CHARACTER_CUE.state` in `envelopes.ts`,
  `envelopes.py`, and `character_cue.json` must all read the same 3-value enum. LiveKit video
  publish is disabled by policy (AGENTS.md); a video-bearing field is a rejection, not a review
  comment.
- **`praiseAllowed` is computed in code**, in `workers/agent/src/tutor_agent/praise.py`
  (`compute_praise_allowed`), never by an LLM. Do not add a contract path (a new envelope
  field, a tool return value taken verbatim, etc.) that lets a prompt set or override it.

## Definition of done

- [ ] `limits.json` holds the number/enum/path, nowhere else does.
- [ ] JSON Schema, Zod schema, and Pydantic model all describe the same shape for every
      touched kind.
- [ ] If a kind was added: it's in `ENVELOPE_KINDS` (TS and Python), the union schemas in both
      `envelopes.ts` and `datachannel-envelope.json`, and `KINDS` in `verify-schemas.py`.
- [ ] `npm run verify` — passes (`verify-schemas`, `verify-praise-gate`, `verify-limits`,
      `verify-forbidden`, `verify-harness`).
- [ ] `npm run typecheck` — passes.
- [ ] `npm run test` — passes, including any new test you added.
