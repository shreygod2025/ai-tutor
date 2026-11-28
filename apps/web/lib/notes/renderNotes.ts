/**
 * The notes document as a PDF: one study sheet, A4 portrait, in a handwriting face.
 *
 * The page reads like the sheet a good tutor hands over at the end: the title with a
 * highlighter swipe, the big idea, numbered parts each headed by its goal with their rules,
 * the board's own one-liners in blue with the words the tutor highlighted or ringed, and on
 * the right the tables, lists and pictures. Then, each group under its heading and below the
 * part's notes: the examples (a picture in the reading column with what to notice), the
 * quick checks with their answers (or, for a check the tutor wrote live, what a good answer
 * shows) and the feedback each answer got, and the practice, each task's picture or passage
 * before its instruction, then its feedback and the answers its reveal showed. The last block
 * is this learner's: what they said well, what to practise, what is next.
 *
 * Server-side, with pdf-lib. The face is Kalam (OFL, vendored in `./fonts`), which
 * covers Latin and Devanagari, so a Hinglish note prints as written. When the font
 * files cannot be read the sheet falls back to Helvetica and loses nothing but the hand.
 * Pure given its inputs: no network, no database; images arrive as bytes.
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import fontkit from "@pdf-lib/fontkit";
import { PDFDocument, PageSizes, StandardFonts, rgb, type PDFFont, type PDFImage, type PDFPage } from "pdf-lib";

import type { NotesBlock, NotesDocument, NotesFeedback, NotesMark, NotesSection, NotesTask } from "./notesModel";

/* -------------------------------------------------------------------------- */
/* Typography and geometry, in points. Presentation, not policy.               */
/* -------------------------------------------------------------------------- */

const MARGIN = 40;
const GUTTER = 22;
const LEFT_SHARE = 0.58;
const LINE = 1.38;

const SIZE = { title: 22, subtitle: 11, big: 12.5, heading: 15, group: 13, body: 11.5, note: 12, small: 9, footer: 8.5 } as const;

const INK = rgb(0.12, 0.16, 0.22);
const MUTED = rgb(0.42, 0.46, 0.52);
const BLUE = rgb(0.11, 0.31, 0.85);
const RED = rgb(0.78, 0.2, 0.17);
const BAND = rgb(0.99, 0.9, 0.5);
const RULE = rgb(0.8, 0.82, 0.86);
const PANEL = rgb(0.985, 0.975, 0.94);

export interface NotesImage {
  readonly bytes: Uint8Array;
  readonly contentType: string;
}

export type NotesImages = ReadonlyMap<string, NotesImage>;

/* -------------------------------------------------------------------------- */
/* Fonts                                                                       */
/* -------------------------------------------------------------------------- */

function fontFile(name: string): Uint8Array | null {
  const candidates = [
    path.join(process.cwd(), "lib", "notes", "fonts", name),
    path.join(process.cwd(), "apps", "web", "lib", "notes", "fonts", name),
  ];
  try {
    candidates.push(fileURLToPath(new URL(`./fonts/${name}`, import.meta.url)));
  } catch {
    // Not a file URL in this bundle: the cwd candidates stand.
  }
  for (const candidate of candidates) {
    try {
      return new Uint8Array(readFileSync(candidate));
    } catch {
      // try the next
    }
  }
  return null;
}

interface Faces {
  readonly regular: PDFFont;
  readonly bold: PDFFont;
  readonly hand: boolean;
}

async function embedFaces(doc: PDFDocument): Promise<Faces> {
  const regular = fontFile("Kalam-Regular.ttf");
  const bold = fontFile("Kalam-Bold.ttf");
  if (regular && bold) {
    doc.registerFontkit(fontkit);
    // Whole faces, not subsets: Kalam's letters are built from composed glyphs that a
    // subset loses, and a sheet with half its letters missing is worse than a bigger file.
    return {
      regular: await doc.embedFont(regular, { subset: false }),
      bold: await doc.embedFont(bold, { subset: false }),
      hand: true,
    };
  }
  return {
    regular: await doc.embedFont(StandardFonts.Helvetica),
    bold: await doc.embedFont(StandardFonts.HelveticaBold),
    hand: false,
  };
}

/* -------------------------------------------------------------------------- */
/* Text helpers                                                                */
/* -------------------------------------------------------------------------- */

/**
 * Signs a face may have no glyph for, written with characters it has. Kalam has no arrows:
 * a note's "→" printed as an empty box (live, 5 Nov 2026), so it prints "->".
 */
const STAND_INS: Readonly<Record<string, string>> = {
  "→": "->",
  "⟶": "->",
  "➔": "->",
  "➜": "->",
  "➝": "->",
  "↦": "->",
  "⇒": "=>",
  "⟹": "=>",
  "←": "<-",
  "⟵": "<-",
  "⇐": "<=",
  "↔": "<->",
  "⇔": "<=>",
};

const characterSets = new WeakMap<PDFFont, ReadonlySet<number>>();

