/**
 * A lesson PDF's vector figures: a diagram or a chart drawn with lines and shapes is
 * rendered to a picture and marked like an embedded one, and its labels leave the text;
 * frames, tables, drawing around an embedded picture and a decoration on every page are
 * not figures; and a JPEG the document embeds keeps its own bytes.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { LIMITS } from "@tutor/contracts";

import { pdf, solidJpeg, solidPng, type Drawing, type Page } from "./support/pdf";

const MEDIA = LIMITS.session.media;
const INK: [number, number, number] = [0.05, 0.45, 0.5];
const PANEL: [number, number, number] = [0.93, 0.96, 0.97];

/**
 * The extractor, loaded fresh, with the canvas reporting system fonts or none. The test
 * PDFs set their words in Helvetica without embedding it, so only system fonts can draw them.
 */
async function extractor(systemFonts: boolean) {
  vi.resetModules();
  vi.doMock("@napi-rs/canvas", async () => {
    const actual = await vi.importActual<typeof import("@napi-rs/canvas")>("@napi-rs/canvas");
    const canvas = {
      ...actual,
      GlobalFonts: { families: systemFonts ? [{ family: "Stand-in", styles: [] }] : [] },
    };
    return { ...canvas, default: canvas };
  });
  return import("@/lib/lessonPlan/extractPdfLesson");
}

afterEach(() => {
  vi.doUnmock("@napi-rs/canvas");
  vi.resetModules();
});

/** Four boxes, A to D, joined by arrows on a light panel that also holds a title and a key. */
function processPage(): Page {
  const boxes = [60, 180, 302, 420];
  const drawings: Drawing[] = [
    { rect: { x: 40, y: 382, width: 480, height: 140 }, fill: PANEL },
    ...boxes.map((x): Drawing => ({
      rect: { x, y: 420, width: 80, height: 60 },
      fill: [1, 1, 1],
      stroke: INK,
    })),
    ...boxes.slice(0, -1).flatMap((x): Drawing[] => [
      { line: { from: [x + 82, 450], to: [x + 112, 450] }, stroke: INK },
      // An arrowhead: a triangle, the drawing that makes this a figure and not a frame.
      { path: "M 0 0 L -8 -4 L -8 4 Z", x: x + 118, y: 450, fill: INK },
    ]),
  ];
  return {
    lines: [
      { text: "Read the process diagram", x: 50, y: 700, size: 18 },
      { text: "The diagram below shows the main route.", x: 50, y: 562 },
      { text: "WATER ROUTE", x: 50, y: 502 },
      ...boxes.map((x, index) => ({ text: "ABCD"[index], x: x + 36, y: 445 })),
      { text: "Arrows show the main route.", x: 50, y: 392 },
      { text: "Name the stage that comes after B.", x: 50, y: 330 },
    ],
    drawings,
  };
}

// The first render loads the native canvas and pdf.js's renderer, which takes longer than
// vitest's default while the whole suite runs in parallel.
const RENDER_TIMEOUT_MS = 60_000;

