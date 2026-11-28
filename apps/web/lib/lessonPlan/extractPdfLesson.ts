/**
 * Read a lesson-plan PDF into ordered, titled sections.
 *
 * ADR-038. `apps/web/lib/storage/pdfInspect.ts` records why this app held no PDF
 * parser: one more dependency reading documents inside the request path. That
 * reasoning still governs STUDENT uploads, which is why it keeps its byte-scan
 * guards. This module is the narrow exception the ADR opens — an operator-only
 * lane, behind the team-demo credential, for a document the operator chose — and
 * it runs BEHIND those same guards rather than instead of them: magic bytes,
 * encryption, byte budget and page budget are all checked before `unpdf` is
 * given anything. Behind the same guards, `pdf-lib` reads a plain JPEG's own bytes
 * out of the file and `@napi-rs/canvas` is what pdf.js renders vector figures on.
 *
 * WHAT IT PRODUCES. One reading, two forms. The page text: each page's lines in
 * document order, with running headers and footers removed, which the worker's lesson
 * source reads today. The `DocumentIR` (`documentIr.ts`, built in `documentBlocks.ts`):
 * the same lines as typed blocks with headings levelled across the document, lists,
 * tables, emphasis, anchored media, roles, furniture kept as furniture, and the
 * publisher's report. Turning either into a lesson is the compiler's job, and keeping
 * them apart is what lets the extraction be tested against real PDFs without a launch.
 *
 * STYLE. Weight and slant come from the font pdf.js loaded for a run; colour, strike-through
 * and letter spacing from the operator list (`textPaint.ts`), which says what colour each
 * run is painted in, which thin rules cross it, and how far apart its letters are set.
 *
 * GEOMETRY. The parser gives every run of text its position and font size, and the
 * page text is built from that rather than from the parser's own line breaks. Runs at
 * one height form a line; a wide gap inside a line separates cells, so a table comes
 * out one row per line with its cells joined by " | " and a cell that wraps onto the
 * next line stays in its column. A line set markedly larger than the page's body text
 * is a heading and is written as `## heading`. `tutor_agent.lesson.source` reads both
 * markers.
 *
 * LINKS. A recording or an image the document links to (an `https` link annotation)
 * is reported in `links`, and its place in the text is marked `{{media:ID}}` on the
 * line it sits beside. The link's own label ("Play Audio 1") is taken out of the text:
 * it is a button, not something to teach. Nothing is fetched here.
 *
 * PICTURES. An image drawn on a page (a chart in a Describe Image lesson, a marked-up
 * sentence) is reported in `images` as decoded pixels, with the same kind of marker on
 * the line nearest its top edge, so it sits with its caption or heading. A plain JPEG
 * also carries its own bytes, so it is stored as the JPEG it is. Icons and bullets are
 * too small to be lesson material and are left out, and so is a picture that repeats on
 * most pages (a logo). Links and pictures share one id space, in reading order.
 *
 * FIGURES. A picture drawn as vector graphics (a chart, a process diagram, a map made of
 * lines and shapes) has no image to take: the region it covers is rendered to pixels and
 * reported like an embedded picture. A figure is a cluster of painted shapes with drawing
 * in it — a slanted line, a polygon, a curve that is not a rounded box, or bars on one
 * baseline — so frames, table grids, rules and background boxes alone never are one, and
 * drawing over an embedded picture is that picture's frame, not a second picture. The
 * figure's labels are in the picture and leave the page text, so they do not come out as
 * a table row ("A | B | C"); its sentences stay. The bounds are `session.media.figure*`.
 *
 * WHAT IT DOES NOT DO. No OCR — a scanned PDF has no text layer and is refused
 * rather than silently taught as an empty lesson. No question or answer-key
 * invention: this returns the document's words and nothing else.
 */
import { createHash } from "node:crypto";

import { LIMITS } from "@tutor/contracts";

import { estimatePdfPageCount, isEncryptedPdf } from "@/lib/storage/pdfInspect";

import { buildDocumentIr, type ReadCell, type ReadEntry, type ReadMedia, type ReadPage, type StyledText } from "./documentBlocks";
import type { DocumentIR } from "./documentIr";
import { markStrikes, TextPainter, type Rule, type TextOps, type TextPaint } from "./textPaint";

const M = LIMITS.materials;
const MEDIA = LIMITS.session.media;

export class LessonPdfError extends Error {
  constructor(
    readonly code:
      | "not_a_pdf"
      | "pdf_encrypted"
      | "pdf_too_large"
      | "pdf_too_many_pages"
      | "pdf_page_count_indeterminate"
      | "pdf_unreadable"
      | "pdf_has_no_text",
    message: string,
  ) {
    super(message);
    this.name = "LessonPdfError";
  }
}

export interface LessonSection {
  /** 1-based, and the page the heading was found on. */
  page: number;
  title: string;
  /** Paragraphs under the heading, in document order. */
  paragraphs: string[];
}

/** One page's text with the running furniture removed, in document order. */
export interface LessonPage {
  /** 1-based. */
  page: number;
  text: string;
}

/** A link the document carries, in reading order. What it points at is not known yet. */
export interface LessonLink {
  /** Stable within the document: `M1`, `M2`, ... The text marks it as `{{media:ID}}`. */
  id: string;
  url: string;
  /** The link's own words in the document ("Play Audio 1"), or "". */
  label: string;
  /** 1-based. */
  page: number;
}

/** A picture drawn on a page, as decoded pixels. Whoever stores it encodes it. */
export interface LessonImage {
  /** Shares the `M1`, `M2`, ... space with links; the text marks it as `{{media:ID}}`. */
  id: string;
  /** 1-based. */
  page: number;
  width: number;
  height: number;
  /** Bytes per pixel in `data`: grey, RGB or RGBA. */
  channels: 1 | 3 | 4;
  /** Row-major pixels, `channels` bytes each. */
  data: Uint8ClampedArray;
  /** The document's own JPEG of these pixels, when it embeds the picture as a plain JPEG. */
  jpeg?: Uint8Array;
}

export interface ExtractedLessonPdf {
  /**
   * A placeholder title: the first heading-shaped line that owns text. The planner
   * (a model reading the whole text) supplies the real title once the lesson is planned.
   */
  title: string;
  /** The short line under that heading when the document has one, else "". */
  subtitle: string;
  /**
   * The whole text, page by page. No sectioning happens here: dividing a document into
   * teachable sections is the planner's job, not a heading heuristic's.
   */
  pages: LessonPage[];
  pageCount: number;
  /** Digest of the uploaded bytes. Identifies the lesson; never a content claim. */
  sha256: string;
  /** The document's `https` links, each marked in `pages` where it sits. */
  links: LessonLink[];
  /** The pictures drawn on its pages, each marked in `pages` where it sits. */
  images: LessonImage[];
  /** Characters kept after the budget was applied, so a caller can say so. */
  chars: number;
  /** True when the document was longer than the budget and was cut at a section. */
  truncated: boolean;
  /** The same reading as typed blocks, with the publisher's report. */
  ir: DocumentIR;
}

/**
 * A line that looks like a heading.
 *
 * Deliberately conservative and structural: short, not sentence-punctuated, and
 * not a bullet. Getting this wrong only changes where a section starts — never
 * what the document says — so a plain heuristic is the right amount of machinery.
 */
