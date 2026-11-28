/**
 * The reader's lines become typed blocks: the `DocumentIR`.
 *
 * `extractPdfLesson` hands over each page as the geometry read it: single lines (one cell)
 * and tables (rows of cells kept in their columns), each cell with its styled stretches,
 * plus the pictures and links on the page and the coloured boxes text sits in. This module
 * decides, across the whole document at once:
 *
 * - HEADINGS by size and weight against the document's body text, not one page's: a line
 *   set larger than the body, or wholly bold, short and not a sentence. Their levels rank
 *   the heading styles the document uses, largest and heaviest first.
 * - LISTS: a line opened by a bullet or a number is an item, and the lines under it that
 *   keep its indent are the rest of that item.
 * - PARAGRAPHS: lines at the body's line pitch, in one box, at one size. A line ending in a
 *   hyphen is joined to the next without the hyphen only when the document spells the
 *   joined word elsewhere; otherwise the hyphen stays and no space is added.
 * - CALLOUTS: a paragraph inside a coloured box.
 * - LABELS: a page's running header or footer (role `furniture`), a short capitalised
 *   kicker above a heading, and a play button with no link behind it.
 * - ROLES from the document's own labels (`LIMITS.lesson.document.roleLabels`), read at the
 *   start of a block or from the heading a block sits under, and from the block's shape: a
 *   question asks.
 * - EMPHASIS: the stretches set bold, italic, struck through or in a colour that is not
 *   the body's and not a grey. A heading's own weight is its type, not emphasis.
 *
 * Nothing here adds or removes a word of the document: every line the page text keeps is
 * in exactly one block, furniture included.
 */
import { LIMITS } from "@tutor/contracts";

import type {
  Block,
  BlockRole,
  DocumentIR,
  Media,
  PublicationProblem,
  PublicationReport,
  Span,
} from "./documentIr";

const DOCUMENT = LIMITS.lesson.document;
/** How sure a reading is, by grade (`LIMITS.lesson.document.confidence`). */
const CONFIDENCE = DOCUMENT.confidence;

/** A rectangle in user space: left, bottom, right, top. */
export type Box = [number, number, number, number];

/** A stretch of a cell set in one style. */
export interface StyledText {
  text: string;
  bold: boolean;
  italic: boolean;
  strike: boolean;
  /** `#rrggbb`. */
  colour: string;
}

/** One cell as read: its words, its styled stretches, and where it sits. */
export interface ReadCell {
  text: string;
  spans: StyledText[];
  x0: number;
  x1: number;
  /** The baseline. */
  y: number;
  size: number;
}

export type ReadEntry =
  | {
      kind: "line";
      cell: ReadCell;
      /** A running header, footer or page number: the page text drops it. */
      furniture?: boolean;
    }
  | { kind: "table"; rows: ReadCell[][]; furniture?: boolean };

export interface ReadMedia {
  id: string;
  kind: "picture" | "link";
  box: Box;
  label: string;
  /** The entry the page text marks it on; -1 when the page had no line for it. */
  entry: number;
}

export interface ReadPage {
  page: number;
  /** The page's visible box: x0, y0, x1, y1. */
  view: Box;
  entries: ReadEntry[];
  media: ReadMedia[];
  /** Filled boxes, coloured and not the page's own background, that text can sit in. */
  frames: Box[];
}

