/**
 * The document representation the reader produces: what the PDF says, typed and in order.
 *
 * The extractor reads a lesson PDF once into a `DocumentIR`: blocks in reading order, each
 * with its page, its box, its kind (heading, paragraph, list, table, figure, callout,
 * label), a heading's level, its words, the emphasis that carries meaning, a list's items,
 * a table's rows, the pictures and recordings anchored to it, and a role (what the block
 * is for in the lesson) with how sure the reader is. The compiler plans from it; the
 * publisher is shown its `PublicationReport`.
 *
 * Ids are `b<page>-<n>`, stable within one reading of one PDF by one reader version.
 * Media ids are the `M1`, `M2` … the page text marks as `{{media:Mn}}`.
 */
import { LIMITS, type PublicationReport as ContractReport } from "@tutor/contracts";

export type BlockType = (typeof LIMITS.enums.documentBlockType)[number];
export type BlockRole = (typeof LIMITS.enums.documentBlockRole)[number];

/** A stretch of a block's words set differently from the document's body text. */
export interface Span {
  text: string;
  bold?: boolean;
  italic?: boolean;
  /** Drawn through: the document marks these words as wrong. */
  strike?: boolean;
  /** `#rrggbb`, only for a colour that is not the body's and not a grey. */
  colour?: string;
}

export interface Block {
  id: string;
  /** 1-based. */
  page: number;
  /** Reading order across the whole document, from 0. */
  order: number;
  /** Left, top, right, bottom in points from the page's top-left corner. */
  bbox?: [number, number, number, number];
  type: BlockType;
  /** Headings only: 1 is the largest, heaviest style the document uses for headings. */
  level?: 1 | 2 | 3;
  /** Plain words in reading order. A list's items and a table's rows are joined by lines. */
  text: string;
  /** Emphasis that carries meaning: only the parts not set as body text. */
  spans: Span[];
  items?: string[];
  rows?: string[][];
  headerRows?: number;
  /** The pictures and recordings anchored here, by media id. */
  media?: string[];
  role: BlockRole;
  /** 0..1: how sure the reader is of this block's type and role. */
  confidence: number;
}

/** A picture or a link the document carries. What a link points at is learned at publication. */
export interface Media {
  id: string;
  /** `picture`: drawn on the page. `link`: an `https` link, a recording or an image once fetched. */
  kind: "picture" | "link";
  page: number;
  bbox?: [number, number, number, number];
  /** A link's own words ("Play Audio 1"), or "". */
  label: string;
  /** What publication made of it: stored as audio or image, kept as a plain link, or left out. */
  resolved?: "audio" | "image" | "plain" | "omitted";
}

/** The publisher's report: its shape is the contract's (`PublicationReportSchema`). */
export type PublicationReport = ContractReport;
export type PublicationProblem = PublicationReport["problems"][number];

export interface DocumentIR {
  irVersion: string;
  title: string;
  pages: number;
  blocks: Block[];
  media: Media[];
  report: PublicationReport;
}