function isHeading(line: string): boolean {
  if (line.length === 0 || line.length > MAX_HEADING_CHARS) return false;
  if (/[.;:,]$/.test(line)) return false;
  if (/^[-*•–•]/.test(line)) return false;
  if (/^\d+[.)]\s/.test(line)) return true;
  const words = line.split(/\s+/);
  if (words.length > MAX_HEADING_WORDS) return false;
  const capitalised = words.filter((word) => /^[A-Z0-9"'(]/.test(word)).length;
  return capitalised / words.length >= HEADING_CAPITALISATION;
}

/** Prose, however large it was printed: it ends a sentence, or holds one mid-line. */
function isSentenceLike(line: string): boolean {
  return /[.!?]$/.test(line.trim()) || /[.!?]\s+[A-Z]/.test(line);
}

/** A heading is a line, not a paragraph; these bound "line". */
const MAX_HEADING_CHARS = 90;
const MAX_HEADING_WORDS = 12;
/** Share of words that must start capitalised for a line to read as a heading. */
const HEADING_CAPITALISATION = 0.6;
/** A line repeated on at least this share of pages is running furniture. */
const FURNITURE_PAGE_SHARE = 0.5;
/**
 * Running furniture runs at a page's edges: only this many lines from the top and from
 * the bottom of a page can be a header or a footer. A line repeated mid-page is the
 * document's own text: the exam's instruction sentence is printed, word for word, on
 * the worked example and on every practice task (TCY's PDFs, 14 Oct 2026: "Type the
 * missing words in each blank." and the last line of every "Read the passage below…"
 * box were dropped from every page they appeared on).
 */
const FURNITURE_EDGE_LINES = 2;
/** Below this, a document has a text layer in name only (a scan with a stray label). */

function normalise(line: string): string {
  return line.replace(/\s+/g, " ").trim();
}

/**
 * Drop the lines that repeat on most pages.
 *
 * A running header ("TCY / Lesson plan") or a page number otherwise becomes a
 * heading on every page and shreds the document into one-line sections. Only
 * lines short enough to be furniture are considered, so a repeated instruction
 * sentence inside the lesson survives.
 */
/**
 * A running header or footer often ends in its page number, "3", "3 / 4", "page 3 of 4",
 * set apart by a rule or a bullet ("DUST OF SNOW • ROBERT FROST | 2 / 4"); compare lines
 * without it.
 */
function furnitureKey(line: string): string {
  return line.replace(/[\s|•·–—-]*(?:page\s*)?\d+(?:\s*(?:\/|of)\s*\d+)?\s*$/i, "").trim();
}

/** The lines at a page's edges: the only ones a header or a footer can be. */
function edgeLines(lines: string[]): string[] {
  if (lines.length <= FURNITURE_EDGE_LINES * 2) return lines;
  return [...lines.slice(0, FURNITURE_EDGE_LINES), ...lines.slice(-FURNITURE_EDGE_LINES)];
}

function furniture(pages: string[][]): Set<string> {
  if (pages.length < 3) return new Set();
  const counts = new Map<string, number>();
  for (const lines of pages) {
    for (const key of new Set(edgeLines(lines).map(furnitureKey))) {
      if (!key || key.length > MAX_HEADING_CHARS) continue;
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
  }
  const threshold = Math.ceil(pages.length * FURNITURE_PAGE_SHARE);
  return new Set(
    [...counts.entries()].filter(([, count]) => count >= threshold).map(([key]) => key),
  );
}

/** Whether a line sits where running furniture runs: at its page's top or bottom edge. */
function atPageEdge(lines: string[], index: number): boolean {
  return index < FURNITURE_EDGE_LINES || index >= lines.length - FURNITURE_EDGE_LINES;
}

/** Page numbers change per page, so they are matched by shape rather than by repetition. */
function isPageNumber(line: string): boolean {
  return /^(?:page\s+)?\d+(?:\s*[/of]{1,2}\s*\d+)?$/i.test(line);
}

export async function extractPdfLesson(bytes: Uint8Array): Promise<ExtractedLessonPdf> {
  if (bytes.byteLength > LIMITS.upload.maxBytes) {
    throw new LessonPdfError("pdf_too_large", "the lesson plan PDF is over the upload budget");
  }
  if (Buffer.from(bytes.subarray(0, 5)).toString("latin1") !== "%PDF-") {
    throw new LessonPdfError("not_a_pdf", "that file is not a PDF");
  }
  if (isEncryptedPdf(bytes)) {
    throw new LessonPdfError("pdf_encrypted", "an encrypted PDF cannot be read");
  }
  // The byte-scan estimate runs BEFORE the parser, so a document claiming to be
  // enormous never reaches it. `null` still means refuse: pdfInspect.ts explains
  // why "cannot be scanned" is not "probably fine".
  const estimated = estimatePdfPageCount(bytes);
  if (estimated === null) {
    throw new LessonPdfError(
      "pdf_page_count_indeterminate",
      "this PDF's page count could not be read; re-export it and try again",
    );
  }
  if (estimated > M.maxPdfPages) {
    throw new LessonPdfError("pdf_too_many_pages", `a lesson plan may be at most ${M.maxPdfPages} pages`);
  }

  // BEFORE the parser, not after. pdf.js takes ownership of the typed array it
  // is given and DETACHES the backing buffer, so `bytes` is zero-length by the
  // time extraction returns — hashing it there yields the digest of nothing for
  // every document, which silently collapses every upload onto one lesson id.
  // The parser also gets its own copy, so the caller's bytes survive the call.
  const sha256 = createHash("sha256").update(bytes).digest("hex");

  // pdf.js sends a page's fonts through this method and does not polyfill it. On a Node
  // without it, getOperatorList only warns and hands back the page's drawing cut short: the
  // text survives and the pictures after that point are lost. Not `LessonPdfError`: the
  // document is fine, the server is wrong, and a lesson must not be stored without its pictures.
  if (!("transferToFixedLength" in ArrayBuffer.prototype)) {
    throw new Error(`Node ${process.version} cannot read a PDF's pictures: this app runs on Node 22`);
  }

  let perPage: PageReading[];
  let pageCount: number;
  const links: LessonLink[] = [];
  const images: LessonImage[] = [];
  try {
    const { getDocumentProxy, getResolvedPDFJS } = await import("unpdf");
    const { OPS } = await getResolvedPDFJS();
    const document = await getDocumentProxy(Uint8Array.from(bytes));
    pageCount = document.numPages;
    perPage = [];
    // Every page is read before any figure is rendered: a picture or a drawing repeated on
    // most pages is furniture, and furniture is never rendered or stored.
    const read: PageRead[] = [];
    for (let number = 1; number <= pageCount; number += 1) {
      const page = (await document.getPage(number)) as unknown as PdfPage;
      const drawing = await pageDrawing(page, OPS as PdfOps);
      const items = (await page.getTextContent()).items as PdfTextItem[];
      read.push({
        page,
        items,
        annotations: (await page.getAnnotations()) as PdfAnnotation[],
        images: drawing.images,
        figures: pageFigures(drawing, items, page.view),
        paints: drawing.paints,
        frames: drawing.frames,
      });
    }
    const furniture = repeatedImages(
      read.map((entry) => [...entry.images, ...entry.figures].map((picture) => picture.digest)),
    );
    const jpegs = await embeddedJpegs(
      bytes,
      read.flatMap((entry) => entry.images.filter((image) => !furniture.has(image.digest))),
    );
    for (const [index, entry] of read.entries()) {
      const pictures: DrawnImage[] = entry.images
        .filter((image) => !furniture.has(image.digest))
        .map((image) => ({ ...image, jpeg: image.ref ? jpegs.get(image.ref) : undefined }));
      const pictured: Box[] = [];
      for (const figure of entry.figures.filter((found) => !furniture.has(found.digest))) {
        const rendered = await renderFigure(entry.page, figure);
        if (rendered === null) continue;
        pictures.push(rendered.picture);
        if (rendered.labelsDrawn) pictured.push(figure.region);
      }
      const fonts = fontStyles(entry.page, entry.items);
      perPage.push(
        pageText(entry.items, entry.annotations, pictures, pictured, index + 1, links, images, {
          fonts,
          paints: entry.paints,
          frames: entry.frames,
          view: entry.page.view as Box,
        }),
      );
    }
  } catch {
    throw new LessonPdfError("pdf_unreadable", "this PDF could not be read");
  }
  if (pageCount > M.maxPdfPages) {
    throw new LessonPdfError("pdf_too_many_pages", `a lesson plan may be at most ${M.maxPdfPages} pages`);
  }

  // The page text and the document's blocks come from one reading: a line the text drops
  // as a page number or running furniture is a furniture block, never a missing one.
  const readLines = perPage.map((reading) => {
    const lines: PageLine[] = [];
    for (const line of reading.lines) {
      const text = normalise(line.text);
      if (!text) continue;
      if (isPageNumber(text)) {
        if (line.entry >= 0) reading.read.entries[line.entry].furniture = true;
        continue;
      }
      lines.push({ ...line, text });
    }
    return lines;
  });
  const repeated = furniture(readLines.map((lines) => lines.map((line) => line.text)));

  const sections: LessonSection[] = [];
  let chars = 0;
  let truncated = false;
  let cut: { page: number; quote: string } | undefined;
  const kept: LessonPage[] = [];
  const readPages: ReadPage[] = [];
  outer: for (const [index, lines] of readLines.entries()) {
    const pageLines: string[] = [];
    const reading = perPage[index].read;
    const texts = lines.map((line) => line.text);
    for (const [position, { text: line, entry }] of lines.entries()) {
      if (atPageEdge(texts, position) && repeated.has(furnitureKey(line))) {
        if (entry >= 0) reading.entries[entry].furniture = true;
        continue;
      }
      if (chars >= M.maxExtractedChars) {
        truncated = true;
        cut = { page: index + 1, quote: withoutHeadingMark(line).slice(0, MAX_HEADING_CHARS) };
        // The blocks stop where the text stops.
        const last = position > 0 ? lines[position - 1].entry : -1;
        reading.entries = reading.entries.slice(0, last + 1);
        reading.media = reading.media.filter((media) => media.entry <= last && media.entry >= 0);
        readPages.push(reading);
        break outer;
      }
      chars += line.length;
      pageLines.push(line);
      if (line.startsWith(HEADING_MARK) || isHeading(line)) {
        sections.push({ page: index + 1, title: withoutHeadingMark(line), paragraphs: [] });
        continue;
      }
      const current = sections.at(-1);
      if (current) current.paragraphs.push(line);
      // Prose before the first heading opens an untitled section, so a document
      // that starts with a paragraph keeps its opening words.
      else sections.push({ page: index + 1, title: "", paragraphs: [line] });
    }
    if (pageLines.length) kept.push({ page: index + 1, text: pageLines.join("\n") });
    readPages.push(reading);
  }

  // A running page header ("PTE Read Aloud - Concise Training Chapter Page 1") is a
  // heading with nothing under it; the document's title is the first heading that owns
  // text, and a short unpunctuated first line under it is its subtitle.
  // A heading written as sentences ("Identify the main message. Select the strongest
  // details.") is a tagline the geometry read as large text, never the document's title.
  const titled = sections.filter((section) => section.title && !isSentenceLike(section.title));
  const opening =
    titled.find((section) => section.paragraphs.length) ??
    titled[0] ??
    sections.find((section) => section.title && section.paragraphs.length) ??
    sections.find((section) => section.title);
  const title = opening?.title ?? "";
  const lead = opening?.paragraphs[0] ?? "";
  const subtitle =
    lead && lead.length <= LIMITS.session.guide.maxTextChars && !/[.!?]$/.test(lead) ? lead : "";
  // Structure is never a reason to refuse: the planner builds the sections from
  // whatever text there is. Only a document with no extractable text at all (a scan or
  // an image-only export) cannot be taught.
  if (!kept.length) {
    throw new LessonPdfError(
      "pdf_has_no_text",
      "this PDF has no readable text: a scan or an image-only export cannot be taught yet",
    );
  }
  // A link on a page the budget cut away has no marker left to stand for.
  const text = kept.map((page) => page.text).join("\n");
  const marked = (id: string) => text.includes(mediaMarker(id));
  for (const reading of readPages) reading.media = reading.media.filter((media) => marked(media.id));
  return {
    title,
    subtitle,
    pages: kept,
    pageCount,
    sha256,
    links: links.filter((link) => marked(link.id)),
    images: images.filter((image) => marked(image.id)),
    chars,
    truncated,
    ir: buildDocumentIr({ title, pageCount, pages: readPages, cut }),
  };
}

/** How the text marks where a linked recording or image sits. */
export function mediaMarker(id: string): string {
  return `{{media:${id}}}`;
}

/** How the text marks a line the page sets as a heading. */
export const HEADING_MARK = "## ";
/** How the text joins the cells of a table row. */
export const CELL_SEPARATOR = " | ";

export function withoutHeadingMark(line: string): string {
  return line.startsWith(HEADING_MARK) ? line.slice(HEADING_MARK.length) : line;
}

interface PdfTextItem {
  str?: string;
  hasEOL?: boolean;
  transform?: number[];
  width?: number;
  height?: number;
  fontName?: string;
}

interface PdfAnnotation {
  subtype?: string;
  url?: string;
  rect?: number[];
}

/** The pdf.js operators this module reads. */
interface PdfOps extends TextOps {
  save: number;
  restore: number;
  transform: number;
  paintFormXObjectBegin: number;
  paintFormXObjectEnd: number;
  beginGroup: number;
  endGroup: number;
  beginAnnotation: number;
  endAnnotation: number;
  paintImageXObject: number;
  paintInlineImageXObject: number;
  paintImageXObjectRepeat: number;
  constructPath: number;
  stroke: number;
  closeStroke: number;
  fill: number;
  eoFill: number;
  fillStroke: number;
  eoFillStroke: number;
  closeFillStroke: number;
  closeEOFillStroke: number;
}

interface PdfOperatorList {
  fnArray: number[];
  argsArray: unknown[][];
}

interface PdfObjects {
  get(key: string, callback: (value: unknown) => void): unknown;
  get(key: string): unknown;
  has(key: string): boolean;
}

interface PdfViewport {
  width: number;
  height: number;
  convertToViewportPoint(x: number, y: number): number[];
}

interface PdfPage {
  getOperatorList(): Promise<PdfOperatorList>;
  getTextContent(): Promise<{ items: unknown[] }>;
  getAnnotations(): Promise<unknown[]>;
  getViewport(options: { scale: number; offsetX?: number; offsetY?: number }): PdfViewport;
  render(options: { canvas: unknown; canvasContext: unknown; viewport: PdfViewport }): { promise: Promise<void> };
  /** The page's visible box in user space: x0, y0, x1, y1. */
  view: number[];
  objs: PdfObjects;
  commonObjs: PdfObjects;
}

interface DecodedImage {
  width?: number;
  height?: number;
  data?: Uint8ClampedArray | Uint8Array;
  /** The image's object in the file ("158R"), when it is an XObject rather than inline. */
  ref?: string;
}

/** A picture found on a page: where it sits (user space) and its decoded pixels. */
interface DrawnImage {
  /** The top and left of the picture on the page, whatever size it is drawn at. */
  top: number;
  x: number;
  /** The pixels: the picture's own size, not the size it is drawn at. */
  width: number;
  height: number;
  channels: 1 | 3 | 4;
  data: Uint8ClampedArray;
  digest: string;
  /** Where the picture is drawn on the page. */
  box: Box;
  ref?: string;
  jpeg?: Uint8Array;
}

/** One page as read, before anything on it is rendered. */
interface PageRead {
  page: PdfPage;
  items: PdfTextItem[];
  annotations: PdfAnnotation[];
  images: DrawnImage[];
  figures: Figure[];
  paints: TextPaint[];
  frames: Box[];
}

type Matrix = [number, number, number, number, number, number];
type Point = [number, number];
/** A rectangle in user space: left, bottom, right, top. */
type Box = [number, number, number, number];

/** pdf.js `Util.transform`: `m2` applied inside `m1`. */
function multiply(m1: Matrix, m2: Matrix): Matrix {
  return [
    m1[0] * m2[0] + m1[2] * m2[1],
    m1[1] * m2[0] + m1[3] * m2[1],
    m1[0] * m2[2] + m1[2] * m2[3],
    m1[1] * m2[2] + m1[3] * m2[3],
    m1[0] * m2[4] + m1[2] * m2[5] + m1[4],
    m1[1] * m2[4] + m1[3] * m2[5] + m1[5],
  ];
}

function apply(m: Matrix, x: number, y: number): Point {
  return [m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]];
}

function bounds(points: Point[]): Box {
  // A loop, not a spread: a map's outline can hold more points than a call takes arguments.
  const box: Box = [Infinity, Infinity, -Infinity, -Infinity];
  for (const [x, y] of points) {
    box[0] = Math.min(box[0], x);
    box[1] = Math.min(box[1], y);
    box[2] = Math.max(box[2], x);
    box[3] = Math.max(box[3], y);
  }
  return box;
}

/** The unit square through a transform: where an image drawn under it lands. */
function unitBox(m: Matrix): Box {
  return bounds([apply(m, 0, 0), apply(m, 1, 0), apply(m, 0, 1), apply(m, 1, 1)]);
}

function union(a: Box, b: Box): Box {
  return [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])];
}

