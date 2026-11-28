# HTTP API reference

Every route the web app serves, grouped by who calls it. The machine-readable form is [openapi.yaml](openapi.yaml); `npm run verify:openapi` fails when a route exists in the code and not there, or the reverse. The Zod schemas in [`packages/contracts`](../../packages/contracts/src/) are authoritative for every field. Error codes are listed once, in [errors.md](errors.md).

Base address: the tutor's public origin, written `TUTOR` below. Every route is under `/api`. Numbers are named by their `LIMITS` symbol in [`limits.json`](../../packages/contracts/limits.json); [production-pipeline.md](production-pipeline.md) states the ones TCY needs as plain values.

## Credentials

| Credential | Carried as | Who holds it | Opens |
|---|---|---|---|
| Publishing key | `Authorization: Bearer` | TCY's backend | The lesson routes. The credential names the tenant; nothing in a request does |
| Student token | The `platformToken` form field or JSON field | Minted by TCY's backend per tap, carried once by the browser | One launch. `role` `student`, at most `LIMITS.jwt.maxTtlSeconds` old, `jti` claimed once |
| Administrator token | `Authorization: Bearer` | TCY's backend | The cost and privacy routes. The same JWT as a student's with `role` `admin`; `org` is the only tenant it touches |
| Session cookie | `tutor_session_access`, HttpOnly, `SameSite=Strict`, path `/api` | The learner's browser, set at launch | The session page's routes for `LIMITS.livekit.tokenTtlSeconds` |
| LiveKit room token | In the bootstrap response | The learner's browser | The audio room and the DataChannel, and the redispatch route |
| Worker secret | `Authorization: Bearer` | The web app and the agent worker | The internal routes. Compared in constant time |
| Team-demo password | HTTP Basic, user `team` | Shiftora | Every page and the development lane, only where `TCY_DEMO_PASSWORD_SHA256` is set |

Two rules hold on every route. A browser request from any origin other than `PLATFORM_ALLOWED_ORIGIN` is refused with `origin_not_allowed` before the handler runs; a request with no `Origin` header is not a browser and passes to the handler. A JSON body is read to a cap before it is parsed: `LIMITS.upload.maxBytes` on the launch routes, `LIMITS.materials.maxJsonBytes` on the service routes.

## For TCY's backend

### Publish a lesson

```http
POST TUTOR/api/lessons
Authorization: Bearer <publishing key>
Content-Type: application/json
```

Request, `LessonPublishRequestSchema`:

| Field | Required | Meaning |
|---|---|---|
| `categoryId`, `categoryName` | yes | TCY's category: its primary key, as text, and its name |
| `topicId`, `topicName` | yes | TCY's topic: its primary key, as text, and its name, which the student sees as the lesson title. Letters, digits, dot, dash, underscore; at most `LIMITS.lesson.prepare.maxTopicIdChars` |
| `pdfUrl` | yes | `https`, no credentials, on `LIMITS.session.htmlIngestion.allowedHosts` or `LESSON_ALLOWED_HOSTS`, returning the file with no redirect |
| `language` | no | `LIMITS.enums.locale`; `en` otherwise |

What happens: the PDF is fetched under SSRF controls, read and kept in the object store; every recording and image it links is fetched and stored, every picture drawn on a page is stored; the reading is recorded as a document with its publication report; and a tutor worker is dispatched to prepare the lesson. The version is the SHA-256 of the PDF's bytes. The document is `approved` at once, or a `draft` that a reviewer approves for a tenant in `LIMITS.lesson.publication.signOffTenants`.

Response, `LessonStatusResponseSchema`:

| Status | Body | Meaning |
|---|---|---|
| 202 | `{ categoryId, categoryName, topicId, topicName, version, status: "preparing", state, report }` | Registered; a worker is preparing it |
| 200 | `{ categoryId, categoryName, topicId, topicName, version, status, error?, state, report }` | These bytes were already published; `status` is `ready` or `failed`, or `preparing` when publishing them again started a re-read or a re-plan |

