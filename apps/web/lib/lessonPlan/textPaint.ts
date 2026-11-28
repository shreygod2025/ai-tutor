/**
 * Where a page paints its text, and in what colour: read from the page's operator list.
 *
 * pdf.js's text content says what the words are and where they start, but not their
 * colour, not whether they are struck through, and not whether they were set with wide
 * letter spacing. The operator list says all three: `setFillRGBColor` before the text is
 * shown, the text matrix and the glyph widths that place each shown run, and the thin
 * horizontal rules drawn across it. This module follows the text state through the
 * operator list and reports each shown run as a `TextPaint` on the page.
 */

type Matrix = [number, number, number, number, number, number];

/** One run of shown text: where it starts and ends on its baseline, in user space. */
export interface TextPaint {
  x0: number;
  x1: number;
  y: number;
  /** The run's font size on the page. */
  size: number;
  /** `#rrggbb`. */
  colour: string;
  text: string;
  /** Set with letter spacing wide enough that pdf.js puts a space between its letters. */
  spaced: boolean;
  /** A rule is drawn through the middle of it: the document strikes these words out. */
  strike?: boolean;
}

/** A thin level line drawn on the page: a strike-through, an underline, a table rule. */
export interface Rule {
  x0: number;
  x1: number;
  y: number;
}

/** The pdf.js operators that change or show text, or set the fill colour. */
export interface TextOps {
  beginText: number;
  setCharSpacing: number;
  setWordSpacing: number;
  setHScale: number;
  setLeading: number;
  setFont: number;
  setTextRise: number;
  moveText: number;
  setLeadingMoveText: number;
  setTextMatrix: number;
  nextLine: number;
  showText: number;
  showSpacedText: number;
  nextLineShowText: number;
  nextLineSetSpacingShowText: number;
  setFillRGBColor: number;
}

interface Glyph {
  unicode?: string;
  width?: number;
  isSpace?: boolean;
}

/** Letter spacing at or above this share of the font size spaces the letters out. */
const SPACED_SHARE = 0.1;
/** A strike-through runs between these shares of the font size above the baseline. */
const STRIKE_LOW = 0.15;
const STRIKE_HIGH = 0.6;
/** A rule must cover this share of a run to strike it. */
const STRIKE_COVER = 0.6;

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