/** Whether two boxes come within `gap` of each other (a negative gap: overlap by more than it). */
function near(a: Box, b: Box, gap: number): boolean {
  return a[0] - gap <= b[2] && b[0] - gap <= a[2] && a[1] - gap <= b[3] && b[1] - gap <= a[3];
}

function inside(inner: Box, outer: Box): boolean {
  return (
    inner[0] >= outer[0] - EDGE_TOLERANCE &&
    inner[1] >= outer[1] - EDGE_TOLERANCE &&
    inner[2] <= outer[2] + EDGE_TOLERANCE &&
    inner[3] <= outer[3] + EDGE_TOLERANCE
  );
}

function area(box: Box): number {
  return Math.max(0, box[2] - box[0]) * Math.max(0, box[3] - box[1]);
}

/** In points: coordinates this close are one edge, one baseline, one length. */
const EDGE_TOLERANCE = 1;
/** A shape covering this share of the page is its background or its border, never a figure's. */
const BACKGROUND_PAGE_SHARE = 0.5;
/** pdf.js path data (`DrawOPS`): each code is followed by its coordinates. */
const PATH_MOVE = 0;
const PATH_LINE = 1;
const PATH_CURVE = 2;
const PATH_QUADRATIC = 3;
const PATH_CLOSE = 4;

/** One painted subpath, on the page. */
interface Shape {
  box: Box;
  /**
   * What frames, tables and backgrounds are made of: straight edges that run level or
   * upright, and corners or ellipses whose curves stay on the shape's own box. Anything
   * else (a slanted line, a polygon, a wedge, a curve through the middle) is drawing.
   */
  framing: boolean;
  /** A filled rectangle: one bar of a bar chart, or a cell's or a box's background. */
  block: boolean;
  /** The colour it is filled with, `#rrggbb`; absent for a stroke. */
  fill?: string;
}

