# Deployment

## Production: TCY's VM

Docker Compose on one Linux host that TCY owns. The LiveKit SFU and the agent worker run on that same host, in one Compose network (ADR-017): the barge-in budget does not survive a network hop between them.

### Host

- Linux x86-64, Docker Engine 27+, Compose v2.
- 8 vCPU, 32 GB RAM, 200 GB SSD, a sustained 1 Gbps interface. This is the minimum for the 50–60 concurrent-session pilot; the load run sets the final size. What each part costs a lesson, measured and estimated, is in [capacity.md](capacity.md).
- Static public IPv4, DNS and a trusted TLS certificate for the tutor subdomain.

### Network

| Direction | Path |
|---|---|
| Inbound TCP 443 | Web app and secure WebSocket signalling |
| Inbound TCP 7881, UDP 7882 | LiveKit media. TURN ports are agreed with TCY where UDP cannot pass |
| Outbound HTTPS/WSS | Sarvam, DeepSeek and Rumik APIs; the host TCY serves lesson PDFs, recordings and images from |
| Private to the Docker network | Postgres, Redis, object storage, OpenTelemetry |

### Services

`deploy/production/docker-compose.yml` is the whole stack:

| Service | What it is | Reachable from |
|---|---|---|
| `caddy` | The one public address. Terminates TLS with an automatic certificate, forwards `/rtc` to LiveKit and everything else to the web app, and answers 404 for the worker's internal routes | Internet, 80 and 443 |
| `web` | The web app (`apps/web/Dockerfile`). Health check: `/api/healthz` | The Compose network |
| `migrate` | The same image, run once before `web` starts: applies `migrations/` and exits | — |
| `retention` | The same image, as a clock: once a day it asks the web app to erase the learner data of sessions past the retention period | — |
| `agent` | The agent worker (`workers/agent/Dockerfile`). Health check: LiveKit Agents' own health port | The Compose network |
| `livekit` | The SFU, configured by `deploy/production/livekit.yaml` | The Compose network for signalling; internet for media, TCP 7881 and UDP 7882 |
| `postgres`, `redis`, `minio` | Lessons, sessions and costs; token replay protection; lesson files and uploads. Each on a named volume | The Compose network |
| `storage-init` | Creates the storage bucket once and exits | — |

The browser dials LiveKit at the page's own address, so no LiveKit address is built into the web image. Settings are one file, `deploy/production/tutor.env`, copied from `tutor.env.example`; Compose refuses to start while a required value is empty. Installing, upgrading, backing up and the four failure runbooks are in [runbooks/](runbooks/README.md).

The repository-root `docker-compose.yml` is the development stack: LiveKit in development mode, default passwords, no web service. It is never run on TCY's host.

Lessons need four settings to agree. `TCY_MATERIAL_CREDENTIALS` on the web app holds the publishing credential and its tenant; that tenant is the same value as the `org` claim of TCY's student tokens. `LESSON_ALLOWED_HOSTS` on the web app lists any host, beyond `LIMITS.session.htmlIngestion.allowedHosts`, that lesson PDFs and their linked files are served from. `WORKER_SHARED_SECRET` and the internal web address (`TUTOR_WEB_INTERNAL_URL`) are the same on the web app and the agent worker, which prepares lessons through the web app's internal routes. Lesson recordings and images are stored in the object store, so every web replica uses the `s3` storage driver. In the production Compose file the internal address and the storage driver are fixed and the shared secret is one line of `tutor.env` read by both services; the publishing credential and the allowed hosts are TCY's values in that file.

### TCY confirms

- Container runtime and Compose access.
- WebSocket support through the edge proxy.
- Inbound and outbound firewall rules, and the load-test window.
- Staging and production DNS names, TLS ownership, the backup target and the retention policy.
- The JWT issuer, the JWKS URL and the allowed origin ([tcy_integration.md](../integration/launch-and-jwt.md)).
- The host lesson PDFs, recordings and images are served from.

## Team demo: Railway

One Railway project runs the web app, the agent worker, Postgres, Redis, an S3 bucket and a self-hosted LiveKit with one replica. LiveKit media is TCP-only there, bridged to Railway's TCP proxy by `deploy/railway/livekit-entrypoint.py`, so it does not establish UDP quality or mobile network coverage. A shared password protects the demo; it is not student authentication. Runbook: [deploy/railway/README.md](../../deploy/railway/README.md).
