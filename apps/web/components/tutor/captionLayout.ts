import { LIMITS } from "@tutor/contracts";

export interface CaptionPage {
  /** Absolute word offset keeps already-visible word elements stable. */
  start: number;
  words: string[];
}

/** Fit the received words to the actual font and width, preserving every word. */
export function captionPages(
  text: string,
  width: number,
  measure: (text: string) => number,
  maxLines = LIMITS.datachannel.captionMaxLines,
): CaptionPage[] {
  const words = text.trim().split(/\s+/).filter(Boolean);
  const pages: CaptionPage[] = [];
  let page: CaptionPage = { start: 0, words: [] };
  let lineWidth = 0;
  let lines = 1;
  const space = measure(" ");
  for (const [index, word] of words.entries()) {
    const wordWidth = measure(word);
    if (lineWidth > 0 && lineWidth + space + wordWidth > width) {
      if (lines >= maxLines) {
        pages.push(page);
        page = { start: index, words: [] };
        lines = 1;
      } else {
        lines += 1;
      }
      lineWidth = 0;
    }
    page.words.push(word);
    lineWidth = lineWidth > 0 ? lineWidth + space + wordWidth : wordWidth;
  }
  if (page.words.length) pages.push(page);
  return pages;
}
