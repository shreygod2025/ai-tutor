/**
 * How the reading pane turns approved source text into paragraphs and headings.
 *
 * Authored structure (blank lines, "Paragraph A" labels) is honoured first. Text
 * extracted from a PDF page arrives as one block of wrapped lines with no blank
 * lines between paragraphs, so inside a block: full-width lines are wrapping, a
 * short line that ends a sentence ends a paragraph, and a short line with no closing
 * punctuation is a heading. Every piece stays an exact substring of the source
 * (lines are re-joined with their own newlines), so highlight offsets still resolve.
 */

export interface ReadingPart {
  label?: string;
  text: string;
}

/** A line under this many words with no closing punctuation reads as a heading. */
const HEADING_MAX_WORDS = 9;
/** A line this much shorter than the block's typical line ends a paragraph or is a heading. */
const SHORT_LINE_RATIO = 0.7;

export function readingParagraphs(text: string): ReadingPart[] {
  const parts: ReadingPart[] = [];
  for (const block of text.split(/\r?\n\s*\r?\n|(?=^Paragraph [A-Z]\s*$)/m)) {
    if (!block.trim()) continue;
    const labelled = block.match(/^(Paragraph [A-Z])\s*\r?\n([\s\S]*)$/);
    if (labelled) parts.push({ label: labelled[1], text: labelled[2].trim() });
    else parts.push(...wrappedParagraphs(block));
  }
  return parts;
}

function wrappedParagraphs(block: string): ReadingPart[] {
  const lines = block.split(/\r?\n/);
  const lengths = lines
    .map((line) => line.trim().length)
    .filter((length) => length > 0)
    .sort((a, b) => a - b);
  const typical = lengths.length ? lengths[Math.floor(lengths.length / 2)] : 0;
  const short = (line: string) => line.trim().length < typical * SHORT_LINE_RATIO;
  const heading = (line: string) => {
    const trimmed = line.trim();
    return (
      trimmed.split(/\s+/).length <= HEADING_MAX_WORDS &&
      short(line) &&
      /^[A-Z0-9]/.test(trimmed) &&
      !/[.!?,;:]$/.test(trimmed)
    );
  };
  const parts: ReadingPart[] = [];
  let label: string | undefined;
  let current: string[] = [];
  const flush = () => {
    if (current.length) parts.push({ ...(label ? { label } : {}), text: current.join("\n").trim() });
    current = [];
    label = undefined;
  };
  for (const line of lines) {
    if (!line.trim()) {
      flush();
      continue;
    }
    if (lines.length > 1 && heading(line)) {
      flush();
      label = line.trim();
      continue;
    }
    current.push(line);
    if (short(line) && /[.!?]["”)]?$/.test(line.trim())) flush();
  }
  flush();
  return parts.length ? parts : [{ text: block.trim() }];
}
