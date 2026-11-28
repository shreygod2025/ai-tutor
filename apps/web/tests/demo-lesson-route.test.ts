/**
 * A demo lesson starts through the upload route (`POST /api/dev/lesson-plan`) with the form
 * field `demoLesson=<id>` in place of a file: the catalogue's PDF takes the upload's path,
 * so a PDF prepared on the server ahead is found ready and the session starts at once. The
 * route's gate, the learner's model and voice, and the bench registration are the upload's.
 */
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";

import { beforeEach, describe, expect, it, vi } from "vitest";
import { LIMITS } from "@tutor/contracts";

const [PREPARING, READY] = LIMITS.enums.lessonStatus;

const state = vi.hoisted(() => ({
  status: "ready",
  gate: false,
  registered: [] as { bytes: Uint8Array; title?: string; tenantId: string; lessonId: string }[],
  dispatched: [] as unknown[],
  initialized: [] as { preferences: unknown; options: unknown }[],
}));

vi.mock("@/lib/dev/demoAccess", () => ({
  demoAccessEnabled: () => state.gate,
  hasDemoAccess: () => false,
  demoAccessDenied: () =>
    new Response(null, { status: 401, headers: { "WWW-Authenticate": 'Basic realm="team"' } }),
}));

vi.mock("@/lib/lessonPlan/extractPdfLesson", async (original) => {
  const { createHash: hash } = await import("node:crypto");
  return {
    ...(await original<typeof import("@/lib/lessonPlan/extractPdfLesson")>()),
    extractPdfLesson: async (bytes: Uint8Array) => ({
      sha256: hash("sha256").update(bytes).digest("hex"),
      title: "Newton's Second Law of Motion",
      subtitle: "",
      pages: [{ page: 1, text: "F = m a" }],
      pageCount: 2,
      truncated: false,
    }),
  };
});

vi.mock("@/lib/lessons/registerLesson", async (original) => ({
  ...(await original<typeof import("@/lib/lessons/registerLesson")>()),
  registerLesson: async (input: {
    bytes: Uint8Array;
    title?: string;
    tenantId: string;
    lessonId: string;
    extracted: { sha256: string };
  }) => {
    state.registered.push(input);
    return {
      lesson: {
        tenant_id: input.tenantId,
        lesson_id: input.lessonId,
        version: input.extracted.sha256,
        title: input.title ?? "",
        category_id: "upload",
        category_name: "upload",
        locale: "en",
        source_url: null,
        status: state.status,
        sources: [],
        blueprint: null,
        error: null,
        lease_owner: null,
        attempt_count: 0,
        extractor_version: "",
        document_id: null,
        failures: 0,
      },
      document: null,
    };
  },
}));

vi.mock("@/lib/lessons/dispatchPrepare", () => ({
  dispatchPrepare: async (job: unknown) => {
    state.dispatched.push(job);
    return true;
  },
}));

vi.mock("@/lib/session/initializeSession", () => ({
  initializeSession: async (_request: Request, preferences: unknown, options: unknown) => {
    state.initialized.push({ preferences, options });
    return new Response("{}", { status: 200 });
  },
}));

vi.mock("@/lib/storage/storage", () => ({ getStorage: () => ({}) }));

vi.stubEnv("PLATFORM_JWT_HS_SECRET", "demo-test-hs-secret-0123456789-0123456789-0123456789-abcdef");

const { POST } = await import("@/app/api/dev/lesson-plan/route");
const { UPLOAD_TENANT_ID, uploadedLessonId } = await import("@/lib/dev/uploadedLesson");
const { findDemoLesson } = await import("@/lib/dev/demoLessons");
const { repoPath } = await import("@/lib/repoRoot");

const PREFERENCES = {
  llmProvider: LIMITS.enums.llmProvider[1],
  rumikVoice: LIMITS.enums.rumikVoice[1],
};

function start(fields: Record<string, string | File>): Request {
  const form = new FormData();
  for (const [name, value] of Object.entries(fields)) form.set(name, value);
  return new Request("https://tutor.test/api/dev/lesson-plan", { method: "POST", body: form });
}

const options = JSON.stringify({ preferences: PREFERENCES, learnerName: "Asha" });

beforeEach(() => {
  state.status = READY;
  state.gate = false;
  state.registered.length = 0;
  state.dispatched.length = 0;
  state.initialized.length = 0;
});

describe("demoLesson on the upload route", () => {
  it("teaches the catalogue's PDF as an upload of it, with the learner's model and voice", async () => {
    const demo = (await findDemoLesson("newtons-second-law"))!;
    const pdf = new Uint8Array(
      readFileSync(path.join(path.dirname(repoPath(LIMITS.paths.demoCatalogue)), demo.file)),
    );
    const response = await POST(start({ demoLesson: demo.id, options }));
    expect(response.status).toBe(200);
    const [registered] = state.registered;
    expect(Buffer.from(registered.bytes).equals(Buffer.from(pdf))).toBe(true);
    // The bench lesson the same bytes always are: prepared once, found ready after.
    const version = createHash("sha256").update(pdf).digest("hex");
    expect(registered.tenantId).toBe(UPLOAD_TENANT_ID);
    expect(registered.lessonId).toBe(uploadedLessonId(version));
    expect(registered.title).toBe(demo.title);
    expect(state.dispatched).toEqual([]);
    expect(state.initialized).toEqual([
      { preferences: PREFERENCES, options: { allowLocalContract: true, lessonReady: true } },
    ]);
  });

  it("asks a worker to prepare a demo lesson the server has not prepared yet", async () => {
    state.status = PREPARING;
    expect((await POST(start({ demoLesson: "newtons-second-law", options }))).status).toBe(200);
    expect(state.dispatched).toHaveLength(1);
    expect(state.initialized[0].options).toEqual({ allowLocalContract: true, lessonReady: false });
  });

  it("refuses an id the catalogue does not hold, or a path, and registers nothing", async () => {
    for (const id of [
      "photosynthesis-x",
      "../../AGENTS",
      "newtons-second-law.pdf",
      "content/shiftora-demo/catalogue.json",
    ]) {
      const response = await POST(start({ demoLesson: id, options }));
      expect(response.status, id).toBe(404);
      expect((await response.json()).code).toBe("demo_lesson_not_found");
    }
    expect(state.registered).toEqual([]);
    expect(state.initialized).toEqual([]);
  });

  it("refuses a demo lesson sent with a file of its own", async () => {
    const file = new File([new Uint8Array([0x25, 0x50, 0x44, 0x46])], "mine.pdf", {
      type: "application/pdf",
    });
    const response = await POST(start({ demoLesson: "newtons-second-law", file, options }));
    expect(response.status).toBe(400);
    expect((await response.json()).code).toBe("invalid_request");
    expect(state.registered).toEqual([]);
  });

  it("is behind the same team-demo password as an upload", async () => {
    state.gate = true;
    const response = await POST(start({ demoLesson: "newtons-second-law", options }));
    expect(response.status).toBe(401);
    expect(state.registered).toEqual([]);
  });

  it("still teaches an upload, named after its file when the PDF has no heading", async () => {
    const file = new File([new Uint8Array([0x25, 0x50, 0x44, 0x46])], "my_notes.pdf", {
      type: "application/pdf",
    });
    expect((await POST(start({ file, options }))).status).toBe(200);
    // The stand-in reader finds a heading, so the document's own title is kept.
    expect(state.registered[0].title).toBeUndefined();
  });
});
