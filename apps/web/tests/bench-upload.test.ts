/**
 * The bench upload (`POST /api/dev/lesson-plan`) asks a worker to prepare the lesson
 * whenever registering left it preparing: a new PDF, or one the reader in force read again.
 * Without it, a PDF uploaded again after a reader upgrade waits on nobody but its session.
 */
import { beforeEach, expect, it, vi } from "vitest";

import { LIMITS } from "@tutor/contracts";

const VERSION = "b".repeat(64);
const [PREPARING, READY] = LIMITS.enums.lessonStatus;

const state = vi.hoisted(() => ({
  status: "preparing",
  dispatched: [] as unknown[],
  initialized: 0,
}));

vi.mock("@/lib/lessonPlan/extractPdfLesson", async (original) => ({
  ...(await original<typeof import("@/lib/lessonPlan/extractPdfLesson")>()),
  extractPdfLesson: async () => ({
    sha256: "b".repeat(64),
    title: "Read Aloud",
    subtitle: "",
    pages: [{ page: 1, text: "Read the passage aloud." }],
    pageCount: 1,
    truncated: false,
  }),
}));

vi.mock("@/lib/lessons/registerLesson", async (original) => ({
  ...(await original<typeof import("@/lib/lessons/registerLesson")>()),
  registerLesson: async (input: { tenantId: string; lessonId: string }) => ({
    lesson: {
      tenant_id: input.tenantId,
      lesson_id: input.lessonId,
      version: "b".repeat(64),
      title: "Read Aloud",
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
  }),
}));

vi.mock("@/lib/lessons/dispatchPrepare", () => ({
  dispatchPrepare: async (job: unknown) => {
    state.dispatched.push(job);
    return true;
  },
}));

vi.mock("@/lib/session/initializeSession", () => ({
  initializeSession: async () => {
    state.initialized += 1;
    return new Response("{}", { status: 200 });
  },
}));

vi.mock("@/lib/storage/storage", () => ({ getStorage: () => ({}) }));

vi.stubEnv("PLATFORM_JWT_HS_SECRET", "bench-test-hs-secret-0123456789-0123456789-0123456789-abcdef");

const { POST } = await import("@/app/api/dev/lesson-plan/route");
const { UPLOAD_TENANT_ID, uploadedLessonId } = await import("@/lib/dev/uploadedLesson");

function upload(): Request {
  const form = new FormData();
  form.set("file", new File([new Uint8Array([0x25, 0x50, 0x44, 0x46])], "read-aloud.pdf", { type: "application/pdf" }));
  return new Request("https://tutor.test/api/dev/lesson-plan", { method: "POST", body: form });
}

beforeEach(() => {
  state.dispatched.length = 0;
  state.initialized = 0;
});

it("asks a worker to prepare a PDF that registering left preparing", async () => {
  state.status = PREPARING;
  expect((await POST(upload())).status).toBe(200);
  expect(state.dispatched).toEqual([
    { tenantId: UPLOAD_TENANT_ID, lessonId: uploadedLessonId(VERSION), version: VERSION },
  ]);
  expect(state.initialized).toBe(1);
});

it("asks nobody to prepare a PDF that is ready", async () => {
  state.status = READY;
  expect((await POST(upload())).status).toBe(200);
  expect(state.dispatched).toEqual([]);
  expect(state.initialized).toBe(1);
});
