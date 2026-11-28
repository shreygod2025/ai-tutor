/**
 * A lesson PDF's pictures: an image drawn on a page is reported with its pixels and marked
 * on the line nearest its top edge; icons and a logo repeated on every page are not.
 */
import { describe, expect, it } from "vitest";

import { LIMITS } from "@tutor/contracts";

import { extractPdfLesson, mediaMarker } from "@/lib/lessonPlan/extractPdfLesson";

import { pdf, solidPng, type Page, type Picture } from "./support/pdf";

const MIN = LIMITS.session.media.embeddedImageMinSide;

describe("extractPdfLesson pictures", () => {
  it("reports a picture with its pixels and marks it beside its caption", async () => {
    const chart = await solidPng(224, 168, [99, 30, 30]);
    const icon = await solidPng(MIN - 1, MIN - 1, [0, 0, 0]);
    const extracted = await extractPdfLesson(
      await pdf([
        {
          lines: [
            { text: "Describe Image", x: 50, y: 700 },
            { text: "Look at the chart below and name the biggest value.", x: 50, y: 600 },
            { text: "You have 25 seconds to study it.", x: 50, y: 310 },
          ],
          // The chart sits under its caption, drawn at half its size; the icon is a
          // bullet-sized decoration.
          pictures: [
            { png: chart, x: 50, y: 400, width: 112, height: 84 },
            { png: icon, x: 500, y: 760, width: 12, height: 12 },
          ],
        },
      ]),
    );
    expect(extracted.images).toHaveLength(1);
    const [image] = extracted.images;
    // Its own pixels, not the size it is drawn at.
    expect(image).toMatchObject({ id: "M1", page: 1, width: 224, height: 168 });
    expect([3, 4]).toContain(image.channels);
    expect(image.data.length).toBe(224 * 168 * image.channels);
    // Red, as drawn.
    expect([...image.data.slice(0, 3)]).toEqual([99, 30, 30]);
    const lines = extracted.pages[0].text.split("\n");
    expect(lines).toContain(`Look at the chart below and name the biggest value. ${mediaMarker("M1")}`);
    expect(extracted.links).toEqual([]);
  });

  it("gives links and pictures one id space in reading order, and leaves a logo out", async () => {
    const logo = await solidPng(MIN, MIN, [10, 10, 99]);
    const chart = await solidPng(210, 140, [20, 99, 20]);
    const clip = "https://content.tcyonline.com/ai-tutor/describe-image/1.mp3";
    const withLogo = (lines: Page["lines"], pictures: Picture[] = []): Page => ({
      lines,
      pictures: [{ png: logo, x: 450, y: 680, width: MIN, height: MIN }, ...pictures],
    });
    const extracted = await extractPdfLesson(
      await pdf([
        withLogo([{ text: "Describe Image", x: 50, y: 700 }, { text: "An overview of the task.", x: 50, y: 680 }]),
        withLogo(
          // The button is emitted away from its row's heading, as a layout tool does.
          [
            { text: "Play Audio 1", x: 450, y: 600, link: clip },
            { text: "Example 2", x: 50, y: 400 },
            { text: "Example 1", x: 50, y: 600 },
          ],
          [{ png: chart, x: 50, y: 210, width: 210, height: 140 }],
        ),
        withLogo([{ text: "Scoring", x: 50, y: 700 }, { text: "Content, fluency and pronunciation.", x: 50, y: 680 }]),
      ]),
    );
    // The link is higher on its page than the chart, so it is M1 and the chart M2; the logo
    // repeats on every page and is furniture.
    expect(extracted.links).toEqual([{ id: "M1", url: clip, label: "Play Audio 1", page: 2 }]);
    expect(extracted.images.map((image) => [image.id, image.page, image.width])).toEqual([["M2", 2, 210]]);
    const lines = extracted.pages[1].text.split("\n");
    expect(lines).toContain(`Example 1 ${mediaMarker("M1")}`);
    expect(lines).toContain(`Example 2 ${mediaMarker("M2")}`);
    expect(extracted.pages.map((page) => page.text).join("\n")).not.toContain(mediaMarker("M3"));
  });
});
