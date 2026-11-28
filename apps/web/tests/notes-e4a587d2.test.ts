/**
 * The notes sheet of live session e4a587d2 (5 Nov 2026, Describe Image, redesign build
 * eaaaebc), rebuilt from its own plan (the worker's fixture `describe-image-e4a587d2-t1t3`,
 * the three parts the session reached) and its own checkpoint (`fixtures/notes-e4a587d2.json`:
 * the engine's snapshot as the session saved it, the learner's turns, and the titles of the
 * eleven parts it did not reach). Each test holds what the session's sheet got wrong.
 */
import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";
import { extractText, getDocumentProxy } from "unpdf";

import { buildNotesDocument, tableTitle, type NotesDocument } from "@/lib/notes/notesModel";
import { renderNotesPdf } from "@/lib/notes/renderNotes";
import { repoPath } from "@/lib/repoRoot";

interface Session {
  readonly engine: unknown;
  readonly learnerTurns: string[];
  readonly notReached: string[];
}

interface Plan {
  targets: {
    id: string;
    targetCheck: { case: { id: string; text: string } | null } | null;
    chunks: { check: { case: { id: string; text: string } | null } | null }[];
  }[];
}

const PLAN = JSON.parse(
  readFileSync(
    repoPath("workers/agent/tests/fixtures/plans/describe-image-e4a587d2-t1t3.v3.json"),
    "utf8",
  ),
) as Plan;
const SESSION = JSON.parse(
  readFileSync(repoPath("apps/web/tests/fixtures/notes-e4a587d2.json"), "utf8"),
) as Session;
const DATE = new Date(2026, 10, 5);

/** The session's sheet; its "not reached" list holds the eleven parts the plan cut leaves out. */
function sheet(): NotesDocument {
  const doc = buildNotesDocument({
    blueprint: PLAN,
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

/** Every case a check of the plan works on. */
const CASES = PLAN.targets.flatMap((t) => [
  ...t.chunks.flatMap((c) => (c.check?.case ? [c.check.case] : [])),
  ...(t.targetCheck?.case ? [t.targetCheck.case] : []),
]);

describe("the notes of session e4a587d2", () => {
  it("names each case as the one the learner worked on, never as an example of the tutor's", async () => {
    const doc = sheet();
    const blocks = doc.sections.flatMap((s) => s.blocks);
    const cases = blocks.filter((b) => b.kind === "case");
    expect(cases.map((b) => (b.kind === "case" ? b.text : ""))).toEqual(
      CASES.filter((c) =>
        ["t1c2kc", "t1kc", "t2c3kc", "t2c4kc", "t2kc", "t3c2kc"].includes(c.id),
      ).map((c) => c.text),
    );
    expect(cases.every((b) => b.kind === "case" && b.worked)).toBe(true);
    const caseTexts = new Set(CASES.map((c) => c.text));
    expect(blocks.some((b) => b.kind === "example" && caseTexts.has(b.text))).toBe(false);
    const text = (await pages(doc)).join(" ");
    expect(text).toContain("The case you worked on:");
    // The plan's examples stay examples, the document's own: nothing is made for the lesson.
    expect(text).toContain("Example:");
    expect(text).not.toContain("made for practice");
    expect(text).not.toContain("The tutor's own example:");
  }, 60_000);

  it("says t2 was mastered on its last try after help, and t1 on its own", () => {
    const [t1, t2, t3] = sheet().sections;
    // t1's check was right the first time it was asked.
    expect(t1.outcome).toBe("Mastered on your own.");
    // t2k took a scaffold and a correction before the fresh asking they answered whole.
    expect(t2.outcome).toBe("Mastered on your own at the last try, after help along the way.");
    expect(t3.outcome).toBe("Begun, not finished.");
  });

  it("prints t2's table under no title when its title only writes out its header row", async () => {
    const doc = sheet();
    const table = doc.sections[1].blocks.find((b) => b.kind === "table");
    expect(table).toMatchObject({
      kind: "table",
      title: "",
      headers: ["Criterion", "Score", "What it reflects"],
    });
    expect((await pages(doc)).join(" ")).not.toContain("Criterion | Score");
    // A title that is the table's own name stays.
    expect(tableTitle("Scoring criteria", ["Criterion", "Score"])).toBe("Scoring criteria");
    expect(tableTitle("Criterion | Score", ["Criterion"])).toBe("Criterion | Score");
  });

  it("leaves no page holding only t2's last check, and no page holding one bullet", async () => {
    const all = await pages(sheet());
    // t2k's check never stands alone on a page: another check of t2's is on it, or t3
    // starts below it.
    const t2k = all.findIndex((page) =>
      page.includes("Tell me what they're marking in Describe Image"),
    );
    const checks = all[t2k].split("Quick check:").length - 1;
    expect(checks >= 2 || all[t2k].includes("3. Step 1: Topic and image type")).toBe(true);
    // The closing block is one page: what is left for next time stands beside their words.
    const closing = all.findIndex((page) => page.includes("Your lesson"));
    expect(closing).toBe(all.length - 1);
    for (const title of SESSION.notReached) expect(all[closing]).toContain(title);
    expect(all.length).toBeLessThan(8);
  }, 60_000);
});
