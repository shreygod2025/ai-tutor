// A three-page handout whose pictures are lesson material: a bar chart embedded as a PNG
// under its caption, a photograph embedded as a JPEG, and a practice page with none. The
// lab's ingest test reads it to check that every picture's stored file is written and
// matches its page's marker. Run: node make-pictures.cjs pictures.pdf
const { PDFDocument, StandardFonts } = require("pdf-lib");
const sharp = require("sharp");
const fs = require("node:fs");

const CHART = `<svg xmlns="http://www.w3.org/2000/svg" width="320" height="220">
  <rect width="320" height="220" fill="#ffffff"/>
  <line x1="30" y1="190" x2="310" y2="190" stroke="#000000" stroke-width="2"/>
  <rect x="50" y="110" width="40" height="80" fill="#1f77b4"/>
  <rect x="120" y="40" width="40" height="150" fill="#ff7f0e"/>
  <rect x="190" y="140" width="40" height="50" fill="#2ca02c"/>
  <rect x="260" y="90" width="40" height="100" fill="#d62728"/>
</svg>`;

const PHOTO = `<svg xmlns="http://www.w3.org/2000/svg" width="360" height="240">
  <defs><linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#87ceeb"/><stop offset="1" stop-color="#f4a460"/>
  </linearGradient></defs>
  <rect width="360" height="240" fill="url(#sky)"/>
  <rect x="40" y="120" width="80" height="120" fill="#8b4513"/>
  <rect x="150" y="100" width="70" height="140" fill="#556b2f"/>
  <circle cx="290" cy="60" r="30" fill="#ffd700"/>
</svg>`;

const PAGES = [
  {
    lines: [
      ["h", "Describing a bar chart"],
      ["p", "Look at the bar chart below. It shows how many students joined each club."],
    ],
    picture: { kind: "png", svg: CHART, width: 320, height: 220 },
  },
  {
    lines: [
      ["h", "Describing a photograph"],
      ["p", "The photograph below shows a market street in the evening."],
    ],
    picture: { kind: "jpg", svg: PHOTO, width: 360, height: 240 },
  },
  {
    lines: [
      ["h", "Practice"],
      ["p", "Describe the bar chart in your own words: say which club is the largest and which is the smallest."],
    ],
  },
];

async function main() {
  const out = process.argv[2];
  if (!out) throw new Error("usage: node make-pictures.cjs <out.pdf>");
  const document = await PDFDocument.create();
  const regular = await document.embedFont(StandardFonts.Helvetica);
  const bold = await document.embedFont(StandardFonts.HelveticaBold);
  for (const spec of PAGES) {
    const page = document.addPage([600, 800]);
    let y = 740;
    for (const [kind, text] of spec.lines) {
      const size = kind === "h" ? 20 : 12;
      page.drawText(text, { x: 50, y, size, font: kind === "h" ? bold : regular, maxWidth: 500 });
      y -= kind === "h" ? 36 : 24;
    }
    if (spec.picture) {
      const { kind, svg, width, height } = spec.picture;
      const raster = sharp(Buffer.from(svg));
      const bytes = kind === "png" ? await raster.png().toBuffer() : await raster.jpeg().toBuffer();
      const image = kind === "png" ? await document.embedPng(bytes) : await document.embedJpg(bytes);
      page.drawImage(image, { x: 50, y: y - height, width, height });
    }
  }
  fs.writeFileSync(out, await document.save({ useObjectStreams: false }));
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
