/**
 * TCY #32 (12 Nov 2026): "Downloadable notes are unorganised and omit important examples."
 * TCY's academic team: "Organise notes by learning objective and include the actual methods,
 * key examples, feedback and practice covered during the session."
 *
 * A part of the sheet is a learning target, headed by its goal: what it teaches (its points
 * and board notes, the method), then its examples (the document's, the tutor's own labelled
 * so, a picture with what to notice, the worked example demonstrated with its model answer and
 * why it works), the learner's answers with the feedback each got (completed, corrected and
 * taught, in plain words), and its practice (each task's picture or passage before its
 * instruction, the feedback the attempt got and the answers its reveal showed). Nothing the
 * reveal held back is printed, and no id is.
 */
import { describe, expect, it } from "vitest";
import { extractText, getDocumentProxy } from "unpdf";

import { buildNotesDocument, type NotesBlock, type NotesTask } from "@/lib/notes/notesModel";
import { renderNotesPdf } from "@/lib/notes/renderNotes";

const DATE = new Date(2026, 10, 12);

const PASSAGE = "Seeds can remain inactive until conditions are suitable for growth.";
const PRACTICE = "The price of a product does not always reflect its total environmental cost.";

const ASK_STRESS = "In accurately, which syllable is strong, and which stay lighter?";
const ASK_MESSAGE = "Which words in that sentence carry the message?";
const ASK_ROUTINE = "Take the passage through the routine: what do you stress?";

const check = (id: string, says: string[]) => ({
  id,
  intent: "Verifies the idea.",
  kind: "apply",
  criteria: says.map((text, index) => ({ id: `${id}.${index + 1}`, says: text, cites: [] })),
  uses: "",
  case: null,
});

const task = (id: string, fields: Record<string, unknown>) => ({
  id,
  kind: "read_aloud",
  role: "practice",
  tryFirst: false,
  heading: "",
  instruction: "Look at the text below and read it aloud.",
  board: "",
  stimulus: { kind: "passage", media: [], text: "", hiddenText: "", options: [] },
  items: [],
  responseMode: "spoken_monologue",
  reveal: "after_attempt",
  key: "",
  modelResponse: "",
  whyItWorks: "",
  ...fields,
});

