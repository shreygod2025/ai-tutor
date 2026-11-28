# apps/web — session UI + session init

Next.js 15 App Router. Verifies the TCY JWT, admits the launch, mints the LiveKit token, renders the board and the 2D character, applies envelopes. It also serves the lesson publish and status routes, the admin cost view and the worker's internal routes. It is the only thing the student's phone runs.

## Rules that bite here

- Browser never holds provider keys — see the root `CLAUDE.md` "Never" list; `.agents/hooks/verify-forbidden.py` scans this directory for provider SDK imports.
- No LiveKit video publish. Root `CLAUDE.md` "Never"; same hook.
- Tenant comes from the JWT `org` claim only, never from the request body — see `docs/operations/security.md` and `packages/contracts/src/session.ts`.
- Numbers come from `LIMITS` in `@tutor/contracts`, never literals — `.agents/hooks/verify-limits.py` enforces.
- Canvas parse runs off the main thread; apply runs inside a rAF budget — see `docs/reference/board.md`. The two mandated file locations are `LIMITS.paths`, not a choice.
- Envelope arrival order and barge-in invalidation are client behaviour, not worker behaviour — see `docs/reference/board.md` and `docs/reference/agent-worker.md`.

## Depth

`docs/operations/security.md` for session init, auth and uploads. `docs/reference/board.md` for the board and the three clocks. `docs/integration/launch-and-jwt.md` for the launch contract.
