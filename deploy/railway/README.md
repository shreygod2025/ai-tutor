# TCY Railway team demo

This deployment uses the existing `ai-whiteboard-tutor` project. The web service
is built from the repository root with `npm run build --workspace web`, starts
with the root `npm start` (the migrations, then `next start --hostname ::` on
`$PORT`) and uses `/api/healthz`. Its pre-deploy command, `npm run db:migrate`,
stays harmless: an applied migration is skipped. Listening on `::` takes IPv4 and
IPv6, so the web is reachable on Railway's private network as well as its public
domain, at `http://ai-whiteboard-tutor.railway.internal:$PORT`.

Services: web, `tutor-agent` (`workers/agent/Dockerfile`), Postgres, Redis and
`livekit` (`deploy/railway/livekit.Dockerfile`). Private S3 storage is a Railway
bucket. The web and agent share LiveKit credentials and `WORKER_SHARED_SECRET`.
Provider credentials are configured only on the agent; the agent prepares each
published lesson once and teaches it from the stored copy. The agent's
`TUTOR_WEB_INTERNAL_URL` points to the web service; authenticated API callbacks
do not use the demo password.

## Team access

Set `TCY_DEMO_PASSWORD_SHA256` to the SHA-256 hex digest of a random team password.
The browser uses HTTP Basic authentication, username `team`, over HTTPS.
Pages and `/api/dev/*` require this credential. The bench upload route also
checks it directly, and remains disabled in production when the setting is
absent. This is explicitly a shared team demo identity, not TCY student access.
`TCY_MATERIAL_CREDENTIALS` holds the publisher credentials for `POST /api/lessons`
(SHA-256 digests only). Rotate the password by replacing its digest and redeploying.

Other APIs retain their existing platform, session, publisher or worker
authentication. `/api/healthz` remains available to Railway. The production TCY
integration still needs its real issuer/JWKS and published lessons.

## Demo lessons

The home page offers the demo lessons of `content/shiftora-demo/catalogue.json`
(`LIMITS.paths.demoCatalogue`) beside an upload. The web app reads the catalogue and its
PDFs from disk where it runs: the service is built from the repository root and starts in
`apps/web`, and the catalogue is found from the repository root, so a change to it ships
with a deploy. Each lesson is taught as an upload of its PDF is, so a PDF never prepared on
this deployment keeps its first learner on "Preparing lesson" for the minutes the
preparation model takes. Prepare them ahead after a deploy that adds or changes one. From a
shell on the web service (`railway ssh`, service `web`):

```bash
TUTOR_WEB_INTERNAL_URL=http://localhost:$PORT npm run lessons:prepare-demos -- --dry-run
TUTOR_WEB_INTERNAL_URL=http://localhost:$PORT npm run lessons:prepare-demos
```

The dry run lists each lesson (id, version, status) and says how many preparations the
run would start, each a compile on the preparation model that the agent pays for. The run
registers each lesson not ready exactly as the home page's Start does, so a worker prepares
it (one whose preparation failed is prepared again), and reports `R ready, P preparing,
F failed` until each is ready or failed; `--only <id>` takes one lesson. It exits `0` only
when every lesson is ready. Stopping it stops nothing on the server, and running it again
watches what is being prepared and starts nothing twice. The home page says, under the
chosen lesson, whether it is prepared. The service already has `WORKER_SHARED_SECRET`; the
agent must be running, since it does the compiles.

## Tutor observation log

Set `TUTOR_DEV_TRACE=1` on the `tutor-agent` service to see what the tutor extracted
from a lesson document and what each turn is grounded in (ADR-041). A dashed log button
then appears in the board's top-left corner once the lesson starts; without the variable
the worker publishes nothing and the button does not exist. It is for this team demo and
local development only: never set it on a deployment that serves TCY learners. The log
carries lesson text but no answer key and no teacher-only source text.

## LiveKit networking

Railway public networking exposes HTTP and TCP. This demo maps LiveKit ICE/TCP
to a Railway TCP proxy: `RAILWAY_TCP_APPLICATION_PORT` is the proxy's container
port; `RAILWAY_TCP_PROXY_PORT` is the port LiveKit advertises and binds.
The entrypoint resolves the proxy IP and forwards to the container interface
address using socat. Loopback forwarding would miss the ICE mux's address lookup.
Run one replica; this configuration does not configure distributed room routing.
LiveKit remains the self-hosted upstream v1.12.0 image. No video is enabled by
this hosting change; participant grants remain controlled by the web contracts.

This requires transport verification. TCP-only media is a demo deployment
tradeoff, not evidence of production mobile latency or network coverage.

## Releases

GitHub source must be `priyanshu-shiftora/tyc-aitutor`, branch `tcy-railway`, once
the repository owner grants Railway GitHub App access. Until then, releases are
explicit CLI uploads, not automatic deployments. Check the exact deployment ID
for `SUCCESS`, `/api/healthz`, unauthorized page/launch rejection, authenticated
page access, and worker registration. A healthy web process does not prove real
speech, lesson quality or the ten client acceptance checks.