/** A plan of teaching chunks (`BlueprintV3`) as the compiler writes one on 12 Nov 2026. */
const PLAN = {
  schemaVersion: 3,
  title: "Read Aloud",
  subtitle: "",
  goal: "Read a passage aloud clearly.",
  profile: {
    role: "teaching_notes",
    kind: "exam task guide: Read Aloud",
    approach: "Teach the routine, demonstrate the worked example, then run the practice with feedback.",
  },
  media: [{ id: "M1", kind: "image", assetId: "asset-chart", title: "Image 1" }],
  sections: [
    { heading: "Stress", treatment: "in_depth", targetIds: ["t1"] },
    { heading: "Worked example", treatment: "through_practice", targetIds: ["t2"] },
    { heading: "Practice", treatment: "through_practice", targetIds: ["t3"] },
  ],
  targets: [
    {
      id: "t1",
      capability: "Place stress on the strong syllable and the message words.",
      displayTitle: "Emphasis pattern",
      sourceHeading: "Stress",
      chunks: [
        {
          id: "t1c1",
          points: [
            {
              id: "t1c1p1",
              text: "One syllable in a longer word is strongest.",
              board: [{ id: "t1c1b1", kind: "flow", title: "Routine", steps: ["1. Find the word", "2. Mark the syllable"] }],
            },
          ],
          examples: [
            { id: "t1c1x1", kind: "passage", text: "de-VEL-op, en-VI-ron-ment", media: [], use: "Hear the one strong syllable." },
            { id: "t1c1x2", kind: "illustration", text: "PHO-to-graph, pho-TO-gra-phy", media: [], use: "The strong syllable moves." },
            { id: "t1c1x3", kind: "picture", text: "", media: ["M1"], use: "Notice the tallest bar first." },
          ],
          check: check("t1c1k", ["Names the strong syllable.", "Keeps the other syllables lighter."]),
        },
        {
          id: "t1c2",
          points: [{ id: "t1c2p1", text: "Message words carry the emphasis.", board: [] }],
          examples: [],
          check: check("t1c2k", ["Gives weight to the message words."]),
        },
      ],
      targetCheck: check("t1k", ["Reads with strong syllables and message words."]),
      misconceptions: [{ id: "t1m1", cites: [], wrongIdea: "Every syllable should be equally strong." }],
      documentQuestions: [],
      tasks: [],
    },
    {
      id: "t2",
      capability: "Follow the worked example's reading of the seeds passage.",
      displayTitle: "Worked example: seeds passage",
      sourceHeading: "Worked example",
      chunks: [],
      tasks: [
        task("T1", {
          role: "worked",
          heading: "Worked example",
          board: "Read aloud: prepare 35 s, respond 35 s",
          stimulus: { kind: "image", media: ["M1"], text: PASSAGE, hiddenText: "", options: [] },
          key: PASSAGE,
          modelResponse: "Seeds can remain inactive / until conditions are suitable for growth.",
          whyItWorks: "The pause separates the two ideas without breaking a phrase.",
        }),
      ],
    },
    {
      id: "t3",
      capability: "Read the practice passages aloud with the routine.",
      displayTitle: "Practice",
      sourceHeading: "Practice",
      chunks: [],
      tasks: [
        // Tried: its key is its passage, printed once, as the passage.
        task("T2", { heading: "Practice task 1", board: "Read aloud: prepare 40 s, respond 40 s", stimulus: { kind: "passage", media: [], text: PRACTICE, hiddenText: "", options: [] }, key: PRACTICE }),
        // Tried on one item of two: an after-answers key waits for both.
        task("T3", {
          kind: "fill_blanks",
          heading: "Practice task 2",
          instruction: "Fill each gap.",
          reveal: "after_answers",
          items: [
            { id: "i1", prompt: "The cat ___ on the mat.", key: "sat", accepted: [] },
            { id: "i2", prompt: "Dogs ___ loudly.", key: "bark", accepted: [] },
          ],
        }),
        // Tried, and its key is never shown.
        task("T4", { kind: "select_one", heading: "Practice task 3", instruction: "Choose the best summary.", reveal: "never", key: "B" }),
        // Put up and left untried.
        task("T5", { heading: "Practice task 4", stimulus: { kind: "passage", media: [], text: "Historical maps reveal more than places.", hiddenText: "", options: [] }, key: "x", modelResponse: "Model four." }),
        // A recording heard and repeated: its transcript is the answer once the attempt closes.
        task("T6", { kind: "reproduce", heading: "Practice task 5", instruction: "Repeat the sentence you hear.", stimulus: { kind: "recording", media: [], text: "", hiddenText: "The library opens at nine.", options: [] } }),
        // Never put up: not on the sheet.
        task("T7", { heading: "Practice task 6", key: "never seen" }),
      ],
    },
  ],
};

/** A target's state as `TargetState.to_json` writes it. */
function state(target: string, status: string, delivered: string[], checks: [string, string, string[], string[]][]) {
  return {
    target_id: target,
    status,
    stage: "chunks",
    check_id: "",
    chunk_id: "",
    pending: "",
    delivered,
    remediation: [],
    confirmations: 0,
    flags: [],
    retrievals: [],
    started_at: 0,
    closed_at: -1,
    chunks: [],
    checks: checks.map(([check_id, result, help, misses]) => ({
      check_id,
      question_as_heard: "",
      attempts: 1,
      help,
      result,
      misses,
      asked: 1,
      met: [],
      earlier: [],
    })),
    met: [],
    credits: [],
    decided_by: "",
  };
}

const evidence = (question_id: string, verdicts: string[], met: string[], missing: string[], misconception = "") => ({
  question_id,
  target_id: question_id.slice(0, 2),
  question: "",
  attempts: verdicts.length,
  verdicts,
  met_criteria: met,
  missing_criteria: missing,
  misconception,
  assisted: verdicts.some((v) => v !== "correct"),
  result: "",
  graded: true,
  evidence: "",
});

