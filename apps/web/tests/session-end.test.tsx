/**
 * How a lesson ends, as the learner sees it: a card for each end reason, Rejoin where the
 * lesson can go on, Exit telling the tutor (`leave`), and why a still mouth is still.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { LIMITS, StudentActionEnvelopeSchema } from "@tutor/contracts";

import { mouthBlockReason } from "@/components/tutor/CharacterStage";
import { JoinLessonOverlay } from "@/components/tutor/JoinLessonOverlay";
import { endCard } from "@/lib/ui/endCard";
import { publishStudentAction } from "@/lib/ui/SessionShell";
import { CHARACTER_STATE, TURN_STATE } from "@/store/useTutorSessionStore";

const SESSION_ID = "11111111-1111-4111-8111-111111111111";

describe("the end card", () => {
  it("names every end reason the contract lists, and calls only a finished lesson complete", () => {
    for (const reason of LIMITS.enums.endReason) {
      for (const resumable of [true, false]) {
        const card = endCard(reason, resumable);
        expect(card.title.length).toBeGreaterThan(0);
        expect(card.body.length).toBeGreaterThan(0);
        expect(card.title === "Lesson complete").toBe(reason === "completed");
      }
    }
  });

  it("gives each cause its own words", () => {
    expect(endCard("completed", false).title).toBe("Lesson complete");
    expect(endCard("student", false).title).toBe("Lesson ended");
    expect(endCard("timeout", false).title).toBe("Time’s up");
    expect(endCard("cost_cap", false).title).toBe("Lesson stopped");
    expect(endCard("error", true).title).toBe("Lesson paused");
    expect(endCard("error", false).title).toBe("Lesson stopped");
    expect(endCard("disconnected", true).title).toBe("Connection lost");
  });

  it("offers Rejoin only where the lesson can go on from where it stopped", () => {
    expect(endCard("error", true).rejoin).toBe(true);
    expect(endCard("disconnected", true).rejoin).toBe(true);
    expect(endCard("error", false).rejoin).toBe(false);
    for (const reason of ["completed", "student", "timeout", "cost_cap", "no_reply"] as const) {
      expect(endCard(reason, true).rejoin).toBe(false);
    }
  });

  it("reads an ended lesson with no reason as a plain end, never as complete", () => {
    expect(endCard(undefined, undefined)).toMatchObject({ title: "Lesson ended", rejoin: false });
  });
});

describe("the tutor-unavailable card", () => {
  const render = (props: Partial<React.ComponentProps<typeof JoinLessonOverlay>>) =>
    renderToStaticMarkup(
      <JoinLessonOverlay
        busy={false}
        error={null}
        onStart={() => {}}
        voiceUnavailable
        {...props}
      />,
    );

  it("offers Try again when the lesson can be picked up again, and always the way back", () => {
    const html = render({ onRejoin: () => {} });
    expect(html).toContain("Try again");
    expect(html).toContain('href="/"');
  });

  it("offers only the way back when it cannot", () => {
    const html = render({});
    expect(html).not.toContain("Try again");
    expect(html).toContain('href="/"');
  });
});

describe("Exit", () => {
  it("tells the tutor the learner is leaving with a leave action the contract accepts", async () => {
    const publishData = vi.fn(async () => undefined);
    const { envelope, published } = await publishStudentAction({
      participant: { publishData } as never,
      sessionId: SESSION_ID,
      syncEpochUs: "1",
      action: "leave",
    });
    expect(published).toBe(true);
    expect(envelope.action).toBe("leave");
    expect(StudentActionEnvelopeSchema.safeParse(envelope).success).toBe(true);
    expect(publishData).toHaveBeenCalledOnce();
  });
});

describe("the mouth's gate", () => {
  it("names why the mouth is shut: no strip, the lesson over, or no speaking cue", () => {
    const speaking = {
      hasMouth: true,
      characterState: CHARACTER_STATE.speaking,
      turnState: TURN_STATE.speaking,
    };
    expect(mouthBlockReason(speaking)).toBeNull();
    expect(mouthBlockReason({ ...speaking, hasMouth: false })).toBe("noSheet");
    expect(mouthBlockReason({ ...speaking, turnState: TURN_STATE.ended })).toBe("ended");
    // A barge-in LiveKit later took back leaves the character listening while the voice
    // plays: that is the stretch `mouth.blocked` reports.
    expect(mouthBlockReason({ ...speaking, characterState: CHARACTER_STATE.listening })).toBe(
      "notSpeaking",
    );
    expect(mouthBlockReason({ ...speaking, turnState: TURN_STATE.thinking })).toBeNull();
  });
});