/** Whether the face has a glyph for `ch`: an embedded face draws one it lacks as an empty box, with no error. */
function drawable(font: PDFFont, ch: string): boolean {
  let set = characterSets.get(font);
  if (!set) {
    set = new Set(font.getCharacterSet());
    characterSets.set(font, set);
  }
  if (!set.has(ch.codePointAt(0) ?? -1)) return false;
  try {
    font.encodeText(ch);
    return true;
  } catch {
    return false;
  }
}

/** One character as the face prints it: itself, a stand-in of characters it has, or a placeholder. */
function printable(font: PDFFont, ch: string): string {
  if (drawable(font, ch)) return ch;
  const standIn = STAND_INS[ch] ?? ch.normalize("NFKD");
  if (standIn !== ch && [...standIn].every((c) => drawable(font, c))) return standIn;
  return "?";
}

/** The text as the face prints it: a character it has no glyph for is never an empty box or an exception. */
function encodable(font: PDFFont, text: string, cache: Map<string, string>): string {
  let out = "";
  for (const ch of text.replace(/[\r\n\t]+/g, " ")) {
    let mapped = cache.get(ch);
    if (mapped === undefined) {
      mapped = printable(font, ch);
      cache.set(ch, mapped);
    }
    out += mapped;
  }
  return out;
}

/** Greedy word wrap by measured width; a word wider than the line is broken by characters. */
export function wrapText(text: string, maxWidth: number, measure: (candidate: string) => number): string[] {
  const words = text.split(/\s+/).filter((word) => word !== "");
  if (words.length === 0) return [""];
  const lines: string[] = [];
  let current = "";
  const push = (word: string) => {
    if (measure(word) <= maxWidth) {
      current = word;
      return;
    }
    let chunk = "";
    for (const ch of word) {
      if (measure(chunk + ch) > maxWidth && chunk !== "") {
        lines.push(chunk);
        chunk = "";
      }
      chunk += ch;
    }
    current = chunk;
  };
  for (const word of words) {
    const candidate = current === "" ? word : `${current} ${word}`;
    if (measure(candidate) <= maxWidth) current = candidate;
    else {
      if (current !== "") lines.push(current);
      push(word);
    }
  }
  if (current !== "") lines.push(current);
  return lines;
}

/* -------------------------------------------------------------------------- */
/* The writer: two columns, paged                                              */
/* -------------------------------------------------------------------------- */

type Column = "left" | "right";

interface Writer {
  readonly doc: PDFDocument;
  readonly faces: Faces;
  readonly cache: Map<string, string>;
  readonly pageWidth: number;
  readonly pageHeight: number;
  readonly left: { x: number; w: number };
  readonly right: { x: number; w: number };
  readonly title: string;
  page: PDFPage;
  y: Record<Column, number>;
  pageNumber: number;
  /** Parts begun on the current page: the first part shares the title page. */
  sectionsOnPage: number;
  /**
   * The current page holds nothing but a check, moved there whole with the case or example
   * it asks on because they did not fit what was left of the page before.
   */
  lonely: boolean;
  /**
   * The current part has begun its groups (its examples, answers, practice): their pictures
   * are read in order with them, in the left column, not beside its notes.
   */
  grouped: boolean;
}

function newPage(w: Writer): void {
  if (w.pageNumber > 0) footer(w);
  w.page = w.doc.addPage([w.pageWidth, w.pageHeight]);
  w.pageNumber += 1;
  w.sectionsOnPage = 0;
  w.lonely = false;
  w.y = { left: w.pageHeight - MARGIN, right: w.pageHeight - MARGIN };
}

/** The brand at the foot of every page, right-aligned against the title and page number. */
const BRAND = "Shiftora.ai";

function footer(w: Writer): void {
  const text = encodable(w.faces.regular, `${w.title}  ·  page ${w.pageNumber}`, w.cache);
  w.page.drawText(text, { x: MARGIN, y: MARGIN / 2, size: SIZE.footer, font: w.faces.regular, color: MUTED });
  const brandWidth = w.faces.bold.widthOfTextAtSize(BRAND, SIZE.footer);
  w.page.drawText(BRAND, { x: w.pageWidth - MARGIN - brandWidth, y: MARGIN / 2, size: SIZE.footer, font: w.faces.bold, color: INK });
}

/** Room for `height` in `column`, turning the page when there is none. */
function ensure(w: Writer, column: Column, height: number): void {
  if (w.y[column] - height < MARGIN + SIZE.footer * 2) newPage(w);
}

function columnOf(w: Writer, column: Column): { x: number; w: number } {
  return column === "left" ? w.left : w.right;
}

function measure(font: PDFFont, size: number) {
  return (candidate: string) => font.widthOfTextAtSize(candidate, size);
}

interface TextStyle {
  readonly size: number;
  readonly font: PDFFont;
  readonly color: ReturnType<typeof rgb>;
  readonly marks?: readonly NotesMark[];
  /** A highlighter band behind the whole first line (a title, the big idea). */
  readonly band?: boolean;
  readonly indent?: number;
}

