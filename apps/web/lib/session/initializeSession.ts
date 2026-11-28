/**
 * Session initialization: the one place a launch becomes a live room.
 *
 * WHY THIS IS NOT IN THE ROUTE FILE. A Next.js App Router route module may export
 * only its HTTP handlers, and Next generates a type that says so — an extra export
 * makes `tsc` fail against `.next/types` whenever those types were last written by
 * the dev server. The implementation lives here; the route file exports `POST`
 * alone, and the bench upload route calls this in-process.
 *
 * TWO SHAPES. A lesson launch (`LessonLaunchRequestSchema`): TCY's study planner
 * names a published lesson, and the server opens it. A normalized launch
 * (`InitializeSessionRequestSchema`): the launch the worker reads, built by a broker
 * in this process from a lesson it registered itself. Both are verified by the same
 * JWT rules. In production only a signed lesson launch is admitted over HTTP.
 */
import { randomUUID } from "node:crypto";
import { NextResponse } from "next/server";
import {
  InitializeSessionRequestSchema,
  canonicalLaunchJson,
  InitializeSessionResponseSchema,
  LessonLaunchRequestSchema,
  LIMITS,
  llmProviderSchema,
  sessionErrorBody,
  sessionErrorStatus,
  type LaunchPayload,
  type LessonRef,
  type SessionErrorCode,
  type SessionPreferences,
} from "@tutor/contracts";
import { AuthError, verifyPlatformJwt } from "@/lib/auth/verifyPlatformJwt";
import { bodyDigest } from "@/lib/auth/jtiReplayStore";
import { allowSessionInit } from "@/lib/auth/rateLimit";
import { saveSessionContext } from "@/lib/db/sessionContext";
import { countRunningSessions, insertSessionRecord } from "@/lib/db/sessions";
import { mintLiveKitRoom } from "@/lib/livekit/mintRoomToken";
import { mintSessionAccess, SESSION_ACCESS_COOKIE } from "@/lib/auth/sessionAccess";
import { LessonNotAvailableError, lessonLaunch, openLesson } from "@/lib/lessons/openLesson";
import { bindSessionLesson } from "@/lib/lessons/repository";
import { getStorage } from "@/lib/storage/storage";
import { ServiceError, readBoundedText } from "@/lib/lessons/http";

const [PREPARING, READY] = LIMITS.enums.lessonStatus;

/**
 * AuthError -> BP2a section 8. Every row is a deliberate statement about who is
 * broken: the four 401s say the token is bad, the 409 says the same jti came
 * back carrying a different body, and the three 503s say WE are broken — our
 * configuration, our replay cache, or TCY's key set — and none of those may be
 * reported to TCY as an invalid token.
 */
const AUTH_ERROR_CODES: Record<AuthError["code"], SessionErrorCode> = {
  INVALID_TOKEN: "token_invalid",
  EXPIRED: "token_expired",
  CLAIM_MISMATCH: "token_claims_invalid",
  JTI_REPLAY: "jti_replay",
  DUPLICATE_INIT: "duplicate_init_body_mismatch",
  CONFIG: "auth_not_configured",
  JWKS_UNAVAILABLE: "jwks_unavailable",
  REPLAY_STORE_UNAVAILABLE: "replay_store_unavailable",
};

/** UI-safe text. Never the exception's own message. */
const AUTH_ERROR_MESSAGES: Record<AuthError["code"], string> = {
  INVALID_TOKEN: "the platform token is not valid",
  EXPIRED: "the platform token has expired",
  CLAIM_MISMATCH: "the platform token claims are not acceptable",
  JTI_REPLAY: "this launch token has already been used",
  DUPLICATE_INIT: "this launch token was already used for a different request",
  CONFIG: "session authentication is not configured",
  JWKS_UNAVAILABLE: "the platform key set is unavailable; retry shortly",
  REPLAY_STORE_UNAVAILABLE: "the replay cache is unavailable; retry shortly",
};

