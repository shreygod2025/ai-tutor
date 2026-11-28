# Error codes

Every refusal the web app sends is JSON with a `code`. The status is fixed by the code, so a caller can switch on either. The `message` is fixed text written for a screen: it never carries a stack trace, a provider's words, a file name the caller sent, or a database address. Where a route answers with no body, the table says so.

The machine-readable surface is [openapi.yaml](openapi.yaml). The route-by-route reference is [api-reference.md](api-reference.md).

## Launching a session

`POST /api/session/launch` and `POST /api/session/initialize`. Body `{ code, message, sessionId? }`. The codes and statuses are `SESSION_ERROR_CODES` and `SESSION_ERROR_STATUS` in [`packages/contracts/src/session.ts`](../../packages/contracts/src/session.ts).

| Code | Status | Meaning | Who fixes it |
|---|---|---|---|
| `malformed_request` | 400 | The body does not match the launch contract: a field missing, misspelt, of the wrong type or not allowed; or `categoryId` is not the category the topic was published under. In production, also an unsigned launch | TCY, against [production-pipeline.md](production-pipeline.md#6-launch-a-student) |
| `token_invalid` | 401 | The signature does not verify with the configured key, or `iss` or `aud` is wrong | TCY: the signing key and the two claims |
| `token_expired` | 401 | `exp` has passed, or the token is older than `LIMITS.jwt.maxTtlSeconds` | TCY: mint at tap time; check the server clock |
| `token_claims_invalid` | 401 | A claim is missing or outside its allowed values | TCY, against the claims table |
| `jti_replay` | 401 | This `jti` was already used | TCY: a new `jti` per launch |
| `origin_not_allowed` | 403 | The browser's `Origin` is not the configured planner origin. Sent by the middleware before any handler runs | Both: `PLATFORM_ALLOWED_ORIGIN` must equal the planner's exact origin |
| `role_not_allowed` | 403 | The token's `role` is not `student`. An administrator's token opens no lesson | TCY |
| `launch_claims_mismatch` | 403 | The token and the launch disagree: `launchSha256`, `sub`, `topicId`, `sid`, `mode` or `locale` | TCY: sign the launch you send; check the fingerprint example |
| `lesson_plan_not_available` | 403 | The lesson was never published, or its newest version failed to prepare and no earlier one is ready | TCY: publish and wait for `ready` |
| `duplicate_init_body_mismatch` | 409 | The same `jti` arrived again with a different body | TCY |
| `request_too_large` | 413 | The body is over `LIMITS.upload.maxBytes` | TCY |
| `rate_limited` | 429 | More launches from one address than `LIMITS.rateLimit.sessionInitPerMinutePerIp`, or the tenant already has `LIMITS.rateLimit.maxConcurrentSessionsPerTenant` lessons running | Retry shortly |
| `auth_not_configured` | 503 | No verifier is configured on this deployment | Shiftora |
| `jwks_unavailable` | 503 | TCY's key set could not be fetched | TCY's JWKS endpoint; retry |
| `replay_store_unavailable` | 503 | Redis is unavailable, so replay protection and rate limiting cannot run. Admission is refused, never skipped | Shiftora; retry |
| `livekit_unavailable` | 503 | The room could not be created, the session context could not be stored, or the running-session count could not be read | Shiftora; retry |

The `launch` route answers the first two of these with `{ code }` only, since the form has no screen to read a message on; the browser is redirected on success.

## Publishing a lesson

`POST /api/lessons` (with or without `?validate=true`), `GET /api/lessons/{topicId}`, `POST /api/lessons/{topicId}/approve` and `POST /api/lessons/{topicId}/withdraw`. Body `{ code, message }`.

| Code | Status | Meaning |
|---|---|---|
| `unauthorized` | 401 | The key is missing or wrong, or lacks the scope the route needs: `prepare` to publish, read and withdraw, `review` to approve |
| `invalid_request` | 400 | A field is missing, misspelt or not allowed; or the `topicId` in the path is not a valid id |
| `json_required` | 415 | The body is not `application/json` |
| `request_too_large` | 413 | The body is over `LIMITS.materials.maxJsonBytes` |
| `not_found` | 404 | No version of this lesson exists in the credential's tenant; for approve, no document of the version named |
| `lesson_source_unavailable` | 422 | The PDF could not be fetched from `pdfUrl`: not an allowed host, a redirect, a non-2xx answer, or too slow |
| `not_a_pdf` | 422 | The bytes are not a PDF |
| `pdf_encrypted` | 422 | The PDF is password-protected |
| `pdf_too_large` | 422 | Over `LIMITS.upload.maxBytes` |
| `pdf_too_many_pages` | 422 | Over `LIMITS.materials.maxPdfPages` |
| `pdf_page_count_indeterminate` | 422 | The page count could not be read; re-save the PDF |
| `pdf_unreadable` | 422 | The PDF could not be parsed |
| `pdf_has_no_text` | 422 | No selectable text: a scan or a page that is one picture |
| `lesson_media_unavailable` | 422 | A linked recording or image could not be fetched, is over its byte cap, or is not a recording or image. The message names the link and the page |
| `lesson_too_many_links` | 422 | More than `LIMITS.session.media.maxAssets` linked files |
| `storage_unavailable` | 503 | The lesson's recordings and pictures could not be stored: the object store is unreachable or its bucket does not exist. Shiftora's side; publish again once storage is back |
| `persistence_unavailable` | 503 | The database or the object store is unavailable |

A lesson that fetched and parsed but could not be compiled is not a refusal: publishing answers `202 preparing`, and the status route later answers `failed` with `error` set. What the reader found that the publisher should fix but that does not stop publication (a play button with no link, a picture left out, text past the budget) is in the answer's `report.problems`, each with its page, the document's words and a severity.

## The session page

Routes the browser calls after launch, authenticated by the session cookie.

| Route | Code | Status | Meaning |
|---|---|---|---|
| `GET /api/session/{id}/bootstrap` | `unauthorized` | 401 | No cookie, a cookie for another session, or an expired one |
| | `session_not_found` | 404 | The session is not this learner's, or it ended and cannot be reopened: a reason outside `LIMITS.enums.resumableEndReason`, or its deadline has passed |
| | `persistence_unavailable` | 503 | The session context could not be read |
| `GET /api/assets/{assetId}` | no body | 401, 404, 503 | No cookie; not this session's asset; storage down |
| `POST /api/session/redispatch` | `verdict` field | see below | |

The redispatch route answers `{ verdict }`:

| Verdict | Status | Meaning |
|---|---|---|
| `ok` | 200 | The tutor was dispatched again |
| `unauthorized` | 401 | The room token does not verify or names another room |
| `unknown_session` | 404 | No dispatch is on record for this session |
| `expired` | 410 | The session's join window has closed |
| `too_soon` | 429 | Less than `LIMITS.session.tutorRedispatchMinIntervalSeconds` since the last attempt |
| `exhausted` | 429 | `LIMITS.session.tutorRedispatchMaxAttempts` attempts were already made |
| `unavailable` | 503 | The session context could not be read |

## Uploads

`POST /api/session/{id}/assets`. Body `{ error, code, reason }`; `code` repeats `reason`. The vocabulary is `UPLOAD_REASONS` in [`apps/web/lib/storage/uploadErrors.ts`](../../apps/web/lib/storage/uploadErrors.ts).

| Reason | Status | Meaning |
|---|---|---|
| `upload_unauthorized` | 401 | No valid session cookie |
| `upload_forbidden` | 403 | The cookie is for another session |
| `upload_invalid_target` | 403 | The session or tenant id is not a usable storage key |
| `upload_empty_body` | 400 | No bytes |
| `upload_too_large` | 413 | Over `LIMITS.upload.maxBytes`, by declared length or by count |
| `upload_mime_not_allowed` | 415 | The sniffed type is not in `LIMITS.upload.allowedMimeTypes`. The `Content-Type` header is ignored |
| `pdf_too_many_pages` | 422 | Over `LIMITS.upload.maxPdfPages` |
| `pdf_page_count_indeterminate` | 422 | The page count could not be read; re-save the PDF |
| `pdf_encrypted` | 422 | Password-protected |
| `upload_storage_unavailable` | 503 | The bytes validated and storage refused them |

## Administration

`GET /api/admin/session-costs`, `DELETE /api/privacy/session/{id}`, `DELETE /api/privacy/student/{id}`. Body `{ code, message }`.

| Code | Status | Meaning |
|---|---|---|
| `unauthorized` | 401 | No bearer token, or one that does not verify |
| `unauthorized` | 403 | The token verifies but its `role` is not `admin` |
| `invalid_request` | 400 | A malformed `cursor`, session id or learner id |
| `token_used_for_another_action` | 409 | This token's `jti` was already claimed for a different erasure. Mint one token per action |
| `session_not_found` | 404 | The session is not in the administrator's tenant |
| `session_in_progress` | 409 | The session's lesson is still running. Erasure waits; it never interrupts |
| `auth_unavailable` | 503 | The key set or the replay store is unavailable |
| `persistence_unavailable` | 503 | The database is unavailable |

A cost read may reuse a valid administrator token. An erasure claims the token once.

## The notes download

`GET /api/session/{sessionId}/notes` and `GET /api/admin/sessions/{sessionId}/notes`. Body `{ code, message }`.

| Code | Status | Meaning | Who fixes it |
|---|---|---|---|
| `unauthorized` | 401 | No session cookie, or one for another session; for the administrator's route, no valid admin token | The learner reopens the lesson page; the administrator signs in again |
| `session_not_found` | 404 | The session is not this learner's, or does not exist in the administrator's tenant | Check the session id |
| `notes_not_available` | 404 | The session is pinned to no prepared lesson, so there is nothing to make notes from | Only a session that never reached a lesson |
| `persistence_unavailable` | 503 | The database or the object store could not be read | Shiftora |

## Worker-only routes

Behind `WORKER_SHARED_SECRET`. Never reachable by TCY or a browser. Body `{ code, message }` unless noted.

| Code | Status | Where | Meaning |
|---|---|---|---|
| `worker_unauthorized` | 401 | every internal route | The shared secret is missing or wrong |
| `malformed_request` | 400 | every internal route | The body, a path id or a query parameter failed validation (for lessons replan, `compiler` other than `true` or `false`); for lessons complete, also a `ready` blueprint whose `schemaVersion` is not `LIMITS.lesson.blueprintSchemaVersion` |
| `json_required` | 415 | JSON routes | The body is not `application/json` |
| `request_too_large` | 413 | checkpoint, complete, turns | Over `LIMITS.materials.checkpoint.maxPayloadBytes`, `LIMITS.upload.maxBytes` or `LIMITS.materials.maxJsonBytes` |
| `not_found` | 404 | lessons claim, lessons asset, lessons replan, lessons demo | No such lesson version or file; for lessons replan, a topic with no current plan; for lessons demo, an id the demo catalogue does not hold |
| `session_not_found` | 404 | context, checkpoint, lesson status, turns | No session with this id in this tenant; for turns, also an erased session |
| `session_mismatch` | 403 | end | The body names another session than the path |
| `worker_lease_lost` | 409 | lessons complete, checkpoint | Another worker took the lesson lease or the session generation |
| `worker_lease_held` | 409 | checkpoint claim | Another worker holds a live lease on the session |
| `checkpoint_conflict` | 409 | checkpoint save | `expectedRevision` is not the current revision |
| `operation_conflict` | 409 | checkpoint | The same `operationId` arrived again with a different body |
| `session_expired` | 410 | checkpoint claim, join | The session's deadline has passed |
| `persistence_unavailable` | 503 | every internal route | The database or storage is unavailable |

The asset routes under this heading answer status only, with no body.

## Development lane

`POST /api/dev/lesson-plan`, present on development and team-demo deployments only. The same codes answer an upload and a demo lesson (`demoLesson`).

| Code | Status | Meaning |
|---|---|---|
| no body | 404 | Production without the team-demo credential |
| no body, `WWW-Authenticate: Basic` | 401 | The team-demo password is required |
| `invalid_request` | 400 | No PDF attached, too many files beside it, a demo lesson sent with a file, or unreadable options |
| `demo_lesson_not_found` | 404 | `demoLesson` names no lesson of the demo catalogue (`LIMITS.paths.demoCatalogue`) |
| `upload_too_large` | 413 | The PDF or the attached files are over their caps |
| any publishing PDF or link code | 422 | As in the publishing table |
| `lesson_plan_not_teachable` | 422 | The PDF parsed but could not be compiled into a lesson |
| `storage_unavailable` | 503 | The PDF's pictures or recordings could not be stored; as in the publishing table |
| `demo_lesson_unavailable` | 503 | The catalogue names the demo lesson, but its PDF cannot be read on this deployment |
| `auth_not_configured` | 503 | No signing secret on this deployment |