/** Draw one marked line: highlighter bands first, the words, then any rings. */
function drawMarkedLine(w: Writer, line: string, x: number, y: number, style: TextStyle): void {
  const { font, size } = style;
  const marks = style.marks ?? [];
  const lower = line.toLowerCase();
  const spans = marks
    .map((mark) => {
      const phrase = encodable(font, mark.text, w.cache);
      const at = lower.indexOf(phrase.toLowerCase());
      if (at < 0 || !phrase) return null;
      const before = font.widthOfTextAtSize(line.slice(0, at), size);
      const width = font.widthOfTextAtSize(line.slice(at, at + phrase.length), size);
      return { kind: mark.kind, before, width };
    })
    .filter((span): span is { kind: NotesMark["kind"]; before: number; width: number } => span !== null);
  if (style.band) {
    w.page.drawRectangle({ x: x - 3, y: y - size * 0.28, width: font.widthOfTextAtSize(line, size) + 6, height: size * 1.05, color: BAND, opacity: 0.75 });
  }
  for (const span of spans) {
    if (span.kind !== "highlight") continue;
    w.page.drawRectangle({ x: x + span.before - 1.5, y: y - size * 0.26, width: span.width + 3, height: size * 1.02, color: BAND, opacity: 0.7 });
  }
  w.page.drawText(line, { x, y, size, font, color: style.color });
  for (const span of spans) {
    if (span.kind !== "circle") continue;
    w.page.drawEllipse({
      x: x + span.before + span.width / 2,
      y: y + size * 0.33,
      xScale: span.width / 2 + size * 0.45,
      yScale: size * 0.78,
      borderColor: RED,
      borderWidth: 1.4,
      opacity: 0,
      borderOpacity: 0.95,
    });
  }
}

/** A paragraph in a column, wrapped and paged. Returns the height used. */
function paragraph(w: Writer, column: Column, text: string, style: TextStyle, gapAfter = 4): void {
  const col = columnOf(w, column);
  const indent = style.indent ?? 0;
  const safe = encodable(style.font, text, w.cache);
  const lines = wrapText(safe, col.w - indent, measure(style.font, style.size));
  const step = style.size * LINE;
  lines.forEach((line, index) => {
    ensure(w, column, step);
    w.y[column] -= step;
    drawMarkedLine(w, line, col.x + indent, w.y[column], { ...style, band: style.band && index === 0 });
  });
  w.y[column] -= gapAfter;
}

function hairline(w: Writer, column: Column, gap = 6): void {
  const col = columnOf(w, column);
  ensure(w, column, gap * 2);
  w.y[column] -= gap;
  w.page.drawLine({ start: { x: col.x, y: w.y[column] }, end: { x: col.x + col.w, y: w.y[column] }, thickness: 0.6, color: RULE });
  w.y[column] -= gap;
}

/* -------------------------------------------------------------------------- */
/* Blocks                                                                      */
/* -------------------------------------------------------------------------- */

function rule(w: Writer, text: string): void {
  paragraph(w, "left", text, { size: SIZE.body, font: w.faces.regular, color: INK }, 5);
}

function note(w: Writer, text: string, marks: readonly NotesMark[]): void {
  paragraph(w, "left", text, { size: SIZE.note, font: w.faces.bold, color: BLUE, marks }, 7);
}

/** One paragraph of a block in the left column, to draw or to measure. */
interface Para {
  readonly text: string;
  readonly style: TextStyle;
  readonly gap: number;
}

function exampleParas(w: Writer, text: string, use: string, made: boolean): Para[] {
  const label = made ? "The tutor's own example:" : "Example:";
  return [
    { text: label, style: { size: SIZE.body, font: w.faces.bold, color: INK }, gap: 1 },
    { text, style: { size: SIZE.body, font: w.faces.regular, color: INK, indent: 10 }, gap: use ? 1 : 6 },
    ...(use ? [{ text: use, style: { size: SIZE.small, font: w.faces.regular, color: MUTED, indent: 10 }, gap: 6 }] : []),
  ];
}

/** The case a check is worked on: the one the learner worked on, or one to work on. */
function caseParas(w: Writer, text: string, worked: boolean): Para[] {
  const label = `${worked ? "The case you worked on" : "A case to work on"}:`;
  return [
    { text: label, style: { size: SIZE.body, font: w.faces.bold, color: INK }, gap: 1 },
    { text, style: { size: SIZE.body, font: w.faces.regular, color: INK, indent: 10 }, gap: 6 },
  ];
}

/**
 * A question asked, then its key's answer, or what a good answer shows for one written live;
 * then the feedback their answer got. A question not yet asked has neither: it is listed alone.
 */