/**
 * Everything one page paints: its pictures, the shapes its figures are found from, its
 * text runs with their colours, and the coloured boxes its text can sit in.
 */
interface PageDrawing {
  images: DrawnImage[];
  shapes: Shape[];
  paints: TextPaint[];
  frames: Box[];
}

/** A level shape no thicker than this, in points, is a rule: a strike-through or an underline. */
const RULE_THICKNESS = 1.5;
/** A box at least this share of the page wide can hold a callout. */
const FRAME_PAGE_SHARE = 0.3;
/** Fills this close to white on every channel are the page's own background. */
const NEAR_WHITE = 0xf0;

/** The subpaths of one painted path, through the transform it is painted under. */
function shapesOf(data: ArrayLike<number>, ctm: Matrix, filled: boolean): Shape[] {
  const found: Shape[] = [];
  let points: Point[] = [];
  let controls: Point[] = [];
  let edges: [Point, Point][] = [];
  let curved = false;
  const finish = () => {
    if (points.length > 1) {
      const box = bounds([...points, ...controls]);
      const onBox = ([x, y]: Point) =>
        Math.abs(x - box[0]) <= EDGE_TOLERANCE ||
        Math.abs(x - box[2]) <= EDGE_TOLERANCE ||
        Math.abs(y - box[1]) <= EDGE_TOLERANCE ||
        Math.abs(y - box[3]) <= EDGE_TOLERANCE;
      const level = ([[x1, y1], [x2, y2]]: [Point, Point]) =>
        Math.abs(x1 - x2) <= EDGE_TOLERANCE || Math.abs(y1 - y2) <= EDGE_TOLERANCE;
      const framing = edges.every(level) && [...points, ...controls].every(onBox);
      found.push({ box, framing, block: framing && filled && !curved });
    }
    points = [];
    controls = [];
    edges = [];
    curved = false;
  };
  let index = 0;
  while (index < data.length) {
    const code = data[index++];
    if (code === PATH_MOVE) {
      finish();
      points.push(apply(ctm, data[index], data[index + 1]));
      index += 2;
    } else if (code === PATH_LINE) {
      const point = apply(ctm, data[index], data[index + 1]);
      if (points.length) edges.push([points[points.length - 1], point]);
      points.push(point);
      index += 2;
    } else if (code === PATH_CURVE) {
      controls.push(apply(ctm, data[index], data[index + 1]), apply(ctm, data[index + 2], data[index + 3]));
      points.push(apply(ctm, data[index + 4], data[index + 5]));
      curved = true;
      index += 6;
    } else if (code === PATH_QUADRATIC) {
      controls.push(apply(ctm, data[index], data[index + 1]));
      points.push(apply(ctm, data[index + 2], data[index + 3]));
      curved = true;
      index += 4;
    } else if (code === PATH_CLOSE) {
      if (points.length > 1) edges.push([points[points.length - 1], points[0]]);
    } else {
      break;
    }
  }
  finish();
  return found;
}

/** An image's decoded pixels, when they are a picture big enough to be lesson material. */
function pictureOf(image: DecodedImage | null, box: Box): DrawnImage | null {
  if (!image?.data || !image.width || !image.height) return null;
  const channels = image.data.length / (image.width * image.height);
  if (channels !== 1 && channels !== 3 && channels !== 4) return null;
  if (Math.min(image.width, image.height) < MEDIA.embeddedImageMinSide) return null;
  const data = image.data instanceof Uint8ClampedArray ? image.data : new Uint8ClampedArray(image.data);
  return {
    top: box[3],
    x: box[0],
    width: image.width,
    height: image.height,
    channels,
    data,
    digest: createHash("sha256").update(data).digest("hex"),
    box,
    ...(image.ref ? { ref: image.ref } : {}),
  };
}

/**
 * What one page paints: the pictures big enough to be lesson material, with where each
 * sits, and every filled or stroked shape.
 *
 * The content stream places an image by mapping the unit square through the current
 * transform, so the transform at each image operator is the picture's rectangle; the
 * decoded pixels come from the page's object store once the operator list has run. A path
 * is read from its own coordinates through the same transform. Annotations' own drawings
 * are not the page's.
 */
async function pageDrawing(page: PdfPage, OPS: PdfOps): Promise<PageDrawing> {
  const list = await page.getOperatorList();
  const images: DrawnImage[] = [];
  const shapes: Shape[] = [];
  const painted = new Map<number, boolean>([
    [OPS.stroke, false],
    [OPS.closeStroke, false],
    [OPS.fill, true],
    [OPS.eoFill, true],
    [OPS.fillStroke, true],
    [OPS.eoFillStroke, true],
    [OPS.closeFillStroke, true],
    [OPS.closeEOFillStroke, true],
  ]);
  const stored = (key: string) =>
    new Promise<unknown>((resolve) => (key.startsWith("g_") ? page.commonObjs : page.objs).get(key, resolve));
  const painter = new TextPainter(OPS, (font) => {
    const loaded = page.commonObjs.has(font) ? (page.commonObjs.get(font) as { fontMatrix?: number[] } | null) : null;
    return loaded?.fontMatrix?.[0] ?? GLYPH_SCALE;
  });
  let ctm: Matrix = [1, 0, 0, 1, 0, 0];
  const saved: Matrix[] = [];
  let annotation = 0;
  for (let index = 0; index < list.fnArray.length; index += 1) {
    const fn = list.fnArray[index];
    const args = list.argsArray[index] ?? [];
    if (fn === OPS.save || fn === OPS.beginGroup) {
      saved.push(ctm);
      painter.save();
    } else if (fn === OPS.restore || fn === OPS.endGroup || fn === OPS.paintFormXObjectEnd) {
      ctm = saved.pop() ?? ctm;
      painter.restore();
    } else if (fn === OPS.transform && args.length === 6) ctm = multiply(ctm, args as Matrix);
    else if (fn === OPS.paintFormXObjectBegin) {
      // A form draws in its own space: its matrix, inside the transform it is painted under.
      saved.push(ctm);
      painter.save();
      const matrix = args[0] as ArrayLike<number> | null | undefined;
      if (matrix && matrix.length === 6) ctm = multiply(ctm, Array.from(matrix) as Matrix);
    } else if (fn === OPS.beginAnnotation) {
      saved.push(ctm);
      painter.save();
      annotation += 1;
    } else if (fn === OPS.endAnnotation) {
      ctm = saved.pop() ?? ctm;
      painter.restore();
      annotation = Math.max(0, annotation - 1);
    } else if (annotation === 0 && painter.handle(fn, args, ctm)) {
      continue;
    } else if (fn === OPS.paintImageXObject && typeof args[0] === "string") {
      const picture = pictureOf((await stored(args[0])) as DecodedImage | null, unitBox(ctm));
      if (picture) images.push(picture);
    } else if (fn === OPS.paintInlineImageXObject && typeof args[0] === "object") {
      const picture = pictureOf({ ...(args[0] as DecodedImage), ref: undefined }, unitBox(ctm));
      if (picture) images.push(picture);
    } else if (fn === OPS.paintImageXObjectRepeat && typeof args[0] === "string") {
      // One image stamped at several places: one picture, where its stamps are.
      const [key, scaleX, scaleY, positions] = args as [string, number, number, ArrayLike<number>];
      const boxes: Box[] = [];
      for (let at = 0; at + 1 < (positions?.length ?? 0); at += 2) {
        boxes.push(unitBox(multiply(ctm, [scaleX, 0, 0, scaleY, positions[at], positions[at + 1]])));
      }
      if (!boxes.length) continue;
      const picture = pictureOf((await stored(key)) as DecodedImage | null, boxes.reduce(union));
      if (picture) images.push(picture);
    } else if (fn === OPS.constructPath && annotation === 0) {
      // [paint operator, [path data], bounds]; a path that is only a clip paints nothing.
      const filled = painted.get(args[0] as number);
      const data = (args[1] as unknown[] | undefined)?.[0];
      if (filled === undefined || !data || typeof (data as ArrayLike<number>).length !== "number") continue;
      for (const shape of shapesOf(data as ArrayLike<number>, ctm, filled)) {
        shapes.push(filled ? { ...shape, fill: painter.fill } : shape);
      }
    }
  }
  // A picture drawn twice on one page is one picture.
  const seen = new Set<string>();
  const unique = images.filter((image) => !seen.has(image.digest) && seen.add(image.digest));
  const rules: Rule[] = shapes
    .filter((shape) => shape.box[3] - shape.box[1] <= RULE_THICKNESS && shape.box[2] - shape.box[0] > RULE_THICKNESS)
    .map((shape) => ({ x0: shape.box[0], x1: shape.box[2], y: (shape.box[1] + shape.box[3]) / 2 }));
  markStrikes(painter.paints, rules);
  const [left, , right] = page.view;
  const frames = shapes
    .filter(
      (shape) =>
        shape.block &&
        shape.fill !== undefined &&
        !nearWhite(shape.fill) &&
        shape.box[2] - shape.box[0] >= FRAME_PAGE_SHARE * Math.abs(right - left) &&
        shape.box[3] - shape.box[1] > RULE_THICKNESS,
    )
    .map((shape) => shape.box);
  return { images: unique, shapes, paints: painter.paints, frames };
}