function hex(args: unknown[]): string | null {
  const [first] = args;
  if (typeof first === "string" && /^#[0-9a-f]{6}$/i.test(first)) return first.toLowerCase();
  const values = (
    args.length === 1 && first && typeof first === "object"
      ? Array.from(first as ArrayLike<number>)
      : args
  ) as number[];
  if (values.length < 3 || values.slice(0, 3).some((value) => typeof value !== "number"))
    return null;
  return `#${values
    .slice(0, 3)
    .map((value) =>
      Math.max(0, Math.min(255, Math.round(value)))
        .toString(16)
        .padStart(2, "0"),
    )
    .join("")}`;
}

interface TextState {
  colour: string;
  font: string;
  fontSize: number;
  charSpacing: number;
  wordSpacing: number;
  hScale: number;
  leading: number;
  rise: number;
}

/**
 * Follows the text state through one page's operator list. The caller walks the list (it
 * already tracks the transform for pictures and shapes) and hands each operator here.
 */
export class TextPainter {
  readonly paints: TextPaint[] = [];
  private state: TextState = {
    colour: "#000000",
    font: "",
    fontSize: 0,
    charSpacing: 0,
    wordSpacing: 0,
    hScale: 1,
    leading: 0,
    rise: 0,
  };
  private readonly saved: TextState[] = [];
  private tm: Matrix = [1, 0, 0, 1, 0, 0];
  private tlm: Matrix = [1, 0, 0, 1, 0, 0];

  constructor(
    private readonly ops: TextOps,
    /** The glyph-to-text scale of a font (`fontMatrix[0]`), by its loaded name. */
    private readonly glyphScale: (font: string) => number,
  ) {}

  /** The fill colour now in force: what a filled shape painted next is filled with. */
  get fill(): string {
    return this.state.colour;
  }

  save(): void {
    this.saved.push({ ...this.state });
  }

  restore(): void {
    this.state = this.saved.pop() ?? this.state;
  }

  /** True when the operator was a text or fill-colour operator this painter consumed. */
  handle(fn: number, args: unknown[], ctm: Matrix): boolean {
    const ops = this.ops;
    const state = this.state;
    const move = (tx: number, ty: number) => {
      this.tlm = multiply(this.tlm, [1, 0, 0, 1, tx, ty]);
      this.tm = [...this.tlm];
    };
    switch (fn) {
      case ops.beginText:
        this.tm = [1, 0, 0, 1, 0, 0];
        this.tlm = [1, 0, 0, 1, 0, 0];
        return true;
      case ops.setFillRGBColor: {
        const colour = hex(args);
        if (colour) state.colour = colour;
        return true;
      }
      case ops.setFont:
        state.font = String(args[0] ?? "");
        state.fontSize = Number(args[1]) || 0;
        return true;
      case ops.setCharSpacing:
        state.charSpacing = Number(args[0]) || 0;
        return true;
      case ops.setWordSpacing:
        state.wordSpacing = Number(args[0]) || 0;
        return true;
      case ops.setHScale:
        state.hScale = (Number(args[0]) || 100) / 100;
        return true;
      case ops.setLeading:
        state.leading = Number(args[0]) || 0;
        return true;
      case ops.setTextRise:
        state.rise = Number(args[0]) || 0;
        return true;
      case ops.moveText:
        move(Number(args[0]) || 0, Number(args[1]) || 0);
        return true;
      case ops.setLeadingMoveText:
        state.leading = -(Number(args[1]) || 0);
        move(Number(args[0]) || 0, Number(args[1]) || 0);
        return true;
      case ops.setTextMatrix:
        this.tm = (args.length === 6 ? args : Array.from((args[0] as ArrayLike<number>) ?? [])).map(
          Number,
        ) as Matrix;
        this.tlm = [...this.tm];
        return true;
      case ops.nextLine:
        move(0, -state.leading);
        return true;
      case ops.nextLineShowText:
        move(0, -state.leading);
        this.show(args[0], ctm);
        return true;
      case ops.nextLineSetSpacingShowText:
        state.wordSpacing = Number(args[0]) || 0;
        state.charSpacing = Number(args[1]) || 0;
        move(0, -state.leading);
        this.show(args[2], ctm);
        return true;
      case ops.showText:
      case ops.showSpacedText:
        this.show(args[0], ctm);
        return true;
      default:
        return false;
    }
  }

  private show(glyphs: unknown, ctm: Matrix): void {
    if (!Array.isArray(glyphs) || !this.state.fontSize) return;
    const { fontSize, charSpacing, wordSpacing, hScale, rise, colour, font } = this.state;
    const scale = this.glyphScale(font);
    const start = multiply(ctm, this.tm);
    let advance = 0;
    let text = "";
    for (const glyph of glyphs as (Glyph | number | null)[]) {
      if (typeof glyph === "number") {
        advance -= (glyph / 1000) * fontSize * hScale;
        continue;
      }
      if (!glyph) continue;
      text += glyph.unicode ?? "";
      const spacing = charSpacing + (glyph.isSpace ? wordSpacing : 0);
      advance += ((glyph.width ?? 0) * scale * fontSize + spacing) * hScale;
    }
    this.tm = multiply(this.tm, [1, 0, 0, 1, advance, 0]);
    if (!text.trim()) return;
    const at = (tx: number): [number, number] => [
      start[0] * tx + start[2] * rise + start[4],
      start[1] * tx + start[3] * rise + start[5],
    ];
    const [x0, y] = at(0);
    const [x1] = at(advance);
    const size = Math.hypot(start[2], start[3]) * fontSize;
    this.paints.push({
      x0: Math.min(x0, x1),
      x1: Math.max(x0, x1),
      y,
      size,
      colour,
      text,
      spaced: Math.abs(charSpacing) >= SPACED_SHARE * fontSize && /\S\s?\S/.test(text),
    });
  }
}

/** Mark each paint a rule runs through the middle of, over most of its length. */
export function markStrikes(paints: TextPaint[], rules: Rule[]): void {
  for (const paint of paints) {
    const low = paint.y + STRIKE_LOW * paint.size;
    const high = paint.y + STRIKE_HIGH * paint.size;
    const width = paint.x1 - paint.x0;
    if (width <= 0) continue;
    const covered = rules
      .filter((rule) => rule.y >= low && rule.y <= high)
      .reduce(
        (sum, rule) => sum + Math.max(0, Math.min(rule.x1, paint.x1) - Math.max(rule.x0, paint.x0)),
        0,
      );
    if (covered >= STRIKE_COVER * width) paint.strike = true;
  }
}