`status` says whether the version can be taught. `preparing` while it is being prepared, and while its only plans have an earlier shape and the re-plan that failed has attempts left. `ready` when it has a plan of the shape the worker teaches (`LIMITS.lesson.blueprintSchemaVersion`), also after a later re-plan of it failed: it stays the lesson it was. `failed`, with `error`, when it has none and none is coming: its preparation failed, its re-plan's `LIMITS.lesson.prepare.replanAttempts` are spent, or its only plans have an earlier shape and making it again has not started.

`state` is the document's (`LIMITS.enums.documentState`). `report` is `PublicationReportSchema`: counts of `blocks`, `headings`, `tables`, `lists` and `pictures`; `recordings.linked` (links stored as recordings) and `recordings.unlinked` (`[{ page, label }]`, play buttons with nothing behind them); `tasks` (filled once the lesson is prepared); and `problems` (`[{ page, quote, problem, severity }]`, severity `blocking` or `warning`). Both are absent for a version published before documents were kept.

`POST TUTOR/api/lessons?validate=true` is a dry run: the PDF and every file it links are fetched and read exactly as publishing does, nothing is stored or prepared, and the answer is `200` with `LessonValidationResponseSchema`: `{ categoryId, categoryName, topicId, topicName, version, state, report }`, `state` being the one publishing would give. A PDF publishing would refuse is refused the same way.

Publishing the same bytes twice changes nothing. Publishing changed bytes under the same `topicId` creates a new version; learners keep being taught the topic's current plan until the new version's plan is ready, sessions in progress stay on theirs, and a failed new version leaves learners on the last ready one.

### Where a lesson stands

```http
GET TUTOR/api/lessons/{topicId}
Authorization: Bearer <publishing key>
```

Answers the same body as publishing, for the newest version in the credential's tenant. A `preparing` lesson whose prepare job was lost is dispatched again by this call, so polling never waits on nobody. A topic whose current plan an older reader (`LIMITS.lesson.extractorVersion`) or compiler (`LIMITS.lesson.compilerVersion`) made, or whose plan has an earlier shape than `LIMITS.lesson.blueprintSchemaVersion`, is read again from its kept PDF, or planned again, in the shadow of the plan taught; the topic moves to the new plan only when it is ready. A re-plan that failed is tried again by this call or the pre-warm once `LIMITS.lesson.prepare.replanRetrySeconds` have passed, and at once by a launch (or a session's claim) of a version with no plan the worker teaches, until `LIMITS.lesson.prepare.replanAttempts` attempts for the compiler in force have failed; publishing the PDF again starts the count again.

### Approve a document

```http
POST TUTOR/api/lessons/{topicId}/approve
Authorization: Bearer <key with the review scope>
Content-Type: application/json
```

Body `{}` for the newest published version, or `{ "version": "<sha256>" }`. The document becomes `approved`, and once its plan is ready it is what new learners of the topic are taught. Answers `200` with the status body. Only a tenant in `LIMITS.lesson.publication.signOffTenants` needs this; every other tenant's documents are approved when published.

### Withdraw a topic

```http
POST TUTOR/api/lessons/{topicId}/withdraw
Authorization: Bearer <publishing key>
```

No body. Every document of the topic is `withdrawn`; a launch of it is refused with `lesson_plan_not_available`, and learners already in it finish on the plan they started. Answers `200` with the status body, `state: "withdrawn"`. Publishing the topic again, or approving a version, brings it back.

### Launch a student

```http
POST TUTOR/api/session/launch
Content-Type: application/x-www-form-urlencoded

platformToken=<signed JWT>&launch=<JSON, LessonLaunchSchema>
```