/** pdf.js's default glyph-to-text scale: glyph widths are thousandths of the font size. */
const GLYPH_SCALE = 0.001;

function nearWhite(colour: string): boolean {
  const value = Number.parseInt(colour.slice(1), 16);
  return [(value >> 16) & 0xff, (value >> 8) & 0xff, value & 0xff].every((channel) => channel >= NEAR_WHITE);
}

/** A vector picture on a page: the region to render, and what identifies it across pages. */
interface Figure {
  region: Box;
  digest: string;
  /** The words inside the region, which the picture shows. */
  labels: PdfTextItem[];
}

/** Where a run of text sits on the page. */
function textBox(item: PdfTextItem): Box {
  const [a, b, c, d, x, y] = item.transform ?? [1, 0, 0, 1, 0, 0];
  const size = Math.hypot(a, b) || 1;
  const rise = Math.hypot(c, d) || size;
  const width = item.width ?? 0;
  const height = item.height || rise;
  const along: Point = [a / size, b / size];
  const up: Point = [c / rise, d / rise];
  return bounds([
    [x, y],
    [x + along[0] * width, y + along[1] * width],
    [x + up[0] * height, y + up[1] * height],
    [x + along[0] * width + up[0] * height, y + along[1] * width + up[1] * height],
  ]);
}

/**
 * How many filled rectangles stand on one baseline at different lengths: the bars of a
 * bar chart. Table cells and word chips share a baseline at one height, so they never count.
 */
function barCount(blocks: Box[]): number {
  let most = 0;
  const orientations: [(box: Box) => number, (box: Box) => number][] = [
    [(box) => box[1], (box) => box[3] - box[1]],
    [(box) => box[0], (box) => box[2] - box[0]],
  ];
  for (const [base, length] of orientations) {
    const sorted = [...blocks].sort((p, q) => base(p) - base(q));
    let group: Box[] = [];
    const settle = () => {
      const lengths = new Set(group.map((box) => Math.round(length(box) / EDGE_TOLERANCE)));
      if (lengths.size > 1) most = Math.max(most, group.length);
    };
    for (const box of sorted) {
      if (group.length && base(box) - base(group[0]) > EDGE_TOLERANCE) {
        settle();
        group = [];
      }
      group.push(box);
    }
    settle();
  }
  return most;
}

/**
 * The figures a page draws as vector graphics.
 *
 * Shapes within `figureGap` of each other form one cluster, and so do clusters whose boxes
 * come that close. A cluster is a figure when it has `figureMinShapes` shapes with drawing
 * among them, or that many bars; short labels within `figureGap` of it join its region,
 * which must be at least `figureMinSide` on each side and carry at most
 * `figureMaxTextShare` of words. A cluster over an embedded picture is that picture's frame.
 */
function pageFigures(drawing: PageDrawing, items: PdfTextItem[], view: number[]): Figure[] {
  const [left, bottom, right, top] = view;
  const pageArea = Math.abs((right - left) * (top - bottom));
  const shapes = drawing.shapes.filter((shape) => area(shape.box) < BACKGROUND_PAGE_SHARE * pageArea);
  if (shapes.length < MEDIA.figureMinShapes) return [];
  const words = items
    .filter((item) => item.str != null && item.str.trim() !== "")
    .map((item) => ({ item, box: textBox(item) }));

  // Shapes into clusters: a sweep along x, then clusters whose boxes meet are one.
  const order = shapes.map((_, index) => index).sort((p, q) => shapes[p].box[0] - shapes[q].box[0]);
  const parent = shapes.map((_, index) => index);
  const root = (index: number): number => {
    while (parent[index] !== index) index = parent[index] = parent[parent[index]];
    return index;
  };
  for (let i = 0; i < order.length; i += 1) {
    const a = shapes[order[i]].box;
    for (let j = i + 1; j < order.length; j += 1) {
      const b = shapes[order[j]].box;
      if (b[0] - MEDIA.figureGap > a[2]) break;
      if (near(a, b, MEDIA.figureGap)) parent[root(order[j])] = root(order[i]);
    }
  }
  const grouped = new Map<number, Shape[]>();
  for (const [index, shape] of shapes.entries()) {
    const members = grouped.get(root(index));
    if (members) members.push(shape);
    else grouped.set(root(index), [shape]);
  }
  const clusters = [...grouped.values()].map((members) => ({
    box: members.map((shape) => shape.box).reduce(union),
    members,
  }));
  for (let merged = true; merged; ) {
    merged = false;
    for (let i = 0; i < clusters.length; i += 1) {
      for (let j = i + 1; j < clusters.length; ) {
        if (!near(clusters[i].box, clusters[j].box, MEDIA.figureGap)) {
          j += 1;
          continue;
        }
        // The grown box is checked against every other cluster again.
        clusters[i].box = union(clusters[i].box, clusters[j].box);
        clusters[i].members = clusters[i].members.concat(clusters[j].members);
        clusters.splice(j, 1);
        merged = true;
        j = i + 1;
      }
    }
  }

  const figures: Figure[] = [];
  for (const { box, members } of clusters) {
    if (members.length < MEDIA.figureMinShapes) continue;
    const drawn = members.some((shape) => !shape.framing);
    const bars = members
      .filter((shape) => shape.block && !words.some(({ box: word }) => inside([word[0], word[1], word[0], word[1]], shape.box)))
      .map((shape) => shape.box);
    if (!drawn && barCount(bars) < MEDIA.figureMinShapes) continue;
    // A short label beside the drawing (an axis value, a box's caption) is part of it.
    let region = box;
    for (const { item, box: word } of words) {
      if (near(word, box, MEDIA.figureGap) && !inside(word, box) && !isSentenceLike(item.str ?? "")) {
        region = union(region, word);
      }
    }
    if (Math.min(region[2] - region[0], region[3] - region[1]) < MEDIA.figureMinSide) continue;
    if (drawing.images.some((image) => near(image.box, region, -EDGE_TOLERANCE))) continue;
    const labels = words.filter(({ box: word }) => inside(word, region));
    const covered = labels.reduce((sum, { box: word }) => sum + area(word), 0);
    if (covered > MEDIA.figureMaxTextShare * area(region)) continue;
    const geometry = members.map((shape) => shape.box.map((value) => value.toFixed(1)).join(",")).join(";");
    // Two figures that share a label overlap once it joins both: they are one picture.
    const overlapping = figures.find((figure) => near(figure.region, region, -EDGE_TOLERANCE));
    if (overlapping) {
      overlapping.region = union(overlapping.region, region);
      overlapping.digest = createHash("sha256").update(overlapping.digest + geometry).digest("hex");
      overlapping.labels = words.filter(({ box: word }) => inside(word, overlapping.region)).map(({ item }) => item);
      continue;
    }
    figures.push({
      region,
      digest: createHash("sha256").update(geometry).digest("hex"),
      labels: labels.map(({ item }) => item),
    });
  }
  return figures;
}

type CanvasModule = typeof import("@napi-rs/canvas");

/** The canvas pdf.js renders with in Node, loaded once; null where it cannot load. */
let canvasModule: Promise<CanvasModule | null> | undefined;

function loadCanvas(): Promise<CanvasModule | null> {
  canvasModule ??= (async () => {
    try {
      // Native code, so the server loads it from node_modules rather than a bundle.
      const loaded = (await import(/* webpackIgnore: true */ /* turbopackIgnore: true */ "@napi-rs/canvas")) as CanvasModule & {
        default?: CanvasModule;
      };
      const canvas = loaded.default ?? loaded;
      const { createIsomorphicCanvasFactory } = await import("unpdf");
      await createIsomorphicCanvasFactory(async () => canvas);
      return canvas;
    } catch (error) {
      console.warn("[lessons] vector figures cannot be rendered here", {
        name: (error as { name?: string })?.name ?? "unknown",
      });
      return null;
    }
  })();
  return canvasModule;
}

/**
 * A figure's region rendered to pixels, as a picture placed where the region is.
 *
 * `labelsDrawn` says whether the picture shows the figure's words: a font the document
 * does not embed is drawn with the system's fonts, and where there are none its words
 * stay in the page text instead. Null when the figure cannot be rendered.
 */