/** A heading is a line, not a paragraph; these bound "line". */
const MAX_HEADING_CHARS = 90;
const MAX_HEADING_WORDS = 14;
/** Larger than the body by this share: a heading by size. */
const HEADING_SIZE_SHARE = 1.15;
/** Within this share of the body's size, a wholly bold line can be a heading by weight. */
const BOLD_HEADING_SIZE_SHARE = 0.9;
/** A line this bold (by characters) is set bold. */
const BOLD_SHARE = 0.9;
/** Lines further apart than this many font sizes are in different paragraphs. */
const PARAGRAPH_GAP = 1.55;
/** List items further apart than this many font sizes are in different lists. */
const LIST_GAP = 2.4;
/** A line that ends a sentence and is shorter than this share of its paragraph's widest line ends the paragraph. */
const SHORT_LINE_SHARE = 0.6;
/** Sizes within this share of each other are one size. */
const SIZE_TOLERANCE = 0.1;
/** A colour whose channels differ by less than this is a grey: never emphasis. */
const GREY_CHROMA = 48;
/** A kicker is at most this many words, all capitals. */
const MAX_KICKER_WORDS = 5;
/** A leading label is at most this many words before its colon. */
const MAX_LABEL_WORDS = 4;
/** A play-button label is at most this long. */
const MAX_BUTTON_CHARS = 40;
/** Points of slack when comparing x positions. */
const X_TOLERANCE = 3;

const BULLET = /^[•●○◦▪▫■□➢➤►▸‣⁃–—\-*✓✔✗✘☐★→]\s+/u;
const ENUMERATOR =
  /^(?:\(?\d{1,2}[.)]|\(?[a-hA-H][.)]|\((?:i{1,3}|iv|v|vi{0,3})\)|(?:i{1,3}|iv|v|vi{0,3})\.)\s+/;

function isSentenceLike(text: string): boolean {
  return /[.!]$/.test(text.trim()) || /[.!?]\s+[A-Z]/.test(text);
}

function words(text: string): string[] {
  return text.split(/\s+/).filter(Boolean);
}

function chroma(colour: string): number {
  const value = Number.parseInt(colour.slice(1), 16);
  const channels = [(value >> 16) & 0xff, (value >> 8) & 0xff, value & 0xff];
  return Math.max(...channels) - Math.min(...channels);
}

/** The value that covers the most characters. */
function modeBy<T>(entries: [T, number][]): T | undefined {
  const weight = new Map<T, number>();
  for (const [key, count] of entries) weight.set(key, (weight.get(key) ?? 0) + count);
  let best: T | undefined;
  let most = -1;
  for (const [key, count] of weight) if (count > most) [best, most] = [key, count];
  return best;
}

function boldShare(cell: ReadCell): number {
  const total = cell.spans.reduce((sum, span) => sum + span.text.replace(/\s/g, "").length, 0);
  if (!total) return 0;
  return (
    cell.spans
      .filter((span) => span.bold)
      .reduce((sum, span) => sum + span.text.replace(/\s/g, "").length, 0) / total
  );
}

function sameSize(a: number, b: number): boolean {
  return Math.abs(a - b) <= SIZE_TOLERANCE * Math.max(a, b);
}

/** A label normalised for comparison with the vocabulary: lower case, no number or punctuation around it. */
function labelKey(label: string): string {
  return label
    .replace(ENUMERATOR, "")
    .toLowerCase()
    .replace(/[\s:.)\]\-–—]*\d*[\s:.)\]\-–—]*$/u, "")
    .replace(/^[^\p{L}]+/u, "")
    .replace(/\s+/g, " ")
    .trim();
}

/** The role a label names, from `roleLabels`: the label is the phrase, or starts with it. */
export function roleOfLabel(label: string): BlockRole | null {
  const key = labelKey(label);
  if (!key) return null;
  let found: BlockRole | null = null;
  let longest = 0;
  for (const [role, phrases] of Object.entries(DOCUMENT.roleLabels) as [BlockRole, string[]][]) {
    for (const phrase of phrases) {
      if ((key === phrase || key.startsWith(phrase + " ")) && phrase.length > longest) {
        found = role;
        longest = phrase.length;
      }
    }
  }
  return found;
}

const escaped = (phrase: string) => phrase.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const PHRASES = DOCUMENT.recordingLabels.map(escaped).join("|");
/** A play button's words: one of `recordingLabels`, with or without its number. */
const BUTTON = new RegExp(`(?:${PHRASES})(?:\\s*\\d+)?`, "iu");
/** A play button set inside a passage: in brackets. */
const BUTTON_IN_TEXT = new RegExp(`\\[((?:${PHRASES})(?:\\s*\\d+)?)\\]`, "giu");