const asked = (check_id: string, chunk_id: string | null, question: string, result: string) => ({
  check_id,
  target_id: "t1",
  chunk_id,
  question,
  line: "",
  result,
});

const SAID_PARTIAL = "In accurately the first syllable is strong, like AC-cur-ate-ly, I think that is it";
const SAID_WRONG = "I would stress every word the same so nothing is missed.";

/** The lesson as `LessonEngine.snapshot` writes it at its end. */
const SNAPSHOT = {
  schemaVersion: 3,
  targets: {
    policyVersion: "test",
    targets: [
      state("t1", "shown", ["t1c1", "t1c1x1", "t1c1x2", "t1c1x3", "t1c2"], [
        ["t1c1k", "assisted", ["complete"], ["partial"]],
        ["t1c2k", "shown", ["correct"], ["misconception"]],
        ["t1k", "shown", ["correct"], ["blank"]],
      ]),
      state("t2", "taught", [], [["T1", "answered", [], []]]),
      // The lesson never reached the practice part: its tasks ran on "another one".
      state("t3", "unseen", [], []),
    ],
  },
  checksAsked: [
    asked("t1c1k", "t1c1", ASK_STRESS, "assisted"),
    asked("t1c2k", "t1c2", ASK_MESSAGE, "shown"),
    asked("t1k", null, ASK_ROUTINE, "shown"),
  ],
  learningEvidence: {
    policyVersion: "test",
    questions: [
      evidence("t1c1k", ["partial"], ["t1c1k.1"], ["t1c1k.2"]),
      evidence("t1c2k", ["incorrect"], [], ["t1c2k.1"], "t1m1"),
      evidence("t1k", ["incorrect"], [], ["t1k.1"]),
    ],
    required: {},
    assisted: ["t1c1k", "t1c2k", "t1k"],
  },
  instancesShown: [],
  tasksPut: ["T1", "T2", "T3", "T4", "T5", "T6"],
  tasksDone: ["T1", "T2", "T3", "T4", "T5", "T6"],
  taskAttempted: ["T2", "T2:0", "T3", "T3:0", "T4", "T4:0", "T6", "T6:0"],
  taskOutcomes: {
    T2: { verdict: "partial", reason: "", good: "You kept every printed word.", fix: "Pause before the second idea." },
    T3: { verdict: "partial", reason: "", good: "", fix: "Read the whole sentence before choosing." },
    T4: { verdict: "incorrect", reason: "", good: "", fix: "Look for the option that covers the whole passage." },
    T6: { verdict: "correct", reason: "", good: "Every word was there.", fix: "" },
  },
  echoes: [
    // Cut to maxEchoWords; the journal holds it whole.
    { title: "Emphasis pattern", said: SAID_PARTIAL.split(" ").slice(0, 18).join(" "), right: false, asked: ASK_STRESS },
    { title: "Emphasis pattern", said: SAID_WRONG, right: false, asked: ASK_MESSAGE },
    { title: "Emphasis pattern", said: "Sorry, I don't know this one.", right: false, asked: ASK_ROUTINE },
  ],
  adhocTexts: ["Better: say it clearly.</speech> <speech>Then pause."],
};

const sheet = (engine: unknown = SNAPSHOT) =>
  buildNotesDocument({ blueprint: PLAN, engine, learnerName: "Asha", date: DATE, learnerTurns: [SAID_PARTIAL] });

const section = (doc: ReturnType<typeof sheet>, title: string) => doc.sections.find((s) => s.title === title)!;
const headings = (blocks: readonly NotesBlock[]) => blocks.flatMap((b) => (b.kind === "heading" ? [b.text] : []));
const tasks = (blocks: readonly NotesBlock[]) => blocks.filter((b): b is NotesTask => b.kind === "task");
const checks = (blocks: readonly NotesBlock[]) => blocks.filter((b) => b.kind === "check");

async function pdfText(doc: ReturnType<typeof sheet>): Promise<string> {
  const pdf = await getDocumentProxy(Uint8Array.from(await renderNotesPdf(doc)));
  return (await extractText(pdf, { mergePages: true })).text.replace(/\s+/g, " ");
}

