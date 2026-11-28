import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { LIMITS } from "@tutor/contracts";
import { BoardViewport } from "@/components/tutor/BoardViewport";
import { ActiveQuestion } from "@/components/tutor/ActiveQuestion";
import { validateTutorDrawCommand } from "@/lib/canvas/CanvasPort";
import { layoutBoardText, type NativeShape } from "@/lib/canvas/NativeSvgAdapter";
import { publishStudentAction } from "@/lib/ui/SessionShell";

describe("continuous lesson board", () => {
  it("accepts and renders notes below the old slide boundary while preserving earlier notes", () => {
    const later: NativeShape = { id: "later", command: { op: "text", x: 40, y: LIMITS.canvas.boardHeight * 3, text: "A later explanation", fontSize: 30 } };
    expect(validateTutorDrawCommand(later.command).ok).toBe(true);
    expect(layoutBoardText(later.command as Extract<NativeShape["command"], {op: "text"}>)).not.toBeNull();
    const markup = renderToStaticMarkup(<BoardViewport shapes={[{ id: "earlier", command: { op: "text", x: 40, y: 80, text: "Earlier notes" } }, later]} />);
    expect(markup).toContain("Earlier notes");
    expect(markup).toContain("A later explanation");
    expect(markup).toContain('aria-label="Board view"');
    expect(markup).toContain("Follow");
    expect(markup).toContain(`min-width:${LIMITS.canvas.readableMinWidth}px`);
    expect(markup).toContain("Fit overview");
  });
  it("rejects notes beyond the document ceiling", () => {
    expect(validateTutorDrawCommand({ op: "text", x: 40, y: LIMITS.canvas.maxDocumentHeight + 1, text: "outside" }).ok).toBe(false);
  });
  it("renders a text question without requiring a slide or answer options", () => {
    const markup = renderToStaticMarkup(<ActiveQuestion question={{ quizId: "q", stepId: "s", attemptId: "a", inputType: "text", prompt: "Write an example.", options: [] }} disabled={false} onAnswer={async () => true} />);
    expect(markup).toContain("textarea");
    expect(markup).toContain("Write an example.");
    expect(markup).not.toContain('type="radio"');
    expect(markup).toContain("Review board");
    expect(markup).toContain('aria-expanded="true"');
    expect(markup).toContain('aria-live="polite"');
  });
  it("publishes multi-answer identity intact for server-side active-attempt validation", async () => {
    let encoded = "";
    const result = await publishStudentAction({ participant: { publishData: async (bytes: Uint8Array) => { encoded = new TextDecoder().decode(bytes); } }, sessionId: "00000000-0000-4000-8000-000000000001", syncEpochUs: "1", action: "quiz_answer", quizId: "q", stepId: "s", attemptId: "a", optionIds: ["first", "second"] });
    expect(result.published).toBe(true);
    expect(JSON.parse(encoded)).toMatchObject({ quizId: "q", stepId: "s", attemptId: "a", optionIds: ["first", "second"] });
  });
});