async function renderFigure(
  page: PdfPage,
  figure: Figure,
): Promise<{ picture: DrawnImage; labelsDrawn: boolean } | null> {
  const canvasLib = await loadCanvas();
  if (canvasLib === null) return null;
  const { region } = figure;
  const pad = EDGE_TOLERANCE;
  const box: Box = [region[0] - pad, region[1] - pad, region[2] + pad, region[3] + pad];
  try {
    let scale = MEDIA.figureRenderScale;
    const pixels = area(box) * scale * scale;
    if (pixels > MEDIA.figureMaxPixels) scale *= Math.sqrt(MEDIA.figureMaxPixels / pixels);
    const whole = page.getViewport({ scale });
    const [ax, ay] = whole.convertToViewportPoint(box[0], box[1]);
    const [bx, by] = whole.convertToViewportPoint(box[2], box[3]);
    const width = Math.floor(Math.abs(bx - ax));
    const height = Math.floor(Math.abs(by - ay));
    if (Math.min(width, height) < MEDIA.embeddedImageMinSide) return null;
    const viewport = page.getViewport({ scale, offsetX: -Math.min(ax, bx), offsetY: -Math.min(ay, by) });
    const canvas = canvasLib.createCanvas(width, height);
    const context = canvas.getContext("2d");
    await page.render({ canvas, canvasContext: context, viewport }).promise;
    // Rendered over the page's white: the picture has no transparency to keep.
    const rgba = context.getImageData(0, 0, width, height).data;
    const data = new Uint8ClampedArray(width * height * 3);
    for (let pixel = 0, out = 0; pixel < rgba.length; pixel += 4, out += 3) {
      data[out] = rgba[pixel];
      data[out + 1] = rgba[pixel + 1];
      data[out + 2] = rgba[pixel + 2];
    }
    const systemFonts = canvasLib.GlobalFonts.families.length > 0;
    const embedded = (font: string | undefined) => {
      if (!font || !page.commonObjs.has(font)) return false;
      return !(page.commonObjs.get(font) as { missingFile?: boolean } | null)?.missingFile;
    };
    return {
      picture: {
        top: region[3],
        x: region[0],
        width,
        height,
        channels: 3,
        data,
        digest: figure.digest,
        box: region,
      },
      labelsDrawn: systemFonts || figure.labels.every((item) => embedded(item.fontName)),
    };
  } catch (error) {
    console.warn("[lessons] a vector figure could not be rendered", {
      name: (error as { name?: string })?.name ?? "unknown",
    });
    return null;
  }
}

/**
 * The document's own bytes for each picture it embeds as a plain JPEG, by object.
 *
 * pdf.js hands over decoded pixels; the JPEG itself is read from the file, and only when
 * it is exactly the picture shown: one DCT filter, eight bits, grey or RGB, with no mask,
 * no decode array and no decode parameters. Anything else is stored from its pixels.
 */
async function embeddedJpegs(bytes: Uint8Array, pictures: DrawnImage[]): Promise<Map<string, Uint8Array>> {
  const found = new Map<string, Uint8Array>();
  const wanted = pictures.filter((picture) => picture.ref && picture.channels !== 4);
  if (!wanted.length) return found;
  try {
    const { PDFArray, PDFDocument, PDFName, PDFNumber, PDFRawStream, PDFRef } = await import("pdf-lib");
    const sharp = (await import("sharp")).default;
    const document = await PDFDocument.load(bytes, { ignoreEncryption: true, updateMetadata: false });
    // pdf-lib keeps one instance per name, so a name is compared by identity.
    const is = (value: unknown, key: string) => value === PDFName.of(key);
    const plainColour = (space: unknown): boolean => {
      if (is(space, "DeviceRGB") || is(space, "DeviceGray")) return true;
      if (!(space instanceof PDFArray) || space.size() !== 2 || !is(space.lookup(0), "ICCBased")) return false;
      const profile = space.lookup(1);
      const components = profile instanceof PDFRawStream ? profile.dict.lookup(PDFName.of("N")) : null;
      return components instanceof PDFNumber && [1, 3].includes(components.asNumber());
    };
    for (const picture of wanted) {
      const ref = /^(\d+)R(\d*)$/.exec(picture.ref!);
      if (!ref || found.has(picture.ref!)) continue;
      const object = document.context.lookup(PDFRef.of(Number(ref[1]), Number(ref[2] || 0)));
      if (!(object instanceof PDFRawStream)) continue;
      const { dict } = object;
      const filter = dict.lookup(PDFName.of("Filter"));
      const dct =
        is(filter, "DCTDecode") ||
        (filter instanceof PDFArray && filter.size() === 1 && is(filter.lookup(0), "DCTDecode"));
      const bits = dict.lookup(PDFName.of("BitsPerComponent"));
      const plain =
        dct &&
        bits instanceof PDFNumber &&
        bits.asNumber() === 8 &&
        plainColour(dict.lookup(PDFName.of("ColorSpace"))) &&
        ["SMask", "Mask", "Decode", "DecodeParms", "ImageMask"].every((key) => !dict.has(PDFName.of(key)));
      if (!plain) continue;
      const meta = await sharp(object.contents).metadata();
      if (meta.format !== "jpeg" || meta.width !== picture.width || meta.height !== picture.height) continue;
      // A copy: the parsed file's bytes are not held for the life of the picture.
      found.set(picture.ref!, new Uint8Array(object.contents));
    }
  } catch {
    // The file's own JPEGs could not be read: the pictures are stored from their pixels.
  }
  return found;
}

/** The pictures that repeat on most pages: a logo in a running header, never lesson material. */
function repeatedImages(digests: string[][]): Set<string> {
  if (digests.length < 3) return new Set();
  const counts = new Map<string, number>();
  for (const page of digests) {
    for (const digest of new Set(page)) {
      counts.set(digest, (counts.get(digest) ?? 0) + 1);
    }
  }
  const threshold = Math.ceil(digests.length * FURNITURE_PAGE_SHARE);
  return new Set(
    [...counts.entries()].filter(([, count]) => count >= threshold).map(([digest]) => digest),
  );
}

/** Slack around a link's rectangle when deciding which words are its label. */
const LINK_RECT_TOLERANCE = 2;
/** Two runs this close in height sit on one line, as a share of the font size. */
const LINE_SHARE = 0.35;
/** A gap inside a line wider than this many font sizes separates two cells. */
const CELL_GAP_SHARE = 1.2;
/** A gap wider than this share of the font size is a space the text lost. */
const SPACE_SHARE = 0.15;
/** A cell this close to a column's left edge, in points, is in that column. */
const COLUMN_TOLERANCE = 6;
/** A line this much larger than the page's body text is a heading. */
const HEADING_SIZE_SHARE = 1.2;
/** Lines closer than this many font sizes are lines of one row, not two rows. */
const ROW_GAP_SHARE = 1.5;
/** A bullet stands at most this many font sizes before its item's words: it opens the item, not a column. */
const BULLET_GAP_SHARE = 4;
/** Between letter-spaced words, a cell gap is this many times the usual. */
const SPACED_GAP_SCALE = 2;
/** A painted run on a text item's baseline: within this share of the font size. */
const BASELINE_SHARE = 0.25;
/** pdf.js reports text with no painted run under it in the colour a page starts with. */
const DEFAULT_COLOUR = "#000000";

/** Symbol-font bullets pdf.js leaves in the private use area, as the characters they draw. */
const PRIVATE_GLYPHS: Record<string, string> = { "": "•", "": "–" };
const PRIVATE_GLYPH = /[]/g;
/** A cell that is nothing but a bullet. */
const LONE_BULLET = /^[•●○◦▪▫■□➢➤►▸‣⁃–\-*✓✔✗✘☐★]$/u;

interface FontStyle {
  bold: boolean;
  italic: boolean;
}

/** Bold and italic for each font the page's text is set in, from the font pdf.js loaded. */
function fontStyles(page: PdfPage, items: PdfTextItem[]): Map<string, FontStyle> {
  const found = new Map<string, FontStyle>();
  for (const item of items) {
    const key = item.fontName;
    if (!key || found.has(key)) continue;
    type LoadedFont = { name?: string; bold?: boolean; black?: boolean; italic?: boolean };
    let font: LoadedFont | null;
    try {
      font = page.commonObjs.has(key) ? (page.commonObjs.get(key) as LoadedFont | null) : null;
    } catch {
      font = null;
    }
    const name = font?.name ?? "";
    found.set(key, {
      bold: Boolean(font?.bold || font?.black) || /bold|black|heavy|semibold|demibold/i.test(name),
      italic: Boolean(font?.italic) || /italic|oblique/i.test(name),
    });
  }
  return found;
}

/** What a page's lines are read with besides the text: its fonts, painted runs and boxes. */
interface PageStyle {
  fonts: Map<string, FontStyle>;
  paints: TextPaint[];
  frames: Box[];
  view: Box;
}

/** One run of text as the parser places it. */
interface Run {
  text: string;
  x: number;
  y: number;
  size: number;
  width: number;
  /** Inside a figure that is rendered as a picture. */
  pictured: boolean;
  spans: StyledText[];
  /** Set with wide letter spacing: its word gaps are as wide as the spacing makes them. */
  spaced: boolean;
}