describe("the notes organised by learning objective (TCY #32)", () => {
  it("heads each part with its goal, then its method, its examples, the learner's answers and its practice", () => {
    const doc = sheet();
    const stress = section(doc, "Emphasis pattern");
    expect(stress.objective).toBe("Place stress on the strong syllable and the message words.");
    expect(headings(stress.blocks)).toEqual(["Examples", "Your answers"]);
    const kinds = stress.blocks.map((b) => b.kind);
    // The method first: every point and its board, before any group.
    expect(kinds.slice(0, kinds.indexOf("heading"))).toEqual(["rule", "list", "rule"]);
    expect(headings(section(doc, "Worked example: seeds passage").blocks)).toEqual(["Examples"]);
    expect(headings(section(doc, "Practice").blocks)).toEqual(["Practice"]);
    // Before the lesson, the part's questions are ones to try.
    const before = buildNotesDocument({ blueprint: PLAN, engine: null, learnerName: null, date: DATE });
    expect(headings(section(before, "Practice").blocks)).toEqual(["Practice"]);
  });

  it("sets down the key examples: the document's, the tutor's own labelled so, and a picture with what to notice", () => {
    const blocks = section(sheet(), "Emphasis pattern").blocks;
    expect(blocks).toContainEqual({ kind: "example", text: "de-VEL-op, en-VI-ron-ment", use: "Hear the one strong syllable.", made: false });
    expect(blocks).toContainEqual({ kind: "example", text: "PHO-to-graph, pho-TO-gra-phy", use: "The strong syllable moves.", made: true });
    expect(blocks).toContainEqual({ kind: "image", assetId: "asset-chart", title: "Image 1", caption: "Notice the tallest bar first." });
  });

  it("sets down the worked example demonstrated: its picture and passage, then its instruction, model answer and why it works", () => {
    const [worked] = tasks(section(sheet(), "Worked example: seeds passage").blocks);
    expect(worked).toEqual({
      kind: "task",
      worked: true,
      state: "demonstrated",
      heading: "Worked example",
      images: [{ assetId: "asset-chart", title: "Image 1" }],
      passage: PASSAGE,
      lines: [],
      instruction: "Read aloud: prepare 35 s, respond 35 s",
      feedback: null,
      // Its key is its passage, printed once, as the passage.
      answer: [],
      model: "Seeds can remain inactive / until conditions are suitable for growth.",
      why: "The pause separates the two ideas without breaking a phrase.",
    });
  });

  it("gives each answer's feedback in plain words: completed with what was added, corrected with the mistake, taught", () => {
    const [stress, message, routine] = checks(section(sheet(), "Emphasis pattern").blocks);
    // In the right direction: completed. Their words whole, from the journal, and what the tutor added.
    expect(stress).toMatchObject({
      question: ASK_STRESS,
      shows: ["Names the strong syllable.", "Keeps the other syllables lighter."],
      feedback: { kind: "completed", said: SAID_PARTIAL, added: ["Keeps the other syllables lighter."], watch: "" },
    });
    // A wrong idea the plan names: set right, and the wrong idea told.
    expect(message).toMatchObject({
      feedback: { kind: "corrected", said: SAID_WRONG, added: [], watch: "Every syllable should be equally strong." },
    });
    // "I don't know": taught, with nothing of theirs quoted.
    expect(routine).toMatchObject({ feedback: { kind: "taught", said: "", added: [], watch: "" } });
  });

  it("says a check answered right on its own, or right on its own after help the first time", () => {
    const engine = {
      ...SNAPSHOT,
      targets: { policyVersion: "test", targets: [state("t1", "mastered", ["t1c1", "t1c2"], [["t1c1k", "independent", [], []], ["t1c2k", "independent", [], []]])] },
      checksAsked: [asked("t1c1k", "t1c1", ASK_STRESS, "independent"), asked("t1c2k", "t1c2", ASK_MESSAGE, "independent")],
      learningEvidence: { questions: [evidence("t1c1k", ["correct"], ["t1c1k.1", "t1c1k.2"], []), evidence("t1c2k", ["partial", "correct"], ["t1c2k.1"], [])] },
    };
    const [first, second] = checks(section(sheet(engine), "Emphasis pattern").blocks);
    expect(first).toMatchObject({ feedback: { kind: "own" } });
    expect(second).toMatchObject({ feedback: { kind: "later" } });
  });

  it("sets down the practice tried with the feedback its attempt got, and only the answers its reveal showed", () => {
    const practice = section(sheet(), "Practice");
    // The part was never reached, but its tasks ran: it is on the sheet, not left for next time.
    expect(sheet().closing.nextTime).not.toContain("Practice");
    const byHeading = new Map(tasks(practice.blocks).map((t) => [t.heading, t]));
    expect([...byHeading.keys()]).toEqual(["Practice task 1", "Practice task 2", "Practice task 3", "Practice task 4", "Practice task 5"]);
    expect(byHeading.get("Practice task 1")).toMatchObject({
      worked: false,
      state: "tried",
      passage: PRACTICE,
      instruction: "Read aloud: prepare 40 s, respond 40 s",
      feedback: { good: "You kept every printed word.", fix: "Pause before the second idea." },
      answer: [],
    });
    // One item of two answered: an after-answers key waits; the items are printed.
    expect(byHeading.get("Practice task 2")).toMatchObject({
      state: "tried",
      lines: ["1. The cat ___ on the mat.", "2. Dogs ___ loudly."],
      feedback: { good: "", fix: "Read the whole sentence before choosing." },
      answer: [],
    });
    // A key never revealed is never printed.
    expect(byHeading.get("Practice task 3")).toMatchObject({ state: "tried", answer: [], model: "" });
    // Put up and left: nothing of its answers.
    expect(byHeading.get("Practice task 4")).toMatchObject({ state: "left", feedback: null, answer: [], model: "" });
    // A recording repeated: the words they heard, once the attempt closed.
    expect(byHeading.get("Practice task 5")).toMatchObject({ state: "tried", answer: ["The library opens at nine."] });
  });

  it("prints no answer of a task before the lesson, the worked example among its part's examples", () => {
    const before = buildNotesDocument({ blueprint: PLAN, engine: null, learnerName: null, date: DATE });
    // Every task of the plan, the one the lesson would never put up too.
    const all = tasks(before.sections.flatMap((s) => s.blocks));
    expect(all).toHaveLength(7);
    expect(all.every((t) => t.state === "ahead" && !t.answer.length && !t.model && !t.why && !t.feedback)).toBe(true);
    expect(section(before, "Worked example: seeds passage").blocks[0]).toEqual({ kind: "heading", text: "Examples" });
    expect(JSON.stringify(before)).not.toContain("never seen");
  });

  it("prints the tutor's own lines without the turn's markup", () => {
    expect(sheet().ownNotes).toEqual(["Better: say it clearly. Then pause."]);
  });

  it("still gives the sheet when the checkpoint's task records or ledger cannot be read", () => {
    const doc = sheet({ ...SNAPSHOT, taskOutcomes: "garbled", taskAttempted: 7, learningEvidence: [1, 2] });
    // The feedback the check records give, without what the ledger adds.
    const [stress, message] = checks(section(doc, "Emphasis pattern").blocks);
    expect(stress).toMatchObject({ feedback: { kind: "completed", added: [] } });
    expect(message).toMatchObject({ feedback: { kind: "corrected", watch: "" } });
    // The tasks put up are there, none of them read as tried.
    expect(tasks(section(doc, "Practice").blocks).every((t) => t.state === "left" && !t.answer.length)).toBe(true);
  });

  it("renders the sheet in that order, the picture before its instruction, and no id", async () => {
    const text = await pdfText(sheet());
    for (const line of [
      "Goal: Place stress on the strong syllable and the message words.",
      "The tutor's own example:",
      "Notice the tallest bar first.",
      "Your answer: on the right track, and the tutor completed it.",
      `You said: “${SAID_PARTIAL}”`,
      "The tutor added: • Keeps the other syllables lighter.",
      "Your answer: set right by the tutor, and the idea taught again.",
      "The mistake: Every syllable should be equally strong.",
      "Your answer: you were not sure, so the tutor taught it.",
      "Worked example",
      "Model answer:",
      "Why it works: The pause separates the two ideas",
      "Practice task 1",
      "What worked: You kept every printed word.",
      "To fix next: Pause before the second idea.",
      "Not tried in the lesson: try it on your own.",
    ]) expect(text).toContain(line);
    // The method, then its examples, the answers and the practice.
    const order = ["Goal: Place stress", "Examples", "Your answers", "Worked example", "Practice task 1"].map((line) => text.indexOf(line));
    expect(order).toEqual([...order].sort((a, b) => a - b));
    // The worked example's passage before its instruction, the instruction before its model answer.
    const worked = text.indexOf(PASSAGE);
    expect(worked).toBeLessThan(text.indexOf("Task: Read aloud: prepare 35 s"));
    expect(text.indexOf("Task: Read aloud: prepare 35 s")).toBeLessThan(text.indexOf("Model answer:"));
    // A flow whose steps carry their numbers is not numbered again.
    expect(text).toContain("1. Find the word");
    expect(text).not.toContain("1. 1.");
    // No id of the plan's or the checkpoint's.
    expect(text).not.toMatch(/\bt\d+(c\d+)?(k|m)\d*(\.\d+)?\b|\bT\d\b|asset-chart/);
    expect(text).not.toContain("never seen");
  }, 30_000);
});

