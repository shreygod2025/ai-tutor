/**
 * A lesson PDF's links: where the document links a recording or an image, the text is
 * marked on the line the link sits beside, and the link's own label is not taught.
 */
import { describe, expect, it } from "vitest";

import { extractPdfLesson, mediaMarker } from "@/lib/lessonPlan/extractPdfLesson";

import { pdf, type Page } from "./support/pdf";

/** A one-page PDF. A line with `link` is drawn as the link's label inside its rectangle. */
const onePagePdf = (lines: Page["lines"]) => pdf([{ lines }]);

const AUDIO_1 = "https://content.tcyonline.com/ai-tutor/repeat-sentence/1.mp3";
const AUDIO_2 = "https://content.tcyonline.com/ai-tutor/repeat-sentence/2.mp3";

describe("extractPdfLesson links", () => {
  it("marks each link beside the line it sits next to and drops the button's label", async () => {
    // The buttons are drawn first, as a layout tool emits them, far from their examples in
    // the content stream; on the page each sits on the same row as its example's heading.
    const extracted = await extractPdfLesson(
      await onePagePdf([
        { text: "Play Audio 1", x: 450, y: 600, link: AUDIO_1 },
        { text: "Play Audio 2", x: 450, y: 510, link: AUDIO_2 },
        { text: "Three Worked Examples", x: 50, y: 700 },
        { text: "Example 1", x: 50, y: 600 },
        { text: "Participation in undergraduate research can sharpen thinking skills.", x: 50, y: 580 },
        { text: "Example 2", x: 50, y: 510 },
        { text: "Attending lectures and making notes are key to your success.", x: 50, y: 490 },
      ]),
    );
    expect(extracted.links).toEqual([
      { id: "M1", url: AUDIO_1, label: "Play Audio 1", page: 1 },
      { id: "M2", url: AUDIO_2, label: "Play Audio 2", page: 1 },
    ]);
    const lines = extracted.pages[0].text.split("\n");
    expect(lines).toContain(`Example 1 ${mediaMarker("M1")}`);
    expect(lines).toContain(`Example 2 ${mediaMarker("M2")}`);
    expect(extracted.pages[0].text).not.toContain("Play Audio");
  });

  it("ignores links that are not https and leaves a page without links untouched", async () => {
    const extracted = await extractPdfLesson(
      await onePagePdf([
        { text: "Repeat Sentence Basics", x: 50, y: 700 },
        { text: "You hear one sentence once and repeat it into the microphone.", x: 50, y: 680 },
        { text: "Old site", x: 50, y: 600, link: "http://example.com/clip.mp3" },
      ]),
    );
    expect(extracted.links).toEqual([]);
    expect(extracted.pages[0].text).toContain("Old site");
    expect(extracted.pages[0].text).not.toContain("{{media");
  });
});