/**
 * Every failure leaves through here, so BP2a section 8's body shape
 * (`{ code, message, sessionId? }`) is structural rather than remembered, and
 * the status always matches the code.
 *
 * `message` is written here and never taken from an exception. A Zod path, a
 * LiveKit SDK message or a Postgres DSN fragment reaching the client would
 * break BP2a's "message is safe for UI; no stack traces", so the exception goes
 * to the server log as `detail` instead.
 */
function fail(code: SessionErrorCode, message: string, detail?: unknown): NextResponse {
  if (detail !== undefined) {
    console.warn(`[session] init refused code=${code}: ${String(detail)}`);
  }
  return NextResponse.json(sessionErrorBody(code, message), { status: sessionErrorStatus(code) });
}

/** First hop of X-Forwarded-For. The rate-limit key, and nothing else. */
function clientKey(request: Request): string {
  const forwarded = request.headers.get("x-forwarded-for");
  return forwarded?.split(",")[0]?.trim() || "unknown";
}

/**
 * What a launch with no `preferences` gets: the configured model, and no speaker,
 * which the worker reads as the configured one (`session.providers`).
 */
function defaultPreferences(): SessionPreferences {
  return { llmProvider: llmProviderSchema.parse(LIMITS.session.providers.llm.provider) };
}

/**
 * The session initializer, callable in-process.
 *
 * `localPreferences`: only a server-side broker on this machine supplies it, so a
 * learner's voice and model choice can ride along with a launch contract that has
 * no field for them. A request that arrives over HTTP never sets it, and therefore
 * can never inject browser overrides into a signed TCY launch.
 */
export interface LocalInitializeOptions {
  /**
   * Admit the normalized launch in production.
   *
   * ONLY a server-side broker in this app sets this, and only for a launch this
   * server built itself from a lesson it registered — today that is the bench
   * upload route. The production gate below exists so that a REQUEST cannot push
   * an unsigned launch through; an object we constructed in-process is not a
   * request, and the route that does it is behind the team-demo credential on
   * both the middleware and its own check.
   *
   * It is a parameter rather than a header or an env flag on purpose: there is
   * no way to set it from outside this process.
   */
  allowLocalContract?: boolean;
  /**
   * The broker's lesson is prepared already. Absent or false, the session's room waits for
   * its learner as long as a preparation can take (`sessionRoomOptions`).
   */
  lessonReady?: boolean;
}

