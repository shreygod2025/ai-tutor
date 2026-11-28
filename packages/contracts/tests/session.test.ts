import { describe, expect, it } from "vitest";
import demoLaunch from "../../../apps/web/tests/fixtures/tcy-demo-handoff.json";
import {
  AgentDispatchHandoffSchema,
  canonicalLaunchJson,
  InitializeSessionRequestSchema,
  InitializeSessionResponseSchema,
  LaunchPayloadSchema,
  LearningObservationSchema,
  LessonLaunchSchema,
  LIMITS,
  SESSION_ERROR_STATUS,
  SessionErrorBodySchema,
  SessionPreferencesSchema,
  sessionErrorBody,
  sessionErrorStatus,
  TcyLearningSummarySchema,
  rumikVoiceSchema,
} from "../src";

const learningObservation = {
  observationId: "00000000-0000-4000-8000-000000000010",
  sessionId: "00000000-0000-4000-8000-000000000001",
  studentId: "student-1",
  skill: "fluency_coherence",
  kind: "improvement",
  summary: "The student linked ideas more smoothly after the retry.",
  evidence: "First answer paused between clauses; the retry used 'however' fluently.",
  evidenceUtteranceIds: ["utterance-1"],
  assessment: {
    status: "assessed",
    assessmentId: "assessment-1",
    correctness: "correct",
    relevance: "on_topic",
    completeness: "complete",
    action: "accept",
    praiseAllowed: true,
    assessedAt: "2026-09-03T09:59:00.000Z",
  },
  confidence: 0.8,
  recommendedNextAction: "Practise one more contrast response with a new prompt.",
  lessonPlanId: "lesson-1",
  stepId: "step-2",
  createdAt: "2026-09-03T10:00:00.000Z",
} as const;

describe("a lesson launch", () => {
  const launch = {
    contractVersion: LIMITS.lesson.launchContractVersion,
    categoryId: "100140",
    topicId: "688557",
    durationMinutes: 15,
    student: { id: "stu-9" },
  };
  it("names a category, a topic, a learner and a length, and nothing the server works out", () => {
    expect(LessonLaunchSchema.safeParse(launch).success).toBe(true);
    expect(
      LessonLaunchSchema.safeParse({ ...launch, pdfUrl: "https://www.tcyonline.com/l.pdf", language: "en" }).success,
    ).toBe(true);
    expect(LessonLaunchSchema.safeParse({ ...launch, version: "a".repeat(64) }).success).toBe(false);
    expect(LessonLaunchSchema.safeParse({ ...launch, pdfUrl: "http://www.tcyonline.com/l.pdf" }).success).toBe(false);
    expect(LessonLaunchSchema.safeParse({ ...launch, topicId: "has spaces" }).success).toBe(false);
    expect(LessonLaunchSchema.safeParse({ ...launch, categoryId: 100140 }).success).toBe(false);
    expect(LessonLaunchSchema.safeParse({ ...launch, lessonId: "pte-repeat-sentence" }).success).toBe(false);
    expect(LessonLaunchSchema.safeParse({ ...launch, durationMinutes: 0 }).success).toBe(false);
  });

  it("is digested in one canonical encoding: keys sorted at every level, arrays in order", () => {
    const encoded = canonicalLaunchJson({ student: { name: "Asha", id: "9" }, lessonId: "l", tags: ["b", "a"] });
    expect(encoded).toBe('{"lessonId":"l","student":{"id":"9","name":"Asha"},"tags":["b","a"]}');
    expect(() => canonicalLaunchJson({ when: undefined })).toThrow();
  });
});