The student's browser submits this as a top-level form, never inside a frame. The server verifies the token and that it signs this launch, finds the topic's current plan (or, before its first plan is ready, the version still preparing it), pins the session to it, inserts the session record, creates the audio room and the worker dispatch, sets the session cookie and answers `303` to `LIMITS.paths.sessionPage`. The launch fields, the claims, the canonical JSON the `launchSha256` claim digests and the signing code are in [production-pipeline.md](production-pipeline.md#6-launch-a-student).

Order of checks: rate limit by address, body size, body shape, token signature and time claims, claims shape, `jti` claim in Redis, launch digest against `launchSha256`, the `topicId` claim against `topicId`, `sub` against `student.id`, `sid` against `plannerSessionId`, `mode` is `teach`, `role` is `student`, `locale` against `language`, the tenant's running-session count, then the topic is opened and its stored category checked against `categoryId`. An unauthenticated caller can never make the server fetch a PDF: the lesson is opened last.

A launch's `pdfUrl` is read only when the tenant has no version of the lesson at all. It can never replace a stored lesson.

### Session cost

```http
GET TUTOR/api/admin/session-costs?format=csv&cursor=<opaque>
Authorization: Bearer <administrator token>
```

| Query | Meaning |
|---|---|
| `format=csv` | A formula-safe CSV attachment, at most `LIMITS.billing.maxExportRows` rows. JSON otherwise, at most `LIMITS.billing.maxListRows` |
| `cursor` | The `nextCursor` from the previous page; newest sessions first |

JSON: `{ sessions: [...], nextCursor }`. Each session row carries its ids, `categoryId`, `categoryName`, `topicId` and `topicName`, start and end, `endReason` (from `LIMITS.enums.endReason`; `null` while the lesson runs), duration, the summed meters (`inputTokens`, `cachedInputTokens`, `outputTokens`, `sttSeconds`, `ttsCharacters`), `meteredUsd` with `meteredInr` at the stated `inrPerUsd`, `pricedUsd` and `unpricedMeters` when a meter has no confirmed rate, `pricingStatus` (`priced`, `unpriced`, or `in_progress` while the lesson runs), `capHit`, and the reply latency (`voiceLoopTurns`, `voiceLoopP50Ms`, `voiceLoopP95Ms`). An unpriced meter is shown, never summed as zero. [operations/cost.md](../operations/cost.md) explains the figures.

A read reuses a valid administrator token; no `jti` is consumed.

### Session notes

```http
GET TUTOR/api/admin/sessions/{sessionId}/notes
Authorization: Bearer <administrator token>
```

The same study sheet the learner downloads, as a PDF attachment, for one session in the administrator's tenant: built on the server from the pinned lesson's plan and the session's checkpoint, so it needs nothing stored beyond what the session already wrote. `/admin/costs` offers it per row. A read reuses a valid administrator token; no `jti` is consumed.

### Erase a learner's data

```http
DELETE TUTOR/api/privacy/session/{sessionId}
DELETE TUTOR/api/privacy/student/{studentId}
Authorization: Bearer <administrator token>
```

| Route | Answers | Rule |
|---|---|---|
| session | `{ erased: 1 }` | `404` when the session is not this tenant's; `409 session_in_progress` while its lesson runs |
| student | `{ erased, inProgress }` | Every session of that learner in the tenant, and their learner record; the ones still running are counted and left |

Each token is good for one erasure of one target: the `jti` is claimed with the target's name, so a second use or another target is `409 token_used_for_another_action`. What an erasure removes and keeps is in [operations/privacy.md](../operations/privacy.md).

## For the session page

The browser calls these after the redirect. TCY's backend never does.

| Route | Auth | Does |
|---|---|---|
| `POST /api/session/initialize` | the student token in a JSON body `{ platformToken, launch, clientCapabilities? }` | The same admission as the launch form, answering the initialization payload as JSON instead of a redirect, with `lessonStatus` `preparing` for a session pinned to a lesson and `ready` otherwise. In production only a signed lesson launch is admitted |
| `GET /api/session/{sessionId}/bootstrap` | session cookie | Returns `InitializeSessionResponseSchema`: the room name, the LiveKit address and a room token good for microphone audio and data only, the DataChannel topics, `syncEpochOriginUs`, the lesson title, the learner's first name and `lessonStatus`. Makes sure a tutor is dispatched for a session pinned to a lesson, so a page reload after a worker restart gets a tutor again; a session whose lesson `failed` gets no tutor dispatched, and its `error` is one plain sentence the web chooses, or absent, never the worker's own reason. A session that ended with a reason in `LIMITS.enums.resumableEndReason` (`error`, `voice_unavailable`, `disconnected`) is reopened first, while its deadline has not passed: the reload or Rejoin carries the lesson on where it stopped. Never a PDF address, a storage key or an answer key |
| `POST /api/session/{sessionId}/assets` | session cookie | Uploads one photo, screenshot, short PDF or text file as the learner's session input. Body is the raw bytes. Validation order: declared length, capped read, sniffed type, encrypted PDF, page count, store under `LIMITS.upload.storagePathTemplate`. Answers `201 { assetId, mimeType, bytes, sha256 }` |
| `GET /api/assets/{assetId}` | session cookie | Reads back a recording or image of the pinned lesson, or the session's own upload. The board loads images only through this route |
| `GET /api/session/{sessionId}/notes` | session cookie | The learner's notes as a PDF: one study sheet built on the server from the pinned lesson's plan and the session's checkpoint, with the answers only to the questions the lesson asked. Works during the lesson and after it. Never a transcript |
| `POST /api/session/redispatch` | session cookie, else the LiveKit room token in the body | Asks for the tutor again when none joined within `LIMITS.session.tutorJoinTimeoutSeconds`, reopening a resumable session as the bootstrap does. Answers `{ verdict }` |
| `GET /api/healthz` | none | `{ ok: true, service: "web" }`. The Compose health check |

What the browser receives over the DataChannel once in the room is not HTTP. The envelope kinds are in [architecture.md](../architecture.md#envelopes) and [reference/envelopes.md](../reference/envelopes.md).

## Worker-only routes

The agent worker has no database, Redis or storage client. It persists only through these routes, on `TUTOR_WEB_INTERNAL_URL`, with `WORKER_SHARED_SECRET`. The production proxy answers `404` for `/api/internal/` from outside, and the others are useless without the secret.

| Route | Does |
|---|---|
| `GET /api/session/{sessionId}/context?tenantId=` | The dispatch handoff: tenant, learner, launch and the pinned lesson. A session is dispatched by reference, so this is how the worker learns what to teach. While `LIMITS.lesson.pedagogy.learnerRecord` is true (false by default) it also carries `learnerRecord: { targets, preferences }`: the learner's saved target states for this lesson (`null` when there are none) and their preferences |
| `POST /api/internal/lessons/claim` | Body `{ tenantId, lessonId, version, owner }`. A session (its id as `owner`) is answered `{ state: "ready", lesson }` with the plan it is pinned to, or pinned now to its version's newest plan. Otherwise `ready` with the newest plan, `claimed` with the lesson to prepare under a lease of `LIMITS.lesson.prepare.leaseSeconds`, `held` while another worker prepares it, or `failed` with the reason. Only a plan of the shape the worker teaches (`LIMITS.lesson.blueprintSchemaVersion`) is ever handed out: a pin to a plan of an earlier shape counts as none, a version whose plans all have an earlier shape is planned again and goes to the lease, and the session is pinned to the new plan once it is ready. `lesson` is `{ lessonId, version, title, locale, sources, blueprint, ir }`, `ir` being the DocumentIR the pages were read into (null for a version read before documents were kept). A repeat by the lease holder renews the lease |
| `POST /api/internal/lessons/complete` | Body `{ tenantId, lessonId, version, owner, status, blueprint?, sources?, error? }`. Only the lease holder's result is stored. `ready` needs a `blueprint` whose `schemaVersion` is `LIMITS.lesson.blueprintSchemaVersion` (`400` otherwise: nothing is stored, and the lease is let go so the next claimant takes the version at once; it is not `409`, which a worker of the earlier release reads as a lost lease and claims again); it writes a new plan to `lesson_plans`, which is never changed, pins the owner's session to it (also one pinned to a plan of an earlier shape) and makes it the topic's current plan when its document is approved and no more recently published version's plan is current. `failed` leaves whatever plan the topic is taught and counts against the compiler it was for |
| `GET /api/internal/lessons/asset?tenantId=&lessonId=&version=&assetId=` | One recording or image of a lesson, for transcription or description at preparation |
| `GET /api/internal/lessons/replan?tenantId=&compiler=` | For the operator's pre-warm (`scripts/prewarm-lessons.mjs`), not the worker. `{ topics: [{ tenantId, topicId, version, status, error, failures, degraded }] }`: every topic whose current plan has an earlier shape than `LIMITS.lesson.blueprintSchemaVersion`, or is degraded (`degraded: true`: the plan's `usage.degraded`, made with something standing in for a compile call that failed; it is taught), of the tenant named or all; withdrawn and unapproved topics are not listed. With `compiler=true`, also every topic whose current plan a compiler other than `LIMITS.lesson.compilerVersion` made, and each topic carries `reason` (`LIMITS.enums.replanReason`: `shape`, else `degraded`, else `compiler`) and `compilerVersion`, the compiler that made its current plan. A topic leaves the list once its new plan is current, not degraded and, asked with `compiler=true`, of the compiler in force; one degraded again stays, `ready`, and so does one another compiler made again. A listed topic that is `preparing` with nobody preparing it is dispatched again. `compiler` other than `true` or `false` is `400 malformed_request` |
| `POST /api/internal/lessons/replan` | For the pre-warm. Body `{ tenantId, topicId, compiler? }`. Plans the topic's current version again and asks a worker to prepare it (one paid compile), only when its current plan has an earlier shape or is degraded, or, with `compiler: true`, was made by a compiler other than `LIMITS.lesson.compilerVersion`; a degraded one on every call that finds it not being made. Answers `{ tenantId, topicId, version, status, started }`; `started` is false when it is already being made, an earlier-shape or other-compiler plan's last failure is more recent than `LIMITS.lesson.prepare.replanRetrySeconds` or its `replanAttempts` are spent, its re-plan for the compiler in force is already made (a worker of another release made it, so another compiler's plan is current), or its plan is one the worker teaches whole (and, with `compiler: true`, of the compiler in force). `404 not_found` for a topic with no current plan |
| `GET /api/internal/lessons/demo` | For the operator's `scripts/prepare-demo-lessons.mjs`, not the worker. `{ lessons: [{ id, title, lessonId, version, status, error }] }`: each lesson of the demo catalogue, `version` its PDF's SHA-256 and `lessonId` the bench lesson those bytes are, with that version's preparation; `status` is null for a PDF never registered. A lesson that is `preparing` with nobody preparing it is dispatched again |
| `POST /api/internal/lessons/demo` | For the same command. Body `{ id }`. Registers the demo lesson's PDF exactly as the home page's Start does (the bench lane) and asks a worker to prepare it when that leaves it `preparing`: a PDF never prepared or one whose preparation failed, one paid compile. Answers `{ id, lessonId, version, status, started }`; `started` is false for a lesson already ready. `404 not_found` for an id the catalogue does not hold; a PDF that cannot be read or stored answers as publishing does (`422`, `503`) |
| `POST /api/internal/session/{sessionId}/lesson` | Body `{ tenantId, status, error? }`. Reports the pinned lesson's preparation state for one session; `ready` unlocks Start lesson in the browser, and `failed` replaces the start card with "This lesson could not be prepared" and a way back to the lessons |
| `GET /api/internal/session/{sessionId}/checkpoint?tenantId=` | The current checkpoint, revision, lease generation, first-join time and deadline |
| `POST /api/internal/session/{sessionId}/checkpoint` | Body `{ tenantId, workerId, operationId, expectedRevision, leaseGeneration?, operation, checkpoint? }` with `operation` from `LIMITS.enums.checkpointOperation`: `claim` takes a new lease generation (and reopens a session that ended with a reason in `LIMITS.enums.resumableEndReason` before its deadline), `join` sets the first-join time and the deadline once, `save` stores a fenced checkpoint; a `save` with no `checkpoint` renews the lease and keeps the stored one. Optimistic concurrency on the revision, bounded by `LIMITS.materials.checkpoint.maxPayloadBytes`. Idempotent on `operationId`: the same body again answers the operation's receipt (revision, worker, lease generation, first-join time, deadline, `sessionEnded`, and a claim's `lastOpeningId`) with the checkpoint as stored when nothing has been written since, else `checkpoint: null`; a different body under it is `operation_conflict`. A session keeps its latest `LIMITS.materials.checkpoint.maxIdempotencyEntries` receipts, each for `LIMITS.materials.checkpoint.idempotencyRetentionSeconds` |
| `POST /api/internal/session/{sessionId}/turns` | Body `{ tenantId, turns }`: at most `LIMITS.session.journal.maxBatchTurns` rows of the session's turn journal, each `{ turnId, seq, at, role, kind, text, heard?, spoken?, interrupted?, beat?, targetId?, stage?, verdict?, action?, latencyMs? }` with `role` from `LIMITS.enums.turnRole` and `kind` from that role's kinds. The text is whole, never clipped. Idempotent on `(turnId, seq)`: a stored row is never written over; answers `{ accepted, duplicates, conflicts }`, where a conflict is a stored key sent with other words |
| `GET /api/session/{sessionId}/assets/{assetId}?tenantId=` | A lesson file or a learner upload for a live session |
| `POST /api/session/{sessionId}/end` | The session record: end reason (`LIMITS.enums.endReason`), duration, final cursor, metered cost rows, `capHit`, the lesson's written summary and the reply latency, and optionally `learnerRecord: { lessonPlanId, targets, preferences }` (at most `LIMITS.materials.checkpoint.maxPayloadBytes`). Answers `204`. This is what the cost view reads. While `LIMITS.lesson.pedagogy.learnerRecord` is true the learner record is merged into `learner_profile` for the session's own tenant and learner, replacing that lesson plan's entry; otherwise it is not stored |
| `POST /api/internal/retention/sweep` | Erases at most `LIMITS.privacy.sweepBatch` sessions older than `LIMITS.privacy.retentionDays`, and as many learner records not written for that long, and deletes at most `LIMITS.materials.checkpoint.receiptSweepBatch` checkpoint receipts older than `LIMITS.materials.checkpoint.idempotencyRetentionSeconds`; answers `{ erased, receipts, remaining }`. The `retention` service calls it every `LIMITS.privacy.sweepIntervalSeconds` and repeats while `remaining` is true |

## Development lane

`POST /api/dev/lesson-plan` takes a multipart form with a lesson PDF, optional recordings and images standing in for its links, and options, and starts a session for the uploader at once. In place of the PDF, the form field `demoLesson` names a lesson of the demo catalogue (`LIMITS.paths.demoCatalogue`, read from disk where the web app runs) by its id; its PDF's bytes take the upload's path, so a demo lesson prepared on the server ahead (`scripts/prepare-demo-lessons.mjs`) is found ready and starts at once. The id is looked up in the catalogue and never names a file: an id it does not hold is `404 demo_lesson_not_found`, and `demoLesson` with a file is `400 invalid_request`. The home page reads the catalogue on the server and shows each lesson's title, subject, level, minutes and summary, never its file. The upload is registered in its own bench tenant and prepared exactly as a published lesson is (ADR-038): a worker is asked to prepare it whenever registering leaves it `preparing`, a new PDF or one the reader in force reads again. It is behind the team-demo password wherever one is configured and answers `404` in production without one. It is not a student surface and is never offered to TCY's learners.