/** One cell of a line: a run of text with no wide gap inside it. */
interface Cell {
  text: string;
  x: number;
  y: number;
  /** Its right edge. */
  x1: number;
  size: number;
  /** Every run of it is inside a rendered figure: the picture shows it. */
  pictured?: boolean;
  spans: StyledText[];
}

/** A visual line: cells at one height, left to right. */
interface Line {
  y: number;
  size: number;
  cells: Cell[];
}

/** A table being read: where its columns start, and the rows found so far. */
interface Table {
  columns: number[];
  rows: Cell[][];
}

/** A laid-out entry of a page: one line, or a table whose rows keep their cells apart. */
type Laid = { kind: "line"; cell: Cell; heading: boolean } | { kind: "table"; rows: Cell[][] };

/** A link or a picture on the page, in the order the ids are given out. */
type PageMedia =
  | { kind: "link"; top: number; x: number; annotation: PdfAnnotation }
  | { kind: "image"; top: number; x: number; image: DrawnImage };

/** One line of a page's text, and the laid-out entry it came from. */
interface PageLine {
  text: string;
  /** The entry in `read.entries`; -1 for a line that only carries media markers. */
  entry: number;
}

/** One page read: its text lines for the page text, and its entries for the document's blocks. */
interface PageReading {
  lines: PageLine[];
  read: ReadPage;
}

/**
 * A text item's words with their style: weight and slant from its font; colour, strike and
 * letter spacing from the painted runs on its baseline. A run painted in two colours is
 * split where the colour changes.
 */
function styledRun(item: PdfTextItem, x: number, y: number, size: number, width: number, style: PageStyle) {
  const font = style.fonts.get(item.fontName ?? "") ?? { bold: false, italic: false };
  const near = BASELINE_SHARE * size + EDGE_TOLERANCE;
  const inner = Math.min(EDGE_TOLERANCE, width / 2);
  const covering = style.paints.filter(
    (paint) => Math.abs(paint.y - y) <= near && paint.x1 > x + inner && paint.x0 < x + width - inner,
  );
  let text = (item.str ?? "").replace(PRIVATE_GLYPH, (glyph) => PRIVATE_GLYPHS[glyph]);
  // Letter spacing: pdf.js puts a space between letters set wide apart. Those are not words.
  const spaced = covering.length > 0 && covering.every((paint) => paint.spaced);
  if (spaced && /^\S(?: \S)+$/.test(text.trim())) text = text.replace(/ /g, "");
  const style0 = (paint: TextPaint | undefined) => ({
    bold: font.bold,
    italic: font.italic,
    strike: paint?.strike ?? false,
    colour: paint?.colour ?? DEFAULT_COLOUR,
  });
  if (covering.length < 2) return { text, spaced, spans: [{ text, ...style0(covering[0]) }] };
  // Each painted run takes as many of the item's characters as it paints inside the item,
  // with the spaces after them.
  const ordered = [...covering].sort((p, q) => p.x0 - q.x0);
  const spans: StyledText[] = [];
  let at = 0;
  for (const [index, paint] of ordered.entries()) {
    const painted = paint.text.replace(/\s/g, "").length;
    const share = Math.max(0, Math.min(paint.x1, x + width) - Math.max(paint.x0, x)) / Math.max(paint.x1 - paint.x0, EDGE_TOLERANCE);
    let need = index === ordered.length - 1 ? Infinity : Math.round(painted * Math.min(1, share));
    const start = at;
    while (at < text.length && (need > 0 || /\s/.test(text[at]))) {
      if (!/\s/.test(text[at])) need -= 1;
      at += 1;
    }
    if (at === start) continue;
    const piece = { text: text.slice(start, at), ...style0(paint) };
    const last = spans[spans.length - 1];
    if (last && last.colour === piece.colour && last.strike === piece.strike) last.text += piece.text;
    else spans.push(piece);
  }
  return { text, spaced, spans };
}

function runs(items: PdfTextItem[], style: PageStyle, pictured: Box[] = []): Run[] {
  const found: Run[] = [];
  for (const item of items) {
    if (item.str == null || item.str.trim() === "") continue;
    const [a, b, , , x, y] = item.transform ?? [1, 0, 0, 1, 0, 0];
    const box = textBox(item);
    const size = Math.hypot(a, b) || 1;
    const width = item.width ?? 0;
    const { text, spans, spaced } = styledRun(item, x, y, size, width, style);
    found.push({ text, x, y, size, width, pictured: pictured.some((region) => inside(box, region)), spans, spaced });
  }
  // Reading order: top of the page first, then left to right.
  return found.sort((p, q) => q.y - p.y || p.x - q.x);
}

/** Runs at one height form a line; a wide gap inside a line separates cells. */
function lines(sorted: Run[]): Line[] {
  const found: Line[] = [];
  let open: { y: number; size: number; runs: Run[] } | null = null;
  for (const run of sorted) {
    if (open !== null && Math.abs(run.y - open.y) <= Math.max(2, LINE_SHARE * open.size)) {
      open.runs.push(run);
      continue;
    }
    if (open !== null) found.push(toLine(open));
    open = { y: run.y, size: run.size, runs: [run] };
  }
  if (open !== null) found.push(toLine(open));
  return found;
}

function appendText(cell: Cell, text: string): void {
  const last = cell.spans[cell.spans.length - 1];
  if (last) last.text += text;
  cell.text += text;
}

/** Collapse a cell's whitespace across its stretches and trim it; its text is their words. */
function tidy(cell: Cell): void {
  const out: StyledText[] = [];
  let spaced = true;
  for (const span of cell.spans) {
    let text = span.text.replace(/\s+/g, " ");
    if (spaced) text = text.replace(/^ /, "");
    if (!text) continue;
    spaced = text.endsWith(" ");
    const last = out[out.length - 1];
    const same =
      last && last.bold === span.bold && last.italic === span.italic && last.strike === span.strike && last.colour === span.colour;
    if (same) last.text += text;
    else out.push({ ...span, text });
  }
  while (out.length && !(out[out.length - 1].text = out[out.length - 1].text.trimEnd())) out.pop();
  cell.spans = out;
  cell.text = out.map((span) => span.text).join("");
}

function toLine(open: { y: number; size: number; runs: Run[] }): Line {
  const ordered = [...open.runs].sort((p, q) => p.x - q.x);
  const cells: Cell[] = [];
  let previous: Run | null = null;
  for (const run of ordered) {
    const gap = previous === null ? 0 : run.x - (previous.x + previous.width);
    const cell = cells[cells.length - 1];
    // A bullet opens its item: the gap after it is an indent, not a column.
    const bullet =
      cells.length === 1 && LONE_BULLET.test(cell.text.trim()) && gap <= BULLET_GAP_SHARE * open.size;
    // Between two letter-spaced runs the word gap is as wide as the spacing makes it.
    const cellGap = Math.max(8, CELL_GAP_SHARE * open.size) * (previous?.spaced && run.spaced ? SPACED_GAP_SCALE : 1);
    if (previous === null || (gap > cellGap && !bullet)) {
      cells.push({
        text: run.text,
        x: run.x,
        y: run.y,
        x1: run.x + run.width,
        size: run.size,
        pictured: run.pictured,
        spans: run.spans.map((span) => ({ ...span })),
      });
    } else {
      const needsSpace =
        bullet || (gap > SPACE_SHARE * open.size && !/\s$/.test(cell.text) && !/^\s/.test(run.text));
      if (needsSpace) appendText(cell, " ");
      cell.text += run.text;
      cell.spans.push(...run.spans.map((span) => ({ ...span })));
      cell.x1 = Math.max(cell.x1, run.x + run.width);
      cell.pictured = cell.pictured && run.pictured;
    }
    previous = run;
  }
  for (const cell of cells) tidy(cell);
  return { y: open.y, size: open.size, cells: cells.filter((cell) => cell.text !== "") };
}

/** The font size most of the page's characters are set in. */
function bodySize(sorted: Run[]): number {
  const weight = new Map<number, number>();
  for (const run of sorted) {
    const key = Math.round(run.size * 2) / 2;
    weight.set(key, (weight.get(key) ?? 0) + run.text.length);
  }
  let best = 0;
  let size = 0;
  for (const [key, count] of weight) {
    if (count > best) [best, size] = [count, key];
  }
  return size || 1;
}

function column(x: number, columns: number[]): number {
  return columns.findIndex((edge) => Math.abs(edge - x) <= COLUMN_TOLERANCE);
}

/** A cell wrapped onto the next line: its words join the cell above, in its column. */
function appendCell(owner: Cell, cell: Cell): void {
  appendText(owner, " ");
  owner.text += cell.text;
  owner.spans.push(...cell.spans.map((span) => ({ ...span })));
  owner.x1 = Math.max(owner.x1, cell.x1);
}