describe("the launch the worker reads", () => {
  it("validates the demo payload", () => {
    const launch = LaunchPayloadSchema.parse(demoLaunch);
    expect(launch.sessionDuration).toEqual({ value: 15, unit: "minutes" });
    expect(launch.lessonPlanId).toBe("lp-ielts-writing-task1-bar-chart");
    expect(launch.lesson).toBeUndefined();
  });

  it("carries the stored lesson by reference and refuses a malformed one", () => {
    const lesson = { lessonId: "pte-repeat-sentence", version: "a".repeat(64) };
    expect(LaunchPayloadSchema.parse({ ...demoLaunch, lesson }).lesson).toEqual(lesson);
    expect(LaunchPayloadSchema.safeParse({ ...demoLaunch, lesson: { ...lesson, version: "short" } }).success).toBe(false);
    expect(LaunchPayloadSchema.safeParse({ ...demoLaunch, lesson: { ...lesson, pdfUrl: "https://x" } }).success).toBe(false);
  });

  it("refuses a launch of another contract version, mode or locale", () => {
    expect(LaunchPayloadSchema.safeParse({ ...demoLaunch, contractVersion: "tcy.tutor.launch.v2" }).success).toBe(false);
    expect(LaunchPayloadSchema.safeParse({ ...demoLaunch, mode: "quiz" }).success).toBe(false);
    expect(LaunchPayloadSchema.safeParse({ ...demoLaunch, locale: "fr" }).success).toBe(false);
  });

  it("keeps trusted dispatch identity beside the launch", () => {
    const launch = LaunchPayloadSchema.parse(demoLaunch);
    expect(
      AgentDispatchHandoffSchema.parse({
        contractVersion: LIMITS.session.launchContractVersion,
        sessionId: "00000000-0000-4000-8000-000000000001",
        tenantId: "tcy-local",
        studentId: launch.student.id,
        launch,
      }).studentId,
    ).toBe(launch.student.id);
  });
});

describe("cross-session learning summaries", () => {
  it("accepts an evidence-backed learning observation", () => {
    expect(LearningObservationSchema.parse(learningObservation)).toEqual(learningObservation);
  });

  it("rejects an observation with empty evidence", () => {
    expect(() =>
      LearningObservationSchema.parse({ ...learningObservation, evidence: "" }),
    ).toThrow();
  });

  it("rejects too many transcript evidence references", () => {
    expect(() =>
      LearningObservationSchema.parse({
        ...learningObservation,
        evidenceUtteranceIds: Array.from(
          { length: LIMITS.session.learningObservation.maxEvidenceUtterances + 1 },
          (_, index) => `utterance-${index}`,
        ),
      }),
    ).toThrow();
  });

  it("requires assessment provenance and accepts conservative unassessed", () => {
    expect(() =>
      LearningObservationSchema.parse({
        ...learningObservation,
        assessment: undefined,
      }),
    ).toThrow();
    expect(
      LearningObservationSchema.parse({
        ...learningObservation,
        assessment: { status: "unassessed" },
      }).assessment.status,
    ).toBe("unassessed");
  });

  it("rejects an observation with an unknown skill", () => {
    expect(() =>
      LearningObservationSchema.parse({ ...learningObservation, skill: "reading" }),
    ).toThrow();
  });

  it("rejects confidence outside the configured bounds", () => {
    expect(() =>
      LearningObservationSchema.parse({
        ...learningObservation,
        confidence: LIMITS.session.learningObservation.confidenceMax + 1,
      }),
    ).toThrow();
  });

  it.each(LIMITS.enums.learningExportStatus)(
    "accepts %s summaries and preserves session, lesson, and step provenance",
    (status) => {
      const parsed = TcyLearningSummarySchema.parse({
        summaryId: "00000000-0000-4000-8000-000000000020",
        sessionId: learningObservation.sessionId,
        studentId: learningObservation.studentId,
        status,
        observations: [learningObservation],
        createdAt: "2026-09-03T10:05:00.000Z",
        acknowledgedAt: status === "acknowledged" ? "2026-09-03T10:06:00.000Z" : null,
      });

      expect(parsed.status).toBe(status);
      expect(parsed.sessionId).toBe(learningObservation.sessionId);
      expect(parsed.observations[0]).toMatchObject({
        lessonPlanId: learningObservation.lessonPlanId,
        stepId: learningObservation.stepId,
      });
    },
  );
});

describe("W2-T04 typed error contract", () => {
  it("gives every code exactly one BP2a section 8 status", () => {
    const statuses = new Set(Object.values(SESSION_ERROR_STATUS));
    expect([...statuses].sort((a, b) => a - b)).toEqual([400, 401, 403, 409, 413, 429, 503]);
    for (const code of Object.keys(SESSION_ERROR_STATUS)) {
      expect(SessionErrorBodySchema.parse(sessionErrorBody(code as never, "safe text")).code).toBe(
        code,
      );
    }
  });

  it("carries sessionId only when there is one", () => {
    expect(sessionErrorBody("token_invalid", "no")).toEqual({
      code: "token_invalid",
      message: "no",
    });
    const withSession = sessionErrorBody(
      "livekit_unavailable",
      "retry",
      "00000000-0000-4000-8000-000000000001",
    );
    expect(SessionErrorBodySchema.parse(withSession).sessionId).toBeDefined();
  });

  it("refuses an invented code and an empty message", () => {
    expect(() => SessionErrorBodySchema.parse({ code: "teapot", message: "x" })).toThrow();
    expect(() => SessionErrorBodySchema.parse({ code: "jti_replay", message: "" })).toThrow();
  });

  it("puts the six BP2a rows where BP2a puts them", () => {
    expect(sessionErrorStatus("jti_replay")).toBe(401);
    expect(sessionErrorStatus("role_not_allowed")).toBe(403);
    expect(sessionErrorStatus("duplicate_init_body_mismatch")).toBe(409);
    expect(sessionErrorStatus("upload_too_large")).toBe(413);
    expect(sessionErrorStatus("rate_limited")).toBe(429);
    expect(sessionErrorStatus("livekit_unavailable")).toBe(503);
  });
});

