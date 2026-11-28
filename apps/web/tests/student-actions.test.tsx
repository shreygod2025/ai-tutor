/**
 * The quiz slice of the store, the control bar over the board, and STUDENT_ACTION.
 *
 * `environment: "node"`, so components are checked through `renderToStaticMarkup`
 * and the store through its actions. What is asserted:
 *
 *   - a QUIZ_PROMPT stays while the cursor is on its step and goes when it is not;
 *   - the control bar over the board is five controls and nothing else;
 *   - STUDENT_ACTION payloads match the schema (`confused` still carries "raised" /
 *     "lowered" on the wire even though the bar has no hand control any more).
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LIMITS } from "@tutor/contracts";

import { TeachingControls } from "@/components/tutor/TeachingControls";
import { publishStudentAction } from "@/lib/ui/SessionShell";
import { useTutorSessionStore, type QuizPrompt } from "@/store/useTutorSessionStore";

const SESSION_ID = "11111111-1111-4111-8111-111111111111";
const QUIZ_ID = "q_skim_1";

const store = () => useTutorSessionStore.getState();

const quizPrompt = (): QuizPrompt => ({
  quizId: QUIZ_ID,
  stepId: "u4-s1",
  prompt: "Which reading skill finds the gist?",
  options: [
    { id: "a", text: "Scanning" },
    { id: "b", text: "Skimming" },
  ],
});

beforeEach(() => {
  store().resetSession();
});

describe("QUIZ_PROMPT", () => {
  it("survives its own step's cursor and clears when the cursor leaves the step", () => {
    const prompt = quizPrompt();
    store().setQuizPrompt(prompt);
    store().setCursor({ unitId: "u4", stepId: prompt.stepId, checkpoint: "asked" });
    expect(store().quiz?.quizId).toBe(QUIZ_ID);
    store().setCursor({ unitId: "u4", stepId: "u4-s2", checkpoint: "enter" });
    expect(store().quiz).toBeNull();
  });

  it("records the chosen option and takes the prompt down on answer", () => {
    store().setQuizPrompt(quizPrompt());
    store().answerQuiz(QUIZ_ID, "b");
    expect(store().quizAnswers[QUIZ_ID]).toBe("b");
    expect(store().quiz).toBeNull();
  });
});

describe("dock controls", () => {
  const noop = () => {};
  const render = (over: Partial<React.ComponentProps<typeof TeachingControls>> = {}) =>
    renderToStaticMarkup(
      <TeachingControls
        joined
        busy={false}
        micMuted={false}
        paused={false}
        volumeMuted={false}
        notesReady
        onPause={noop}
        onVolume={noop}
        onDownload={noop}
        onExit={noop}
        onMicrophone={noop}
        {...over}
      />,
    );

  it("keeps the W1 labels for mic, pause, volume, download and exit and carries nothing else", () => {
    const markup = render();
    expect(markup).toContain('aria-label="Mute microphone"');
    expect(markup).toContain('aria-label="Pause tutor audio"');
    expect(markup).toContain('aria-label="Mute tutor sound"');
    expect(markup).toContain('aria-label="Download lesson notes"');
    expect(markup).toContain('aria-label="Exit lesson"');
    for (const label of [
      "Raise hand", "Lower hand", "Chat", "Add a photo or PDF", "Open keyboard",
      "I&#x27;m confused", "Open lesson menu", "More actions",
    ]) {
      expect(markup).not.toContain(`aria-label="${label}"`);
    }
    expect(markup.match(/<button /g)).toHaveLength(5);
  });

  it("shows pause and volume as pressed toggles when they are on", () => {
    const markup = render({ paused: true, volumeMuted: true });
    expect(markup).toContain('aria-label="Resume tutor audio"');
    expect(markup).toContain('aria-label="Turn tutor sound on"');
    expect(markup.match(/aria-pressed="true"/g)).toHaveLength(2);
  });
});

describe("STUDENT_ACTION", () => {
  const sent: Array<{ body: Record<string, unknown>; options: { reliable: boolean; topic: string } }> = [];
  const participant = {
    publishData: vi.fn(async (data: Uint8Array, options: { reliable: boolean; topic: string }) => {
      sent.push({ body: JSON.parse(new TextDecoder().decode(data)), options });
    }),
  };
  const common = { participant, sessionId: SESSION_ID, syncEpochUs: "1700000000000000" };
  const wire = { kind: "STUDENT_ACTION", topic: "tutor.control.v1", sessionId: SESSION_ID, syncEpochUs: "1700000000000000" };

  it("publishes each action reliably on the control topic with exactly the given fields", async () => {
    sent.length = 0;
    await publishStudentAction({ ...common, action: "quiz_answer", quizId: QUIZ_ID, optionId: "b" });
    await publishStudentAction({ ...common, action: "confused", text: "raised" });
    await publishStudentAction({ ...common, action: "confused", text: "lowered" });
    await publishStudentAction({ ...common, action: "chat", text: "What is skimming?" });

    expect(sent.map((entry) => entry.body)).toEqual([
      { ...wire, action: "quiz_answer", quizId: QUIZ_ID, optionId: "b" },
      { ...wire, action: "confused", text: "raised" },
      { ...wire, action: "confused", text: "lowered" },
      { ...wire, action: "chat", text: "What is skimming?" },
    ]);
    for (const entry of sent) {
      expect(entry.options).toEqual({ reliable: true, topic: "tutor.control.v1" });
    }
  });

  it("reports an unpublished action without throwing, and refuses text over the cap", async () => {
    const closed = { publishData: vi.fn(async () => { throw new Error("closed"); }) };
    const result = await publishStudentAction({ ...common, participant: closed, action: "confused" });
    expect(result.published).toBe(false);
    expect(result.envelope.action).toBe("confused");

    await expect(
      publishStudentAction({
        ...common,
        action: "chat",
        text: "x".repeat(LIMITS.session.slides.maxStudentTextChars + 1),
      }),
    ).rejects.toThrow();
  });
});
