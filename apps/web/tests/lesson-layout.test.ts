/**
 * A lesson PDF's structure, read from its geometry: a line set larger than the body text is
 * a heading, and a table comes out one row per line with its cells joined, a wrapped cell
 * staying in its column.
 */
import { readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import {
  CELL_SEPARATOR,
  extractPdfLesson,
  HEADING_MARK,
} from "@/lib/lessonPlan/extractPdfLesson";
import { repoPath } from "@/lib/repoRoot";

import { pdf } from "./support/pdf";

const CHAPTERS = path.join("content", "tcy", "pte-mock-test-1", "instructions");
const READ_ALOUD = path.join(CHAPTERS, "read-aloud", "PTE_Read_Aloud_Concise_Chapter-3.pdf");
const REPEAT_SENTENCE = path.join(
  CHAPTERS,
  "repeat-sentence",
  "PTE_Repeat_Sentence_Concise_Chapter.pdf",
);

function pageLines(text: string): string[] {
  return text.split(/\r?\n/);
}

describe("extractPdfLesson layout", () => {
  it("marks a heading by its size and reads a table one row per line", async () => {
    const bytes = await pdf([
      {
        lines: [
          { text: "How is it scored?", x: 50, y: 740, size: 20 },
          { text: "Three areas are scored, as the table shows.", x: 50, y: 710 },
          // The header row and two rows, the first with a cell that wraps.
          { text: "Scoring area", x: 50, y: 680 },
          { text: "What is assessed", x: 200, y: 680 },
          { text: "What lowers the score", x: 400, y: 680 },
          { text: "Content", x: 50, y: 660 },
          { text: "The words you read.", x: 200, y: 660 },
          { text: "Omissions and insertions.", x: 400, y: 660 },
          { text: "Correct words receive credit.", x: 200, y: 646 },
          { text: "Fluency", x: 50, y: 626 },
          { text: "Smooth rhythm and phrasing.", x: 200, y: 626 },
          { text: "Hesitations and long pauses.", x: 400, y: 626 },
          { text: "Both use a 0-5 scale.", x: 50, y: 596 },
        ],
      },
    ]);
    const extracted = await extractPdfLesson(bytes);
    expect(pageLines(extracted.pages[0].text)).toEqual([
      `${HEADING_MARK}How is it scored?`,
      "Three areas are scored, as the table shows.",
      ["Scoring area", "What is assessed", "What lowers the score"].join(CELL_SEPARATOR),
      [
        "Content",
        "The words you read. Correct words receive credit.",
        "Omissions and insertions.",
      ].join(CELL_SEPARATOR),
      ["Fluency", "Smooth rhythm and phrasing.", "Hesitations and long pauses."].join(
        CELL_SEPARATOR,
      ),
      "Both use a 0-5 scale.",
    ]);
    expect(extracted.title).toBe("How is it scored?");
  });

  it("reads TCY's Read Aloud chapter with its headings and its scoring table", async () => {
    const extracted = await extractPdfLesson(new Uint8Array(readFileSync(repoPath(READ_ALOUD))));
    const first = pageLines(extracted.pages[0].text);
    expect(first).toContain(`${HEADING_MARK}PTE Read Aloud`);
    expect(first).toContain(`${HEADING_MARK}What happens in Read Aloud?`);
    expect(first).toContain(`${HEADING_MARK}How is Read Aloud scored?`);
    expect(first).toContain(
      ["Scoring area", "What is assessed", "What lowers the score"].join(CELL_SEPARATOR),
    );
    expect(first).toContain(
      [
        "Content",
        "The words you read from the prompt. Correct words receive credit.",
        "Omissions, insertions and replacements.",
      ].join(CELL_SEPARATOR),
    );
    expect(first).toContain(
      [
        "Oral Fluency",
        "Smooth rhythm, phrasing, stress and a natural, reasonably constant rate.",
        "Hesitations, repetitions, false starts, long pauses and uneven or staccato delivery.",
      ].join(CELL_SEPARATOR),
    );
    // Body text is neither a heading nor a row, and the subtitle is still found.
    expect(first).toContain(
      "The core idea: Read Aloud is not a race. A strong response combines accurate words, clear pronunciation",
    );
    expect(extracted.title).toBe("PTE Read Aloud");
    expect(extracted.subtitle).toMatch(/^How to read clearly/);
    // The practice page's self-check is a two-column table too.
    const third = pageLines(extracted.pages[2].text);
    expect(third).toContain(
      [
        "Content",
        "Did I read the words accurately, without unnecessary omissions, insertions or replacements?",
      ].join(CELL_SEPARATOR),
    );
  });

  it("keeps a row together when every one of its columns wraps", async () => {
    const extracted = await extractPdfLesson(
      new Uint8Array(readFileSync(repoPath(REPEAT_SENTENCE))),
    );
    const first = pageLines(extracted.pages[0].text);
    expect(first).toContain(`${HEADING_MARK}How the task works`);
    expect(first).toContain(
      [
        "A sentence lasting about 3-9 seconds. The audio cannot be replayed.",
        "When the audio ends, the microphone opens. Start promptly and repeat what you heard. You have 15 seconds to answer.",
      ].join(CELL_SEPARATOR),
    );
    expect(first).toContain(
      ["Keep words together in meaningful phrases.", "If you make a small mistake, keep going."].join(
        CELL_SEPARATOR,
      ),
    );
  });
});

describe("running furniture", () => {
  it("drops a repeated header at the page edge and keeps a repeated instruction mid-page", async () => {
    // TCY's PDFs (14 Oct 2026): the exam's instruction sentence is printed word for word
    // on the worked example and on every practice task; it was dropped as a header.
    const instruction = "You will hear a recording. Type the missing words in each blank.";
    const page = (heading: string, body: string) => ({
      lines: [
        { text: "PTE Academic · Listening Fill in the Blanks", x: 50, y: 800, size: 9 },
        { text: heading, x: 50, y: 740, size: 20 },
        { text: "Tutor: show the gapped text first.", x: 50, y: 710 },
        { text: instruction, x: 50, y: 690 },
        { text: body, x: 50, y: 670 },
        { text: "Student Focus: predict the word class of each gap.", x: 50, y: 650 },
        { text: "Page 3 of 9", x: 50, y: 40, size: 9 },
      ],
    });
    const bytes = await pdf([
      page("7. Worked Example", "Over the past two decades, museums have begun to (1) ________."),
      page("8. Practice Task 1", "Cities that want to (1) ________ to a warmer climate."),
      page("9. Practice Task 2", "Most of the (1) ________ completed the questionnaire."),
    ]);
    const extracted = await extractPdfLesson(bytes);
    for (const extractedPage of extracted.pages) {
      const lines = pageLines(extractedPage.text);
      expect(lines).toContain(instruction);
      expect(lines.some((line) => line.includes("PTE Academic · Listening"))).toBe(false);
    }
  });

  it("drops a running footer that ends in its page number out of the page count", async () => {
    // Dust of Snow's lesson flow (12 Nov 2026): "DUST OF SNOW • ROBERT FROST | 2 / 4" ended
    // every page and was taught as a point ("This is the second page of the notes").
    const page = (n: number, heading: string, body: string) => ({
      lines: [
        { text: heading, x: 50, y: 740, size: 20 },
        { text: body, x: 50, y: 700 },
        { text: `Note ${n}: read the lines aloud before you discuss them.`, x: 50, y: 680 },
        { text: `DUST OF SNOW • ROBERT FROST  ${n} / 4`, x: 50, y: 40, size: 9 },
      ],
    });
    const extracted = await extractPdfLesson(
      await pdf([
        page(1, "What happened", "A crow shakes snow from a hemlock tree."),
        page(2, "What changed", "The speaker's mood changes."),
        page(3, "Hear the echoes", "The end words rhyme in an alternating pattern."),
        page(4, "The biggest word", "The snow saved some part of the day."),
      ]),
    );
    for (const [index, extractedPage] of extracted.pages.entries()) {
      const lines = pageLines(extractedPage.text);
      expect(lines.some((line) => line.includes("ROBERT FROST"))).toBe(false);
      expect(lines).toContain(`Note ${index + 1}: read the lines aloud before you discuss them.`);
    }
  });
});

describe("the document's title", () => {
  it("is the first heading that is not written as sentences, even when a tagline is printed larger", async () => {
    const extracted = await extractPdfLesson(
      await pdf([
        {
          lines: [
            { text: "Describe Image: Select, Structure, Speak", x: 50, y: 740, size: 22 },
            { text: "Identify the main message. Select the strongest details. Speak in order.", x: 50, y: 700, size: 18 },
            { text: "Why this task matters", x: 50, y: 650, size: 14 },
            { text: "A describe image task gives you forty seconds to speak about a chart.", x: 50, y: 630 },
            { text: "You are scored on content, fluency and pronunciation.", x: 50, y: 616 },
          ],
        },
      ]),
    );
    expect(extracted.title).toBe("Describe Image: Select, Structure, Speak");
    expect(extracted.subtitle).toBe("");
  });
});
