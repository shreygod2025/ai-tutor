/**
 * Lesson PDFs built in memory for the lesson-lane tests: a page of text lines, where a line
 * with `link` is drawn as the label of a URI link, pictures drawn at a given size, and
 * vector drawing (rectangles, lines and SVG paths) under the text.
 */
import {
  PDFDocument,
  PDFName,
  PDFString,
  StandardFonts,
  popGraphicsState,
  pushGraphicsState,
  rgb,
  setCharacterSpacing,
  type PDFFont,
} from "pdf-lib";
import sharp from "sharp";

/** An embedded image: a PNG, or a JPEG kept as the JPEG it is. */
export interface Picture {
  png?: Uint8Array;
  jpeg?: Uint8Array;
  x: number;
  y: number;
  width: number;
  height: number;
}

type Colour = [number, number, number];

/** Vector drawing, in points from the page's bottom-left; colours are 0-1 RGB. */
export type Drawing =
  | {
      rect: { x: number; y: number; width: number; height: number };
      fill?: Colour;
      stroke?: Colour;
    }
  | { line: { from: [number, number]; to: [number, number] }; stroke?: Colour }
  /** An SVG path, its y axis pointing down from (x, y). */
  | { path: string; x: number; y: number; fill?: Colour; stroke?: Colour };

/** A stretch of a line set in its own style: weight and slant, colour, letter spacing. */
export interface Piece {
  text: string;
  bold?: boolean;
  italic?: boolean;
  colour?: Colour;
  /** Extra space after every character, in points. */
  spacing?: number;
}

export interface Page {
  /** A line's `pieces`, when given, are set one after another from `x` instead of `text`. */
  lines: { text: string; x: number; y: number; link?: string; size?: number; pieces?: Piece[] }[];
  pictures?: Picture[];
  drawings?: Drawing[];
}

/** A solid PNG of the given size, the way a chart or a marked-up sentence is embedded. */
export async function solidPng(width: number, height: number, rgb: [number, number, number]) {
  return new Uint8Array(
    await sharp({
      create: { width, height, channels: 3, background: { r: rgb[0], g: rgb[1], b: rgb[2] } },
    })
      .png()
      .toBuffer(),
  );
}

/** A solid JPEG of the given size, the way a photograph is embedded. */
export async function solidJpeg(width: number, height: number, rgb: [number, number, number]) {
  return new Uint8Array(
    await sharp({
      create: { width, height, channels: 3, background: { r: rgb[0], g: rgb[1], b: rgb[2] } },
    })
      .jpeg()
      .toBuffer(),
  );
}

export async function pdf(pages: Page[]): Promise<Uint8Array> {
  const document = await PDFDocument.create();
  const font = await document.embedFont(StandardFonts.Helvetica);
  const fonts: Record<string, PDFFont> = {
    regular: font,
    bold: await document.embedFont(StandardFonts.HelveticaBold),
    italic: await document.embedFont(StandardFonts.HelveticaOblique),
    boldItalic: await document.embedFont(StandardFonts.HelveticaBoldOblique),
  };
  for (const spec of pages) {
    const page = document.addPage([600, 800]);
    const colour = (value?: Colour) => (value ? rgb(...value) : undefined);
    for (const drawing of spec.drawings ?? []) {
      if ("rect" in drawing) {
        page.drawRectangle({
          ...drawing.rect,
          color: colour(drawing.fill),
          borderColor: colour(drawing.stroke),
          borderWidth: drawing.stroke ? 1 : 0,
        });
      } else if ("line" in drawing) {
        const [fromX, fromY] = drawing.line.from;
        const [toX, toY] = drawing.line.to;
        page.drawLine({
          start: { x: fromX, y: fromY },
          end: { x: toX, y: toY },
          thickness: 1,
          color: colour(drawing.stroke) ?? rgb(0, 0, 0),
        });
      } else {
        page.drawSvgPath(drawing.path, {
          x: drawing.x,
          y: drawing.y,
          color: colour(drawing.fill),
          borderColor: colour(drawing.stroke),
          borderWidth: drawing.stroke ? 1 : 0,
        });
      }
    }
    const annotations = [];
    for (const line of spec.lines) {
      const size = line.size ?? 12;
      if (line.pieces) {
        let x = line.x;
        for (const piece of line.pieces) {
          const face = fonts[piece.bold && piece.italic ? "boldItalic" : piece.bold ? "bold" : piece.italic ? "italic" : "regular"];
          if (piece.spacing) page.pushOperators(pushGraphicsState(), setCharacterSpacing(piece.spacing));
          page.drawText(piece.text, { x, y: line.y, size, font: face, color: colour(piece.colour) });
          if (piece.spacing) page.pushOperators(popGraphicsState());
          x += face.widthOfTextAtSize(piece.text, size) + (piece.spacing ?? 0) * piece.text.length;
        }
      } else {
        page.drawText(line.text, { x: line.x, y: line.y, size, font });
      }
      if (line.link === undefined) continue;
      const width = font.widthOfTextAtSize(line.text, size);
      annotations.push(
        document.context.register(
          document.context.obj({
            Type: "Annot",
            Subtype: "Link",
            Rect: [line.x - 4, line.y - 4, line.x + width + 4, line.y + 16],
            A: { Type: "Action", S: "URI", URI: PDFString.of(line.link) },
          }),
        ),
      );
    }
    if (annotations.length) page.node.set(PDFName.of("Annots"), document.context.obj(annotations));
    for (const picture of spec.pictures ?? []) {
      const embedded = picture.jpeg
        ? await document.embedJpg(picture.jpeg)
        : await document.embedPng(picture.png!);
      page.drawImage(embedded, {
        x: picture.x,
        y: picture.y,
        width: picture.width,
        height: picture.height,
      });
    }
  }
  // Plain objects, so the byte-scan page count that guards the parser can read it.
  return document.save({ useObjectStreams: false });
}
