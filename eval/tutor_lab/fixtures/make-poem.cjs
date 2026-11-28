// A bare poem: no teaching of its own, only the title, the poet and the lines (William
// Wordsworth, "I Wandered Lonely as a Cloud", 1815 text, public domain). Built to show the
// compiler recognising a poem (profile: kind poem) and planning it the way a natural
// teacher teaches one: read aloud, what it says, how it says it, the learner's response.
const { PDFDocument, StandardFonts } = require("pdf-lib");
const fs = require("node:fs");

const STANZAS = [
  [
    "I wandered lonely as a cloud",
    "That floats on high o'er vales and hills,",
    "When all at once I saw a crowd,",
    "A host, of golden daffodils;",
    "Beside the lake, beneath the trees,",
    "Fluttering and dancing in the breeze.",
  ],
  [
    "Continuous as the stars that shine",
    "And twinkle on the milky way,",
    "They stretched in never-ending line",
    "Along the margin of a bay:",
    "Ten thousand saw I at a glance,",
    "Tossing their heads in sprightly dance.",
  ],
  [
    "The waves beside them danced; but they",
    "Out-did the sparkling waves in glee:",
    "A poet could not but be gay,",
    "In such a jocund company:",
    "I gazed - and gazed - but little thought",
    "What wealth the show to me had brought:",
  ],
  [
    "For oft, when on my couch I lie",
    "In vacant or in pensive mood,",
    "They flash upon that inward eye",
    "Which is the bliss of solitude;",
    "And then my heart with pleasure fills,",
    "And dances with the daffodils.",
  ],
];

async function main() {
  const pdf = await PDFDocument.create();
  const regular = await pdf.embedFont(StandardFonts.Helvetica);
  const bold = await pdf.embedFont(StandardFonts.HelveticaBold);
  const width = 595, height = 842, margin = 60;
  const page = pdf.addPage([width, height]);
  let y = height - margin;
  page.drawText("I Wandered Lonely as a Cloud", { x: margin, y: y - 20, size: 20, font: bold });
  y -= 34;
  page.drawText("William Wordsworth", { x: margin, y: y - 11, size: 11, font: regular });
  y -= 30;
  for (const stanza of STANZAS) {
    for (const line of stanza) {
      page.drawText(line, { x: margin, y: y - 11, size: 11, font: regular });
      y -= 16;
    }
    y -= 12;
  }
  const bytes = await pdf.save({ useObjectStreams: false });
  fs.writeFileSync(process.argv[2], bytes);
  console.log("wrote", process.argv[2], bytes.length, "bytes,", pdf.getPageCount(), "pages");
}

main().catch((error) => { console.error(error); process.exit(1); });
