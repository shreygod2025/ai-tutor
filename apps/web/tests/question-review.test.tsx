import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it } from "vitest";
import { ActiveQuestion, questionReviewState } from "@/components/tutor/ActiveQuestion";
import { CHECKPOINT, useTutorSessionStore, type QuizJudgement, type QuizPrompt } from "@/store/useTutorSessionStore";

const question: QuizPrompt = { quizId: "question-a", stepId: "practice", attemptId: "attempt-a", inputType: "text", prompt: "What does the diagram show?", options: [] };
const accepted: QuizJudgement = { turnId: "attempt-a", stepId: "practice", action: "accept", correctness: "correct", relevance: "on_topic", completeness: "complete", praiseAllowed: true };
const store = () => useTutorSessionStore.getState();
beforeEach(() => store().resetSession());

describe("question judgement and read-only completion", () => {
  it("renders the received verdict instead of remaining in a reviewing state", () => {
    store().setQuizPrompt(question);
    store().applyQuizJudgement(accepted);
    expect(store().quizJudgement).toEqual(accepted);
    const markup = renderToStaticMarkup(<ActiveQuestion question={question} judgement={store().quizJudgement} disabled={false} onAnswer={async () => true} />);
    expect(markup).toContain("Answer accepted. You can review the question.");
    expect(markup).not.toContain("Your tutor is reviewing it.");
    expect(markup).toContain('type="submit" disabled=""');
    expect(markup).toContain(">Accepted</button>");
  });

  it("allows image review after judgement but audio only after code completes feedback", () => {
    const before = questionReviewState(null, "sent", false);
    expect(before.answerLocked).toBe(true);
    expect(before.mediaLocked).toBe(true);
    const judged = questionReviewState(accepted, "sent", false);
    expect(judged.answerLocked).toBe(true);
    expect(judged.mediaLocked).toBe(false);
    expect(judged.audioLocked).toBe(true);
    const completed = questionReviewState(accepted, "sent", false, true);
    expect(completed.answerLocked).toBe(true);
    expect(completed.audioLocked).toBe(false);
    expect(questionReviewState(accepted, "sent", true, true).audioLocked).toBe(true);
  });

  it("rejects stale step/attempt verdicts and clears judgement only for a new prompt identity", () => {
    store().setQuizPrompt(question);
    store().applyQuizJudgement({ ...accepted, turnId: "stale-attempt" });
    expect(store().quizJudgement).toBeNull();
    store().applyQuizJudgement({ ...accepted, stepId: "another-step" });
    expect(store().quizJudgement).toBeNull();
    store().applyQuizJudgement(accepted);
    store().setQuizPrompt({ ...question });
    expect(store().quizJudgement).toEqual(accepted);
    store().setQuizPrompt({ ...question, attemptId: "retry-b" });
    expect(store().quizJudgement).toBeNull();
    store().applyQuizJudgement(accepted);
    expect(store().quizJudgement).toBeNull();
  });

  it("retains the final reviewed question at done and removes it when the cursor leaves", () => {
    store().setQuizPrompt(question);
    store().applyQuizJudgement(accepted);
    store().setCursor({ unitId: "unit", stepId: "practice", checkpoint: CHECKPOINT.done });
    expect(store().quiz).toEqual(question);
    expect(store().quizJudgement).toEqual(accepted);
    store().setCursor({ unitId: "unit", stepId: "next", checkpoint: CHECKPOINT.enter });
    expect(store().quiz).toBeNull();
    expect(store().quizJudgement).toBeNull();
  });
});
