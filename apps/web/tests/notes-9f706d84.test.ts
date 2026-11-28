/**
 * The notes sheet of live session 9f706d84 (5 Nov 2026, Describe Image, redesign build
 * f6a83a3), rebuilt from its own plan, cut to the four parts the session reached, and its
 * own checkpoint (`fixtures/notes-9f706d84.json`: the plan, the engine's snapshot as the
 * session saved it, the learner's turns, and the titles of the eight parts it did not
 * reach). The document's Step 1 section is taught by t3 and t4, and its first section by
 * t1: the sheet set t3 and t4 down as one part under Step 1's heading, their goals joined
 * as ".;", Steps 2–3 with no heading of its own, and headed t1 by the document's
 * "Describe Image". Each target is a part of its own, headed as the board heads it.
 */
import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";
import { extractText, getDocumentProxy } from "unpdf";

import { buildNotesDocument, type NotesDocument } from "@/lib/notes/notesModel";
import { renderNotesPdf } from "@/lib/notes/renderNotes";
import { repoPath } from "@/lib/repoRoot";

interface Session {
  readonly plan: {
    readonly sections: { heading: string; targetIds: string[] }[];
    readonly targets: {
      id: string;
      displayTitle: string;
      capability: string;
      chunks: { check: { case: { text: string } | null } | null }[];
    }[];
  };
  readonly engine: unknown;
  readonly learnerTurns: string[];
  readonly notReached: string[];
}

const SESSION = JSON.parse(
  readFileSync(repoPath("apps/web/tests/fixtures/notes-9f706d84.json"), "utf8"),
) as Session;
const DATE = new Date(2026, 10, 5);
const TARGETS = SESSION.plan.targets;

/** The session's sheet; its "not reached" list holds the eight parts the plan cut leaves out. */
function sheet(): NotesDocument {
  const doc = buildNotesDocument({
    blueprint: SESSION.plan,
    engine: SESSION.engine,
    learnerName: "Asha",
    date: DATE,
    learnerTurns: SESSION.learnerTurns,
  });
  return {
    ...doc,
    closing: { ...doc.closing, nextTime: [...doc.closing.nextTime, ...SESSION.notReached] },
  };
}

async function pages(doc: NotesDocument): Promise<string[]> {
  const pdf = await getDocumentProxy(Uint8Array.from(await renderNotesPdf(doc)));
  const { text } = await extractText(pdf, { mergePages: false });
  return text.map((page) => page.replace(/\s+/g, " "));
}

describe("the notes of session 9f706d84", () => {
  it("gives each target taught a part of its own, headed by its own name, with its own goal", () => {
    // The plan as the session had it: one section of the document taught by two targets.
    const step1 = SESSION.plan.sections.find((s) => s.heading.startsWith("Step 1"))!;
    expect(step1.targetIds).toEqual(["t3", "t4"]);
    const doc = sheet();
    expect(doc.sections.map((s) => [s.number, s.title])).toEqual([
      [1, "What the task asks"],
      [2, "How marks are awarded"],
      [3, "Step 1: Topic, type and tense"],
      [4, "Steps 2–3: Main feature and route"],
    ]);
    doc.sections.forEach((section, index) => {
      expect(section.objective).toBe(TARGETS[index].capability.trim());
      expect(section.objective).not.toContain(".;");
    });
    // Each part says what happened to its own target, and to no other.
    expect(doc.sections[2].outcome).toBe("Mastered on your own.");
    expect(doc.sections[3].outcome).toBe("Begun, not finished.");
    // t4's case and its check are under t4's heading, not t3's.
    const t4Case = TARGETS[3].chunks[0].check!.case!.text.trim();
    const t4 = doc.sections[3].blocks;
    expect(t4.some((b) => b.kind === "case" && b.text === t4Case)).toBe(true);
    expect(doc.sections[2].blocks.some((b) => b.kind === "case" && b.text === t4Case)).toBe(
      false,
    );
  });

  it("prints a goal for t1, taught in depth in a section after its brief one, and briefs t2", () => {
    const [t1, t2] = sheet().sections;
    // t1 is named first by the document's brief "Describe Image" section, then taught in
    // depth under "Understand the task": a part taught, its goal printed.
    expect(t1.status).toBe("taught");
    // t2's only section is brief.
    expect(t2.status).toBe("briefed");
  });

  it("prints every part's heading and goal on the sheet, one part to each heading", async () => {
    const text = (await pages(sheet())).join(" ");
    expect(text).toContain("1. What the task asks");
    expect(text).toContain("3. Step 1: Topic, type and tense");
    expect(text).toContain("4. Steps 2–3: Main feature and route");
    expect(text).not.toContain("Step 1: Identify the topic and image type (about 5 seconds)");
    expect(text).not.toContain(".;");
    for (const title of SESSION.notReached) expect(text).toContain(title);
  }, 60_000);
});
