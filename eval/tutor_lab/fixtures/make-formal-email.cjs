// A longer lesson PDF on a topic outside PTE/IELTS (eleven sections), built to exercise the
// compiler and the placement check: some sections carry the document's own example, some
// none; some ask the learner questions or set a task, some ask nothing; a summary box only
// restates. Run: node make-formal-email.cjs formal-email.pdf
const { PDFDocument, StandardFonts } = require("pdf-lib");
const fs = require("node:fs");

const BLOCKS = [
  ["h1", "Writing a Formal Email in English"],
  ["p", "A guide for people who write to managers, clients and offices they do not know."],
  ["h2", "1. What makes an email formal"],
  ["p", "A formal email is one the reader could forward to their manager without you feeling embarrassed. It has four parts in a fixed order: a subject line, a greeting, a body and a sign-off. Formal does not mean long. Most formal emails are under one hundred and fifty words. Formal means every sentence is complete, nothing is in capital letters, and there are no emojis, no slang and no text abbreviations such as u or pls."],
  ["h2", "2. The subject line"],
  ["p", "The subject line says what the email is about in five to eight words. It names the thing, not the feeling. A good subject line lets the reader find the email again a month later. Start with the topic and add a date or a number when there is one."],
  ["p", "Example: \"Invoice 4471 for March: payment query\" is a good subject line. \"Hi\" and \"Urgent!!!\" are not, because they tell the reader nothing about the content."],
  ["h2", "3. The greeting"],
  ["p", "The greeting is the first line, and it always ends with a comma. Use Dear plus the person's title and surname when you know it: \"Dear Ms Sharma,\". Use Dear plus the first name only when the person has signed their own email to you with their first name. When you do not know the name, write \"Dear Hiring Team,\" or \"Dear Sir or Madam,\". Never write Hey, Hiya or Dear Sir alone, because half of all readers are not a sir."],
  ["p", "Which greeting would you use for a person whose name you do not know?"],
  ["h2", "4. The opening line"],
  ["p", "The opening line comes right after the greeting and says who you are or why you are writing, in one sentence. If the reader knows you, skip who you are and go straight to why. A thank you works well as an opening line when the reader did something for you. Never open with I hope this email finds you well, because it says nothing and every reader has seen it a thousand times."],
  ["p", "Example: \"I am writing to ask about the delivery date for order 2231.\" Or: \"Thank you for sending the contract so quickly.\""],
  ["h2", "5. Saying why you are writing"],
  ["p", "After the opening line, give the reader the one thing you need from them. Put it in its own short paragraph so it cannot be missed. One email, one request. If you have two requests, write two emails or number them clearly."],
  ["p", "Example: \"Could you confirm whether the meeting is still on Thursday at ten?\" is one clear request. \"Let me know about the meeting and also the budget and the room\" is three requests hiding in one sentence, and the reader will answer only the last one."],
  ["h2", "6. Asking politely"],
  ["p", "In a formal email, could you and would you be able to are the normal ways to ask. Can you is fine for a colleague you know. Please on its own does not make an order polite: \"Please send the file\" is still an order. Add a reason when the request is large, because a reason makes it easier to say yes."],
  ["p", "Which of these two would you write to a client: \"Send the signed form by Friday.\" or \"Could you send the signed form by Friday, so that we can start on Monday?\""],
  ["h2", "7. Giving bad news gently"],
  ["p", "Bad news goes in the middle of the email, never in the subject line and never in the first sentence. Say what is true in one plain sentence, then say what you can offer instead. Do not apologise three times; once is enough and more sounds weak."],
  ["p", "Example: \"Unfortunately we cannot deliver on the fifteenth. We can deliver on the eighteenth, or send half the order on the fifteenth if that helps.\""],
  ["h2", "8. The closing line"],
  ["p", "The closing line tells the reader what happens next. It names the next step and, when there is one, the date. It is the last full sentence before the sign-off. A closing line that only says Thanks in advance puts pressure on the reader; a closing line that names the next step helps them."],
  ["h2", "9. The sign-off"],
  ["p", "The sign-off is two lines: a closing phrase with a comma, then your name on the next line. Yours sincerely is for a named person. Yours faithfully is for Dear Sir or Madam. Kind regards and Best regards work for almost everyone. Under your name, add your job title and company the first time you write to someone."],
  ["h2", "10. Five common mistakes"],
  ["p", "Mistake one is writing the whole email in one block. Use one short paragraph for each idea. Mistake two is capital letters for emphasis, which reads as shouting. Mistake three is the missing comma after the greeting. Mistake four is a sign-off that does not match the greeting, such as Dear Sir or Madam with Yours sincerely. Mistake five is sending without reading it once aloud; reading aloud catches the sentence that is missing a word."],
  ["p", "Example of mistake two: \"I NEED THE REPORT TODAY\" reads as shouting. \"I need the report today, because the client meeting is at four.\" reads as a reason."],
  ["h2", "11. Practice"],
  ["p", "Here is an email with four mistakes. Subject: hi. hey Priya I hope this email finds you well. send me the slides. thx, Rohan"],
  ["p", "Now read the corrected email aloud once. Which mistake did you fix first? Where would you add a reason?"],
  ["h2", "Remember"],
  ["p", "Four parts in a fixed order. The subject names the thing. The greeting ends with a comma. One email, one request. The closing line names the next step. The sign-off matches the greeting."],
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
