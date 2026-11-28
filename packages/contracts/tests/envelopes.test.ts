import { describe, expect, it } from "vitest";
import {
  DataChannelEnvelopeSchema,
  ENVELOPE_KINDS,
  LIMITS,
  PlatformJwtClaimsSchema,
  StudentActionEnvelopeSchema,
  TOPICS,
} from "../src";
import captionSchema from "../schemas/caption.json";

describe("contracts", () => {
  it("preserves provisional cost pricing and accepts older cost envelopes", () => {
    const cost = {
      kind: "SESSION_COST", topic: TOPICS.control,
      sessionId: "11111111-1111-1111-1111-111111111111",
      meteredUsd: 0, meteredInr: 0, capUsd: LIMITS.cost.maxUsdPerSession,
      sttUsd: 0, ttsUsd: 0, llmUsd: 0, sttSeconds: 0, ttsCharacters: 0,
      llmInputTokens: 0, llmOutputTokens: 0, syncEpochUs: "1",
    };
    expect(DataChannelEnvelopeSchema.parse(cost)).toEqual(cost);
    expect(DataChannelEnvelopeSchema.parse({ ...cost, pricingComplete: false }))
      .toEqual({ ...cost, pricingComplete: false });
    expect(DataChannelEnvelopeSchema.safeParse({ ...cost, pricingComplete: "false" }).success)
      .toBe(false);
  });
  it("carries learner reading with its cursor and rejects private source metadata", () => {
    const cursor = { kind: "LESSON_CURSOR", topic: TOPICS.control,
      sessionId: "11111111-1111-1111-1111-111111111111", unitId: "U", stepId: "S",
      checkpoint: "enter", syncEpochUs: "1",
      readingSources: [{ id: "P1", title: "Paragraph A", text: "Trees shade the road." }],
    };
    expect(DataChannelEnvelopeSchema.parse(cursor)).toEqual(cursor);
    expect(DataChannelEnvelopeSchema.safeParse({ ...cursor, readingSources: [{ ...cursor.readingSources[0], answer: "private" }] }).success).toBe(false);
    expect(DataChannelEnvelopeSchema.safeParse({ ...cursor, readingSources: [] }).success).toBe(true);
    const titled = { ...cursor, lessonTitle: "PTE Read Aloud", lessonSubtitle: "How to read clearly" };
    expect(DataChannelEnvelopeSchema.parse(titled)).toEqual(titled);
    expect(DataChannelEnvelopeSchema.safeParse({ ...cursor, lessonTitle: "" }).success).toBe(false);
  });
  it.each(LIMITS.enums.captionSpeaker)("parses a %s CAPTION", (speaker) => {
    const parsed = DataChannelEnvelopeSchema.parse({
      kind: "CAPTION",
      topic: LIMITS.datachannel.captionTopic,
      sessionId: "11111111-1111-1111-1111-111111111111",
      utteranceId: "utterance-1",
      speaker,
      text: "Could you explain that again?",
      final: true,
    });
    expect(parsed.kind).toBe("CAPTION");
  });

  it("rejects a CAPTION with empty text", () => {
    expect(() => DataChannelEnvelopeSchema.parse({
      kind: "CAPTION",
      topic: LIMITS.datachannel.captionTopic,
      sessionId: "11111111-1111-1111-1111-111111111111",
      utteranceId: "utterance-1",
      speaker: "student",
      text: "",
      final: false,
    })).toThrow();
  });

  describe("a CAPTION's offset", () => {
    const interim = {
      kind: "CAPTION",
      topic: LIMITS.datachannel.captionTopic,
      sessionId: "11111111-1111-1111-1111-111111111111",
      utteranceId: "utterance-1",
      speaker: "tutor",
      text: " the chart",
      final: false,
    } as const;

    it("places an interim caption's words in the utterance's text", () => {
      const parsed = DataChannelEnvelopeSchema.parse({ ...interim, offset: 7 });
      expect(parsed.kind === "CAPTION" && parsed.offset).toBe(7);
      // Absent, the text is the whole caption, as every caption without one.
      const whole = DataChannelEnvelopeSchema.parse(interim);
      expect(whole.kind === "CAPTION" && whole.offset).toBeUndefined();
      expect(DataChannelEnvelopeSchema.safeParse({ ...interim, offset: 0 }).success).toBe(true);
    });

    it("is a whole number of code points from the start, never negative", () => {
      for (const offset of [-1, 1.5, "7", null]) {
        expect(DataChannelEnvelopeSchema.safeParse({ ...interim, offset }).success).toBe(false);
      }
    });

    it("is never on a final caption, which carries the whole text", () => {
      expect(DataChannelEnvelopeSchema.safeParse({ ...interim, final: true, offset: 7 }).success).toBe(false);
      expect(DataChannelEnvelopeSchema.safeParse({ ...interim, final: true }).success).toBe(true);
    });

    it("is in the JSON Schema, with the same rule for a final caption", () => {
      expect(captionSchema.properties.offset).toEqual({ type: "integer", minimum: 0 });
      expect(captionSchema.required).not.toContain("offset");
      expect(captionSchema.if).toEqual({ properties: { final: { const: true } } });
      expect(captionSchema.then).toEqual({ not: { required: ["offset"] } });
    });
  });

  it("rejects a CAPTION with an invalid speaker", () => {
    expect(() => DataChannelEnvelopeSchema.parse({
      kind: "CAPTION",
      topic: LIMITS.datachannel.captionTopic,
      sessionId: "11111111-1111-1111-1111-111111111111",
      utteranceId: "utterance-1",
      speaker: "administrator",
      text: "Hello",
      final: true,
    })).toThrow();
  });

  it("parses SESSION_COST", () => {
    const parsed = DataChannelEnvelopeSchema.parse({
      kind: "SESSION_COST",
      topic: "tutor.control.v1",
      sessionId: "11111111-1111-1111-1111-111111111111",
      meteredUsd: 0.0123,
      meteredInr: 1.17,
      capUsd: LIMITS.cost.maxUsdPerSession,
      sttUsd: 0.001,
      ttsUsd: 0.0103,
      llmUsd: 0.001,
      sttSeconds: 12.5,
      ttsCharacters: 3260,
      llmInputTokens: 900,
      llmOutputTokens: 120,
      syncEpochUs: "1",
    });
    expect(parsed.kind).toBe("SESSION_COST");
  });

  it("rejects a SESSION_COST with negative spend", () => {
    expect(() => DataChannelEnvelopeSchema.parse({
      kind: "SESSION_COST",
      topic: "tutor.control.v1",
      sessionId: "11111111-1111-1111-1111-111111111111",
      meteredUsd: -1,
      meteredInr: 0,
      capUsd: LIMITS.cost.maxUsdPerSession,
      sttUsd: 0,
      ttsUsd: 0,
      llmUsd: 0,
      sttSeconds: 0,
      ttsCharacters: 0,
      llmInputTokens: 0,
      llmOutputTokens: 0,
      syncEpochUs: "1",
    })).toThrow();
  });

  it("parses AUDIO_SYNC_TAG", () => {
    const parsed = DataChannelEnvelopeSchema.parse({
      kind: "AUDIO_SYNC_TAG",
      topic: "tutor.audio.sync.v1",
      sessionId: "11111111-1111-1111-1111-111111111111",
      audioSegmentId: "seg-1",
      syncEpochUs: "0",
      durationUs: "1000",
    });
    expect(parsed.kind).toBe("AUDIO_SYNC_TAG");
  });

  it("rejects extra envelope kinds", () => {
    expect(() =>
      DataChannelEnvelopeSchema.parse({
        kind: "VIDEO_CUE",
        topic: "tutor.character.v1",
        sessionId: "11111111-1111-1111-1111-111111111111",
      }),
    ).toThrow();
  });

  const strokeBatch = (commands: unknown[]) => ({
    kind: "STROKE_BATCH",
    topic: "tutor.canvas.v1",
    sessionId: "11111111-1111-1111-1111-111111111111",
    batchId: "batch-1",
    syncEpochUs: "0",
    audioSegmentId: "seg-1",
    sequence: 0,
    commands,
  });

  it("parses a STROKE_BATCH whose command op is freehand", () => {
    const parsed = DataChannelEnvelopeSchema.parse(
      strokeBatch([{ op: "freehand", points: [0, 0, 1, 1], strokeId: "s-1" }]),
    );
    expect(parsed.kind).toBe("STROKE_BATCH");
    if (parsed.kind !== "STROKE_BATCH") throw new Error("unreachable");
    expect(parsed.commands[0].op).toBe("freehand");
    // Payload stays passthrough: only `op` (and an optional `revealMs`) is constrained.
    expect(parsed.commands[0].strokeId).toBe("s-1");
  });

  it("rejects a STROKE_BATCH command whose op is outside LIMITS.enums.drawOp", () => {
    expect(() =>
      DataChannelEnvelopeSchema.parse(strokeBatch([{ op: "spline", points: [0, 0] }])),
    ).toThrow();
  });

  it("carries a command's revealMs as a whole number of milliseconds, or none", () => {
    const parsed = DataChannelEnvelopeSchema.parse(
      strokeBatch([{ op: "text", text: "Fluency", x: 0, y: 0, revealMs: 1750 }, { op: "text", text: "Pace", x: 0, y: 40 }]),
    );
    if (parsed.kind !== "STROKE_BATCH") throw new Error("unreachable");
    expect(parsed.commands.map((command) => command.revealMs)).toEqual([1750, undefined]);
    for (const revealMs of [-1, 1.5, "1750", null]) {
      expect(DataChannelEnvelopeSchema.safeParse(strokeBatch([{ op: "text", text: "x", x: 0, y: 0, revealMs }])).success).toBe(false);
    }
  });

  it("parses a STROKE_BATCH carrying every op in LIMITS.enums.drawOp", () => {
    const commands = LIMITS.enums.drawOp.map((op) => ({ op }));
    const parsed = DataChannelEnvelopeSchema.parse(strokeBatch(commands));
    if (parsed.kind !== "STROKE_BATCH") throw new Error("unreachable");
    expect(parsed.commands.map((command) => command.op)).toEqual([
      ...LIMITS.enums.drawOp,
    ]);
  });

  it("requires JWT aud ai-language-tutor", () => {
    const now = Math.floor(Date.now() / 1000);
    expect(() =>
      PlatformJwtClaimsSchema.parse({
        sub: "u",
        sid: "s",
        org: "tcy-local",
        role: "student",
        mode: "teach",
        locale: "en",
        iss: "https://tcyonline.com",
        aud: "wrong",
        iat: now,
        exp: now + 60,
        jti: "j",
      }),
    ).toThrow();
  });

  it("parses label-based code-owned judgements and rejects invented scores", () => {
    const judgement = {
      kind: "JUDGEMENT",
      topic: "tutor.control.v1",
      sessionId: "11111111-1111-1111-1111-111111111111",
      turnId: "turn-1",
      stepId: "ask-1",
      correctness: "partial",
      relevance: "on_topic",
      completeness: "partial",
      action: "hint",
      praiseAllowed: false,
      syncEpochUs: "1",
    };
    expect(DataChannelEnvelopeSchema.safeParse(judgement).success).toBe(true);
    expect(DataChannelEnvelopeSchema.safeParse({ ...judgement, correctness: 0.5 }).success).toBe(false);
  });
});