function checkParas(w: Writer, question: string, answer: string, shows: readonly string[], feedback?: NotesFeedback): Para[] {
  const paras: Para[] = [
    { text: "Quick check:", style: { size: SIZE.body, font: w.faces.bold, color: INK }, gap: 1 },
    { text: question, style: { size: SIZE.body, font: w.faces.regular, color: INK, indent: 10 }, gap: 1 },
  ];
  const answered: Para[] = answer
    ? [{ text: `Answer: ${answer}`, style: { size: SIZE.body, font: w.faces.regular, color: BLUE, indent: 10 }, gap: 1 }]
    : !shows.length
    ? []
    : [
        { text: "What a good answer shows:", style: { size: SIZE.body, font: w.faces.regular, color: BLUE, indent: 10 }, gap: 1 },
        ...shows.map((line) => ({ text: `• ${line}`, style: { size: SIZE.body, font: w.faces.regular, color: BLUE, indent: 18 }, gap: 1 })),
      ];
  const all = [...paras, ...answered, ...(feedback ? feedbackParas(w, feedback) : [])];
  return all.map((para, index) => (index === all.length - 1 ? { ...para, gap: 7 } : para));
}

/** What their answer got, in plain words (`NotesFeedback`). */
const FEEDBACK: Readonly<Record<NotesFeedback["kind"], string>> = {
  own: "Your answer: right, on your own.",
  later: "Your answer: right on your own when asked again, after help the first time.",
  completed: "Your answer: on the right track, and the tutor completed it.",
  corrected: "Your answer: set right by the tutor, and the idea taught again.",
  taught: "Your answer: you were not sure, so the tutor taught it.",
};

function feedbackParas(w: Writer, feedback: NotesFeedback): Para[] {
  const line = (text: string, color = INK, indent = 10, font = w.faces.regular): Para => ({ text, style: { size: SIZE.body, font, color, indent }, gap: 1 });
  return [
    line(FEEDBACK[feedback.kind], INK, 10, w.faces.bold),
    ...(feedback.said ? [line(`You said: “${feedback.said}”`, MUTED, 18)] : []),
    ...(feedback.added.length ? [line("The tutor added:", INK, 18), ...feedback.added.map((text) => line(`• ${text}`, INK, 26))] : []),
    ...(feedback.watch ? [line(`The mistake: ${feedback.watch}`, RED, 18)] : []),
  ];
}

/** A group of a part's blocks: its examples, the learner's answers, its practice. */
function headingParas(w: Writer, text: string): Para[] {
  return [{ text, style: { size: SIZE.group, font: w.faces.bold, color: INK, marks: [{ kind: "highlight", text }] }, gap: 4 }];
}

/** What a task is called on the sheet: a worked example or a practice task, by its heading. */
function taskTitle(task: NotesTask): string {
  const kind = task.worked ? "Worked example" : "Practice";
  if (!task.heading) return kind;
  return task.heading.toLowerCase().startsWith(kind.toLowerCase()) ? task.heading : `${kind}: ${task.heading}`;
}

function taskTitlePara(w: Writer, b: NotesTask): Para {
  return { text: taskTitle(b), style: { size: SIZE.body + 0.5, font: w.faces.bold, color: INK }, gap: 3 };
}

/**
 * A task's words after its picture, in the pieces a page turn keeps whole: its passage, lines
 * and instruction; the feedback the attempt got; the answers; the model answer; why it works.
 */
function taskPieces(w: Writer, task: NotesTask): Para[][] {
  const label = (text: string): Para => ({ text, style: { size: SIZE.body, font: w.faces.bold, color: INK }, gap: 1 });
  const body = (text: string, color = INK, indent = 10, gap = 1): Para => ({ text, style: { size: SIZE.body, font: w.faces.regular, color, indent }, gap });
  const pieces: Para[][] = [[
    ...(task.passage ? [body(task.passage, INK, 10, 3)] : []),
    ...task.lines.map((line) => body(line)),
    body(`Task: ${task.instruction}`, INK, 0, 4),
    ...(task.state === "left" ? [body("Not tried in the lesson: try it on your own.", MUTED, 10, 4)] : []),
  ]];
  if (task.feedback) {
    pieces.push([
      label("Your attempt:"),
      ...(task.feedback.good ? [body(`What worked: ${task.feedback.good}`)] : []),
      ...(task.feedback.fix ? [body(`To fix next: ${task.feedback.fix}`, RED)] : []),
    ]);
  }
  if (task.answer.length) pieces.push([label("Answer:"), ...task.answer.map((text) => body(text, BLUE))]);
  if (task.model) pieces.push([label("Model answer:"), body(task.model, BLUE)]);
  if (task.why) pieces.push([label("Why it works:"), body(task.why)]);
  return pieces.map((piece) => piece.map((para, index) => (index === piece.length - 1 ? { ...para, gap: para.gap + 3 } : para)));
}

function taskParas(w: Writer, task: NotesTask): Para[] {
  return taskPieces(w, task).flat();
}

/** The height `paras` take in the left column, as `paragraph` lays them out. */
function parasHeight(w: Writer, paras: readonly Para[]): number {
  const col = columnOf(w, "left");
  return paras.reduce((sum, { text, style, gap }) => {
    const lines = wrapText(encodable(style.font, text, w.cache), col.w - (style.indent ?? 0), measure(style.font, style.size));
    return sum + lines.length * style.size * LINE + gap;
  }, 0);
}

