/**
 * The start card follows the worker's word on the pinned lesson, on the upload lane as on
 * a TCY launch. The upload keeps the initialize payload in sessionStorage, and the page
 * starts from it (`preparing`); it then asks the bootstrap every pollMs until the lesson
 * is ready or has failed, and the card shows what it heard. The bootstrap here is the real
 * route over a mocked session store; only the worker's report is set by hand.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  InitializeSessionResponseSchema,
  LIMITS,
  type InitializeSessionResponse,
  type LessonStatus,
} from "@tutor/contracts";
import { JoinLessonOverlay, LESSON_FAILED_TITLE } from "@/components/tutor/JoinLessonOverlay";
import { UPLOAD_TENANT_ID } from "@/lib/dev/uploadedLesson";
import { loadSessionBootstrap, watchLessonStatus } from "@/lib/ui/SessionShell";

const [PREPARING, READY, FAILED] = LIMITS.enums.lessonStatus;
const POLL_MS = LIMITS.session.lessonStatus.pollMs;

const state = vi.hoisted(() => ({
  sessionId: "5b0c1c55-8f0e-4e55-9d4c-2f1f0c6a9e01",
  tenantId: "tcy-lesson-plan-bench",
  studentId: "bench-upload-abc",
  /** What the worker last reported through the internal lesson route; null before it has. */
  reported: null as null | LessonStatus,
  /** The bootstrap answers 404 from here on: the session ended while the card waited. */
  gone: false,
  dispatched: 0,
}));
vi.mock("@/lib/auth/sessionAccess", () => ({
  readSessionAccess: async () => ({
    sessionId: state.sessionId,
    tenantId: state.tenantId,
    studentId: state.studentId,
    expiresAt: Math.floor(Date.now() / 1000) + 600,
  }),
}));
vi.mock("@/lib/db/sessionContext", async () => {
  const { LaunchPayloadSchema: launchSchema } = await import("@tutor/contracts");
  const fixture = (await import("@/tests/fixtures/tcy-demo-handoff.json")).default;
  return {
    loadSessionContext: async () =>
      state.gone
        ? null
        : {
            studentId: state.studentId,
            launch: {
              ...launchSchema.parse({
                ...fixture,
                student: { ...fixture.student, id: state.studentId },
              }),
              lesson: { lessonId: "upload-abc", version: "a".repeat(64) },
            },
          },
    loadLessonStatus: async () => state.reported,
  };
});
vi.mock("@/lib/livekit/durableDispatch", () => ({
  ensureTutorDispatch: async () => {
    state.dispatched += 1;
  },
}));
vi.mock("@/lib/db/checkpoints", () => ({ reopenSession: async () => false }));
vi.mock("@/lib/config", () => ({
  serverEnv: {
    LIVEKIT_API_KEY: "testkey",
    LIVEKIT_API_SECRET: "test-secret-for-bootstrap-only-0000",
  },
  livekitUrlForClient: () => "wss://tutor.test",
}));
const { GET } = await import("@/app/api/session/[sessionId]/bootstrap/route");

/** The browser's fetch, answered by the bootstrap route in-process. */
const fetcher = (async (input: RequestInfo | URL) =>
  GET(new Request(new URL(String(input), "https://tutor.test")), {
    params: Promise.resolve({ sessionId: state.sessionId }),
  })) as typeof fetch;

/** The payload the upload lane keeps for `/session/<id>`, as `initializeSession` builds it for a pinned lesson. */
const uploadBoot: InitializeSessionResponse = InitializeSessionResponseSchema.parse({
  sessionId: state.sessionId,
  tenantId: UPLOAD_TENANT_ID,
  roomName: "room",
  identity: "student",
  livekitUrl: "wss://tutor.test",
  livekitToken: "room-token",
  expiresAt: Math.floor(Date.now() / 1000) + 600,
  syncEpochOriginUs: "1",
  lessonPlanId: "upload-abc",
  mode: "teach",
  characterProfileId: null,
  features: {
    bargeInMsTarget: LIMITS.session.bargeInMsTarget,
    canvasTopic: "tutor.canvas.v1",
    audioSyncTopic: "tutor.audio.sync.v1",
    characterTopic: "tutor.character.v1",
    controlTopic: "tutor.control.v1",
  },
  lessonStatus: { state: PREPARING },
});

const card = (lessonStatus: LessonStatus | null | undefined, error: string | null = null) =>
  renderToStaticMarkup(
    <JoinLessonOverlay
      busy={false}
      ready
      lessonStatus={lessonStatus ?? null}
      error={error}
      onStart={() => {}}
    />,
  );

/** Starts watching, and hands back each answer the card is given, one at a time. */
function watch() {
  const controller = new AbortController();
  const answers: InitializeSessionResponse[] = [];
  const refusals: string[] = [];
  let wake: (() => void) | null = null;
  watchLessonStatus(
    state.sessionId,
    controller.signal,
    (boot) => {
      answers.push(boot);
      wake?.();
    },
    (message) => {
      refusals.push(message);
      wake?.();
    },
    fetcher,
  );
  /** One poll: the timer fires, the bootstrap answers, the watcher hands it on. */
  const tick = async () => {
    const heard = new Promise<void>((resolve) => {
      wake = resolve;
    });
    await vi.advanceTimersByTimeAsync(POLL_MS);
    await heard;
  };
  return { controller, answers, refusals, tick };
}

