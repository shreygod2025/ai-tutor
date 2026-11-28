/**
 * The reader's DocumentIR on PDFs built in memory: one property per test, each against the
 * shape of document that carries it.
 */
import { describe, expect, it } from "vitest";

import { LIMITS } from "@tutor/contracts";

import { resolveMedia, roleOfLabel } from "@/lib/lessonPlan/documentBlocks";
import { extractPdfLesson } from "@/lib/lessonPlan/extractPdfLesson";

import { pdf, solidPng } from "./support/pdf";

const RED: [number, number, number] = [0.8, 0, 0];

async function read(pages: Parameters<typeof pdf>[0]) {
  return (await extractPdfLesson(await pdf(pages))).ir;
}

describe("DocumentIR", () => {
  it("levels headings by the document's sizes and weights, not one page's", async () => {
    const ir = await read([
      {
        lines: [
          { text: "Describe Image", x: 50, y: 740, size: 22 },
          { text: "How marks are awarded", x: 50, y: 700, size: 16 },
          { text: "Content is judged first.", x: 50, y: 675 },
          { text: "", x: 50, y: 645, pieces: [{ text: "The zero rule", bold: true }] },
          { text: "A response with no content scores nothing.", x: 50, y: 625 },
        ],
      },
      {
        lines: [
          { text: "Practice routine", x: 50, y: 740, size: 16 },
          { text: "Rehearse the opening sentence aloud.", x: 50, y: 715 },
        ],
      },
    ]);
    const headings = ir.blocks.filter((block) => block.type === "heading");
    expect(headings.map((block) => [block.text, block.level])).toEqual([
      ["Describe Image", 1],
      ["How marks are awarded", 2],
      ["The zero rule", 3],
      ["Practice routine", 2],
    ]);
    expect(ir.irVersion).toBe(LIMITS.lesson.document.irVersion);
    expect(ir.blocks.map((block) => block.id)).toEqual([
      "b1-1",
      "b1-2",
      "b1-3",
      "b1-4",
      "b1-5",
      "b2-1",
      "b2-2",
    ]);
    expect(ir.blocks.every((block, index) => block.order === index)).toBe(true);
    const [x0, top, x1, bottom] = ir.blocks[0].bbox!;
    expect(x0).toBe(50);
    expect(top).toBeLessThan(bottom);
    expect(x1).toBeGreaterThan(x0);
  });

  it("joins a paragraph's lines and resolves a line-end hyphen by the document's own spelling", async () => {
    const ir = await read([
      {
        lines: [
          { text: "Speakers from many inter-", x: 50, y: 700 },
          { text: "national backgrounds take a part-", x: 50, y: 685 },
          { text: "time course.", x: 50, y: 670 },
          { text: "An international exam.", x: 50, y: 630 },
        ],
      },
    ]);
    const paragraphs = ir.blocks
      .filter((block) => block.type === "paragraph")
      .map((block) => block.text);
    expect(paragraphs).toEqual([
      "Speakers from many international backgrounds take a part-time course.",
      "An international exam.",
    ]);
  });

  it("keeps a bullet list's items apart, with a wrapped item whole", async () => {
    const ir = await read([
      {
        lines: [
          { text: "Before you speak:", x: 50, y: 700 },
          { text: "• Read the title of the chart", x: 50, y: 680 },
          { text: "• Find the highest and the lowest value and say", x: 50, y: 665 },
          { text: "both with their units", x: 62, y: 650 },
          { text: "• Plan one closing sentence", x: 50, y: 635 },
          { text: "1. Identify the topic", x: 50, y: 600 },
          { text: "2. Select two features", x: 50, y: 585 },
        ],
      },
    ]);
    const lists = ir.blocks.filter((block) => block.type === "list");
    expect(lists.map((block) => block.items)).toEqual([
      [
        "Read the title of the chart",
        "Find the highest and the lowest value and say both with their units",
        "Plan one closing sentence",
      ],
      ["1. Identify the topic", "2. Select two features"],
    ]);
    expect(ir.report.lists).toBe(2);
  });

  it("keeps a bullet drawn apart from its words as one item, not a table column", async () => {
    const ir = await read([
      {
        lines: [
          { text: "•", x: 50, y: 700 },
          { text: "Up to 60 words", x: 68, y: 700 },
          { text: "•", x: 50, y: 685 },
          { text: "One recording attempt", x: 68, y: 685 },
        ],
      },
    ]);
    expect(ir.blocks.map((block) => [block.type, block.items])).toEqual([
      ["list", ["Up to 60 words", "One recording attempt"]],
    ]);
  });

  it("reads a table as rows of cells with its bold header row", async () => {
    const ir = await read([
      {
        lines: [
          { text: "", x: 50, y: 700, pieces: [{ text: "Trait", bold: true }] },
          { text: "", x: 230, y: 700, pieces: [{ text: "Scale", bold: true }] },
          { text: "Content", x: 50, y: 680 },
          { text: "0-3", x: 230, y: 680 },
          { text: "Fluency", x: 50, y: 660 },
          { text: "0-5", x: 230, y: 660 },
        ],
      },
    ]);
    const table = ir.blocks.find((block) => block.type === "table")!;
    expect(table.rows).toEqual([
      ["Trait", "Scale"],
      ["Content", "0-3"],
      ["Fluency", "0-5"],
    ]);
    expect(table.headerRows).toBe(1);
    expect(table.text).toBe("Trait | Scale\nContent | 0-3\nFluency | 0-5");
  });

  it("keeps the emphasis that carries meaning: bold, italic, a colour and a strike-through", async () => {
    const ir = await read([
      {
        // "said tall " runs from x 98 to 142 in 12pt Helvetica after "Mistake: ".
        drawings: [{ line: { from: [98, 704], to: [139, 704] } }],
        lines: [
          {
            text: "",
            x: 50,
            y: 700,
            pieces: [
              { text: "Mistake: ", colour: RED },
              { text: "said tall ", italic: false },
              { text: "never", bold: true },
              { text: " say ", italic: false },
              { text: "trend", italic: true },
            ],
          },
        ],
      },
    ]);
    const block = ir.blocks[0];
    expect(block.text).toBe("Mistake: said tall never say trend");
    expect(block.spans).toEqual(
      expect.arrayContaining([
        { text: "Mistake:", colour: "#cc0000" },
        { text: "never", bold: true },
        { text: "trend", italic: true },
      ]),
    );
    expect(block.spans.find((span) => span.strike)?.text).toContain("tall");
  });

  it("merges words set with wide letter spacing", async () => {
    const extracted = await extractPdfLesson(
      await pdf([
        {
          lines: [
            { text: "", x: 50, y: 700, size: 12, pieces: [{ text: "READ ALOUD", spacing: 6 }] },
            { text: "Read the passage aloud.", x: 50, y: 660 },
          ],
        },
      ]),
    );
    expect(extracted.pages[0].text).toContain("READ ALOUD");
    expect(extracted.ir.blocks[0].text).toBe("READ ALOUD");
  });

  it("gives each block a role from the document's own labels and the section it sits under", async () => {
    const ir = await read([
      {
        lines: [
          { text: "How the task works", x: 50, y: 760, size: 16 },
          { text: "You hear a sentence and repeat it.", x: 50, y: 740 },
          { text: "Example 1: The library opens at nine.", x: 50, y: 710 },
          { text: "Practice task", x: 50, y: 670, size: 16 },
          { text: "Treat each item like the real task.", x: 50, y: 650 },
          { text: "Which word carries the stress?", x: 50, y: 620 },
          { text: "Answer: the second word.", x: 50, y: 590 },
          { text: "Audio script", x: 50, y: 550, size: 16 },
          { text: "The library opens at nine on weekdays.", x: 50, y: 530 },
        ],
      },
    ]);
    const roles = ir.blocks.map((block) => [block.text.slice(0, 20), block.role]);
    expect(roles).toEqual([
      ["How the task works", "teach"],
      ["You hear a sentence ", "teach"],
      ["Example 1: The libra", "example"],
      ["Practice task", "instruction"],
      ["Treat each item like", "instruction"],
      ["Which word carries t", "question"],
      ["Answer: the second w", "answer"],
      ["Audio script", "script"],
      ["The library opens at", "script"],
    ]);
    expect(ir.blocks.every((block) => block.confidence > 0 && block.confidence <= 1)).toBe(true);
  });

  it("reads labels from the published vocabulary, not one exam's wording", () => {
    expect(roleOfLabel("Exercise 3")).toBe("instruction");
    expect(roleOfLabel("7. Worked Example")).toBe("example");
    expect(roleOfLabel("Model answer:")).toBe("answer");
    expect(roleOfLabel("Understand the task")).toBeNull();
  });

  it("reports a play button with no link behind it, and keeps running furniture as furniture", async () => {
    const page = (n: number) => ({
      lines: [
        { text: "TCY Lesson plan", x: 50, y: 780 },
        { text: `Step ${n}`, x: 50, y: 740, size: 16 },
        { text: "Listen to the sentence and repeat it.", x: 50, y: 715 },
        ...(n === 2 ? [{ text: "Play Audio 1", x: 50, y: 690 }] : []),
        {
          text: "Linked recording",
          x: 50,
          y: 660,
          ...(n === 3 ? { link: "https://www.tcyonline.com/a.mp3" } : {}),
        },
        { text: "Keep a steady pace.", x: 50, y: 636 },
      ],
    });
    const ir = await read([page(1), page(2), page(3)]);
    expect(
      ir.blocks.filter((block) => block.role === "furniture" && block.text === "TCY Lesson plan"),
    ).toHaveLength(3);
    expect(ir.report.recordings.unlinked).toEqual([{ page: 2, label: "Play Audio 1" }]);
    expect(ir.report.problems).toEqual([
      expect.objectContaining({ page: 2, quote: "Play Audio 1", severity: "warning" }),
    ]);
    const link = ir.media.find((item) => item.kind === "link")!;
    expect(link).toMatchObject({ page: 3, label: "Linked recording" });
    // The link's words leave the text; its id is anchored on the block it sits beside.
    expect(ir.blocks.some((block) => block.media?.includes(link.id))).toBe(true);

    const resolved = resolveMedia(ir, new Map([[link.id, "audio"]]), []);
    expect(resolved.report.recordings.linked).toBe(1);
    expect(resolved.media.find((item) => item.id === link.id)?.resolved).toBe("audio");
  });

  it("places a picture as a figure block where its top edge sits", async () => {
    const ir = await read([
      {
        lines: [
          { text: "The chart below shows sales.", x: 50, y: 700 },
          { text: "Describe the highest value.", x: 50, y: 400 },
        ],
        pictures: [
          { png: await solidPng(200, 120, [40, 90, 200]), x: 50, y: 450, width: 200, height: 120 },
        ],
      },
    ]);
    expect(ir.blocks.map((block) => block.type)).toEqual(["paragraph", "figure", "paragraph"]);
    expect(ir.blocks[1].media).toEqual(["M1"]);
    expect(ir.report.pictures).toBe(1);
    const left = resolveMedia(ir, new Map(), [{ id: "M1", reason: "over the lesson's files" }]);
    expect(left.report.problems).toEqual([
      expect.objectContaining({ problem: "left out: over the lesson's files" }),
    ]);
  });
});