/** The left column's paragraphs of `b`, for a block kept whole on a page; none for the rest. */
function leftParas(w: Writer, b: NotesBlock): Para[] {
  if (b.kind === "example") return exampleParas(w, b.text, b.use, b.made);
  if (b.kind === "case") return caseParas(w, b.text, b.worked);
  if (b.kind === "check") return checkParas(w, b.question, b.answer, b.shows ?? [], b.feedback);
  if (b.kind === "heading") return headingParas(w, b.text);
  if (b.kind === "task") {
    // Its title, the room its picture takes, and its first lines: what a heading over it keeps.
    const room = b.images.length ? w.pageHeight * PICTURE_SHARE : 0;
    return [{ ...taskTitlePara(w, b), gap: 3 + room }, ...taskParas(w, b).slice(0, 2)];
  }
  return [];
}

/**
 * A page turn before `blocks` when they do not fit what is left of the page but fit a page:
 * a quick check stays whole with its answers, and the case or example it asks on stays with
 * it (live, 5 Nov 2026: a page held nothing but the last check's two answer lines).
 */
function keepTogether(w: Writer, blocks: readonly NotesBlock[]): boolean {
  const height = parasHeight(w, blocks.flatMap((b) => leftParas(w, b)));
  const page = w.pageHeight - MARGIN - (MARGIN + SIZE.footer * 2);
  if (height <= 0 || height > page) return false;
  const before = w.pageNumber;
  ensure(w, "left", height);
  return w.pageNumber !== before;
}

function drawParas(w: Writer, paras: readonly Para[]): void {
  for (const { text, style, gap } of paras) paragraph(w, "left", text, style, gap);
}

/** One line of an aside: bold for a group's name, indented for its items, in its own ink. */
interface AsideLine {
  readonly text: string;
  readonly bold?: boolean;
  readonly indent?: number;
  readonly color?: ReturnType<typeof rgb>;
}

/** An aside's lines as the right column wraps them, and the box's height. */
function asideLayout(w: Writer, title: string, lines: readonly AsideLine[]) {
  const col = w.right;
  const step = SIZE.body * LINE;
  const titleLines = title ? wrapText(encodable(w.faces.bold, title, w.cache), col.w - 12, measure(w.faces.bold, SIZE.body)) : [];
  const bodyLines = lines.flatMap((line) => {
    const font = line.bold ? w.faces.bold : w.faces.regular;
    return wrapText(encodable(font, line.text, w.cache), col.w - 12 - (line.indent ?? 0), measure(font, SIZE.body)).map((text) => ({
      text,
      bold: line.bold,
      indent: line.indent ?? 0,
      color: line.color ?? INK,
    }));
  });
  return { step, titleLines, bodyLines, height: (titleLines.length + bodyLines.length) * step + 14 };
}

/** The room an aside takes in the right column, the gap after it included. */
function asideHeight(w: Writer, title: string, lines: readonly AsideLine[]): number {
  return asideLayout(w, title, lines).height + 8;
}

/** A boxed aside in the right column: a title with a band, then its lines. */
function aside(w: Writer, title: string, lines: readonly AsideLine[], marks: readonly NotesMark[]): void {
  const col = w.right;
  const { step, titleLines, bodyLines, height } = asideLayout(w, title, lines);
  ensure(w, "right", height + 6);
  const top = w.y.right;
  w.page.drawRectangle({ x: col.x - 4, y: top - height, width: col.w + 8, height, color: PANEL, borderColor: RULE, borderWidth: 0.6 });
  let y = top - 8;
  for (const [index, line] of titleLines.entries()) {
    y -= step;
    drawMarkedLine(w, line, col.x + 2, y, { size: SIZE.body, font: w.faces.bold, color: INK, band: index === 0, marks });
  }
  for (const line of bodyLines) {
    y -= step;
    drawMarkedLine(w, line.text, col.x + 2 + line.indent, y, { size: SIZE.body, font: line.bold ? w.faces.bold : w.faces.regular, color: line.color, marks });
  }
  w.y.right = top - height - 8;
}