/**
 * Whether a line that starts in a table's first column continues the row above rather
 * than opening a new one: it sits a line's height below, not a row's, and it picks up
 * mid-sentence, or the cell above it had not finished.
 */
function continuesRow(row: Cell[], columns: number[], line: Line, gap: number): boolean {
  if (gap > ROW_GAP_SHARE * line.size) return false;
  const first = line.cells[0];
  const owner = row.find((cell) => column(cell.x, columns) === column(first.x, columns));
  if (owner === undefined) return false;
  return /^[a-z]/.test(first.text) || !/[.?!:]$/.test(owner.text);
}

/**
 * The page's lines laid out: a heading marked, a table's rows with their cells apart, a
 * wrapped cell kept in its column, and everything else as it reads.
 */
function layout(found: Line[], body: number): Laid[] {
  const out: Laid[] = [];
  let table: Table | null = null;
  let previousY = Number.POSITIVE_INFINITY;
  const flush = () => {
    if (table === null) return;
    if (table.rows.length) out.push({ kind: "table", rows: table.rows });
    table = null;
  };
  for (const line of found) {
    const gap = previousY - line.y;
    previousY = line.y;
    if (line.cells.length >= 2) {
      const inColumns =
        table !== null && line.cells.every((cell) => column(cell.x, table!.columns) >= 0);
      const row = table?.rows[table.rows.length - 1];
      const wrapped =
        inColumns &&
        row !== undefined &&
        (column(line.cells[0].x, table!.columns) > 0 ||
          continuesRow(row, table!.columns, line, gap));
      if (wrapped) {
        // Several cells wrapped onto one line together, each still in its column.
        for (const cell of line.cells) {
          const at = column(cell.x, table!.columns);
          const owner = row.find((c) => column(c.x, table!.columns) === at);
          if (owner !== undefined) appendCell(owner, cell);
          else row.push({ ...cell, spans: cell.spans.map((span) => ({ ...span })) });
        }
        continue;
      }
      if (!inColumns) {
        flush();
        table = { columns: line.cells.map((cell) => cell.x), rows: [] };
      }
      table!.rows.push(line.cells.map((cell) => ({ ...cell, spans: cell.spans.map((span) => ({ ...span })) })));
      continue;
    }
    const cell = line.cells[0];
    if (cell === undefined) continue;
    if (table !== null) {
      const at = column(cell.x, table.columns);
      const row = table.rows[table.rows.length - 1];
      if (row !== undefined && (at > 0 || (at === 0 && continuesRow(row, table.columns, line, gap)))) {
        // A cell that wrapped onto the next line, still in its column.
        const owner = row.find((c) => column(c.x, table!.columns) === at);
        if (owner !== undefined) {
          appendCell(owner, cell);
          continue;
        }
      }
      flush();
    }
    const heading = line.size >= HEADING_SIZE_SHARE * body && cell.text.length <= MAX_HEADING_CHARS;
    out.push({ kind: "line", cell, heading });
  }
  flush();
  return out;
}

function readCell(cell: Cell): ReadCell {
  return { text: cell.text, spans: cell.spans, x0: cell.x, x1: cell.x1, y: cell.y, size: cell.size };
}

/**
 * One page's text from the parser's geometry, with each `https` link and each picture
 * marked on the line it sits beside, and the same page as entries for the document's blocks.
 *
 * A link's label cells are removed and its marker goes on the nearest other line:
 * layouts place a button beside the heading or sentence it belongs to, while the content
 * stream often holds the label elsewhere. A picture's marker goes on the line nearest its
 * top edge, its caption or heading. Inside a rendered figure (`pictured`) a label is part
 * of the picture and leaves the text; a sentence there stays, so no prose is lost.
 */
function pageText(
  items: PdfTextItem[],
  annotations: PdfAnnotation[],
  pictures: DrawnImage[],
  pictured: Box[],
  page: number,
  links: LessonLink[],
  images: LessonImage[],
  style: PageStyle,
): PageReading {
  const sorted = runs(items, style, pictured);
  const body = bodySize(sorted);
  const found: PageMedia[] = [
    ...annotations
      .filter(
        (annotation) =>
          annotation.subtype === "Link" &&
          typeof annotation.url === "string" &&
          /^https:\/\//i.test(annotation.url) &&
          Array.isArray(annotation.rect) &&
          annotation.rect.length === 4,
      )
      .map(
        (annotation): PageMedia => ({
          kind: "link",
          top: Math.max(annotation.rect![1], annotation.rect![3]),
          x: Math.min(annotation.rect![0], annotation.rect![2]),
          annotation,
        }),
      ),
    ...pictures.map((image): PageMedia => ({ kind: "image", top: image.top, x: image.x, image })),
  ].sort((a, b) => b.top - a.top || a.x - b.x);

  const visual = lines(sorted);
  // A link's label is a button, not something to teach: its cells leave the page.
  const labelled = new Map<PageMedia, Cell[]>();
  for (const item of found) {
    if (item.kind !== "link") continue;
    const [x1, y1, x2, y2] = item.annotation.rect!;
    const within: Cell[] = [];
    for (const line of visual) {
      for (const cell of line.cells) {
        if (
          cell.x >= Math.min(x1, x2) - LINK_RECT_TOLERANCE &&
          cell.x <= Math.max(x1, x2) + LINK_RECT_TOLERANCE &&
          cell.y >= Math.min(y1, y2) - LINK_RECT_TOLERANCE &&
          cell.y <= Math.max(y1, y2) + LINK_RECT_TOLERANCE
        ) {
          within.push(cell);
        }
      }
    }
    labelled.set(item, within);
  }
  const removed = new Set([...labelled.values()].flat());
  for (const line of visual) {
    for (const cell of line.cells) if (cell.pictured && !isSentenceLike(cell.text)) removed.add(cell);
  }
  const kept = visual
    .map((line) => ({ ...line, cells: line.cells.filter((cell) => !removed.has(cell)) }))
    .filter((line) => line.cells.length > 0);
  const laid = layout(kept, body);
  const flat: { text: string; y: number; entry: number }[] = [];
  for (const [entry, item] of laid.entries()) {
    if (item.kind === "line") {
      flat.push({ text: (item.heading ? HEADING_MARK : "") + item.cell.text, y: item.cell.y, entry });
    } else {
      for (const row of item.rows) flat.push({ text: row.map((cell) => cell.text).join(CELL_SEPARATOR), y: row[0].y, entry });
    }
  }
  const read: ReadPage = {
    page,
    view: style.view,
    entries: laid.map(
      (item): ReadEntry =>
        item.kind === "line"
          ? { kind: "line", cell: readCell(item.cell) }
          : { kind: "table", rows: item.rows.map((row) => row.map(readCell)) },
    ),
    media: [],
    frames: style.frames,
  };
  if (found.length === 0) return { lines: flat.map(({ text, entry }) => ({ text, entry })), read };

  const marks = new Map<number, string[]>();
  const placed: string[] = [];
  const nearest = (y: number): number => {
    let target = -1;
    for (const [index, line] of flat.entries()) {
      if (target < 0 || Math.abs(line.y - y) < Math.abs(flat[target].y - y)) target = index;
    }
    return target;
  };
  for (const item of found) {
    const id = `M${links.length + images.length + 1}`;
    placed.push(id);
    if (item.kind === "image") {
      const { width, height, channels, data, jpeg } = item.image;
      images.push({ id, page, width, height, channels, data, ...(jpeg ? { jpeg } : {}) });
      const target = nearest(item.top);
      if (target >= 0) marks.set(target, [...(marks.get(target) ?? []), mediaMarker(id)]);
      read.media.push({ id, kind: "picture", box: item.image.box, label: "", entry: flat[target]?.entry ?? -1 });
      continue;
    }
    const [x1, y1, x2, y2] = item.annotation.rect!;
    const label = (labelled.get(item) ?? []).map((cell) => cell.text).join(" ");
    links.push({ id, url: item.annotation.url!, label, page });
    const target = nearest((y1 + y2) / 2);
    if (target >= 0) marks.set(target, [...(marks.get(target) ?? []), mediaMarker(id)]);
    read.media.push({
      id,
      kind: "link",
      box: [Math.min(x1, x2), Math.min(y1, y2), Math.max(x1, x2), Math.max(y1, y2)],
      label,
      entry: flat[target]?.entry ?? -1,
    });
  }
  // A page that is nothing but link labels or pictures still carries them: the first keeps them.
  const orphaned = found.length > 0 && marks.size === 0;
  return {
    lines: flat
      .map((line, index) => ({ text: [line.text, ...(marks.get(index) ?? [])].join(" "), entry: line.entry }))
      .concat(orphaned ? placed.map((id) => ({ text: mediaMarker(id), entry: -1 })) : []),
    read,
  };
}
