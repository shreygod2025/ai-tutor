/**
 * The lesson picker and the upload route, checked against each other.
 *
 * The picker sends ONE options block — learner name, lesson length, model, voice —
 * and the route parses it with a `.strict()` Zod schema. What is asserted here is the
 * join: the object the REAL client builds is accepted by that schema, with nothing
 * dropped. A control added to the page but not to the schema fails here.
 *
 * No route handler is imported: it pulls in the initializer, the PDF parser and the
 * LiveKit client, and this file is about the contract, not the transport.
 */
import { describe, expect, it, vi } from "vitest";
import { LIMITS } from "@tutor/contracts";

import { LessonOptionsSchema, MAX_LESSON_MINUTES } from "@/lib/dev/lessonOptions";
import { startLesson, type LessonChoice } from "@/lib/dev/startSession";

/** Everything the home page can put on a request, all set at once. */
const OPTIONS = {
  preferences: {
    llmProvider: LIMITS.enums.llmProvider[0],
    // The speaker is optional; a lane that does not list it answers 400 once it is picked.
    rumikVoice: LIMITS.enums.rumikVoice[1],
  },
  learnerName: "Asha",
  durationMinutes: 20,
} as const;

const CHOICES = {
  upload: {
    kind: "upload",
    file: new File([new Uint8Array([1, 2, 3])], "plan.pdf", { type: "application/pdf" }),
  },
  demo: { kind: "demo", id: "newtons-second-law" },
} as const satisfies Record<string, LessonChoice>;

/** Run the real client and return the path it chose and the options it built. */
async function sent(choice: LessonChoice): Promise<{ path: string; options: unknown; form: FormData | null }> {
  let path = "";
  let options: unknown;
  let form: FormData | null = null;
  const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    path = String(input);
    const body = init?.body;
    if (body instanceof FormData) {
      form = body;
      options = JSON.parse(String(body.get("options")));
    }
    return new Response(JSON.stringify({ sessionId: "sess-1" }));
  }) as unknown as typeof fetch;
  await startLesson(choice, OPTIONS, { fetchImpl, storage: null });
  return { path, options, form };
}

describe("the upload route accepts what the picker sends", () => {
  for (const [name, choice] of Object.entries(CHOICES)) {
    it(`${name}: the options the picker builds parse, with nothing dropped`, async () => {
      const { options } = await sent(choice);
      const parsed = LessonOptionsSchema.parse(options);
      expect(parsed).toEqual({
        preferences: OPTIONS.preferences,
        learnerName: OPTIONS.learnerName,
        durationMinutes: OPTIONS.durationMinutes,
      });
    });
  }

  it("sends the upload to the route limits.json names", async () => {
    expect((await sent(CHOICES.upload)).path).toBe(LIMITS.paths.devLessonPlanUpload);
  });

  it("names a demo lesson to the same route and sends no file: the server has its PDF", async () => {
    const { path, form } = await sent(CHOICES.demo);
    expect(path).toBe(LIMITS.paths.devLessonPlanUpload);
    expect(form!.get("demoLesson")).toBe(CHOICES.demo.id);
    expect(form!.get("file")).toBeNull();
    expect(form!.getAll("media")).toEqual([]);
  });

  it("still refuses a control the route does not know about", () => {
    expect(() =>
      LessonOptionsSchema.parse({ ...OPTIONS, tutorSpeed: "fast" }),
    ).toThrow();
  });

  it("refuses a lesson longer than the session cap", () => {
    expect(() =>
      LessonOptionsSchema.parse({ durationMinutes: MAX_LESSON_MINUTES + 1 }),
    ).toThrow();
    expect(LessonOptionsSchema.parse({ durationMinutes: MAX_LESSON_MINUTES })).toEqual({
      durationMinutes: MAX_LESSON_MINUTES,
    });
  });
});

describe("a failing upload tells the person what to do next", () => {
  /** Drive `startLesson` against one canned failure and return the message shown. */
  async function messageFor(body: string, status = 422): Promise<string> {
    const fetchImpl = vi.fn(
      async () => new Response(body, { status }),
    ) as unknown as typeof fetch;
    return await startLesson(CHOICES.upload, OPTIONS, { fetchImpl, storage: null }).then(
      () => "",
      (error: Error) => error.message,
    );
  }

  it("shows the route's own sentence when it wrote one for a person", async () => {
    // The uploader of a scanned PDF must hear why, not a generic failure.
    expect(
      await messageFor(JSON.stringify({ code: "not_a_pdf", message: "that file is not a PDF" })),
    ).toBe("that file is not a PDF");
  });

  it("never shows an internal code, however the envelope is shaped", async () => {
    const generic = "the lesson could not be started";
    expect(await messageFor(JSON.stringify({ code: "persistence_unavailable" }))).toBe(generic);
    expect(await messageFor(JSON.stringify({ code: "x", message: "livekit_unavailable" }))).toBe(
      generic,
    );
    expect(await messageFor(JSON.stringify({ message: 42 }))).toBe(generic);
    expect(
      await messageFor(JSON.stringify({ message: "Error: connect ECONNREFUSED\n  at x" })),
    ).toBe(generic);
    expect(await messageFor(JSON.stringify({ message: `${"a".repeat(400)} b` }))).toBe(generic);
    expect(await messageFor("")).toBe(generic);
  });
});