export async function initializeSession(
  request: Request,
  localPreferences?: Pick<SessionPreferences, "llmProvider" | "rumikVoice">,
  localOptions?: LocalInitializeOptions,
) {
  try {
    // 429 first: it is the cheapest decision and the one that has to hold when
    // everything else is under load. The counter itself is W5 — see the
    // INTEGRATION POINT in lib/auth/rateLimit.ts.
    try {
      if (!(await allowSessionInit(clientKey(request)))) {
        return fail("rate_limited", "too many session launches; retry shortly");
      }
    } catch {
      return fail("replay_store_unavailable", "launch coordination is unavailable; retry shortly");
    }

    // 413. The declared length is checked before the body is read, and the real
    // length after, because Content-Length is attacker-supplied.
    //
    // The launch body is not an upload, and BP2a section 8's 413 row is about
    // uploads. This is the same status for the same reason — a request too
    // large to process — reusing the only byte cap the contract owns, so that a
    // multi-megabyte body cannot be buffered on the auth path. The upload 413
    // (`upload_too_large`, same helper, same body shape) belongs to the assets route.
    const declared = Number(request.headers.get("content-length") ?? "");
    if (Number.isFinite(declared) && declared > LIMITS.upload.maxBytes) {
      return fail("request_too_large", "request body is too large");
    }
    const raw = await readBoundedText(request, LIMITS.upload.maxBytes);
    if (Buffer.byteLength(raw, "utf8") > LIMITS.upload.maxBytes) {
      return fail("request_too_large", "request body is too large");
    }

    // The digest is over the RAW text, never a re-serialised object: JSON key
    // order would otherwise decide whether a retry is a 409.
    const digest = bodyDigest(raw);

    let parsedJson: unknown;
    try {
      parsedJson = JSON.parse(raw);
    } catch (err) {
      return fail("malformed_request", "request body does not match the launch contract", err);
    }

    // A lesson launch names a stored topic: `{ categoryId, topicId, student, durationMinutes }`.
    const lessonRequest = LessonLaunchRequestSchema.safeParse(parsedJson);
    if (
      process.env.NODE_ENV === "production" &&
      !lessonRequest.success &&
      !localOptions?.allowLocalContract
    ) {
      return fail("malformed_request", "production launches require a signed lesson launch");
    }
    const normalizedRequest = InitializeSessionRequestSchema.safeParse(parsedJson);
    let platformToken: string;
    if (lessonRequest.success) {
      platformToken = lessonRequest.data.platformToken;
    } else if (normalizedRequest.success) {
      platformToken = normalizedRequest.data.platformToken;
    } else {
      return fail("malformed_request", "request body does not match the launch contract");
    }

    // docs/operations/security.md "Session init, in order" steps 1-5 happen inside here,
    // in that order. Steps 6-9 follow below. Deliberately before the lesson is
    // opened: an unauthenticated caller cannot make this server fetch a PDF.
    const claims = await verifyPlatformJwt(platformToken, { bodyDigest: digest });

    if (lessonRequest.success) {
      const requested = lessonRequest.data.launch;
      // The token signs the launch, so a browser that carries it cannot change the lesson,
      // the learner or the length. Production refuses a launch the token does not sign.
      const signed = claims.launchSha256;
      const actual = bodyDigest(canonicalLaunchJson((parsedJson as { launch: unknown }).launch));
      if (signed ? signed !== actual : process.env.NODE_ENV === "production") {
        return fail("launch_claims_mismatch", "signed launch digest does not match the launch");
      }
      if (claims.topicId !== requested.topicId) {
        return fail("launch_claims_mismatch", "launch.topicId must match the platform token");
      }
      if (claims.sub !== requested.student.id) {
        return fail("launch_claims_mismatch", "launch.student.id must match the platform token");
      }
      if (requested.plannerSessionId && claims.sid !== requested.plannerSessionId) {
        return fail("launch_claims_mismatch", "launch.plannerSessionId must match the platform token");
      }
      if (claims.mode !== LIMITS.enums.mode[0]) {
        return fail("launch_claims_mismatch", "a lesson launch is a teach launch");
      }
    }

    // Step 8: enforce the role. A student gets a mic session; an admin gets the
    // cost surface. Neither gets the other.
    if (claims.role !== "student") {
      return fail("role_not_allowed", "this token does not open a tutor session");
    }

    // Step 7: the launch body must agree with the signed claims. Each is an
    // authorization decision — the token does not authorize THIS launch — so
    // each is a 403 with its own message.
    if (normalizedRequest.success && normalizedRequest.data.launch.mode !== claims.mode) {
      return fail("launch_claims_mismatch", "launch.mode must match the platform token");
    }
    if (claims.mode === "teach" && !(lessonRequest.success ? claims.topicId : claims.lessonPlanId)) {
      return fail(
        "launch_claims_mismatch",
        lessonRequest.success ? "topicId is required for a lesson launch" : "lessonPlanId is required for a teach launch",
      );
    }
    if (
      claims.lessonPlanId &&
      normalizedRequest.success &&
      normalizedRequest.data.launch.lessonPlanId &&
      claims.lessonPlanId !== normalizedRequest.data.launch.lessonPlanId
    ) {
      return fail("launch_claims_mismatch", "launch.lessonPlanId must match the platform token");
    }

    // The request's `preferences` was validated by the normalized request schema;
    // a lesson launch carries none. A broker's local choice wins over both.
    const preferences: SessionPreferences = {
      ...defaultPreferences(),
      ...((normalizedRequest.success ? normalizedRequest.data.preferences : undefined) ?? {}),
      ...(localPreferences ?? {}),
    };

    const tenantId = claims.org;
    // A tenant's lessons in progress are bounded: every one of them is spending.
    try {
      if ((await countRunningSessions(tenantId)) >= LIMITS.rateLimit.maxConcurrentSessionsPerTenant) {
        return fail("rate_limited", "too many lessons are running; retry shortly");
      }
    } catch (err) {
      return fail("livekit_unavailable", "the session service is unavailable; retry shortly", err);
    }
    const sessionId = randomUUID();
    let launch: LaunchPayload;
    /** The stored lesson this session is pinned to, when the launch named one. */
    let pinned: LessonRef | undefined;
    /** The plan that lesson is taught from; null while its first plan is prepared. */
    let pinnedPlan: string | null = null;
    /** TCY's category of that lesson, kept on the session record for the cost export. */
    let category: { id: string; name: string } | undefined;
    if (lessonRequest.success) {
      const requested = lessonRequest.data.launch;
      try {
        const { lesson, planId } = await openLesson(tenantId, requested, () => ({ storage: getStorage() }));
        pinnedPlan = planId;
        // The planner cannot launch a topic under another exam than it was published in.
        if (lesson.category_id && lesson.category_id !== requested.categoryId) {
          return fail("malformed_request", "launch.categoryId does not match the published topic");
        }
        category = {
          id: lesson.category_id || requested.categoryId,
          name: lesson.category_name || requested.categoryName || "",
        };
        launch = lessonLaunch(lesson, {
          studentId: requested.student.id,
          displayName: requested.student.name,
          durationSeconds: requested.durationMinutes * LIMITS.session.secondsPerMinute,
          locale: requested.language ?? claims.locale,
          lessonPlanId: requested.topicId,
        });
        pinned = launch.lesson;
      } catch (err) {
        if (err instanceof LessonNotAvailableError) {
          return fail("lesson_plan_not_available", err.message);
        }
        return fail("lesson_plan_not_available", "the lesson could not be opened", err);
      }
    } else if (normalizedRequest.success) {
      launch = normalizedRequest.data.launch;
      // Only a broker in this process may pin a session to a lesson it registered itself.
      if (launch.lesson && !localOptions?.allowLocalContract) {
        return fail("malformed_request", "a lesson reference is resolved by the server, never sent");
      }
      pinned = launch.lesson;
    } else {
      return fail("malformed_request", "request body does not match the launch contract");
    }

    if (launch.student.id !== claims.sub) {
      return fail("launch_claims_mismatch", "launch.student.id must match the platform token");
    }
    if (launch.locale !== claims.locale) {
      return fail("launch_claims_mismatch", "launch.locale must match the platform token");
    }

    // The worker reads the model and the speaker from the launch it is dispatched with, so
    // they are placed before the dispatch and not after. The request's own
    // `launch.preferences` yields to the top-level field the contract names.
    launch = { ...launch, preferences };

    const lessonTitle = launch.topicTitle?.trim() || undefined;
    // First name only: the chat panel labels the learner's turns with it.
    const studentFirstName = launch.student.displayName?.trim().split(/\s+/)[0] || undefined;

    const sessionRecord = {
      sessionId,
      tenantId,
      userId: claims.sub,
      hostSessionId: claims.sid,
      mode: claims.mode,
      lessonPlanId: claims.lessonPlanId ?? launch.lessonPlanId ?? null,
      topicId: claims.topicId ?? launch.topicId ?? null,
      topicTitle: launch.topicTitle ?? null,
      categoryId: category?.id ?? null,
      categoryName: category?.name ?? null,
      locale: claims.locale,
      characterProfileId: claims.characterProfileId ?? null,
    };
    // Must agree with `mintRoomToken`: a session pinned to a lesson is dispatched BY
    // REFERENCE (session id only), and the worker reads the launch back from the
    // session context, so the context is written before the dispatch is made.
    if (pinned) {
      try {
        if (!(await insertSessionRecord(sessionRecord))) throw new Error("session record persistence unavailable");
        await saveSessionContext(
          { contractVersion: LIMITS.session.launchContractVersion, sessionId, tenantId, studentId: claims.sub, launch },
          sessionId,
          claims.launchSha256 ?? digest,
        );
        // The pin is what lets this session's browser and worker read the lesson's files.
        await bindSessionLesson(sessionId, tenantId, pinned.lessonId, pinned.version, pinnedPlan);
      } catch {
        return fail("livekit_unavailable", "authorized session context could not be persisted");
      }
    }

    let room;
    try {
      room = await mintLiveKitRoom({
        sessionId,
        tenantId,
        // Same template the worker uses to wait for this participant before greeting.
        identity: LIMITS.livekit.studentIdentityTemplate.replace("{studentId}", claims.sub),
        handoff: {
          contractVersion: LIMITS.session.launchContractVersion,
          sessionId,
          tenantId,
          studentId: claims.sub,
          launch,
        },
        // A TCY launch of a topic with no plan yet, or a broker's lesson not yet prepared:
        // its tutor prepares the lesson, or waits for it, before the learner can join.
        lessonPreparing:
          pinned !== undefined &&
          (lessonRequest.success ? pinnedPlan === null : localOptions?.lessonReady !== true),
      });
    } catch (err) {
      // BP2a section 8: "LiveKit or worker attach unhealthy". A 503 with a UI-safe
      // message, never the SDK's own text, which would name the SFU host.
      return fail("livekit_unavailable", "the session service is unavailable; retry shortly", err);
    }

    const payload = {
      sessionId,
      roomName: room.roomName,
      livekitUrl: room.livekitUrl,
      livekitToken: room.token,
      identity: room.identity,
      expiresAt: room.expiresAt,
      syncEpochOriginUs: String(Date.now() * 1000),
      tenantId,
      lessonPlanId: claims.lessonPlanId ?? launch.lessonPlanId ?? null,
      mode: claims.mode,
      characterProfileId: claims.characterProfileId ?? null,
      features: {
        bargeInMsTarget: LIMITS.session.bargeInMsTarget,
        canvasTopic: "tutor.canvas.v1" as const,
        audioSyncTopic: "tutor.audio.sync.v1" as const,
        characterTopic: "tutor.character.v1" as const,
        controlTopic: "tutor.control.v1" as const,
      },
      preferences,
      lessonTitle,
      studentFirstName,
      // The browser may start from this payload without asking the bootstrap (the upload
      // lane keeps it in sessionStorage). A pinned lesson is `preparing` until the worker
      // reports, so the page asks the bootstrap until the lesson is ready or has failed.
      lessonStatus: { state: pinned ? PREPARING : READY },
    };

    const response = InitializeSessionResponseSchema.parse(payload);

    // Session record (BP13 section 2.1). Written AFTER the payload is built so
    // that database latency cannot push `syncEpochOriginUs` — the origin all
    // three clocks are measured from — later than the room it belongs to.
    //
    // Deliberately unguarded: `insertSessionRecord` never throws and returns
    // false on failure, so a Postgres that is down or simply unconfigured logs
    // loudly and the session proceeds. A demo must not die because a container
    // was not started. The full rationale, and where it stops applying, is at
    // the top of apps/web/lib/db/sessions.ts.
    //
    // Awaited rather than fire-and-forget: an invocation can be frozen the
    // moment the response is returned, which would silently drop the write.
    //
    // tenantId is `claims.org` and nothing else (P-R02) — never the request body.
    if (!pinned) await insertSessionRecord(sessionRecord);

    const result = NextResponse.json(response);
    result.cookies.set(
      SESSION_ACCESS_COOKIE,
      await mintSessionAccess({
        sessionId,
        tenantId,
        studentId: claims.sub,
      }),
      {
        httpOnly: true,
        sameSite: "strict",
        secure: new URL(request.url).protocol === "https:",
        path: "/api",
        maxAge: LIMITS.livekit.tokenTtlSeconds,
      },
    );
    return result;
  } catch (err) {
    if (err instanceof ServiceError && err.status === 413) return fail("request_too_large", "request body is too large");
    if (err instanceof AuthError) {
      return fail(AUTH_ERROR_CODES[err.code], AUTH_ERROR_MESSAGES[err.code], err.message);
    }
    return fail("malformed_request", "the session could not be initialized", err);
  }
}
