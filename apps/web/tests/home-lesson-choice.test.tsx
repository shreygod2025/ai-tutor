/**
 * The home page's two ways in: a demo lesson, the first choice whenever the catalogue has
 * one, shown with its title, subject, level and summary; or a PDF of one's own. The Expert
 * and Fast model choice and the voice stay under either.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }) }));

const { LessonSetup } = await import("@/components/home/LessonSetup");

const NEWTON = {
  id: "newtons-second-law",
  title: "Newton's Second Law of Motion",
  subject: "Physics",
  level: "Class 11, JEE Main and NEET",
  minutes: 20,
  summary: "How a net force makes a mass accelerate.",
  ready: true,
};

describe("the lesson setup card", () => {
  it("opens on the demo lessons, showing the chosen one's title, subject, level and summary", () => {
    const html = renderToStaticMarkup(
      <LessonSetup
        demoLessons={[
          NEWTON,
          { ...NEWTON, id: "photosynthesis", title: "Photosynthesis", subject: "Biology" },
        ]}
      />,
    );
    expect(html).toMatch(/role="radio" aria-checked="true"[^>]*>Demo lesson/);
    expect(html).toMatch(/role="radio" aria-checked="false"[^>]*>Your own PDF/);
    expect(html).toContain('<select id="demo-lesson"');
    expect(html).toContain("Photosynthesis · Biology");
    expect(html).toContain('data-demo-lesson="newtons-second-law"');
    for (const shown of [
      NEWTON.subject,
      NEWTON.level,
      NEWTON.summary,
      "Newton&#x27;s Second Law of Motion",
    ]) {
      expect(html).toContain(shown);
    }
    expect(html).toContain("the lesson starts at once");
    expect(html).toContain("Start demo lesson");
    expect(html).not.toContain('type="file"');
    // The model and the voice are chosen under either way in.
    expect(html).toContain("Expert");
    expect(html).toContain("Fast");
    expect(html).toContain('aria-label="Voice"');
  });

  it("says a demo lesson not prepared yet takes minutes, and nothing when the store cannot say", () => {
    expect(
      renderToStaticMarkup(<LessonSetup demoLessons={[{ ...NEWTON, ready: false }]} />),
    ).toContain("takes a few minutes");
    const unknown = renderToStaticMarkup(
      <LessonSetup demoLessons={[{ ...NEWTON, ready: null }]} />,
    );
    expect(unknown).not.toContain("starts at once.");
    expect(unknown).not.toContain("takes a few minutes");
  });

  it("is the upload alone when the catalogue is empty", () => {
    const html = renderToStaticMarkup(<LessonSetup demoLessons={[]} />);
    expect(html).not.toContain("Demo lesson");
    expect(html).toContain('type="file"');
    expect(html).toContain("Start lesson");
  });
});
