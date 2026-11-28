// A prepositions-of-time handout built to exercise placement, example planning and
// fidelity: sections with the document's own examples and no question, a question and no
// example, a list of mistakes with neither, a gap-fill exercise, a read-aloud passage and a
// summary box that only restates. Headings are sentence case with a colon, the way a
// teacher's own handout is written. Run: node make-prepositions.cjs prepositions.pdf
const { PDFDocument, StandardFonts } = require("pdf-lib");
const fs = require("node:fs");

const BLOCKS = [
  ["h1", "Prepositions of Time: At, On, In"],
  ["p", "A short guide for spoken and written English, with practice"],
  ["h2", "Why these small words matter"],
  ["p", "Prepositions of time tell your listener when something happens. English uses three small words for most of this work: at, on and in. Each one covers a different size of time. At is for a point, on is for a day, and in is for a longer period. Learners often mix them up because their first language may use one word for all three, or none at all."],
  ["p", "The good news is that the choice is nearly always about the size of the time you are naming. Once you can see whether you are talking about a clock time, a day, or a month or longer, the right word follows."],
  ["h2", "At: a point in time"],
  ["p", "Use at for a precise point: a clock time, a moment in the day, or a short fixed occasion. The time is a single point on the clock, so we point at it with at."],
  ["p", "Examples: at 7 o'clock, at half past nine, at noon, at midnight, at lunchtime, at the weekend, at Christmas."],
  ["p", "Notice that at night is an exception that simply has to be learned. We say in the morning and in the evening, but at night."],
  ["h2", "On: days and dates"],
  ["p", "Use on for a particular day or date. A day is bigger than a clock time but smaller than a month, and English treats it as a surface you stand on."],
  ["p", "Examples: on Monday, on Friday morning, on 5 March, on my birthday, on New Year's Day."],
  ["p", "Which one would you say: I was born on March the fifth, or I was born in March the fifth? Think about why the full date takes on even though the month alone takes in."],
  ["h2", "In: months, years and longer periods"],
  ["p", "Use in for a stretch of time that has room inside it: a month, a season, a year, a decade, a century, or a part of the day such as the morning or the afternoon. The event sits somewhere inside that stretch."],
  ["p", "In also answers how long from now: in ten minutes means ten minutes from the present moment, not during ten minutes."],
  ["p", "If someone asks when you started your current job, would you answer in 2019 or at 2019, and why?"],
  ["h2", "Three mistakes to watch for"],
  ["p", "Saying in Monday instead of on Monday. A day takes on."],
  ["p", "Saying at the morning instead of in the morning. A part of the day takes in, except night."],
  ["p", "Adding a preposition where English uses none: we say see you next week, not see you in next week, and every day, not in every day."],
  ["h2", "For and since"],
  ["p", "Two more words answer how long. For goes with a length of time, since goes with the starting point. For tells you the size of the period; since tells you where it began."],
  ["p", "Examples: I have lived here for six years. I have lived here since 2019. She has been waiting for twenty minutes. She has been waiting since nine o'clock."],
  ["p", "A quick test: if the words after the preposition name an amount of time, use for. If they name a moment, use since."],
  ["h2", "Exercise: fill in the gap"],
  ["p", "Choose at, on, in, for or since for each sentence. Say the whole sentence aloud."],
  ["p", "1. The meeting starts ___ nine o'clock."],
  ["p", "2. We usually visit my grandparents ___ Sunday."],
  ["p", "3. My sister was born ___ 2004."],
  ["p", "4. I will call you back ___ the afternoon."],
  ["p", "5. They have known each other ___ ten years."],
  ["p", "6. He has been in Delhi ___ last Tuesday."],
  ["h2", "Your turn: read it aloud"],
  ["p", "Now read this short paragraph aloud once, slowly, and listen to each preposition as you say it:"],
  ["p", "My train leaves at six in the morning on Saturday. I have been planning this trip since January, and I will be away for two weeks. We arrive in Goa on the fourteenth and come home at the end of the month."],
  ["h2", "Remember"],
  ["p", "Remember: at for a point in time, on for a day or date, in for a month, a year or a part of the day. For is a length of time; since is a starting point. At night is the exception to learn by heart."],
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
