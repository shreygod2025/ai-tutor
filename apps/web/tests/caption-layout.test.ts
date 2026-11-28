import { describe, expect, it } from "vitest";
import { captionPages } from "@/components/tutor/captionLayout";

describe("speech-paced caption layout", () => {
  const measure = (text: string) => text.length;

  it("moves to a new page when two measured lines are full, before words become hidden", () => {
    const pages = captionPages("one two three four five six", 9, measure, 2);
    expect(pages).toEqual([
      { start: 0, words: ["one", "two", "three"] },
      { start: 3, words: ["four", "five", "six"] },
    ]);
  });

  it("keeps the page start stable as more words fit", () => {
    expect(captionPages("one two", 12, measure).at(-1)?.start).toBe(0);
    expect(captionPages("one two three", 12, measure).at(-1)?.start).toBe(0);
  });

  it("keeps every received word across widths, including the final word of a burst", () => {
    const words = "The existing labels and the operational diagram give useful clues about the missing words".split(" ");
    for (const width of [12, 24, 48]) {
      const pages = captionPages(words.join(" "), width, measure);
      expect(pages.flatMap(page => page.words)).toEqual(words);
      expect(pages.at(-1)?.words.at(-1)).toBe("words");
      for (const page of pages) expect(page.words[0]).toBe(words[page.start]);
    }
  });

  it("uses font measurements rather than assuming equally wide letters", () => {
    const proportional = (text: string) => [...text].reduce((sum, char) => sum + (char === "W" ? 3 : 1), 0);
    expect(captionPages("iii iii iii iii", 9, proportional, 1)).toHaveLength(2);
    expect(captionPages("WWW WWW WWW WWW", 9, proportional, 1)).toHaveLength(4);
  });

  it("does not split Hindi words or discard a word wider than its container", () => {
    const text = "नमस्ते यह एक उदाहरण है supercalifragilisticexpialidocious";
    expect(captionPages(text, 9, measure).flatMap(page => page.words).join(" ")).toBe(text);
    expect(captionPages("   ", 9, measure)).toEqual([]);
  });
});
