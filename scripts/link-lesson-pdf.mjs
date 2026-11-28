/**
 * Turn the "Play Audio N" labels of a lesson PDF into real links.
 *
 * A lesson's recordings reach the tutor as `https` links inside its PDF. A PDF whose
 * "Play Audio 1" is only drawn text has nothing to fetch. This writes a copy in which
 * every such label is a link to `<base>/<N>.<ext>`.
 *
 *   node scripts/link-lesson-pdf.mjs <in.pdf> <out.pdf> --base https://www.tcyonline.com/ai-tutor/pte/repeat-sentence
 *
 * Options: `--label "Play Audio"` (the words before the number) and `--ext mp3`.
 */
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

// The PDF libraries are the web app's own dependencies.
const require = createRequire(
  path.join(path.dirname(fileURLToPath(import.meta.url)), "../apps/web/package.json"),
);
const { PDFDocument, PDFName, PDFString } = require("pdf-lib");
const { getDocumentProxy } = await import(pathToFileURL(require.resolve("unpdf")).href);

function option(name, fallback) {
  const at = process.argv.indexOf(`--${name}`);
  return at > 0 && process.argv[at + 1] ? process.argv[at + 1] : fallback;
}

const [input, output] = process.argv.slice(2);
const base = option("base", "");
if (!input || !output || input.startsWith("--") || output.startsWith("--") || !base) {
  console.error("usage: node scripts/link-lesson-pdf.mjs <in.pdf> <out.pdf> --base https://host/folder [--label \"Play Audio\"] [--ext mp3]");
  process.exit(2);
}
if (new URL(base).protocol !== "https:") {
  console.error("--base must be an https address");
  process.exit(2);
}
const label = option("label", "Play Audio");
const extension = option("ext", "mp3");
const pattern = new RegExp(`^${label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*(\\d+)$`, "i");
/** Points of room around the label, so the whole button is the link. */
const PAD = 3;

const bytes = readFileSync(input);
const reader = await getDocumentProxy(new Uint8Array(bytes));
const found = [];
for (let number = 1; number <= reader.numPages; number += 1) {
  const page = await reader.getPage(number);
  const { items } = await page.getTextContent();
  // A label may be drawn as several runs ("Play Audio" and "1"): join the runs of a line.
  const lines = new Map();
  for (const item of items) {
    if (!("str" in item) || !item.str.trim()) continue;
    const y = Math.round(item.transform[5]);
    const line = lines.get(y) ?? [];
    line.push(item);
    lines.set(y, line);
  }
  for (const line of lines.values()) {
    line.sort((left, right) => left.transform[4] - right.transform[4]);
    for (let start = 0; start < line.length; start += 1) {
      let text = "";
      for (let end = start; end < line.length; end += 1) {
        text = `${text} ${line[end].str}`.replace(/\s+/g, " ").trim();
        const match = pattern.exec(text);
        if (!match) continue;
        const first = line[start];
        const last = line[end];
        const height = Math.max(...line.slice(start, end + 1).map((item) => item.height || 10));
        found.push({
          page: number,
          clip: Number(match[1]),
          rect: [
            first.transform[4] - PAD,
            first.transform[5] - PAD,
            last.transform[4] + last.width + PAD,
            first.transform[5] + height + PAD,
          ],
        });
        start = end;
        break;
      }
    }
  }
}

if (!found.length) {
  console.error(`no "${label} N" label was found in ${input}`);
  process.exit(1);
}

const document = await PDFDocument.load(bytes);
const pages = document.getPages();
for (const item of found) {
  const url = `${base.replace(/\/+$/, "")}/${item.clip}.${extension}`;
  const link = document.context.register(
    document.context.obj({
      Type: "Annot",
      Subtype: "Link",
      Rect: item.rect,
      Border: [0, 0, 0],
      A: { Type: "Action", S: "URI", URI: PDFString.of(url) },
    }),
  );
  const page = pages[item.page - 1];
  const existing = page.node.lookup(PDFName.of("Annots"));
  if (existing && typeof existing.push === "function") existing.push(link);
  else page.node.set(PDFName.of("Annots"), document.context.obj([link]));
  console.log(`page ${item.page}: "${label} ${item.clip}" -> ${url}`);
}
writeFileSync(output, await document.save({ useObjectStreams: false }));
console.log(`${found.length} link(s) written to ${output}`);
