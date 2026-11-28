import { randomUUID } from "node:crypto";
import { NextResponse } from "next/server";
import { SignJWT } from "jose";
import { LIMITS } from "@tutor/contracts";
import { z } from "zod";

import { initializeSession } from "@/lib/session/initializeSession";
import { serverEnv } from "@/lib/config";
import { registerBenchLesson, type BenchLessonSource } from "@/lib/dev/benchLesson";
import { demoAccessDenied, demoAccessEnabled, hasDemoAccess } from "@/lib/dev/demoAccess";
import { findDemoLesson, readDemoLessonPdf } from "@/lib/dev/demoLessons";
import { UPLOAD_TENANT_ID } from "@/lib/dev/uploadedLesson";
import { LessonOptionsSchema } from "@/lib/dev/lessonOptions";
import { LessonPdfError } from "@/lib/lessonPlan/extractPdfLesson";
import { lessonLaunch } from "@/lib/lessons/openLesson";
import { LessonRegistrationError, LessonStorageError } from "@/lib/lessons/registerLesson";

/**
 * Teach an uploaded lesson-plan PDF, or one of the demo lessons.
 *
 * ADR-038. This is the bench lane: in production TCY publishes a lesson PDF once and
 * launches each student into it by `topicId`. Here a colleague uploads one and hears
 * the tutor teach it immediately, so they can try lesson templates and tell us what
 * the parser should understand.
 *
 * ACCESS. Under `/api/dev/`, so the middleware demands the team-demo credential
 * whenever one is configured, and the route refuses outright in production when
 * one is not. It is not a student surface: nothing here is stored, approved or
 * offered to anyone but the uploader's own session.
 *
 * ONE PREPARE PATH. The upload is registered as a lesson in its own bench tenant and
 * prepared exactly as a published lesson is (`registerBenchLesson`): read once, the files
 * it links stored, the blueprint compiled once and kept, and a worker asked to prepare it
 * whenever registering leaves it preparing (a new PDF, or one the reader in force reads
 * again). The same PDF uploaded again starts at once. The PDF's bytes, its text and the
 * files it links are kept under the bench tenant, which no TCY launch can read.
 *
 * A DEMO LESSON. The form field `demoLesson` names a lesson of the demo catalogue
 * (`LIMITS.paths.demoCatalogue`) in place of a `file`: its PDF's bytes take the same path,
 * so a demo lesson prepared on the server ahead (`scripts/prepare-demo-lessons.mjs`)
 * starts at once. The id is looked up in the catalogue; a request never names a file.
 *
 * LINKED FILES. A recording or image the PDF links is fetched from its link, as for a
 * published lesson. An uploader who has those files on their own machine attaches them
 * beside the PDF: a link whose file name matches an attached file is read from the
 * attachment. The link itself must still be an `https` link to an allowed host.
 */
/** The picker's controls. */
const OptionsSchema = LessonOptionsSchema;

const DEFAULT_MINUTES = 20;

const READY = LIMITS.enums.lessonStatus[1];

function refuse(code: string, message: string, status = 400) {
  return NextResponse.json({ code, message }, { status, headers: { "Cache-Control": "no-store" } });
}

/** The PDF to teach, from the form: a demo lesson's or the upload's. A `Response` refuses. */
async function lessonSource(form: FormData): Promise<BenchLessonSource | Response> {
  const demoLesson = form.get("demoLesson");
  const file = form.get("file");
  const attached = new Map<string, File>();
  for (const item of form.getAll("media")) {
    if (item instanceof File && item.size > 0) attached.set(item.name.toLowerCase(), item);
  }

  if (demoLesson !== null) {
    if (file !== null || attached.size > 0) {
      return refuse("invalid_request", "choose a demo lesson or a PDF of your own, not both");
    }
    const demo = await findDemoLesson(demoLesson);
    if (!demo) return refuse("demo_lesson_not_found", "that demo lesson is not available", 404);
    try {
      return { bytes: await readDemoLessonPdf(demo), title: demo.title };
    } catch (error) {
      console.warn(`[lesson-plan] demo lesson ${demo.id} unreadable: ${String(error)}`);
      return refuse("demo_lesson_unavailable", "that demo lesson cannot be opened right now", 503);
    }
  }

  if (!(file instanceof File)) return refuse("invalid_request", "no lesson plan PDF was attached");
  if (file.size > LIMITS.upload.maxBytes) {
    return refuse("upload_too_large", "that lesson plan PDF is too large", 413);
  }
  if (attached.size > LIMITS.session.media.maxAssets) {
    return refuse("invalid_request", "too many files were attached beside the PDF");
  }
  /** A link's bytes: the attached file of the same name, else the link itself. */
  const fetchLinked: typeof fetch = async (input, init) => {
    const name = decodeURIComponent(new URL(String(input)).pathname.split("/").pop() ?? "");
    const linked = attached.get(name.toLowerCase());
    return linked ? new Response(linked) : fetch(input, init);
  };
  return {
    bytes: new Uint8Array(await file.arrayBuffer()),
    // A PDF with no heading of its own is named after the file.
    untitledName: file.name.replace(/\.pdf$/i, "").replace(/[_-]+/g, " ").trim() || undefined,
    fetchImpl: fetchLinked,
  };
}

