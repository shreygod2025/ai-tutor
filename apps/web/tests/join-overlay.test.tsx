import React from "react";
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { JoinLessonOverlay, LESSON_FAILED_MESSAGE, LESSON_FAILED_TITLE, VOICE_UNAVAILABLE_MESSAGE } from "@/components/tutor/JoinLessonOverlay";
import { learnerFailureReason } from "@/lib/lessons/learnerStatus";
import { OUTDATED_PLAN_ERROR } from "@/lib/lessons/repository";

const render = (props: Partial<React.ComponentProps<typeof JoinLessonOverlay>>) =>
  renderToStaticMarkup(<JoinLessonOverlay busy={false} error={null} onStart={() => {}} {...props} />);

describe("the Start lesson card", () => {
  it("offers Start lesson once the lesson is ready", () => {
    const html = render({ lessonStatus: { state: "ready" } });
    expect(html).toContain("Start lesson");
    expect(html).not.toContain("disabled");
  });

  it("waits while an uploaded document is still being prepared", () => {
    const html = render({ lessonStatus: { state: "preparing" } });
    expect(html).toContain("Preparing lesson");
    expect(html).toContain("disabled");
  });

  it("stays up, saying the lesson is starting, until the tutor is heard", () => {
    // The wait after pressing Start happens here, not on an empty whiteboard.
    const html = render({ lessonStatus: { state: "ready" }, starting: true });
    expect(html).toContain("Starting your lesson");
    expect(html).toContain("Your tutor is joining");
    expect(html).toContain("Almost there");
    expect(html).not.toContain("Ready to begin?");
    expect(html).toContain('data-starting="true"');
    expect(html).toContain("disabled");
  });

  it("says the lesson is being prepared when the worker is still compiling after Start", () => {
    // A first-time document, or one prepared again: the card names the wait and stays.
    const html = render({ lessonStatus: { state: "preparing" }, starting: true });
    expect(html).toContain("Preparing your lesson");
    expect(html).toContain("reading the document");
    expect(html).toContain("Almost there");
    expect(html).toContain('data-starting="true"');
    expect(html).toContain("disabled");
  });

  it("keeps waiting past the usual time and says so, rather than giving way", () => {
    const html = render({ lessonStatus: { state: "ready" }, starting: true, slow: true });
    expect(html).toContain("Taking a little longer than usual");
    expect(html).toContain("Your tutor is joining");
    expect(html).toContain("disabled");
  });

  it("shows the failure on the card when the lesson fails after Start, and stops waiting", () => {
    const html = render({ lessonStatus: { state: "failed" }, starting: true, slow: true });
    expect(html).toContain("Lesson unavailable");
    expect(html).toContain(LESSON_FAILED_TITLE);
    expect(html).toContain('data-starting="false"');
    expect(html).not.toContain("Taking a little longer");
    expect(html).not.toContain("Almost there");
    expect(html).not.toContain("Starting your lesson");
  });

  it("says the tutor is unavailable when the voice failed for good, with a way back", () => {
    const html = render({ lessonStatus: { state: "ready" }, starting: false, voiceUnavailable: true });
    expect(html).toContain("Tutor unavailable");
    expect(html).toContain("voice is unavailable right now");
    expect(html).toContain(VOICE_UNAVAILABLE_MESSAGE);
    expect(html).toContain('href="/"');
    expect(html).not.toContain("Starting your lesson");
    expect(html).not.toContain("Almost there");
  });

  it("says plainly that the lesson could not be prepared, with the reason and a way back, and no Start", () => {
    const html = render({ lessonStatus: { state: "failed", error: "The document has no text the tutor can read." } });
    expect(html).toContain('data-lesson-status="failed"');
    expect(html).toContain(LESSON_FAILED_TITLE);
    expect(html).toContain("The document has no text the tutor can read.");
    expect(html).toContain(LESSON_FAILED_MESSAGE);
    expect(html).toContain('href="/"');
    expect(html).not.toContain("Start lesson");
    expect(html).not.toContain("Preparing lesson");
  });

  it("says only that it could not be prepared when there is no reason the learner may read", () => {
    const html = render({ lessonStatus: { state: "failed" } });
    expect(html).toContain(LESSON_FAILED_TITLE);
    expect(html).toContain(`role="alert">${LESSON_FAILED_MESSAGE}<`);
  });

  it("never shows a reason that is not one of the web's own sentences, whatever reaches it", () => {
    // What the worker reported when a plan of an earlier shape failed its validation.
    const raw = "13 validation errors for BlueprintV3\nschemaVersion\n  Field required [type=missing, input_value={'title': 'Read Aloud'}]";
    const html = render({ lessonStatus: { state: "failed", error: raw } });
    expect(html).toContain(LESSON_FAILED_TITLE);
    expect(html).toContain(`role="alert">${LESSON_FAILED_MESSAGE}<`);
    expect(html).not.toContain("validation");
    expect(html).not.toContain("BlueprintV3");
  });

  it("tells the learner in plain words when the lesson is being updated for the new tutor", () => {
    const reason = learnerFailureReason(OUTDATED_PLAN_ERROR);
    expect(reason).toBeDefined();
    const html = render({ lessonStatus: { state: "failed", error: reason } });
    expect(html).toContain(`role="alert">${reason} ${LESSON_FAILED_MESSAGE}<`);
    expect(html).not.toContain("publish the PDF");
  });

  it("stops saying it is preparing when the session was refused for good while it waited", () => {
    const html = render({ lessonStatus: { state: "preparing" }, error: "This lesson session is no longer available." });
    expect(html).toContain("Lesson unavailable");
    expect(html).toContain("This lesson session is no longer available.");
    expect(html).not.toContain("Preparing lesson");
    expect(html).toContain("disabled");
  });
});