describe("preferences and the initialize response", () => {
  const demo = demoLaunch as unknown as Record<string, unknown>;
  const prefs = {
    llmProvider: LIMITS.enums.llmProvider[0],
    rumikVoice: LIMITS.enums.rumikVoice[2],
  };

  it("carries no teacher gender: the speaker list is the whole of rumikVoice", () => {
    expect(SessionPreferencesSchema.parse(prefs)).toEqual(prefs);
    // A stale body that still names a gender or a Sarvam voice is stripped, not rejected.
    expect(SessionPreferencesSchema.parse({ ...prefs, gender: "male", voice: "shruti" })).toEqual(prefs);
    expect(new Set(LIMITS.enums.rumikVoice).size).toBe(LIMITS.enums.rumikVoice.length);
    for (const voice of LIMITS.enums.rumikVoice) {
      expect(rumikVoiceSchema.safeParse(voice).success).toBe(true);
    }
    expect(rumikVoiceSchema.safeParse("shubh").success).toBe(false);
    // The default model is the one session.providers names, first in the enum; every other
    // member is an alternative a session may pick, with its own model named there.
    expect(LIMITS.enums.llmProvider[0]).toBe(LIMITS.session.providers.llm.provider);
    expect([...LIMITS.enums.llmProvider].slice(1)).toEqual(
      Object.keys(LIMITS.session.providers.llm.alternatives),
    );
    expect(LIMITS.enums.rumikVoice).toContain(LIMITS.session.providers.speechOut.speaker);
    expect(SessionPreferencesSchema.parse({ llmProvider: prefs.llmProvider }).rumikVoice).toBeUndefined();
  });

  it("accepts preferences on the launch and refuses members outside limits.json", () => {
    const launch = LaunchPayloadSchema.parse({ ...demo, preferences: prefs });
    expect(launch.preferences).toEqual(prefs);
    expect(LaunchPayloadSchema.parse(demo).preferences).toBeUndefined();
    expect(
      LaunchPayloadSchema.safeParse({ ...demo, preferences: { ...prefs, llmProvider: "claude" } })
        .success,
    ).toBe(false);
    expect(
      LaunchPayloadSchema.safeParse({ ...demo, preferences: { ...prefs, rumikVoice: "alloy" } }).success,
    ).toBe(false);
  });

  it("accepts preferences at the top of the initialize request", () => {
    const token = "x".repeat(40);
    expect(
      InitializeSessionRequestSchema.parse({ platformToken: token, launch: demo, preferences: prefs })
        .preferences,
    ).toEqual(prefs);
  });

  it("echoes preferences and the lesson title on the initialize response", () => {
    const response = InitializeSessionResponseSchema.parse({
      sessionId: "00000000-0000-4000-8000-000000000001",
      roomName: "tenant_tcy-local__sess_x",
      livekitUrl: "ws://localhost:7880",
      livekitToken: "t",
      identity: "student_42",
      expiresAt: 1,
      syncEpochOriginUs: "0",
      tenantId: "tcy-local",
      lessonPlanId: null,
      mode: "teach",
      characterProfileId: null,
      features: {
        bargeInMsTarget: LIMITS.session.bargeInMsTarget,
        canvasTopic: "tutor.canvas.v1",
        audioSyncTopic: "tutor.audio.sync.v1",
        characterTopic: "tutor.character.v1",
        controlTopic: "tutor.control.v1",
      },
      preferences: prefs,
      lessonTitle: "Paraphrasing for Task 1",
      lessonStatus: { state: LIMITS.enums.lessonStatus[1] },
    });
    expect(response.preferences).toEqual(prefs);
    expect(response.lessonTitle).toBe("Paraphrasing for Task 1");
    expect(response.lessonStatus).toEqual({ state: "ready" });
  });
});