/** A play button's words, when that is all the line says (brackets and number allowed). */
export function recordingLabel(text: string): boolean {
  const key = text.replace(/^[^\p{L}]+|[^\p{L}\p{N}]+$/gu, "").trim();
  if (!key || key.length > MAX_BUTTON_CHARS) return false;
  const match = BUTTON.exec(key);
  return match !== null && match.index === 0 && match[0].length === key.length;
}

/**
 * The play buttons a passage carries: the whole passage, or one in brackets inside it. A
 * button stands on its own; "Play audio 3." inside a sentence is a note about one.
 */
function buttonsIn(text: string): string[] {
  if (recordingLabel(text)) return [text.trim()];
  return [...text.matchAll(BUTTON_IN_TEXT)].map((match) => match[1].trim());
}

/** A paragraph-like run of text lines being assembled. */
interface Unit {
  type: "heading" | "paragraph" | "list" | "label" | "table" | "figure";
  page: number;
  cells: ReadCell[];
  /** List items: the cells of each item. */
  items?: ReadCell[][];
  rows?: ReadCell[][];
  furniture?: boolean;
  frame?: number;
  media: string[];
  /** The y used to place a figure among the lines. */
  top: number;
  byWeight?: boolean;
  confidence: number;
}

interface Joined {
  text: string;
  spans: StyledText[];
}

/** Join cells as lines of one passage: a space between lines, a line-end hyphen resolved. */
function joinLines(cells: ReadCell[], vocabulary: Set<string>): Joined {
  const out: StyledText[] = [];
  for (const [index, cell] of cells.entries()) {
    const spans = cell.spans.map((span) => ({ ...span }));
    if (index > 0 && out.length) {
      const last = out[out.length - 1];
      const next = cell.text;
      if (last.text.endsWith("­")) {
        last.text = last.text.slice(0, -1);
      } else if (/\p{L}-$/u.test(last.text) && /^\p{L}/u.test(next)) {
        // A word broken at a hyphen: joined with no space, the hyphen kept unless the
        // document spells the joined word without one.
        const head = /(\p{L}+)-$/u.exec(last.text)?.[1] ?? "";
        const tail = /^\p{L}+/u.exec(next)?.[0] ?? "";
        if (/^\p{Ll}/u.test(next) && vocabulary.has((head + tail).toLowerCase()))
          last.text = last.text.slice(0, -1);
      } else {
        last.text += " ";
      }
    }
    out.push(...spans);
  }
  return merged(out);
}

function merged(spans: StyledText[]): Joined {
  const out: StyledText[] = [];
  for (const span of spans) {
    const last = out[out.length - 1];
    if (
      last &&
      last.bold === span.bold &&
      last.italic === span.italic &&
      last.strike === span.strike &&
      last.colour === span.colour
    ) {
      last.text += span.text;
    } else out.push({ ...span });
  }
  return { text: out.map((span) => span.text).join(""), spans: out };
}

/** The stretches that carry emphasis: not body weight, not upright, struck, or in a colour. */
function emphasis(spans: StyledText[], bodyColour: string): Span[] {
  const found: Span[] = [];
  for (const span of spans) {
    const text = span.text.trim();
    if (!text) continue;
    const colour =
      span.colour !== bodyColour && chroma(span.colour) >= GREY_CHROMA ? span.colour : undefined;
    if (!span.bold && !span.italic && !span.strike && !colour) continue;
    found.push({
      text,
      ...(span.bold ? { bold: true } : {}),
      ...(span.italic ? { italic: true } : {}),
      ...(span.strike ? { strike: true } : {}),
      ...(colour ? { colour } : {}),
    });
  }
  return found;
}

function cellBox(cell: ReadCell): Box {
  return [cell.x0, cell.y - 0.25 * cell.size, cell.x1, cell.y + 0.85 * cell.size];
}

function unionBox(boxes: Box[]): Box | null {
  if (!boxes.length) return null;
  return boxes.reduce((a, b) => [
    Math.min(a[0], b[0]),
    Math.min(a[1], b[1]),
    Math.max(a[2], b[2]),
    Math.max(a[3], b[3]),
  ]);
}

