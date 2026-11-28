// A longer grammar lesson PDF (ten sections) built to exercise the placement check and the
// compiler's example planning: some sections carry the document's own examples, some
// none; some ask the learner a question or set a task, some ask nothing; the summary only
// restates. Run: node make-conditionals.cjs conditionals.pdf
const { PDFDocument, StandardFonts } = require("pdf-lib");
const fs = require("node:fs");

const BLOCKS = [
  ["h1", "Conditionals in English: If, Unless and What Might Have Been"],
  ["p", "A guide for learners who want to talk about possibilities, habits, dreams and regrets without mixing up their tenses."],
  ["h2", "1. What a conditional sentence is"],
  ["p", "A conditional sentence has two halves. One half names a condition and usually starts with if. The other half names the result. The two halves can come in either order. When the if-half comes first, a comma separates the halves; when the result comes first, there is no comma. Everything else about conditionals is about which tenses go in the two halves, and that is decided by one question: how real is the condition?"],
  ["h2", "2. The zero conditional: things that are always true"],
  ["p", "The zero conditional is for facts, habits and rules: things that are true every time the condition is met. Both halves use the present simple. If here means whenever, and you can swap the two words without changing the meaning."],
  ["p", "Example: \"If you heat ice, it melts.\" \"If I drink coffee after dinner, I do not sleep.\" \"Whenever the bell rings, the class ends.\""],
  ["p", "Which of these is a zero conditional: \"If it rains, the match is cancelled\" or \"If it rains, I will take a taxi\"?"],
  ["h2", "3. The first conditional: a real possibility"],
  ["p", "The first conditional is for a real possibility in the future. The if-half uses the present simple and the result uses will plus the base verb. The condition may or may not happen, but the speaker treats it as a live chance. Learners most often get this one wrong by putting will in both halves. The if-half never takes will."],
  ["p", "Example: \"If it rains tomorrow, I will take the bus.\" \"If you finish early, we will go for a walk.\" Wrong: \"If it will rain tomorrow, I will take the bus.\""],
  ["h2", "4. The second conditional: imagining something unreal now"],
  ["p", "The second conditional is for a situation that is unreal, unlikely or imagined in the present or future. The if-half uses the past simple and the result uses would plus the base verb. The past tense here does not mean past time; it marks distance from reality. With the verb be, formal English prefers were for every person: if I were, if she were."],
  ["h2", "5. The third conditional: what did not happen"],
  ["p", "The third conditional looks back at the past and imagines it differently. It is the tense of regret and of relief. The if-half uses the past perfect, had plus the past participle, and the result uses would have plus the past participle. The condition did not happen, so the result did not happen either."],
  ["p", "Example: \"If I had set an alarm, I would have caught the train.\" The speaker did not set an alarm and did not catch the train. \"If she had not called, we would have missed the meeting.\" She did call, so they did not miss it."],
  ["p", "Think of one thing you would have done differently last week. Say it as a third conditional."],
  ["h2", "6. Mixed conditionals: a past cause with a present result"],
  ["p", "A mixed conditional joins a past condition to a present result, or a present condition to a past result. The common one is past to present: if-half in the past perfect, result with would plus the base verb. It says that something that did or did not happen in the past is still shaping the present."],
  ["h2", "7. Unless, as long as and provided that"],
  ["p", "Unless means if not, never plain if. \"Unless you study, you will fail\" means \"If you do not study, you will fail\". Because unless already carries the not, the verb after it stays positive. As long as and provided that mean only if; they set a condition that must be met. All three work with the first conditional and the zero conditional, and they are rare with the third."],
  ["h2", "8. Punctuation and word order"],
  ["p", "When the if-half comes first, write a comma between the halves. When the result comes first, write no comma. The halves never share a will or a would: each half has its own verb group. In speech the if-half is usually said slightly higher and faster than the result, and the comma is a short pause."],
  ["h2", "9. Four mistakes to stop making"],
  ["p", "Mistake one is will in the if-half of a first conditional. Mistake two is would in the if-half of a second conditional. Mistake three is mixing had and would have inside the same half. Mistake four is unless followed by a negative verb, which turns the meaning inside out."],
  ["p", "Example of mistake two: \"If I would have more time, I would learn the guitar\" is wrong. \"If I had more time, I would learn the guitar\" is right."],
  ["h2", "10. Practice"],
  ["p", "Here are three sentences with one mistake each. \"If I will see him, I will tell him.\" \"If I would be you, I would accept.\" \"Unless you do not hurry, we will be late.\""],
  ["p", "Say each sentence correctly. Then say which conditional each one is and why."],
  ["h2", "Remember"],
  ["p", "Zero: present and present, always true. First: present and will, a real chance. Second: past and would, unreal now. Third: had and would have, the past imagined differently. Unless means if not. A comma only when the if-half comes first."],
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
