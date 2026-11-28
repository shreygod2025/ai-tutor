/**
 * The reader against TCY's own PDFs: one compact summary per PDF in `fixtures/ir/`.
 *
 * The PDFs are TCY's and are not all in the repository. The two in `content/tcy` always run;
 * the StudyPlanner set runs when `LESSON_PDF_DIR` (default `tmp/lesson/StudyPlanner PDF Docs`
 * at the repository root) holds them, and is skipped otherwise. A summary records what the
 * reader must keep: block types, heading levels (with a digest of their words), list and
 * table shapes, emphasis counts, roles, pictures and the play buttons with no link. `UPDATE_IR_FIXTURES=1` rewrites them
 * after a deliberate change to the reader; the diff is the review.
 */
import { createHash } from "node:crypto";
import { existsSync, readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { extractPdfLesson } from "@/lib/lessonPlan/extractPdfLesson";
import type { DocumentIR } from "@/lib/lessonPlan/documentIr";

const ROOT = path.resolve(import.meta.dirname, "../../..");
const FIXTURES = path.join(import.meta.dirname, "fixtures", "ir");
const PLANNER =
  process.env.LESSON_PDF_DIR ?? path.join(ROOT, "tmp", "lesson", "StudyPlanner PDF Docs");

function walk(directory: string): string[] {
  if (!existsSync(directory)) return [];
  return readdirSync(directory).flatMap((name) => {
    const full = path.join(directory, name);
    if (statSync(full).isDirectory()) return walk(full);
    return /\.pdf$/i.test(name) ? [full] : [];
  });
}

const located = new Map(
  [...walk(path.join(ROOT, "content", "tcy")), ...walk(PLANNER)].map((file) => [
    path.basename(file, ".pdf"),
    file,
  ]),
);

function count<T extends string>(values: T[]): Record<string, number> {
  const out: Record<string, number> = {};
  for (const value of [...values].sort()) out[value] = (out[value] ?? 0) + 1;
  return out;
}

/** What the reader must keep from one PDF, small enough to review in a diff. */
export function summary(ir: DocumentIR) {
  const spans = ir.blocks.flatMap((block) => block.spans);
  return {
    irVersion: ir.irVersion,
    pages: ir.pages,
    types: count(ir.blocks.map((block) => block.type)),
    roles: count(ir.blocks.map((block) => block.role)),
    // A heading's level and a digest of its words: the words themselves are TCY's, and a
    // task's name can trip the forbidden-vendor scan that reads every file here.
    headings: ir.blocks
      .filter((block) => block.type === "heading")
      .map(
        (block) =>
          `${block.level} ${createHash("sha256").update(block.text).digest("hex").slice(0, 8)}`,
      ),
    lists: ir.blocks.filter((block) => block.type === "list").map((block) => block.items!.length),
    tables: ir.blocks
      .filter((block) => block.type === "table")
      .map(
        (block) =>
          `${block.rows!.length}x${Math.max(...block.rows!.map((row) => row.length))}/${block.headerRows}`,
      ),
    emphasis: {
      bold: spans.filter((span) => span.bold).length,
      italic: spans.filter((span) => span.italic).length,
      strike: spans.filter((span) => span.strike).length,
      colour: spans.filter((span) => span.colour).length,
    },
    pictures: ir.report.pictures,
    figures: ir.blocks
      .filter((block) => block.type === "figure")
      .map((block) => `${block.id} ${block.media?.join(",")}`),
    unlinked: ir.report.recordings.unlinked.map(({ page, label }) => `${page} ${label}`),
    problems: ir.report.problems.length,
  };
}

const fixtures = existsSync(FIXTURES)
  ? readdirSync(FIXTURES).filter((name) => name.endsWith(".json"))
  : [];

describe("DocumentIR on TCY's PDFs", () => {
  it("has a summary for every PDF the reader is held to", () => {
    expect(fixtures.length).toBeGreaterThanOrEqual(2);
    for (const name of located.keys()) expect(fixtures).toContain(`${name}.json`);
  });

  for (const fixture of fixtures) {
    const name = fixture.replace(/\.json$/, "");
    const file = located.get(name);
    it.skipIf(file === undefined)(
      `reads ${name} as its summary records`,
      { timeout: 60_000 },
      async () => {
        const ir = (await extractPdfLesson(new Uint8Array(readFileSync(file!)))).ir;
        const actual = summary(ir);
        if (process.env.UPDATE_IR_FIXTURES === "1") {
          writeFileSync(path.join(FIXTURES, fixture), JSON.stringify(actual, null, 1) + "\n");
        }
        expect(actual).toEqual(JSON.parse(readFileSync(path.join(FIXTURES, fixture), "utf8")));
      },
    );
  }
});
