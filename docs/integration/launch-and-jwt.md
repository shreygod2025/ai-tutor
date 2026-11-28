# TCY Online integration

The tutor is a session feature inside TCY Online's LAMP study planner. The [handoff index](README.md) is the entry point for TCY's engineers. Executable schemas in `packages/contracts` define the accepted fields; `limits.json` owns thresholds, enums and route templates. `docs/integration/integration-status.json` is the machine-checked record of what is admitted, deployed and jointly accepted.

## Contracts

| Surface | Contract | Schema |
|---|---|---|
| Lesson | `tcy.tutor.lesson.v1`: one PDF per TCY topic, published once and prepared once; a student launch names the `categoryId` and `topicId` | `packages/contracts/src/lessons.ts`, [the production pipeline](production-pipeline.md) |
| Web app → worker | `tcy.tutor.launch.v1` handoff, dispatched by `tcy.tutor.reference.v1` reference. Internal; TCY never sends it | `packages/contracts/src/session.ts`, `workers/agent/src/tutor_agent/launch.py` |

## Launch and entry

1. TCY's backend publishes each topic once: `POST /api/lessons` with `{categoryId, categoryName, topicId, topicName, pdfUrl, language?}` and its publishing Bearer credential. The credential decides the tenant. `GET /api/lessons/{topicId}` answers `preparing`, `ready` or `failed`, and asks for a lost prepare job again.
2. When a student taps the topic, TCY's backend builds the launch `{contractVersion, categoryId, topicId, durationMinutes, student, categoryName?, topicName?, plannerSessionId?, language?, pdfUrl?}` and a JWT that signs it. The student's browser posts both as a top-level form to `/api/session/launch`. The launch carries no lesson content and no answer key.
3. The tutor verifies the token, finds the newest version of the lesson that has not failed, pins the session to it, sets an HttpOnly cookie and redirects to the session. A lesson still `preparing` is prepared by that session's worker while the start screen waits; if preparation fails, the page says the lesson could not be prepared, with Back to lessons.
4. `pdfUrl` in a launch is read only when the tenant has no version of the lesson at all, so a launch can never replace a stored lesson.
5. The publishing credential and the signing key stay on TCY's backend. The tenant of the publishing credential and the token's `org` must be the same value. Tokens never go in a query string.

## Verified claims

| Claim | Rule |
|---|---|
| `iss`, `aud` | The configured TCY issuer; audience `ai-language-tutor` |
| `sub` | Matches `launch.student.id` |
| `org` | Sole authority for the tenant |
| `sid` | Matches `launch.plannerSessionId` when the launch carries one |
| `role` | `student` |
| `mode`, `locale` | `teach`; the launch's `language` when it carries one |
| `topicId` | Matches `launch.topicId` |
| `launchSha256` | SHA-256 of the recursively canonicalized `launch` object. Required in production |
| `iat`, `exp`, `jti` | Time claims under `LIMITS.jwt`; atomic replay claim in Redis |

A configured `PLATFORM_JWT_JWKS_URL` selects JWKS verification with the configured asymmetric algorithm; otherwise the configured HS256 secret is used. `NODE_ENV` does not enforce the choice, so a production deployment must set the JWKS URL.

Error codes and their HTTP statuses are `SESSION_ERROR_CODES` and `SESSION_ERROR_STATUS` in `packages/contracts/src/session.ts`. A field moving or changing name is a contract change in `packages/contracts`, never a silent rename.

## PDF publication

TCY authors one PDF per lesson, shared by every student. It carries the lesson in teaching order, the questions to ask with their answers, and each recording and image as an `https` link placed where it belongs; a picture drawn on a page is taken from the page itself. The link's host must be in `LIMITS.session.htmlIngestion.allowedHosts` or listed in `LESSON_ALLOWED_HOSTS`, and must return the file with no redirect. A linked file that cannot be fetched fails the publication. TCY publishes with separate server authentication; a student JWT cannot publish curriculum.

The lesson's version is the SHA-256 of the PDF's bytes. Publishing changed bytes under the same `topicId` creates a new version; sessions in progress stay on theirs. The authoring rules, limits and worked examples are in [the production pipeline](production-pipeline.md).

## Completion

Session notes and learning observations are scoped to the learner. Administrators use `/admin/costs` and its signed-admin-token API and CSV export; unpriced and unfinished sessions are explicit. Delivery of the session record to TCY is [debt.md](../debt.md) item 29.

## Erasing a learner's data

TCY's backend calls the tutor with an administrator's token: the same JWT as a student's, with `role` set to `admin`, sent as `Authorization: Bearer`. The token's `org` is the only tenant the call touches.

| Call | Does | Answers |
|---|---|---|
| `DELETE /api/privacy/student/{studentId}` | Erases every session of that learner, and their learner record | `{erased, inProgress}`: sessions erased, and sessions left because their lesson is still running |
| `DELETE /api/privacy/session/{sessionId}` | Erases one session | `{erased: 1}`; `404` when the session is not this tenant's; `409 session_in_progress` while its lesson runs |

Each token is good for one erasure of one target: mint a new one for every call. Erasing removes who the learner was, the lesson's summary, the launch TCY sent, the lesson's saved progress and the files they uploaded. The session's duration, cost and reply time stay, under the learner id `LIMITS.privacy.erasedStudentId`. Sessions older than `LIMITS.privacy.retentionDays` are erased the same way without a call. [privacy.md](../operations/privacy.md) has the detail.
