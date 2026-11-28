#!/usr/bin/env node
/**
 * Build the tutor character's face and mouth sprites from a viseme sheet.
 *
 * Input: a directory of same-sized PNG frames, one per mouth shape, every frame the
 * whole character with only the mouth changed (the delivery format in
 * `docs/reference/character-artwork.md` section 4). The shape id is the file name
 * without its extension and without commas: `A,E,I.png` is the shape `AEI`.
 *
 * Output, in `apps/web/public`:
 *   teacher-avatar.png   the figure at rest (the `BMP` frame), the whole frame as drawn
 *   teacher-mouths.png   one strip of mouth cells, one per shape, cut from the same
 *                        frame at the same scale so a cell drops exactly over the
 *                        figure's own mouth
 * and `apps/web/lib/character/mouthSheet.json`: the cell order, the frame's size and
 * where the mouth sits in it, as fractions, which `CharacterStage` reads to place the strip.
 *
 * The mouth box is measured, not declared: it is the union of every pixel that
 * differs from the rest frame, padded a little, so a redrawn sheet with the mouth
 * elsewhere needs no edit here.
 *
 *   node scripts/build-character-sprites.mjs --source "<dir>" [--size 512]
 */
import { mkdir, readdir, writeFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import sharp from "sharp";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const PUBLIC_DIR = join(ROOT, "apps", "web", "public");
const SHEET_JSON = join(ROOT, "apps", "web", "lib", "character", "mouthSheet.json");

/** The frame the face is taken from: lips closed, the shape on screen most. */
const REST_SHAPE = "BMP";
/** A pixel counts as mouth when its channels differ from the rest frame by this much. */
const DIFF_THRESHOLD = 24;
/** Breathing room around the measured mouth box, as a share of its width. */
const MOUTH_PADDING = 0.06;
const DEFAULT_SIZE = 512;

function argument(name, fallback) {
  const index = process.argv.indexOf(name);
  return index === -1 ? fallback : process.argv[index + 1];
}

function shapeId(fileName) {
  return fileName.replace(/\.png$/i, "").replaceAll(",", "").trim();
}

async function readRaw(path) {
  const { data, info } = await sharp(path).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  return { data, width: info.width, height: info.height };
}

/** Union bounding box of every pixel that differs from `rest`, or null when identical. */
function differenceBox(rest, frame) {
  let minX = rest.width;
  let minY = rest.height;
  let maxX = -1;
  let maxY = -1;
  for (let y = 0; y < rest.height; y += 1) {
    for (let x = 0; x < rest.width; x += 1) {
      const i = (y * rest.width + x) * 4;
      const difference =
        Math.abs(frame.data[i] - rest.data[i]) +
        Math.abs(frame.data[i + 1] - rest.data[i + 1]) +
        Math.abs(frame.data[i + 2] - rest.data[i + 2]) +
        Math.abs(frame.data[i + 3] - rest.data[i + 3]);
      if (difference > DIFF_THRESHOLD) {
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
      }
    }
  }
  return maxX === -1 ? null : { minX, minY, maxX, maxY };
}

async function main() {
  const source = argument("--source", null);
  if (!source) {
    console.error("usage: node scripts/build-character-sprites.mjs --source <dir> [--size 512]");
    process.exit(2);
  }
  const size = Number(argument("--size", DEFAULT_SIZE));
  const files = (await readdir(source)).filter((name) => /\.png$/i.test(name)).sort();
  const restFile = files.find((name) => shapeId(name) === REST_SHAPE);
  if (!restFile) {
    throw new Error(`no ${REST_SHAPE}.png in ${source}`);
  }
  const rest = await readRaw(join(source, restFile));

  const shapes = [];
  let box = null;
  for (const file of files) {
    const id = shapeId(file);
    const frame = id === REST_SHAPE ? rest : await readRaw(join(source, file));
    if (frame.width !== rest.width || frame.height !== rest.height) {
      throw new Error(`${file} is ${frame.width}x${frame.height}, the rest frame ${rest.width}x${rest.height}`);
    }
    const difference = id === REST_SHAPE ? null : differenceBox(rest, frame);
    if (difference) {
      box = box
        ? {
            minX: Math.min(box.minX, difference.minX),
            minY: Math.min(box.minY, difference.minY),
            maxX: Math.max(box.maxX, difference.maxX),
            maxY: Math.max(box.maxY, difference.maxY),
          }
        : difference;
    }
    shapes.push({ id, file });
    console.log(`${id.padEnd(10)} ${difference ? `mouth ${difference.minX}-${difference.maxX} x ${difference.minY}-${difference.maxY}` : "rest"}`);
  }
  if (!box) {
    throw new Error("no frame differs from the rest frame");
  }

  // The mouth box with padding. The face is the whole frame as TCY drew it, head and
  // shoulders; nothing is cropped, so the tutor looks like the character and not a
  // cut-out, and the mouth cells are placed by fractions of the frame.
  const pad = Math.round((box.maxX - box.minX) * MOUTH_PADDING);
  const mouth = {
    left: Math.max(0, box.minX - pad),
    top: Math.max(0, box.minY - pad),
    right: Math.min(rest.width - 1, box.maxX + pad),
    bottom: Math.min(rest.height - 1, box.maxY + pad),
  };
  const mouthWidth = mouth.right - mouth.left + 1;
  const mouthHeight = mouth.bottom - mouth.top + 1;
  const scale = size / rest.width;
  const faceHeight = Math.round(rest.height * scale);
  const cell = { width: Math.round(mouthWidth * scale), height: Math.round(mouthHeight * scale) };

  await mkdir(dirname(SHEET_JSON), { recursive: true });
  const png = { palette: true, compressionLevel: 9 };

  await sharp(join(source, restFile))
    .resize(size, faceHeight)
    .png(png)
    .toFile(join(PUBLIC_DIR, "teacher-avatar.png"));

  const cells = [];
  for (const shape of shapes) {
    cells.push(
      await sharp(join(source, shape.file))
        .extract({ left: mouth.left, top: mouth.top, width: mouthWidth, height: mouthHeight })
        .resize(cell.width, cell.height)
        .png()
        .toBuffer(),
    );
  }
  await sharp({
    create: { width: cell.width * cells.length, height: cell.height, channels: 4, background: { r: 0, g: 0, b: 0, alpha: 0 } },
  })
    .composite(cells.map((input, index) => ({ input, left: index * cell.width, top: 0 })))
    .png(png)
    .toFile(join(PUBLIC_DIR, "teacher-mouths.png"));

  const sheet = {
    $comment: "Generated by scripts/build-character-sprites.mjs from the viseme sheet; do not edit by hand.",
    rest: REST_SHAPE,
    shapes: shapes.map((shape) => shape.id),
    cell,
    /** The face image's size; the stage keeps the figure at this aspect ratio. */
    frame: { width: size, height: faceHeight },
    /** Where the mouth strip sits on the face, as fractions of its width and height. */
    mouth: {
      left: Number((mouth.left / rest.width).toFixed(4)),
      top: Number((mouth.top / rest.height).toFixed(4)),
      width: Number((mouthWidth / rest.width).toFixed(4)),
      height: Number((mouthHeight / rest.height).toFixed(4)),
    },
  };
  await writeFile(SHEET_JSON, `${JSON.stringify(sheet, null, 2)}\n`);
  console.log(`face ${size}x${faceHeight}, whole frame; ${cells.length} mouth cells ${cell.width}x${cell.height}`);
}

await main();