function table(w: Writer, title: string, headers: readonly string[], rows: readonly (readonly string[])[], marks: readonly NotesMark[]): void {
  const col = w.right;
  const size = SIZE.small + 0.5;
  const step = size * LINE;
  const cellWidth = (col.w - 4) / Math.max(1, headers.length);
  const wrapCell = (text: string, font: PDFFont) => wrapText(encodable(font, text, w.cache), cellWidth - 6, measure(font, size));
  const header = headers.map((h) => wrapCell(h, w.faces.bold));
  const body = rows.map((row) => row.map((cell) => wrapCell(cell, w.faces.regular)));
  const rowHeight = (cells: string[][]) => Math.max(1, ...cells.map((c) => c.length)) * step + 6;
  const titleLines = title ? wrapText(encodable(w.faces.bold, title, w.cache), col.w - 4, measure(w.faces.bold, SIZE.body)) : [];
  const total = titleLines.length * SIZE.body * LINE + rowHeight(header) + body.reduce((sum, cells) => sum + rowHeight(cells), 0) + 10;
  ensure(w, "right", total + 6);
  let y = w.y.right;
  for (const [index, line] of titleLines.entries()) {
    y -= SIZE.body * LINE;
    drawMarkedLine(w, line, col.x, y, { size: SIZE.body, font: w.faces.bold, color: INK, band: index === 0, marks });
  }
  y -= 4;
  const drawRow = (cells: string[][], bold: boolean) => {
    const height = rowHeight(cells);
    cells.forEach((lines, c) => {
      const x = col.x + c * cellWidth;
      w.page.drawRectangle({ x, y: y - height, width: cellWidth, height, borderColor: RULE, borderWidth: 0.7, opacity: 0 });
      lines.forEach((line, l) => {
        drawMarkedLine(w, line, x + 3, y - 4 - (l + 1) * step + step * 0.3, { size, font: bold ? w.faces.bold : w.faces.regular, color: INK, marks });
      });
    });
    y -= height;
  };
  drawRow(header, true);
  for (const cells of body) drawRow(cells, false);
  w.y.right = y - 10;
}

/** The most of a page's height a picture takes. */
const PICTURE_SHARE = 0.28;

async function picture(
  w: Writer,
  assetId: string,
  title: string,
  images: NotesImages,
  column: Column = "right",
  caption = "",
): Promise<void> {
  const source = images.get(assetId);
  let embedded: PDFImage | null = null;
  if (source) {
    try {
      embedded = source.contentType === "image/png" ? await w.doc.embedPng(source.bytes) : await w.doc.embedJpg(source.bytes);
    } catch {
      embedded = null;
    }
  }
  const col = columnOf(w, column);
  const small = { size: SIZE.small, font: w.faces.regular, color: MUTED };
  if (embedded === null) {
    paragraph(w, column, `[${title || "Lesson image"}]`, small, caption ? 1 : 6);
    if (caption) paragraph(w, column, caption, small, 6);
    return;
  }
  // A picture takes its column's width and at most a little over a quarter of the page.
  const tallest = w.pageHeight * PICTURE_SHARE;
  const scale = Math.min(col.w / embedded.width, tallest / embedded.height, 1);
  const width = embedded.width * scale;
  const height = embedded.height * scale;
  ensure(w, column, height + SIZE.small * LINE + 10);
  w.y[column] -= height;
  w.page.drawImage(embedded, { x: col.x, y: w.y[column], width, height });
  w.page.drawRectangle({ x: col.x, y: w.y[column], width, height, borderColor: RULE, borderWidth: 0.6, opacity: 0 });
  if (title) paragraph(w, column, title, small, caption ? 1 : 6);
  // What to notice in a picture shown as an example.
  if (caption) paragraph(w, column, caption, small, 6);
  if (!title && !caption) w.y[column] -= 6;
}

async function block(w: Writer, b: NotesBlock, images: NotesImages): Promise<void> {
  switch (b.kind) {
    case "rule":
      return rule(w, b.text);
    case "note":
      return note(w, b.text, b.marks);
    case "example":
      return drawParas(w, exampleParas(w, b.text, b.use, b.made));
    case "case":
      return drawParas(w, caseParas(w, b.text, b.worked));
    case "check":
      return drawParas(w, checkParas(w, b.question, b.answer, b.shows ?? [], b.feedback));
    case "heading":
      w.grouped = true;
      return drawParas(w, headingParas(w, b.text));
    case "task":
      return task(w, b, images);
    case "list": {
      // A flow whose steps carry their own numbers ("1. Establish the message") is not
      // numbered again (lab, 12 Nov 2026, Read Aloud: "1. 1. Establish the message").
      const numbered = b.flow && b.items.every((item, index) => item.trim().startsWith(`${index + 1}.`));
      return aside(
        w,
        b.title,
        b.items.map((item, index) => ({ text: b.flow ? (numbered ? item : `${index + 1}. ${item}`) : `• ${item}` })),
        b.marks,
      );
    }
    case "groups":
      return aside(
        w,
        b.title,
        b.groups.flatMap((group) => [{ text: group.name, bold: true }, ...group.items.map((item) => ({ text: `• ${item}`, indent: 8 }))]),
        b.marks,
      );
    case "table":
      return table(w, b.title, b.headers, b.rows, b.marks);
    case "image":
      return picture(w, b.assetId, b.title, images, w.grouped ? "left" : "right", b.caption ?? "");
  }
}

/** Both columns from below whatever either holds: a group or a task starts under the part's notes and pictures. */
function level(w: Writer): void {
  const low = Math.min(w.y.left, w.y.right);
  w.y = { left: low, right: low };
}

/**
 * One of the document's tasks, across the left column: its title, its picture, its passage
 * and lines, then its instruction (as the board put them up), the feedback the attempt got
 * and the answers the reveal showed, its model answer and why it works.
 */