function topLeft(box: Box | null, view: Box): [number, number, number, number] | undefined {
  if (!box) return undefined;
  const round = (value: number) => Math.round(value * 10) / 10;
  return [
    round(box[0] - view[0]),
    round(view[3] - box[3]),
    round(box[2] - view[0]),
    round(view[3] - box[1]),
  ];
}

function frameOf(cell: ReadCell, frames: Box[]): number | undefined {
  const box = cellBox(cell);
  const cx = (box[0] + box[2]) / 2;
  const cy = (box[1] + box[3]) / 2;
  const index = frames.findIndex(
    (frame) => cx >= frame[0] && cx <= frame[2] && cy >= frame[1] && cy <= frame[3],
  );
  return index >= 0 ? index : undefined;
}

export interface BuildInput {
  title: string;
  pageCount: number;
  pages: ReadPage[];
  /** The page text was cut at the character budget here: the first line left out. */
  cut?: { page: number; quote: string };
}

/** Every word the document spells, lower case: what a line-end hyphen is checked against. */
function vocabularyOf(pages: ReadPage[]): Set<string> {
  const found = new Set<string>();
  for (const page of pages) {
    for (const entry of page.entries) {
      const cells = entry.kind === "line" ? [entry.cell] : entry.rows.flat();
      for (const cell of cells)
        for (const word of cell.text.toLowerCase().match(/\p{L}+/gu) ?? []) found.add(word);
    }
  }
  return found;
}

