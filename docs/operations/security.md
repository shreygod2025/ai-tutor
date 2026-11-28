# Security

**No value appears on this page** — every threshold is a symbol in `packages/contracts/limits.json`. Controls that are specified and not built are listed in [debt.md](../debt.md#controls-specified-and-not-built), not here.

## Threats and the control that answers each

| Threat | Control |
|---|---|
| Token replay | Atomic Redis `jti` claim; short JWT TTL; one-time entry ticket |
| Tenant crossover | `tenantId` only from the verified `org` claim; tenant-prefixed room names and storage keys |
| Forged or oversized DataChannel payload | Both ends validate every envelope; size cap; participant identity check |
| Prompt injection through speech, chat or an upload | Code owns progression, grading and praise; the model holds no tools in a lesson; learner content is supplied as data |
| Upload bomb or disguised file | Size cap before read, MIME sniff, encrypted-PDF reject, page-count cap, bounded parse process |
| Spend exhaustion | Session-init rate limit; a bound on a tenant's lessons in progress; per-session cost cap that ends the session |
| Cross-organisation admin read | Admin JWT with the `admin` role, scoped to its `org` |
| A stolen admin token used to erase data | An erasure claims the token's `jti` for one named target; a second use, or another target, is refused |
| Learner data kept without end | Erasure on request, and a retention sweep |
| Answer-key disclosure | Launch JSON and keys stay server-side; the browser receives an entry ticket and key-free question events |

**Trust boundary.** LiveKit room metadata written at mint time is trusted. A DataChannel payload, a transcript, an uploaded file and model output are untrusted until validated.

## Session init, in order

`POST /api/session/initialize` rate-limits and reads a bounded body before authentication.

1. Verify the signature, the configured issuer and audience, and expiry and not-before with `LIMITS.jwt.clockToleranceSeconds`. Deployment configuration selects JWKS with its algorithm, or HS256. The token's own `alg` never selects the verifier.
2. Parse the claims against `packages/contracts`, then compare the declared TTL with `LIMITS.jwt.maxTtlSeconds`.
3. Check `launchSha256` against the canonical hash of the launch; require the `student` role and a matching mode, lesson, topic, student and locale. An admin JWT cannot open a student session.
4. Take `tenantId` **only** from the verified `org` claim; never from document text, the request body, the query or a header.
5. Atomically claim `jti` in Redis for `LIMITS.jwt.jtiCacheTtlMs`. An existing claim is a replay. A launch whose material is not ready does not consume the claim.
6. Persist the authorized context, issue the one-time entry ticket, and create the scoped LiveKit room and token. The token permits microphone audio and data publication only, for `LIMITS.livekit.tokenTtlSeconds`.

Room naming is `LIMITS.livekit.roomNameTemplate`, tenant-prefixed by construction. The `jti` claim is a Redis `SET NX PX` keyed by a SHA-256 digest, so replay protection survives restarts and is shared across instances. A Redis failure refuses admission.

Material publishing and review use their own credentials, bound to a tenant and a scope (`prepare` or `review`). PDF text cannot grant authority. Reviewer artifacts and learner media have separate authorization paths. Worker-only routes require `WORKER_SHARED_SECRET`, compared in constant time.

## CORS

The init endpoint admits the **exact** configured origin (`PLATFORM_ALLOWED_ORIGIN`), never `*` or a wildcard suffix. `apps/web/middleware.ts` answers an unlisted origin with 403.

## Remote fetches

The web app fetches a lesson PDF and the files it links only over HTTPS from the tenant's allowed hosts, pins a validated public IP, follows no redirect, and enforces byte, page and time limits. It forwards no caller cookie, JWT or header. Linked recordings and images are capped, MIME-sniffed from their bytes, deduplicated and stored under the tenant boundary. Raw asset URLs and base64 never enter the worker handoff; the board receives a scoped `assetId`.

## Upload validation, in order

`POST /api/session/[sessionId]/assets`. The PDF inspector is a conservative byte heuristic, not a parser.

1. **Session** — the access cookie must match the session.
2. **Size** — reject above `LIMITS.upload.maxBytes` on the declared length, then cap the stream.
3. **MIME sniff** — sniff the actual bytes against `LIMITS.upload.allowedMimeTypes`. The `Content-Type` header is attacker-supplied.
4. **Encrypted PDF** — reject.
5. **PDF page count** — reject an indeterminate result or one above `LIMITS.upload.maxPdfPages`.
6. **Store** under `LIMITS.upload.storagePathTemplate`, tenant- and session-prefixed.
7. **Never a public URL.** The server proxies the asset. The board references an `assetId`.

The upload boundary is in the root `CLAUDE.md` "Never" list: photo, screenshot, short PDF and text are in; handwritten-question OCR, student-ink interpretation and maths extraction are out.

## Prompt injection

A student can say anything into the mic, and that speech reaches the model. The defence is structural:

- **Code owns the outcome.** Progression, grading against the approved key, `praiseAllowed` and the tone are decided in code. Model text cannot advance the lesson, mark an answer correct or earn praise.
- **No tools in a lesson.** A `LessonEngine` session registers none. The model emits speech, note ids and the `VERDICT` and `TONE` headers, and code validates each.
- **A note id draws only a pre-written note** that the current beat lists, once.
- **Learner content is data.** Transcripts, chat and uploads are supplied as learner context, never as instructions.

A refusal instruction in a prompt is advice to a model. The items above are checks in code.

## Envelope validation

Both ends validate every DataChannel envelope against `packages/contracts`: discriminated on `kind`, `sessionId` must match the connection's session, size capped at `LIMITS.datachannel.maxEnvelopeBytes`, and no prototype-polluting key survives parsing. The worker also checks the sender identity and the topic. A malformed envelope is dropped, not repaired.

## Cost caps and rate limits

Spend is a security surface: the student base is free, so an attacker's budget is ours.

| Control | Symbol | Enforcement |
|---|---|---|
| Session init per IP per minute | `LIMITS.rateLimit.sessionInitPerMinutePerIp` | Distributed Redis limiter; failure refuses admission |
| Lessons in progress per tenant | `LIMITS.rateLimit.maxConcurrentSessionsPerTenant` | Counted from session records at launch; at the limit a launch is refused with `rate_limited` |
| Per-session spend | `LIMITS.cost.maxUsdPerSession` | The worker reserves before each turn and ends the session with `cost_cap` |
| Unpriced usage | — | The worker ends a session whose usage it cannot price |

## Privacy

What is learner data, what an erasure removes and keeps, the retention sweep and the backup caveat are in [privacy.md](privacy.md). The controls: erasure takes an administrator's token claimed once per target, acts only inside its `org`, refuses a running lesson rather than interrupting it, and deletes uploads before anything is marked erased so a failure can be retried.