async function task(w: Writer, b: NotesTask, images: NotesImages): Promise<void> {
  level(w);
  const title = taskTitlePara(w, b);
  const paras = taskParas(w, b);
  const pictured = b.images.some((image) => images.has(image.assetId));
  // The title never stands alone at a page's foot: it keeps its picture, or its first lines.
  const first = pictured ? w.pageHeight * PICTURE_SHARE : parasHeight(w, paras.slice(0, 2));
  ensure(w, "left", parasHeight(w, [title]) + first);
  drawParas(w, [title]);
  for (const image of b.images) await picture(w, image.assetId, image.title, images, "left");
  // Each piece whole on a page when it fits one: never a feedback line or two alone at the
  // top of a page.
  for (const piece of taskPieces(w, b)) {
    const height = parasHeight(w, piece);
    if (height <= w.pageHeight - MARGIN - (MARGIN + SIZE.footer * 2)) ensure(w, "left", height);
    drawParas(w, piece);
  }
  w.y.right = Math.min(w.y.right, w.y.left);
}

/* -------------------------------------------------------------------------- */
/* Sections                                                                    */
/* -------------------------------------------------------------------------- */

/**
 * Where a part (or the closing block, `fresh`) begins. A page is a part of the lesson, as
 * the whiteboard showed it: every part after the first starts on a fresh page, never beside
 * the previous part's table (user decision, 12 Oct 2026: one page per heading). A page
 * that holds nothing but the last part's last check, moved there whole with the case it
 * asks on, is no part's own page: the next part starts below it when its opening (`room`)
 * fits there (live, 5 Nov 2026, session e4a587d2: page 5 held only t2's last check).
 */
function sectionStart(w: Writer, room: number, fresh = false): void {
  const headerOnly = w.pageNumber === 1 && !w.sectionsOnPage;
  const low = Math.min(w.y.left, w.y.right);
  const below = !fresh && w.lonely && low - room >= MARGIN + SIZE.footer * 2;
  if (!headerOnly && !below) newPage(w);
  w.lonely = false;
  w.grouped = false;
  w.sectionsOnPage += 1;
  const top = Math.min(w.y.left, w.y.right);
  w.y = { left: top, right: top };
}

/** A part's heading, what happened to it and what it teaches, as `section` writes them. */
function openingParas(w: Writer, s: NotesSection): Para[] {
  return [
    { text: `${s.number}. ${s.title}`, style: { size: SIZE.heading, font: w.faces.bold, color: INK, band: true }, gap: 3 },
    ...goalParas(w, s),
  ];
}

/**
 * What a part teaches, as its goal (not for a part only touched on), then what happened to
 * it in this lesson: the learning objective heads its part (TCY #32).
 */
function goalParas(w: Writer, s: NotesSection): Para[] {
  const goal = s.status !== "briefed" && s.objective ? [{
    text: `Goal: ${s.objective}`,
    style: { size: SIZE.body, font: w.faces.regular, color: INK, marks: [{ kind: "highlight" as const, text: "Goal:" }] },
    gap: 3,
  }] : [];
  const outcome = s.outcome ? [{ text: s.outcome, style: { size: SIZE.small, font: w.faces.regular, color: MUTED }, gap: 5 }] : [];
  return [...goal, ...outcome];
}

/** The first block of a part as the left column writes it, for the room its opening needs. */
function firstParas(w: Writer, b: NotesBlock | undefined): Para[] {
  if (b === undefined) return [];
  if (b.kind === "rule") return [{ text: b.text, style: { size: SIZE.body, font: w.faces.regular, color: INK }, gap: 5 }];
  if (b.kind === "note") return [{ text: b.text, style: { size: SIZE.note, font: w.faces.bold, color: BLUE }, gap: 7 }];
  return leftParas(w, b);
}

async function section(w: Writer, s: NotesSection, images: NotesImages): Promise<void> {
  // A part's heading never stands alone at a page's foot: its opening and its first block.
  sectionStart(w, parasHeight(w, [...openingParas(w, s), ...firstParas(w, s.blocks[0])]) + 10);
  hairline(w, "left", 5);
  w.y.right = w.y.left;
  drawParas(w, openingParas(w, s));
  // The blocks of a group a page turn moved whole, still to draw.
  let moved = 0;
  for (const [index, b] of s.blocks.entries()) {
    if (moved > 0) moved -= 1;
    else {
      // A group's heading starts below the part's notes and pictures, and keeps its first
      // block; a case or an example keeps the check asked on it.
      if (b.kind === "heading") level(w);
      const group = [b];
      if (b.kind === "heading" && s.blocks[index + 1]) group.push(s.blocks[index + 1]);
      const last = group.at(-1)!;
      const after = s.blocks[index + group.length];
      if ((last.kind === "example" || last.kind === "case") && after?.kind === "check") group.push(after);
      const turned = keepTogether(w, group);
      // A check moved whole to a fresh page holds that page alone until a block follows it.
      w.lonely = turned && group.at(-1)?.kind === "check";
      moved = turned ? group.length - 1 : 0;
    }
    await block(w, b, images);
  }
  w.y.left -= 4;
}