/**
 * Decided 12 Nov 2026: notes never print a document question's key before that question has
 * been asked in the session, whether downloaded before the first turn or mid-lesson. The
 * question may be listed, with no key or expected answer; a key shows only once asked.
 */
describe("a document question's key on the notes", () => {
  const KEY = "The strong syllable is the second one.";
  const withQuestions = {
    ...PLAN,
    targets: PLAN.targets.map((t) =>
      t.id === "t1"
        ? {
            ...t,
            documentQuestions: [
              { id: "t1q1", blockId: "P9", prompt: "Where is the stress in develop?", chunk: "t1c1", stage: "chunk", key: { expected: KEY, accept: [], criteria: [], cites: [] }, media: [] },
              { id: "t1q2", blockId: "P10", prompt: "Which word carries the message?", chunk: "t1c2", stage: "chunk", key: { expected: "The noun at the end.", accept: [], criteria: [], cites: [] }, media: [] },
            ],
          }
        : t,
    ),
  };

  it("lists a question with no key before the first turn", async () => {
    const doc = buildNotesDocument({ blueprint: withQuestions, engine: null, learnerName: null, date: DATE });
    expect(checks(section(doc, "Emphasis pattern").blocks)).toEqual([
      { kind: "check", question: "Where is the stress in develop?", answer: "" },
      { kind: "check", question: "Which word carries the message?", answer: "" },
    ]);
    const text = await pdfText(doc);
    expect(text).toContain("Where is the stress in develop?");
    expect(text).not.toContain(KEY);
    expect(text).not.toContain("The noun at the end.");
    expect(text).not.toContain("Answer:");
  }, 30_000);

  it("shows a key mid-lesson only for the question asked, never for one still to come", async () => {
    const engine = {
      ...SNAPSHOT,
      targets: { policyVersion: "test", targets: [state("t1", "in_progress", ["t1c1"], [["t1q1", "independent", [], []]])] },
      checksAsked: [{ check_id: "t1q1", target_id: "t1", chunk_id: "t1c1", question: "Where is the stress in develop?", line: "", result: "independent" }],
      learningEvidence: null,
    };
    const doc = buildNotesDocument({ blueprint: withQuestions, engine, learnerName: null, date: DATE });
    expect(checks(section(doc, "Emphasis pattern").blocks)).toEqual([
      { kind: "check", question: "Where is the stress in develop?", answer: KEY, feedback: { kind: "own", said: "", added: [], watch: "" } },
    ]);
    const text = await pdfText(doc);
    expect(text).toContain(`Answer: ${KEY}`);
    expect(text).not.toContain("The noun at the end.");
  }, 30_000);
});
