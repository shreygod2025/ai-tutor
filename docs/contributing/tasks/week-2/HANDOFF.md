# Week 2 handoff — 5 September 2026

## Verified complete

W2-T03, T04, T06, T07, T10, T11, T13, T14, T15 and T16 are complete. Automated coverage proves replay protection, launch errors, content packs, four lesson step kinds, private uploads, board operations, camera follow, session UI, character gating and envelope validation.

The upload endpoint streams to a hard cap, sniffs bytes, validates PDFs, stores through filesystem or S3/MinIO, and serves only through an authenticated proxy. OpenAPI and deployment specifications are in `docs/integration/openapi.yaml` and `docs/week-2-server-spec.md`.

## Gates run

- `npm run verify` — passed
- `npm run typecheck` — passed
- `npm run test` — passed: contracts 33, web 153, worker 210; 2 Windows runtime skips
- Docker acceptance — blocked because Docker Desktop's Linux engine pipe was unavailable

## Engineering work still required

- **T05:** restore Docker, prove the full stack healthy and open Langfuse.
- **T08/T19:** wire the real Sarvam/Gemini `AgentSession` close event to cursor/cost persistence. The port-driven path is wired; streaming currently publishes usage only.
- **T09:** prove an inline planner plan reaches the worker through live dispatch.
- **T12:** add worker-side authenticated asset fetch and prove live tutor image reference.
- **T17:** run live-room upload, barge-in-drop-pending and main-thread-budget fixtures.
- **T20:** run phone acceptance for planner launch and upload.

## TCY-owned inputs and joint acceptance

- **T01:** TCY auth lead supplies staging JWKS URL, signing algorithm and final issuer. The configurable JWKS branch and local HS256 fallback are tested.
- **T02:** TCY web lead supplies the exact production planner origin. Exact-origin middleware is implemented; wildcards are rejected.
- TCY curriculum lead approves or replaces content pack v0.
- **T18:** TCY and Shiftora jointly execute auth, teach, doubt/upload, webhook, pack and CORS checks.
- TCY confirms VM, DNS/TLS, firewall and outbound-access requirements in `docs/week-2-server-spec.md`.

## Resume order

1. Docker/T05.
2. Real-session finalization/T08/T19.
3. Live inline plan and upload/T09/T12.
4. Integration fixtures/T17 and phone gate/T20.
5. Record TCY owners and dates for every open T18 item.