export function buildDocumentIr(input: BuildInput): DocumentIR {
  const allCells = input.pages.flatMap((page) =>
    page.entries
      .filter((entry) => !entry.furniture)
      .flatMap((entry) => (entry.kind === "line" ? [entry.cell] : entry.rows.flat())),
  );
  const body =
    modeBy(
      allCells.map((cell): [number, number] => [Math.round(cell.size * 2) / 2, cell.text.length]),
    ) ?? 1;
  const bodyColour =
    modeBy(
      allCells.flatMap((cell) =>
        cell.spans.map((span): [string, number] => [span.colour, span.text.length]),
      ),
    ) ?? "#000000";
  const vocabulary = vocabularyOf(input.pages);

  const units: Unit[] = [];
  const entryUnit = new Map<string, Unit>();
  for (const page of input.pages) {
    const pageUnits: Unit[] = [];
    let open: Unit | null = null;
    let previous: ReadCell | null = null;
    const close = () => {
      if (open) pageUnits.push(open);
      open = null;
    };
    for (const [index, entry] of page.entries.entries()) {
      const key = `${page.page}:${index}`;
      if (entry.kind === "table" && entry.furniture && entry.rows.length === 1) {
        // A running footer set as text and a page number: furniture, not a table.
        close();
        const unit: Unit = {
          type: "label",
          page: page.page,
          cells: entry.rows[0],
          furniture: true,
          media: [],
          top: entry.rows[0][0]?.y ?? 0,
          confidence: CONFIDENCE.strong,
        };
        pageUnits.push(unit);
        entryUnit.set(key, unit);
        previous = null;
        continue;
      }
      if (entry.kind === "table") {
        close();
        const unit: Unit = {
          type: "table",
          page: page.page,
          cells: entry.rows.flat(),
          rows: entry.rows,
          furniture: entry.furniture,
          media: [],
          top: entry.rows[0]?.[0]?.y ?? 0,
          confidence: entry.rows.length > 1 ? CONFIDENCE.likely : CONFIDENCE.weak,
        };
        pageUnits.push(unit);
        entryUnit.set(key, unit);
        previous = null;
        continue;
      }
      const cell = entry.cell;
      const text = cell.text;
      const next = page.entries[index + 1];
      const nextCell = next?.kind === "line" ? next.cell : null;
      const gap = previous ? previous.y - cell.y : Infinity;
      const pitch = Math.max(cell.size, previous?.size ?? 0);
      const frame = frameOf(cell, page.frames);
      if (entry.furniture) {
        close();
        const unit: Unit = {
          type: "label",
          page: page.page,
          cells: [cell],
          furniture: true,
          media: [],
          top: cell.y,
          confidence: CONFIDENCE.strong,
        };
        pageUnits.push(unit);
        entryUnit.set(key, unit);
        previous = null;
        continue;
      }
      if (recordingLabel(text)) {
        close();
        const unit: Unit = {
          type: "label",
          page: page.page,
          cells: [cell],
          media: [],
          top: cell.y,
          confidence: CONFIDENCE.fair,
        };
        pageUnits.push(unit);
        entryUnit.set(key, unit);
        previous = cell;
        continue;
      }
      const bold = boldShare(cell) >= BOLD_SHARE;
      const short = text.length <= MAX_HEADING_CHARS && words(text).length <= MAX_HEADING_WORDS;
      const bigger = cell.size >= HEADING_SIZE_SHARE * body;
      // A line whose sentence runs on into the next is a paragraph's first line, however it is set.
      const continued =
        nextCell !== null &&
        cell.y - nextCell.y <= PARAGRAPH_GAP * cell.size &&
        sameSize(cell.size, nextCell.size) &&
        /^\p{Ll}/u.test(nextCell.text);
      // Judged without a leading number: "1. Question Type Overview" is not two sentences.
      const bare = text.replace(ENUMERATOR, "");
      const headingShape =
        short && !/[.,;:]$/.test(bare) && !isSentenceLike(bare) && !BULLET.test(text);
      const kicker =
        words(text).length <= MAX_KICKER_WORDS &&
        /\p{Lu}/u.test(text) &&
        text === text.toUpperCase() &&
        nextCell !== null &&
        nextCell.size > cell.size * (1 + SIZE_TOLERANCE);
      if (headingShape && kicker) {
        close();
        const unit: Unit = {
          type: "label",
          page: page.page,
          cells: [cell],
          frame,
          media: [],
          top: cell.y,
          confidence: CONFIDENCE.guess,
        };
        pageUnits.push(unit);
        entryUnit.set(key, unit);
        previous = cell;
        continue;
      }
      // A numbered line set wholly bold is a numbered heading when it is coloured apart from
      // the body or does not open a run of items; otherwise it is the first of a numbered list.
      const nextIsItem =
        nextCell !== null && (BULLET.test(nextCell.text) || ENUMERATOR.test(nextCell.text));
      const coloured = cell.spans.every(
        (span) => span.colour !== bodyColour && chroma(span.colour) >= GREY_CHROMA,
      );
      const byWeight =
        bold &&
        cell.size >= BOLD_HEADING_SIZE_SHARE * body &&
        (!ENUMERATOR.test(text) || coloured || !nextIsItem);
      const heading = headingShape && !continued && (bigger || byWeight);
      if (heading) {
        const current = open as Unit | null;
        // A heading set on two lines is one heading.
        if (
          current?.type === "heading" &&
          previous !== null &&
          sameSize(previous.size, cell.size) &&
          gap <= PARAGRAPH_GAP * pitch &&
          current.byWeight === !bigger
        ) {
          current.cells.push(cell);
        } else {
          close();
          open = {
            type: "heading",
            page: page.page,
            cells: [cell],
            frame,
            media: [],
            top: cell.y,
            byWeight: !bigger,
            confidence: bigger ? CONFIDENCE.strong : CONFIDENCE.fair,
          };
        }
        entryUnit.set(key, open!);
        previous = cell;
        continue;
      }
      const item = BULLET.test(text) || ENUMERATOR.test(text);
      const current = open as Unit | null;
      if (item) {
        if (current?.type === "list" && gap <= LIST_GAP * pitch) {
          current.items!.push([cell]);
          current.cells.push(cell);
        } else {
          close();
          open = {
            type: "list",
            page: page.page,
            cells: [cell],
            items: [[cell]],
            frame,
            media: [],
            top: cell.y,
            confidence: CONFIDENCE.labelled,
          };
        }
        entryUnit.set(key, open!);
        previous = cell;
        continue;
      }
      if (current?.type === "list" && previous !== null && gap <= PARAGRAPH_GAP * pitch) {
        // A line under an item that keeps the item's indent is more of that item.
        const opener = current.items![current.items!.length - 1][0];
        if (cell.x0 > opener.x0 + X_TOLERANCE || /^\p{Ll}/u.test(text)) {
          current.items![current.items!.length - 1].push(cell);
          current.cells.push(cell);
          entryUnit.set(key, current);
          previous = cell;
          continue;
        }
      }
      if (current?.type === "paragraph" && previous !== null) {
        const widest = Math.max(...current.cells.map((line) => line.x1 - line.x0));
        const ended =
          /[.!?:]["”’)]?$/.test(previous.text) &&
          previous.x1 - previous.x0 < SHORT_LINE_SHARE * widest &&
          !/^\p{Ll}/u.test(text);
        if (
          gap <= PARAGRAPH_GAP * pitch &&
          sameSize(previous.size, cell.size) &&
          current.frame === frame &&
          !ended
        ) {
          current.cells.push(cell);
          entryUnit.set(key, current);
          previous = cell;
          continue;
        }
      }
      close();
      open = {
        type: "paragraph",
        page: page.page,
        cells: [cell],
        frame,
        media: [],
        top: cell.y,
        confidence: CONFIDENCE.likely,
      };
      entryUnit.set(key, open);
      previous = cell;
    }
    close();
    // Pictures take their place among the lines by their top edge; links go to the line they are marked on.
    for (const media of page.media) {
      if (media.kind === "picture") {
        const unit: Unit = {
          type: "figure",
          page: page.page,
          cells: [],
          media: [media.id],
          top: media.box[3],
          confidence: CONFIDENCE.certain,
        };
        const at = pageUnits.findIndex(
          (other) => other.type !== "figure" && other.top < media.box[3],
        );
        pageUnits.splice(at < 0 ? pageUnits.length : at, 0, unit);
        continue;
      }
      const owner = media.entry >= 0 ? entryUnit.get(`${page.page}:${media.entry}`) : undefined;
      const target =
        owner ?? pageUnits.filter((unit) => !unit.furniture).at(-1) ?? pageUnits.at(-1);
      if (target) target.media.push(media.id);
    }
    units.push(...pageUnits);
  }

  // Heading levels: the document's heading styles ranked by size, then weight.
  const style = (unit: Unit) =>
    `${Math.round(unit.cells[0].size * 2) / 2}:${unit.byWeight ? 0 : 1}`;
  const styles = [...new Set(units.filter((unit) => unit.type === "heading").map(style))].sort(
    (a, b) => {
      const [sa, wa] = a.split(":").map(Number);
      const [sb, wb] = b.split(":").map(Number);
      return sb - sa || wb - wa;
    },
  );

  const blocks: Block[] = [];
  const counters = new Map<number, number>();
  const viewOf = new Map(input.pages.map((page) => [page.page, page.view]));
  for (const unit of units) {
    const n = (counters.get(unit.page) ?? 0) + 1;
    counters.set(unit.page, n);
    const view = viewOf.get(unit.page)!;
    const boxes = unit.cells.map(cellBox);
    let block: Block;
    const base = { id: `b${unit.page}-${n}`, page: unit.page, order: blocks.length };
    if (unit.type === "table") {
      const rows = unit.rows!.map((row) => row.map((cell) => cell.text));
      let header = 0;
      while (
        header < unit.rows!.length - 1 &&
        unit.rows![header].every((cell) => boldShare(cell) >= BOLD_SHARE)
      )
        header += 1;
      block = {
        ...base,
        bbox: topLeft(unionBox(boxes), view),
        type: "table",
        text: rows.map((row) => row.join(" | ")).join("\n"),
        spans: emphasis(
          unit.rows!.flat().flatMap((cell) => cell.spans),
          bodyColour,
        ),
        rows,
        headerRows: header,
        role: "teach",
        confidence: unit.confidence,
      };
    } else if (unit.type === "list") {
      const items = unit.items!.map((cells) => joinLines(cells, vocabulary));
      const texts = items.map((item) => item.text.replace(BULLET, "").trim());
      block = {
        ...base,
        bbox: topLeft(unionBox(boxes), view),
        type: "list",
        text: texts.join("\n"),
        spans: emphasis(
          items.flatMap((item) => item.spans),
          bodyColour,
        ),
        items: texts,
        role: "teach",
        confidence: unit.confidence,
      };
    } else if (unit.type === "figure") {
      const picture = input.pages
        .find((page) => page.page === unit.page)
        ?.media.find((media) => media.id === unit.media[0]);
      block = {
        ...base,
        bbox: topLeft(picture?.box ?? null, view),
        type: "figure",
        text: "",
        spans: [],
        role: "teach",
        confidence: unit.confidence,
      };
    } else {
      const joined = joinLines(unit.cells, vocabulary);
      const level =
        unit.type === "heading"
          ? (Math.min(3, styles.indexOf(style(unit)) + 1) as 1 | 2 | 3)
          : undefined;
      const callout = unit.type === "paragraph" && unit.frame !== undefined;
      block = {
        ...base,
        bbox: topLeft(unionBox(boxes), view),
        type: callout ? "callout" : unit.type,
        ...(level ? { level } : {}),
        text: joined.text,
        spans: unit.type === "paragraph" ? emphasis(joined.spans, bodyColour) : [],
        role: unit.furniture ? "furniture" : "teach",
        confidence: callout ? CONFIDENCE.fair : unit.confidence,
      };
    }
    if (unit.media.length) block.media = [...unit.media];
    blocks.push(block);
  }
  assignRoles(blocks);

  const media: Media[] = input.pages.flatMap((page) =>
    page.media.map((item): Media => ({
      id: item.id,
      kind: item.kind,
      page: page.page,
      bbox: topLeft(item.box, page.view),
      label: item.label,
    })),
  );
  return {
    irVersion: DOCUMENT.irVersion,
    title: input.title,
    pages: input.pageCount,
    blocks,
    media,
    report: publicationReport(blocks, media, input.cut),
  };
}

/** A block's own label: a heading or label's words, else the words before an early colon or its bold opening. */
function leadingLabel(block: Block): string {
  if (block.type === "heading" || block.type === "label") return block.text;
  const first =
    block.type === "list"
      ? (block.items?.[0] ?? "")
      : block.type === "table"
        ? (block.rows?.[0]?.[0] ?? "")
        : block.text;
  const colon = /^([^:]{1,40}):/.exec(first)?.[1];
  if (colon && words(colon).length <= MAX_LABEL_WORDS) return colon;
  const opening = block.spans[0];
  if (
    opening?.bold &&
    first.startsWith(opening.text) &&
    words(opening.text).length <= MAX_LABEL_WORDS
  )
    return opening.text;
  return "";
}

/**
 * Each block's role: its own label first, then the label of the heading it sits under, then
 * its shape. A heading's context lasts until the next heading of its level or above.
 */
function assignRoles(blocks: Block[]): void {
  const context: { level: number; role: BlockRole; fresh: boolean }[] = [];
  for (const block of blocks) {
    if (block.role === "furniture") continue;
    const own = roleOfLabel(leadingLabel(block));
    if (block.type === "heading") {
      const level = block.level ?? 3;
      while (context.length && context[context.length - 1].level >= level) context.pop();
      if (own) context.push({ level, role: own, fresh: true });
      block.role = own ?? "teach";
      block.confidence = Math.min(block.confidence, own ? CONFIDENCE.labelled : CONFIDENCE.fair);
      continue;
    }
    if (block.type === "label" && recordingLabel(block.text)) {
      block.role = "furniture";
      block.confidence = Math.min(block.confidence, CONFIDENCE.fair);
      continue;
    }
    const inherited = context.at(-1);
    const asks = /\?/.test(block.text) || /_{3,}/.test(block.text);
    let role: BlockRole = "teach";
    let confidence = CONFIDENCE.weak;
    const previous = blocks[blocks.indexOf(block) - 1];
    if (own === "instruction" && inherited?.role === "instruction" && !inherited.fresh) {
      // A labelled item inside a practice section is one of its questions.
      role = "question";
      confidence = CONFIDENCE.fair;
    } else if (own) {
      role = own;
      confidence = CONFIDENCE.labelled;
    } else if (block.type === "list" && previous?.role === "question") {
      // The options under a question are part of it.
      role = "question";
      confidence = CONFIDENCE.weak;
    } else if (inherited?.role === "instruction") {
      role =
        inherited.fresh && !asks
          ? "instruction"
          : asks || block.type === "list" || block.type === "table"
            ? "question"
            : "instruction";
      confidence = CONFIDENCE.guess;
    } else if (inherited) {
      role = inherited.role;
      confidence = CONFIDENCE.weak;
    } else if (asks && /\?\s*$/.test(block.text.trim())) {
      role = "question";
      confidence = CONFIDENCE.weak;
    }
    if (inherited) inherited.fresh = false;
    // A label that names a role sets the context for what follows it, up to the next heading.
    if (own && block.type === "label") context.push({ level: 4, role: own, fresh: true });
    block.role = role;
    block.confidence = Math.min(block.confidence, confidence);
  }
}

function publicationReport(
  blocks: Block[],
  media: Media[],
  cut?: { page: number; quote: string },
): PublicationReport {
  // Every play button left in the text has no link behind it: a linked one's words leave the text.
  const unlinked: { page: number; label: string }[] = [];
  for (const block of blocks) {
    const passages =
      block.type === "table"
        ? block.rows!.flat()
        : block.type === "list"
          ? block.items!
          : [block.text];
    for (const passage of passages)
      for (const label of buttonsIn(passage)) unlinked.push({ page: block.page, label });
  }
  const problems: PublicationProblem[] = unlinked.map(({ page, label }) => ({
    page,
    quote: label,
    problem:
      "this reads as a play button but has no link behind it, so there is no recording to play",
    severity: "warning",
  }));
  if (cut) {
    problems.push({
      page: cut.page,
      quote: cut.quote,
      problem: `the text from here on is past the ${LIMITS.materials.maxExtractedChars} characters a lesson reads and is left out`,
      severity: "warning",
    });
  }
  return {
    blocks: blocks.length,
    headings: blocks.filter((block) => block.type === "heading").length,
    tables: blocks.filter((block) => block.type === "table").length,
    lists: blocks.filter((block) => block.type === "list").length,
    pictures: blocks.filter((block) => block.type === "figure").length,
    recordings: { linked: media.filter((item) => item.resolved === "audio").length, unlinked },
    tasks: [],
    problems,
  };
}

/**
 * The report once publication has fetched the document's links: which are recordings,
 * which pictures were left out and why, and which links are plain hyperlinks.
 */
export function resolveMedia(
  ir: DocumentIR,
  resolved: Map<string, "audio" | "image" | "plain">,
  omitted: { id: string; reason: string }[],
): DocumentIR {
  const left = new Map(omitted.map((item) => [item.id, item.reason]));
  const media = ir.media.map((item): Media => {
    if (left.has(item.id)) return { ...item, resolved: "omitted" };
    const kind = resolved.get(item.id);
    if (kind) return { ...item, resolved: kind };
    return item.kind === "picture" ? { ...item, resolved: "image" } : item;
  });
  const problems = ir.report.problems.filter((problem) => !problem.problem.startsWith("left out:"));
  for (const item of media) {
    if (item.resolved === "omitted") {
      problems.push({
        page: item.page,
        quote: item.label || item.id,
        problem: `left out: ${left.get(item.id)}`,
        severity: "warning",
      });
    }
  }
  return {
    ...ir,
    media,
    report: {
      ...ir.report,
      recordings: {
        ...ir.report.recordings,
        linked: media.filter((item) => item.resolved === "audio").length,
      },
      problems,
    },
  };
}
