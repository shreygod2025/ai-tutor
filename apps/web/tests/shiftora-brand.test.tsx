/**
 * The web app is Shiftora's own tutor: the Shiftora name and wordmark wherever a learner or
 * a client looks, and nothing of TCY's (no logo, no "TCY study planner", no TCY title). The
 * TCY launch and JWT code stays, dormant, under its internal names; only what is shown is
 * checked here.
 */
import { existsSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { extractText, getDocumentProxy } from "unpdf";

import { metadata } from "@/app/layout";
import { JoinLessonOverlay } from "@/components/tutor/JoinLessonOverlay";
import { renderNotesPdf } from "@/lib/notes/renderNotes";

const WEB = process.cwd();

/** The files whose strings reach a learner's screen. */
const SHOWN = [
  "app/layout.tsx",
  "app/page.tsx",
  "components/home/LessonSetup.tsx",
  "app/admin/costs/page.tsx",
  "lib/ui/SessionShell.tsx",
  "lib/ui/endCard.ts",
  "lib/notes/renderNotes.ts",
  "lib/dev/demoAccess.ts",
  ...readdirSync(path.join(WEB, "components", "tutor"))
    .filter((name) => name.endsWith(".tsx"))
    .map((name) => `components/tutor/${name}`),
];

/** Quoted strings and JSX text that name TCY. Comments may cite TCY's feedback; copy may not. */
function shownTcy(source: string): string[] {
  const quoted = source.match(/(["'`])(?:(?!\1)[^\n\\]|\\.)*TCY(?:(?!\1)[^\n\\]|\\.)*\1/g) ?? [];
  const jsxText = source.match(/>[^<>{}\n]*\bTCY\b[^<>{}\n]*</g) ?? [];
  return [...quoted, ...jsxText];
}

describe("the Shiftora brand", () => {
  it("names the page Shiftora Tutor, with no TCY in its title or description", () => {
    expect(metadata.title).toBe("Shiftora Tutor");
    expect(`${metadata.title} ${metadata.description}`).not.toMatch(/TCY|English/);
  });

  it("ships the Shiftora favicon and no TCY logo", () => {
    expect(existsSync(path.join(WEB, "app", "icon.svg"))).toBe(true);
    expect(existsSync(path.join(WEB, "public", "Logo.png"))).toBe(false);
  });

  it("says TCY in no string a learner can see", () => {
    for (const file of SHOWN) {
      expect(shownTcy(readFileSync(path.join(WEB, file), "utf8")), file).toEqual([]);
    }
  });

  it("puts the Shiftora.ai wordmark on the home page and the lesson's top bar", () => {
    for (const file of ["app/page.tsx", "lib/ui/SessionShell.tsx"]) {
      expect(readFileSync(path.join(WEB, file), "utf8"), file).toContain(">Shiftora.ai</span>");
    }
  });

  it("opens the lesson on the start card without TCY's name", () => {
    const html = renderToStaticMarkup(
      <JoinLessonOverlay busy={false} preparing error={null} onStart={() => {}} />,
    );
    expect(html).toContain("Opening your lesson");
    expect(html).not.toContain("TCY");
  });

  it("signs the notes with Shiftora.ai on every page", async () => {
    const bytes = await renderNotesPdf({
      title: "Newton's second law", subtitle: "", learner: "Asha", date: "12 November 2026", bigIdea: "", ownNotes: [],
      closing: { saidWell: [], practise: [], nextTime: [] },
      sections: [{
        number: 1, title: "Force and acceleration", objective: "", keyIdea: "", status: "taught", outcome: "",
        blocks: [{ kind: "rule", text: "The net force on a body equals its mass times its acceleration." }],
      }],
    });
    const pdf = await getDocumentProxy(Uint8Array.from(bytes));
    const { text } = await extractText(pdf, { mergePages: false });
    expect(text.length).toBeGreaterThan(0);
    for (const page of text) expect(page).toContain("Shiftora.ai");
    expect(text.join(" ")).not.toContain("TCY");
  });
});