beforeEach(() => {
  vi.useFakeTimers();
  state.reported = null;
  state.gone = false;
  state.dispatched = 0;
});
afterEach(() => vi.useRealTimers());

describe("the upload lane's start card", () => {
  it("starts from the kept payload waiting for the lesson, not offering Start", async () => {
    const boot = await loadSessionBootstrap(
      state.sessionId,
      JSON.stringify(uploadBoot),
      new AbortController().signal,
      fetcher,
    );
    expect(boot.lessonStatus).toEqual({ state: PREPARING });
    const html = card(boot.lessonStatus);
    expect(html).toContain("Preparing lesson");
    expect(html).toContain("disabled");
  });

  it("shows a failed prepare as the failure, with a reason of ours, and stops asking", async () => {
    const { answers, tick } = watch();
    await tick();
    expect(answers.at(-1)?.lessonStatus).toEqual({ state: PREPARING });
    expect(card(answers.at(-1)?.lessonStatus)).toContain("Preparing lesson");

    // The worker refuses the document: a graded question has no approved key.
    state.reported = {
      state: FAILED,
      error:
        "the document's tasks cannot be prepared: Task 2 question 3 'Fill the blank: she ___ home' has no answer key",
    };
    await tick();
    const failed = answers.at(-1)?.lessonStatus;
    expect(failed?.state).toBe(FAILED);
    // The learner reads our sentence, never the worker's: no question text, no key.
    expect(failed?.error).toBe(
      "Part of the document did not pass the checks every lesson must pass before it is taught.",
    );
    const html = card(failed);
    expect(html).toContain(LESSON_FAILED_TITLE);
    expect(html).toContain(failed!.error!);
    expect(html).not.toContain("Task 2");
    expect(html).not.toContain("Start lesson");
    expect(html).not.toContain("Preparing lesson");

    // The wait is over: no further poll is scheduled, and no tutor is asked for again.
    const dispatched = state.dispatched;
    expect(vi.getTimerCount()).toBe(0);
    await vi.advanceTimersByTimeAsync(POLL_MS * 3);
    expect(answers).toHaveLength(2);
    expect(state.dispatched).toBe(dispatched);
  });

  it("shows the failure with no reason when the worker's words are not ours to pass on", async () => {
    const { answers, tick } = watch();
    state.reported = {
      state: FAILED,
      error: "Traceback (most recent call last): KeyError: 'answer'",
    };
    await tick();
    expect(answers.at(-1)?.lessonStatus).toEqual({ state: FAILED });
    const html = card(answers.at(-1)?.lessonStatus);
    expect(html).toContain(LESSON_FAILED_TITLE);
    expect(html).not.toContain("Traceback");
  });

  it("offers Start once the worker reports the lesson ready, and stops asking", async () => {
    const { answers, tick } = watch();
    state.reported = { state: READY };
    await tick();
    expect(answers.at(-1)?.lessonStatus).toEqual({ state: READY });
    const html = card(answers.at(-1)?.lessonStatus);
    expect(html).toContain("Start lesson");
    expect(html).not.toContain("disabled");
    expect(vi.getTimerCount()).toBe(0);
  });

  it("keeps waiting, and keeps asking, while the lesson is still being prepared", async () => {
    const { answers, tick } = watch();
    await tick();
    await tick();
    expect(answers.map((boot) => boot.lessonStatus)).toEqual([
      { state: PREPARING },
      { state: PREPARING },
    ]);
    expect(vi.getTimerCount()).toBe(1);
    expect(card(answers.at(-1)?.lessonStatus)).toContain("Preparing lesson");
  });

  it("ends the wait with the reason when the session is gone, instead of waiting for ever", async () => {
    const { answers, refusals, tick } = watch();
    state.gone = true;
    await tick();
    expect(answers).toHaveLength(0);
    expect(refusals).toEqual([expect.stringContaining("no longer available")]);
    expect(vi.getTimerCount()).toBe(0);
    const html = card(uploadBoot.lessonStatus, refusals[0]);
    expect(html).toContain("Lesson unavailable");
    expect(html).not.toContain("Preparing lesson");
  });
});

describe("watching the lesson's state", () => {
  it("asks again after a request that did not get through", async () => {
    const controller = new AbortController();
    const answers: InitializeSessionResponse[] = [];
    let heard: () => void = () => {};
    const answered = new Promise<void>((resolve) => {
      heard = resolve;
    });
    let calls = 0;
    const flaky = (async (input: RequestInfo | URL) => {
      calls += 1;
      if (calls === 1) throw new TypeError("network down");
      return fetcher(input);
    }) as typeof fetch;
    state.reported = { state: READY };
    watchLessonStatus(
      state.sessionId,
      controller.signal,
      (boot) => {
        answers.push(boot);
        heard();
      },
      () => {},
      flaky,
    );
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(calls).toBe(1);
    expect(vi.getTimerCount()).toBe(1);
    await vi.advanceTimersByTimeAsync(POLL_MS);
    await answered;
    expect(answers[0].lessonStatus).toEqual({ state: READY });
  });

  it("stops when the page lets go of it", async () => {
    const controller = new AbortController();
    const seen = vi.fn();
    watchLessonStatus(state.sessionId, controller.signal, seen, seen, fetcher);
    controller.abort();
    await vi.advanceTimersByTimeAsync(POLL_MS * 2);
    expect(seen).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
  });
});
