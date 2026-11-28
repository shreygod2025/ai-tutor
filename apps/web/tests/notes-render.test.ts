/**
 * The notes sheet as a PDF: one document, the handwriting face embedded, the lesson's
 * words on the page and the answers beside their questions. Read back with unpdf, the
 * same reader the lesson lane uses.
 */
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";
import { extractText, getDocumentProxy } from "unpdf";

import { buildNotesDocument } from "@/lib/notes/notesModel";
import { renderNotesPdf, wrapText } from "@/lib/notes/renderNotes";

import { ARTICLES } from "./support/articles";

/** A 1×1 PNG, the smallest picture pdf-lib will embed. */
const ONE_PIXEL_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64",
);

async function textOf(bytes: Uint8Array): Promise<{ pages: number; text: string }> {
  const pdf = await getDocumentProxy(Uint8Array.from(bytes));
  const { totalPages, text } = await extractText(pdf, { mergePages: true });
  return { pages: totalPages, text: text.replace(/\s+/g, " ") };
}

describe("the notes sheet", () => {
  it("renders the whole plan as one study sheet, its questions listed with no key before they are asked", async () => {
    const doc = buildNotesDocument({ blueprint: ARTICLES, engine: null, learnerName: "Asha", date: new Date(2026, 9, 9) });
    const bytes = await renderNotesPdf(doc);
    const { pages, text } = await textOf(bytes);
    // One page per part (the first shares the title page), then the closing block's own.
    expect(pages).toBe(doc.sections.length + (doc.closing.practise.length || doc.closing.nextTime.length ? 1 : 0));
    expect(text).toContain("English Articles");
    expect(text).toContain("The big idea");
    expect(text).toContain("1. A & An");
    expect(text).toContain("Quick check");
    expect(text).toContain("a MBA");
    // No question has been asked yet: none prints its key.
    expect(text).not.toContain("Answer:");
    expect(text).not.toContain("An MBA");
    expect(text).toContain("University");
    expect(text).toContain("Notes for Asha");
    const out = path.join(process.cwd(), "tmp", "notes-test");
    mkdirSync(out, { recursive: true });
    writeFileSync(path.join(out, "articles-plan.pdf"), bytes);
  });

  it("renders this learner's lesson: the parts taught, the picture, and the closing block", async () => {
    const withPicture = {
      ...ARTICLES,
      media: [{ id: "M1", kind: "image", assetId: "asset-1", title: "The pointer picture" }],
      segments: ARTICLES.segments.map((s, i) => (i === 0 ? { ...s, steps: s.steps.map((step, n) => (n === 0 ? { ...step, media: ["M1"] } : step)) } : s)),
    };
    const engine = {
      said: { s1: ["a", "b"], s2: ["c"] },
      outcomes: { s1: { result: "independent" }, s2: { result: "shown" } },
      known: [],
      dropped: [],
      echoes: [{ title: "x", said: "an MBA because of the em sound", right: true }],
      adhocTexts: ["An hour: silent h"],
    };
    const doc = buildNotesDocument({ blueprint: withPicture, engine, learnerName: "Asha", date: new Date(2026, 9, 9) });
    const images = new Map([["asset-1", { bytes: new Uint8Array(ONE_PIXEL_PNG), contentType: "image/png" }]]);
    const bytes = await renderNotesPdf(doc, images);
    const { text } = await textOf(bytes);
    expect(text).toContain("Your lesson");
    expect(text).toContain("an MBA because of the em sound");
    expect(text).toContain("To practise");
    expect(text).toContain("Not reached today");
    expect(text).toContain("No Article");
    expect(text).toContain("Also on the board");
    expect(text).toContain("The pointer picture");
    const out = path.join(process.cwd(), "tmp", "notes-test");
    mkdirSync(out, { recursive: true });
    writeFileSync(path.join(out, "articles-session.pdf"), bytes);
  });

  it("prints a sign the handwriting face has no glyph for with characters it has, never an empty box", async () => {
    // Live, 5 Nov 2026: Kalam has no arrows, and "memorised → Content 0" printed with a box.
    const doc = buildNotesDocument({ blueprint: ARTICLES, engine: null, learnerName: "Asha", date: new Date(2026, 9, 9) });
    const marked = { ...doc, ownNotes: ["Irrelevant, too limited, memorised → Content 0", "Complex visual ⇒ clear description"] };
    const { text } = await textOf(await renderNotesPdf(marked));
    expect(text).toContain("memorised -> Content 0");
    expect(text).toContain("Complex visual => clear description");
    expect(text).not.toContain("→");
  });

  it("keeps a quick check whole with its answers, and the example it asks on with it", async () => {
    // Live, 5 Nov 2026 (session 99897a8e): page 5 held nothing but t3c2k's two answer lines.
    const example = "An image shows a diagram of how a glass bottle is made, with stages from raw materials to the finished bottle.";
    const question = "What tense would you use for that image, and what in the image tells you so?";
    const shows = ["Chooses the present tense.", "Explains that the image has no time reference, being a process."];
    // One line each: the check meets the foot of the page at one of these counts.
    const filler = "Read the title, the units and the time period.";
    for (let rules = 26; rules <= 44; rules += 1) {
      const doc = {
        title: "Describe Image", subtitle: "", learner: "Asha", date: "5 November 2026", bigIdea: "", ownNotes: [],
        closing: { saidWell: [], practise: [], nextTime: [] },
        sections: [{
          number: 1, title: "Step 1: Topic, type and tense", objective: "", keyIdea: "", status: "taught" as const, outcome: "",
          blocks: [
            ...Array.from({ length: rules }, () => ({ kind: "rule" as const, text: filler })),
            { kind: "example" as const, text: example, use: "", made: true },
            { kind: "check" as const, question, answer: "", shows },
          ],
        }],
      };
      const pdf = await getDocumentProxy(Uint8Array.from(await renderNotesPdf(doc)));
      const { text } = await extractText(pdf, { mergePages: false });
      const pages = text.map((page) => page.replace(/\s+/g, " "));
      const last = pages.find((page) => page.includes("being a process"));
      expect(last, `${rules} rules`).toBeDefined();
      expect(last, `${rules} rules`).toContain("What tense would you use");
      expect(last, `${rules} rules`).toContain("glass bottle is made");
      expect(last, `${rules} rules`).toContain("Chooses the present tense");
    }
  }, 60_000);

  it("wraps by measured width and breaks a word wider than the line", () => {
    const measure = (candidate: string) => candidate.length * 10;
    expect(wrapText("one two three", 70, measure)).toEqual(["one two", "three"]);
    expect(wrapText("supercalifragilistic", 50, measure)).toEqual(["super", "calif", "ragil", "istic"]);
    expect(wrapText("", 50, measure)).toEqual([""]);
  });
});
