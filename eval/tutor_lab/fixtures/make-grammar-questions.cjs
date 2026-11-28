// A bare question set: five grammar questions a student brings to a one-to-one lesson,
// with no answers and no teaching of their own. Built to show the compiler recognising a
// question set (profile: role question_set) and planning it one question at a time: the
// idea that question needs, the learner's attempt, then feedback; no key invented.
const { PDFDocument, StandardFonts } = require("pdf-lib");
const fs = require("node:fs");

const BLOCKS = [
  ["h1", "My Grammar Questions"],
  ["p", "Questions from this week's homework that I could not answer."],
  ["p", "1. Which sentence is correct, and why: \"She has lived here since five years\" or \"She has lived here for five years\"?"],
  ["p", "2. Why do we say \"an hour\" but \"a house\" when both words begin with the letter h?"],
  ["p", "3. What is the right form of the verb in this sentence: \"If I had known about the party, I would (come) to it.\"?"],
  ["p", "4. What is the difference in meaning between \"I have finished my project\" and \"I finished my project yesterday\"?"],
  ["p", "5. Which verb is correct in this sentence, and why: \"Neither of the boys was late\" or \"Neither of the boys were late\"?"],
];

async function main() {
  const pdf = await PDFDocument.create();
  const regular = await pdf.embedFont(StandardFonts.Helvetica);
  const bold = await pdf.embedFont(StandardFonts.HelveticaBold);
  const width = 595, height = 842, margin = 60, maxWidth = width - 2 * margin;
  const page = pdf.addPage([width, height]);
  let y = height - margin;

  function wrap(text, font, size) {
    const words = text.split(" ");
    const lines = [];
    let line = "";
    for (const word of words) {
      const trial = line ? `${line} ${word}` : word;
      if (font.widthOfTextAtSize(trial, size) > maxWidth && line) {
        lines.push(line);
        line = word;
      } else {
        line = trial;
      }
    }
    if (line) lines.push(line);
    return lines;
  }

  for (const [kind, text] of BLOCKS) {
    const font = kind === "p" ? regular : bold;
    const size = kind === "h1" ? 20 : 11;
    const leading = size * 1.45;
    if (kind !== "p") y -= 6;
    for (const line of wrap(text, font, size)) {
      page.drawText(line, { x: margin, y: y - size, size, font });
      y -= leading;
    }
    y -= kind === "p" ? 10 : 4;
  }
  const bytes = await pdf.save({ useObjectStreams: false });
  fs.writeFileSync(process.argv[2], bytes);
  console.log("wrote", process.argv[2], bytes.length, "bytes,", pdf.getPageCount(), "pages");
}

main().catch((error) => { console.error(error); process.exit(1); });