describe("AUDIO_SYNC_TAG optional fields", () => {
  const tag = {
    kind: "AUDIO_SYNC_TAG",
    topic: "tutor.audio.sync.v1",
    sessionId: "11111111-1111-1111-1111-111111111111",
    audioSegmentId: "seg-1",
    syncEpochUs: "1",
    durationUs: "0",
  };

  it("accepts a silent board tag with wordBoundaries absent", () => {
    expect(DataChannelEnvelopeSchema.safeParse(tag).success).toBe(true);
  });

  it("rejects wordBoundaries: null — a worker must omit the key, not send null", () => {
    // This is the exact shape a Pydantic model_dump() without exclude_none produced,
    // and it silently dropped every board tag (and the strokes waiting on it).
    expect(DataChannelEnvelopeSchema.safeParse({ ...tag, wordBoundaries: null }).success).toBe(false);
  });
});

describe("quiz prompt and student action envelopes", () => {
  const sessionId = "11111111-1111-1111-1111-111111111111";
  const base = { sessionId, syncEpochUs: "1" };
  const slides = LIMITS.session.slides;

  it("registers twelve envelope kinds", () => {
    expect(ENVELOPE_KINDS).toHaveLength(12);
  });

  it("rejects the retired slide envelope kinds", () => {
    for (const kind of ["SLIDE_DECK", "SLIDE_FOCUS", "SLIDE_INK"]) {
      expect(DataChannelEnvelopeSchema.safeParse({ ...base, kind, topic: TOPICS.control }).success).toBe(false);
    }
  });

  const quiz = {
    ...base,
    kind: "QUIZ_PROMPT",
    topic: "tutor.control.v1",
    quizId: "q-1",
    slideId: "s4",
    stepId: "s4-m2",
    prompt: "Which sentence paraphrases the task?",
    options: [
      { id: "a", text: "Copies it" },
      { id: "b", text: "Restates it" },
    ],
    passage: "The chart shows hours online.",
  };

  it("parses QUIZ_PROMPT and refuses fewer than minQuizOptions or more than maxQuizOptions", () => {
    expect(DataChannelEnvelopeSchema.parse(quiz).kind).toBe("QUIZ_PROMPT");
    expect(
      DataChannelEnvelopeSchema.safeParse({ ...quiz, options: quiz.options.slice(0, 1) }).success,
    ).toBe(false);
    expect(
      DataChannelEnvelopeSchema.safeParse({
        ...quiz,
        options: Array.from({ length: slides.maxQuizOptions + 1 }, (_, i) => ({
          id: `o${i}`,
          text: "x",
        })),
      }).success,
    ).toBe(false);
  });

  it("strips a correct flag from QUIZ_PROMPT options rather than carrying it", () => {
    // Correct ids never travel. Zod's default object mode drops unknown keys, so a
    // worker bug that attaches `correct` cannot reach the browser through the parser.
    const parsed = DataChannelEnvelopeSchema.parse({
      ...quiz,
      options: [
        { id: "a", text: "Copies it", correct: false },
        { id: "b", text: "Restates it", correct: true },
      ],
    });
    if (parsed.kind !== "QUIZ_PROMPT") throw new Error("unreachable");
    expect(parsed.options.every((option) => !("correct" in option))).toBe(true);
  });

  it.each(LIMITS.enums.studentActionKind)("parses a STUDENT_ACTION of kind %s", (action) => {
    const parsed = StudentActionEnvelopeSchema.parse({
      ...base,
      kind: "STUDENT_ACTION",
      topic: "tutor.control.v1",
      action,
      quizId: action === "quiz_answer" ? "q-1" : undefined,
      optionId: action === "quiz_answer" ? "b" : undefined,
      slideId: action === "drew" ? "s2" : undefined,
      text: action === "chat" ? "Can you repeat that?" : undefined,
    });
    expect(parsed.action).toBe(action);
    expect(DataChannelEnvelopeSchema.safeParse(parsed).success).toBe(true);
  });

  it("rejects a STUDENT_ACTION with an unknown action or oversized chat text", () => {
    const chat = {
      ...base,
      kind: "STUDENT_ACTION",
      topic: "tutor.control.v1",
      action: "chat",
      text: "hi",
    };
    expect(DataChannelEnvelopeSchema.safeParse({ ...chat, action: "skip_lesson" }).success).toBe(
      false,
    );
    expect(DataChannelEnvelopeSchema.safeParse({ ...chat, action: "go_to_slide" }).success).toBe(
      false,
    );
    expect(
      DataChannelEnvelopeSchema.safeParse({
        ...chat,
        text: "x".repeat(slides.maxStudentTextChars + 1),
      }).success,
    ).toBe(false);
  });
});