export async function POST(request: Request) {
  if (process.env.NODE_ENV === "production" && !demoAccessEnabled()) {
    return new Response(null, { status: 404 });
  }
  if (demoAccessEnabled() && !hasDemoAccess(request)) return demoAccessDenied();

  // Declared length first, before a byte is buffered: Content-Length is
  // attacker-supplied, so it is a cheap early refusal and never the only one.
  const declared = Number(request.headers.get("content-length") ?? "");
  if (
    Number.isFinite(declared) &&
    declared > LIMITS.upload.maxBytes * 2 + LIMITS.session.media.maxTotalBytes
  ) {
    return refuse("upload_too_large", "that file is too large", 413);
  }

  let form: FormData;
  try {
    form = await request.formData();
  } catch {
    return refuse("invalid_request", "the upload could not be read");
  }

  let options: z.infer<typeof OptionsSchema>;
  try {
    const raw = form.get("options");
    options = OptionsSchema.parse(typeof raw === "string" && raw ? JSON.parse(raw) : {});
  } catch {
    return refuse("invalid_request", "the lesson options are not valid");
  }

  const source = await lessonSource(form);
  if (source instanceof Response) return source;

  const durationSeconds =
    (options.durationMinutes ?? DEFAULT_MINUTES) * LIMITS.session.secondsPerMinute;

  let launch;
  let extracted;
  let lesson;
  try {
    ({ lesson, extracted } = await registerBenchLesson(source));
    launch = lessonLaunch(lesson, {
      studentId: `bench-${lesson.lesson_id}`,
      displayName: options.learnerName,
      durationSeconds,
    });
  } catch (error) {
    if (error instanceof LessonPdfError || error instanceof LessonRegistrationError) {
      return refuse(error.code, error.message, 422);
    }
    // Storage down is our outage, not a fault in the document: said so, as a 503.
    if (error instanceof LessonStorageError) return refuse(error.code, error.message, 503);
    // The uploader chose this document, so they are the right person to hear
    // that it could not be turned into a lesson — but not to receive the
    // exception text, which can carry document content.
    console.warn(`[lesson-plan] compile refused: ${String(error)}`);
    return refuse(
      "lesson_plan_not_teachable",
      "this PDF could not be turned into a lesson; if it has readable text, this is a bug on our side",
      422,
    );
  }

  const secret = serverEnv.PLATFORM_JWT_HS_SECRET;
  if (!secret) return refuse("auth_not_configured", "session signing is not configured", 503);
  const now = Math.floor(Date.now() / 1000);
  const platformToken = await new SignJWT({
    sub: launch.student.id,
    sid: `bench-${randomUUID()}`,
    org: UPLOAD_TENANT_ID,
    role: "student",
    mode: launch.mode,
    lessonPlanId: launch.lessonPlanId,
    topicId: launch.topicId,
    locale: launch.locale,
  })
    .setProtectedHeader({ alg: "HS256" })
    .setIssuer(serverEnv.PLATFORM_JWT_ISSUER)
    .setAudience(serverEnv.PLATFORM_JWT_AUDIENCE)
    .setIssuedAt(now)
    .setExpirationTime(now + LIMITS.jwt.maxTtlSeconds)
    .setJti(randomUUID())
    .sign(new TextEncoder().encode(secret));

  console.info(
    `[lesson-plan] teaching ${source.title ? "demo" : "upload"} lesson=${launch.lessonPlanId} version=${lesson.version.slice(0, 12)} ` +
      `pages=${extracted.pageCount} withText=${extracted.pages.length} truncated=${extracted.truncated}`,
  );

  return initializeSession(
    new Request(new URL(LIMITS.paths.sessionInitialize, request.url), {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        platformToken,
        launch,
        clientCapabilities: {
          supportsAudioWorklet: true,
          supportsWebWorker: true,
          devicePixelRatio: 1,
        },
      }),
    }),
    options.preferences,
    { allowLocalContract: true, lessonReady: lesson.status === READY },
  );
}
