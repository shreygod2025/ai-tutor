// A two-page lesson PDF on a topic outside PTE/IELTS, built to exercise the compiler:
// some sections carry the document's own example, some none; some ask the learner
// questions or set a task, some ask nothing; one summary box only restates.
const { PDFDocument, StandardFonts } = require("pdf-lib");
const fs = require("node:fs");

const BLOCKS = [
  ["h1", "Polite Requests in English"],
  ["p", "How to ask for things at work, in a shop and with friends without sounding rude."],
  ["h2", "1. What a polite request is"],
  ["p", "A request asks someone to do something for you. A polite request shows that you know the other person is free to say no. In English, politeness comes mostly from the words at the start of the sentence, not from the volume or the smile."],
  ["p", "Example: \"Can you send me the file?\" is a request. \"Send me the file.\" is an order. Both ask for the same file; only the start of the sentence changes."],
  ["h2", "2. Three levels of politeness"],
  ["p", "English has three common levels. Level one uses can: \"Can you help me?\" It is friendly and direct, right for friends and close colleagues. Level two uses could: \"Could you help me?\" It is a little softer, right for most people at work. Level three uses would you mind plus the ing form: \"Would you mind helping me?\" It is the softest, right for a manager, a customer or a stranger."],
  ["p", "The higher the level, the longer the sentence. Longer is not better everywhere. Using level three with a close friend sounds cold, as if you were angry with them."],
  ["h2", "3. Softening words"],
  ["p", "Two small words make any request gentler. Just makes the task sound small: \"Could you just check this?\" Possibly makes the answer no easier to give: \"Could you possibly stay ten minutes longer?\" Use one softener in a sentence, never both. A request with too many soft words sounds unsure, and an unsure request is easy to refuse."],
  ["h2", "4. Common mistakes"],
  ["p", "Mistake one is adding please to an order and calling it polite: \"Please send me the file.\" is still an order with please on it. Mistake two is the ing form after would you mind: \"Would you mind to help me?\" is wrong; \"Would you mind helping me?\" is right. Mistake three is answering would you mind with yes when you agree. Yes means you do mind. The answer that agrees is \"Not at all.\""],
  ["p", "Which of these two would you say to your manager: \"Can you check my report?\" or \"Could you check my report when you have a moment?\""],
  ["h2", "5. Practice"],
  ["p", "Read these three requests. Request A: \"Give me the keys.\" Request B: \"Could you pass me the keys?\" Request C: \"Would you mind passing me the keys?\""],
  ["p", "Now say each request aloud once. Which request sounds too direct for a stranger? Where would you add just?"],
  ["h2", "Remember"],
  ["p", "Politeness lives at the start of the sentence. Can is friendly, could is softer, would you mind is softest. One softener is enough. Yes to would you mind means no."],
];

async function main() {
  const pdf = await PDFDocument.create();
  const regular = await pdf.embedFont(StandardFonts.Helvetica);
  const bold = await pdf.embedFont(StandardFonts.HelveticaBold);
  const width = 595, height = 842, margin = 60, maxWidth = width - 2 * margin;
  let page = pdf.addPage([width, height]);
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
    const size = kind === "h1" ? 20 : kind === "h2" ? 14 : 11;
    const leading = size * 1.45;
    const lines = wrap(text, font, size);
    const needed = lines.length * leading + (kind === "p" ? 10 : 6);
    if (y - needed < margin) {
      page = pdf.addPage([width, height]);
      y = height - margin;
    }
    if (kind !== "p") y -= 6;
    for (const line of lines) {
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