it("carries exact source focus and a correlated browser receipt", () => {
  const id = "11111111-1111-4111-8111-111111111111";
  const presentation = { id, sourceId: "P", startOffset: 0, endOffset: 4, quote: "heat" };
  const cursor = { kind: "LESSON_CURSOR", topic: TOPICS.control, sessionId: id,
    unitId: "U", stepId: "S", checkpoint: "enter", syncEpochUs: "1", presentation };
  expect(DataChannelEnvelopeSchema.parse(cursor)).toEqual(cursor);
  expect(DataChannelEnvelopeSchema.safeParse({ ...cursor, presentation: { ...presentation, startOffset: -1 } }).success).toBe(false);
  expect(DataChannelEnvelopeSchema.safeParse({ ...cursor, presentation: { ...presentation, answer: "private" } }).success).toBe(false);
  for (const action of ["presentation_ready", "presentation_error"]) {
    expect(StudentActionEnvelopeSchema.parse({ kind: "STUDENT_ACTION", topic: TOPICS.control,
      sessionId: id, syncEpochUs: "2", action, stepId: "S", presentationId: id }).presentationId).toBe(id);
  }
});

describe("ADR-041 development-only observation log", () => {
  const TRACE = LIMITS.datachannel.devTrace;
  const entry = {
    kind: "DEV_TRACE", topic: TOPICS.control,
    sessionId: "11111111-1111-4111-8111-111111111111", syncEpochUs: "1",
    sequence: 0, category: "extraction", title: "Split into 12 paragraphs",
    detail: "3 heading, 9 text", refs: [{ id: "P1", label: "heading", text: "Read Aloud" }],
  };

  it.each(LIMITS.enums.devTraceCategory)("parses a DEV_TRACE entry of category %s", (category) => {
    expect(DataChannelEnvelopeSchema.parse({ ...entry, category })).toEqual({ ...entry, category });
  });

  it("needs only a sequence, a category and a title", () => {
    const { detail: _detail, refs: _refs, ...bare } = entry;
    expect(DataChannelEnvelopeSchema.parse(bare)).toEqual(bare);
  });

  it("rejects an unknown category, oversized text, too many refs and extra ref keys", () => {
    const bad = (patch: object) => DataChannelEnvelopeSchema.safeParse({ ...entry, ...patch }).success;
    expect(bad({ category: "answer_key" })).toBe(false);
    expect(bad({ title: "" })).toBe(false);
    expect(bad({ title: "t".repeat(TRACE.maxTitleChars + 1) })).toBe(false);
    expect(bad({ detail: "d".repeat(TRACE.maxDetailChars + 1) })).toBe(false);
    expect(bad({ refs: Array.from({ length: TRACE.maxRefs + 1 }, (_, i) => ({ id: `P${i}` })) })).toBe(false);
    expect(bad({ refs: [{ id: "P1", text: "x".repeat(TRACE.maxRefTextChars + 1) }] })).toBe(false);
    expect(bad({ refs: [{ id: "P1", expected: "the answer" }] })).toBe(false);
    expect(bad({ sequence: -1 })).toBe(false);
  });
});