function closing(w: Writer, doc: NotesDocument): void {
  const { saidWell, practise, nextTime } = doc.closing;
  if (!saidWell.length && !practise.length && !nextTime.length && !doc.ownNotes.length) return;
  sectionStart(w, 0, true);
  // The closing block is read as one thing, on its own page: the sheet's last leaf. Their
  // own words are on the left; beside them, as a part's lists are, what to practise, what
  // is left for next time and the tutor's own lines (live, 5 Nov 2026, session e4a587d2:
  // the last of eleven parts not reached stood alone on a page of its own).
  w.y.right = w.y.left;
  hairline(w, "left", 5);
  w.y.right = w.y.left;
  const lists: [string, AsideLine[]][] = [
    ["To practise before next time", practise.map((item) => ({ text: `• ${item}`, color: RED }))],
    ["Not reached today, for next time", nextTime.map((item) => ({ text: `• ${item}`, color: MUTED }))],
    ["Also on the board", doc.ownNotes.map((text) => ({ text: `• ${text}` }))],
  ];
  const shown = lists.filter(([, lines]) => lines.length);
  const beside = shown.reduce((sum, [title, lines]) => sum + asideHeight(w, title, lines), 0);
  // Beside their words when they fit the rest of the page; else after them, as they come.
  const fits = w.y.right - beside >= MARGIN + SIZE.footer * 2;
  if (fits) for (const [title, lines] of shown) aside(w, title, lines, []);
  paragraph(w, "left", "Your lesson", { size: SIZE.heading, font: w.faces.bold, color: INK, band: true }, 5);
  if (saidWell.length) {
    paragraph(w, "left", "In your own words, and right:", { size: SIZE.body, font: w.faces.bold, color: INK }, 1);
    for (const { said, asked } of saidWell) {
      // The question first, small: the answer is right for it, not for any check above.
      if (asked) paragraph(w, "left", asked, { size: SIZE.small, font: w.faces.regular, color: MUTED, indent: 10 }, 1);
      paragraph(w, "left", `“${said}”`, { size: SIZE.body, font: w.faces.regular, color: BLUE, indent: 10 }, 2);
    }
    w.y.left -= 5;
  }
  if (fits) return;
  for (const [title, lines] of shown) {
    paragraph(w, "left", `${title}:`, { size: SIZE.body, font: w.faces.bold, color: INK }, 1);
    for (const line of lines) {
      paragraph(w, "left", line.text, { size: SIZE.body, font: w.faces.regular, color: line.color ?? INK, indent: 10 }, 2);
    }
    w.y.left -= 5;
  }
}

/* -------------------------------------------------------------------------- */
/* The sheet                                                                   */
/* -------------------------------------------------------------------------- */

function header(w: Writer, doc: NotesDocument): void {
  paragraph(w, "left", doc.title, { size: SIZE.title, font: w.faces.bold, color: INK, band: true }, 3);
  if (doc.subtitle) paragraph(w, "left", doc.subtitle, { size: SIZE.subtitle, font: w.faces.regular, color: MUTED }, 4);
  const who = [doc.learner ? `Notes for ${doc.learner}` : "Lesson notes", doc.date].filter(Boolean).join("  ·  ");
  paragraph(w, "left", who, { size: SIZE.small, font: w.faces.regular, color: MUTED }, 8);
  w.y.right = w.y.left;
  if (doc.bigIdea) {
    paragraph(w, "left", "The big idea:", { size: SIZE.big, font: w.faces.bold, color: INK }, 1);
    paragraph(w, "left", doc.bigIdea, { size: SIZE.big, font: w.faces.regular, color: INK }, 6);
  }
}

/** The whole sheet as PDF bytes. */
export async function renderNotesPdf(doc: NotesDocument, images: NotesImages = new Map()): Promise<Uint8Array> {
  const pdf = await PDFDocument.create();
  pdf.setTitle(`${doc.title} — notes`);
  pdf.setProducer("Shiftora Tutor");
  pdf.setCreator("Shiftora.ai");
  const faces = await embedFaces(pdf);
  const [pageWidth, pageHeight] = PageSizes.A4;
  const content = pageWidth - MARGIN * 2;
  const leftWidth = Math.round(content * LEFT_SHARE);
  const w: Writer = {
    doc: pdf,
    faces,
    cache: new Map(),
    pageWidth,
    pageHeight,
    left: { x: MARGIN, w: leftWidth },
    right: { x: MARGIN + leftWidth + GUTTER, w: content - leftWidth - GUTTER },
    title: doc.title,
    page: undefined as unknown as PDFPage,
    y: { left: 0, right: 0 },
    pageNumber: 0,
    sectionsOnPage: 0,
    lonely: false,
    grouped: false,
  };
  newPage(w);
  header(w, doc);
  for (const s of doc.sections) await section(w, s, images);
  closing(w, doc);
  footer(w);
  return pdf.save();
}