describe("extractPdfLesson vector figures", { timeout: RENDER_TIMEOUT_MS }, () => {
  it("renders a diagram drawn with shapes as one picture, marks it and takes its labels out of the text", async () => {
    const { extractPdfLesson, mediaMarker } = await extractor(true);
    const extracted = await extractPdfLesson(await pdf([processPage()]));

    expect(extracted.images).toHaveLength(1);
    const [figure] = extracted.images;
    expect(figure).toMatchObject({ id: "M1", page: 1, channels: 3 });
    expect(figure.jpeg).toBeUndefined();
    // The panel's 480 x 140 points, at the render scale.
    expect(figure.width).toBeGreaterThanOrEqual(480 * MEDIA.figureRenderScale);
    expect(figure.width).toBeLessThan(490 * MEDIA.figureRenderScale);
    expect(figure.height).toBeGreaterThanOrEqual(140 * MEDIA.figureRenderScale);
    expect(figure.data.length).toBe(figure.width * figure.height * 3);
    // Drawn, not blank: the panel's colour and the boxes' ink are both in it.
    const colours = new Set<string>();
    for (let at = 0; at < figure.data.length; at += 3)
      colours.add(figure.data.slice(at, at + 3).join(","));
    expect(colours.size).toBeGreaterThan(2);

    const text = extracted.pages[0].text;
    const lines = text.split("\n");
    expect(lines).toContain(`The diagram below shows the main route. ${mediaMarker("M1")}`);
    // The labels are in the picture, not a table row in the text; the key's sentence stays.
    expect(text).not.toContain("A | B");
    expect(text).not.toContain("WATER ROUTE");
    expect(lines.some((line) => /^[ABCD]$/.test(line))).toBe(false);
    expect(lines).toContain("Arrows show the main route.");
    expect(lines).toContain("Name the stage that comes after B.");
  });

  it("keeps the labels in the text when no font can draw them into the picture", async () => {
    const { extractPdfLesson } = await extractor(false);
    const extracted = await extractPdfLesson(await pdf([processPage()]));
    expect(extracted.images.map((image) => image.id)).toEqual(["M1"]);
    expect(extracted.pages[0].text).toContain("WATER ROUTE");
    expect(extracted.pages[0].text).toContain("A | B | C | D");
  });

  it("finds a bar chart drawn as rectangles on one baseline, with its axis labels", async () => {
    const { extractPdfLesson, mediaMarker } = await extractor(true);
    const heights = [60, 120, 90, 150];
    const extracted = await extractPdfLesson(
      await pdf([
        {
          lines: [
            { text: "Visitors per year, in thousands.", x: 50, y: 520 },
            ...heights.map((_, index) => ({
              text: String(2020 + index),
              x: 92 + index * 70,
              y: 292,
              size: 10,
            })),
            { text: "Which year had the most visitors?", x: 50, y: 230 },
          ],
          drawings: [
            { line: { from: [70, 302], to: [370, 302] } },
            { line: { from: [70, 302], to: [70, 480] } },
            ...heights.map((height, index): Drawing => ({
              rect: { x: 90 + index * 70, y: 302, width: 40, height },
              fill: INK,
            })),
          ],
        },
      ]),
    );
    expect(extracted.images.map((image) => [image.id, image.page])).toEqual([["M1", 1]]);
    const text = extracted.pages[0].text;
    expect(text.split("\n")).toContain(`Visitors per year, in thousands. ${mediaMarker("M1")}`);
    expect(text).not.toContain("2021");
    expect(text).toContain("Which year had the most visitors?");
  });

  it("leaves a table, a framed box and a rule alone: no picture, every word kept", async () => {
    const { extractPdfLesson } = await extractor(true);
    const grid: Drawing[] = [
      { rect: { x: 50, y: 520, width: 450, height: 90 }, stroke: [0.6, 0.6, 0.6] },
      ...[0, 1, 2].map((column): Drawing => ({
        rect: { x: 50 + column * 150, y: 580, width: 150, height: 30 },
        fill: [0.9, 0.9, 0.9],
      })),
      { line: { from: [200, 520], to: [200, 610] } },
      { line: { from: [350, 520], to: [350, 610] } },
      { line: { from: [50, 550], to: [500, 550] } },
      { line: { from: [50, 580], to: [500, 580] } },
    ];
    const extracted = await extractPdfLesson(
      await pdf([
        {
          lines: [
            { text: "Scoring", x: 50, y: 700, size: 18 },
            { text: "Criterion", x: 56, y: 590 },
            { text: "Score", x: 206, y: 590 },
            { text: "Notes", x: 356, y: 590 },
            { text: "Content", x: 56, y: 561 },
            { text: "0-5", x: 206, y: 561 },
            { text: "Key points", x: 356, y: 561 },
            { text: "Fluency", x: 56, y: 530 },
            { text: "0-5", x: 206, y: 530 },
            { text: "Smooth delivery", x: 356, y: 530 },
            { text: "Tip: speak at an even pace and keep going.", x: 60, y: 430 },
          ],
          drawings: [
            ...grid,
            // A framed tip box, with a rounded border, and a rule under the page heading.
            {
              path: "M 8 0 L 472 0 C 476 0 480 4 480 8 L 480 52 C 480 56 476 60 472 60 L 8 60 C 4 60 0 56 0 52 L 0 8 C 0 4 4 0 8 0 Z",
              x: 50,
              y: 400,
              stroke: INK,
            },
            { line: { from: [50, 690], to: [550, 690] } },
          ],
        },
      ]),
    );
    expect(extracted.images).toEqual([]);
    const lines = extracted.pages[0].text.split("\n");
    expect(lines).toContain("Criterion | Score | Notes");
    expect(lines).toContain("Fluency | 0-5 | Smooth delivery");
    expect(lines).toContain("Tip: speak at an even pace and keep going.");
  });

  it("takes drawing around an embedded picture as its frame, not a second picture", async () => {
    const { extractPdfLesson } = await extractor(true);
    const extracted = await extractPdfLesson(
      await pdf([
        {
          lines: [
            { text: "Describe the chart below.", x: 50, y: 520 },
            { text: "You have 25 seconds to study it.", x: 50, y: 254 },
          ],
          pictures: [
            {
              png: await solidPng(236, 176, [120, 30, 30]),
              x: 100,
              y: 304,
              width: 236,
              height: 176,
            },
          ],
          drawings: [
            { rect: { x: 95, y: 299, width: 246, height: 186 }, stroke: INK },
            // Pointers drawn over the picture: slanted lines and arrowheads.
            { line: { from: [80, 470], to: [158, 402] }, stroke: INK },
            { line: { from: [356, 470], to: [278, 402] }, stroke: INK },
            { path: "M 0 0 L 8 -3 L 3 8 Z", x: 158, y: 402, fill: INK },
          ],
        },
      ]),
    );
    expect(extracted.images.map((image) => [image.id, image.width, image.height])).toEqual([
      ["M1", 236, 176],
    ]);
  });

  it("leaves out a decoration drawn the same on every page", async () => {
    const { extractPdfLesson } = await extractor(true);
    const badge: Drawing[] = [
      { path: "M 0 60 L 30 0 L 60 60 Z", x: 480, y: 780, fill: INK },
      { path: "M 10 50 L 50 50 L 30 10 Z", x: 480, y: 780, fill: PANEL },
      { line: { from: [480, 715], to: [540, 715] }, stroke: INK },
    ];
    const pages = [
      "Introduction to the task.",
      "Worked example of the task.",
      "Practice for the task.",
    ].map((said): Page => ({ lines: [{ text: said, x: 50, y: 600 }], drawings: badge }));
    const extracted = await extractPdfLesson(await pdf(pages));
    expect(extracted.images).toEqual([]);
  });

  it("reports a JPEG the document embeds with its own bytes", async () => {
    const { extractPdfLesson } = await extractor(true);
    const photo = await solidJpeg(232, 152, [30, 90, 150]);
    const extracted = await extractPdfLesson(
      await pdf([
        {
          lines: [{ text: "Describe the photograph.", x: 50, y: 600 }],
          pictures: [{ jpeg: photo, x: 50, y: 304, width: 232, height: 152 }],
        },
      ]),
    );
    expect(extracted.images).toHaveLength(1);
    const [image] = extracted.images;
    expect(image).toMatchObject({ id: "M1", width: 232, height: 152 });
    expect(Buffer.from(image.jpeg!).equals(Buffer.from(photo))).toBe(true);
  });
});
