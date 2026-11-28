/**
 * The notes of a plan of teaching chunks (`BlueprintV3`, what the worker teaches): each
 * chunk as it was taught, its board and its instances (pictures included), the checks the
 * tutor wrote live as the learner heard them with what a good answer shows, and the
 * document's own questions with the document's keys. Read from the worker's own plan
 * fixtures, so the sheet and the plan can never drift apart.
 */
import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";
import { extractText, getDocumentProxy } from "unpdf";

import { buildNotesDocument, type NotesBlock } from "@/lib/notes/notesModel";
import { renderNotesPdf } from "@/lib/notes/renderNotes";
import { repoPath } from "@/lib/repoRoot";

const DATE = new Date(2026, 10, 4);

interface Plan {
  targets: {
    id: string;
    displayTitle: string;
    capability: string;
    chunks: {
      id: string;
      points: { text: string; board: unknown[] }[];
      examples: { id: string; kind: string; text: string; use: string }[];
      check: Check | null;
    }[];
    targetCheck: Check | null;
    documentQuestions: unknown[];
  }[];
}

/** A check intent, with the practice case it is worked on. */
interface Check {
  id: string;
  criteria: { says: string }[];
  case: { id: string; kind: string; text: string; media: string[] } | null;
}

function fixture(name: string): Plan {
  return JSON.parse(
    readFileSync(repoPath(`workers/agent/tests/fixtures/plans/${name}`), "utf8"),
  ) as Plan;
}

const DESCRIBE = fixture("describe-image.v3.json");
const READ_ALOUD = fixture("read-aloud.v3.json");

const target = (plan: Plan, id: string) => plan.targets.find((t) => t.id === id)!;
const chunk = (plan: Plan, id: string) =>
  plan.targets.flatMap((t) => t.chunks).find((c) => c.id === id)!;
const says = (check: { criteria: { says: string }[] } | null) => check!.criteria.map((c) => c.says);
const rules = (blocks: readonly NotesBlock[]) =>
  blocks.flatMap((b) => (b.kind === "rule" ? [b.text] : []));
const allBlocks = (doc: ReturnType<typeof buildNotesDocument>) =>
  doc.sections.flatMap((s) => s.blocks);

/** A target's state as `TargetState.to_json` writes it. */
function state(
  targetId: string,
  status: string,
  delivered: string[],
  chunks: [string, string][],
  checks: [string, string][],
) {
  return {
    target_id: targetId,
    status,
    stage: "chunks",
    check_id: null,
    chunk_id: null,
    pending: "",
    delivered,
    remediation: [],
    confirmations: 0,
    flags: [],
    retrievals: [],
    started_at: 0,
    closed_at: null,
    chunks: chunks.map(([id, chunkStatus]) => ({
      chunk_id: id,
      status: chunkStatus,
      met: [],
      credits: [],
      attempts: 0,
      rung: 0,
      result: "unassessed",
    })),
    checks: checks.map(([id, result]) => ({
      check_id: id,
      question_as_heard: "",
      attempts: 1,
      help: [],
      result,
      misses: [],
      asked: 1,
    })),
    met: [],
    credits: [],
    decided_by: "",
  };
}

/**
 * The Describe Image lesson part-way through, as `LessonEngine.snapshot` writes it: t1
 * taught and its checks right unaided; t2 begun; t3's first chunk passed over (the learner
 * showed it), its second taught with its case, and its check right on a fresh asking; t4
 * and the worked example not reached.
 */
const SNAPSHOT = {
  schemaVersion: 3,
  targets: {
    policyVersion: "test",
    targets: [
      state(
        "t1",
        "mastered",
        ["t1c1", "t1c2", "t1c2kc", "t1kc"],
        [
          ["t1c1", "taught"],
          ["t1c2", "passed"],
        ],
        [
          ["t1c2k", "independent"],
          ["t1k", "independent"],
        ],
      ),
      state("t2", "in_progress", ["t2c1"], [["t2c1", "taught"]], []),
      state(
        "t3",
        "assisted",
        ["t3c2", "t3c2x1"],
        [
          ["t3c1", "credited"],
          ["t3c2", "assisted"],
        ],
        [
          ["t3c2k", "assisted"],
          ["t3k", "unassessed"],
        ],
      ),
    ],
  },
  checksAsked: [
    {
      check_id: "t1c2k",
      target_id: "t1",
      chunk_id: "t1c2",
      question: "You said you look for the highs and lows: which bar would you lead with?",
      result: "independent",
    },
    {
      check_id: "t1k",
      target_id: "t1",
      chunk_id: null,
      question: "So what does this task ask of you?",
      result: "independent",
    },
    {
      check_id: "t3c2k",
      target_id: "t3",
      chunk_id: "t3c2",
      question: "Is 2010 a single year or a period?",
      result: "assisted",
    },
    {
      check_id: "t3c2k",
      target_id: "t3",
      chunk_id: "t3c2",
      question: "And 2007 to 2015?",
      result: "assisted",
    },
    {
      check_id: "t3k",
      target_id: "t3",
      chunk_id: null,
      question: "What would you say first about a visual of your own?",
      result: "unassessed",
    },
  ],
  credits: [
    { criterion_id: "t3c1k.1", quote: "the title and the type", turn_id: 3, kind: "shown" },
  ],
  instancesShown: ["t1c2kc", "t1kc"],
  tasksDone: [],
  echoes: [
    {
      title: "Understanding the task",
      said: "The hotel bars are the tallest everywhere.",
      right: true,
      used: false,
      asked: "You said you look for the highs and lows: which bar would you lead with?",
    },
  ],
  adhocTexts: [],
};

describe("the notes of a plan of teaching chunks", () => {
  it("is the whole plan before the lesson begins: every chunk's points, board and instances, the picture included", () => {
    const doc = buildNotesDocument({
      blueprint: DESCRIBE,
      engine: null,
      learnerName: "Asha",
      date: DATE,
    });
    expect(doc.title).toBe("Describe Image");
    const points = DESCRIBE.targets.flatMap((t) =>
      t.chunks.flatMap((c) => c.points.map((p) => p.text)),
    );
    // The worked example teaches no chunk: its part's goal says what it is for, and no rule
    // repeats it.
    expect(rules(allBlocks(doc))).toEqual(points);
    expect(doc.sections.at(-1)!.objective).toBe(target(DESCRIBE, "t10").capability);
    // The bar chart is the case t1c2k is worked on, among the part's questions after its
    // teaching; the target check is worked on the learner's own words, so no case of its own
    // is set down.
    const [first] = doc.sections;
    const questions = first.blocks.findIndex((b) => b.kind === "heading" && b.text === "Questions to try");
    expect(first.blocks.slice(questions)).toContainEqual({ kind: "image", assetId: "lab-M1", title: "" });
    expect(target(DESCRIBE, "t1").targetCheck!.case).toBeNull();
    expect(first.blocks.filter((b) => b.kind === "case")).toEqual([]);
    // A case the document gives is quoted as the document's, not the tutor's own.
    const caseExample = chunk(DESCRIBE, "t3c2").examples[0];
    expect(allBlocks(doc)).toContainEqual({
      kind: "example",
      text: caseExample.text,
      use: caseExample.use,
      made: false,
    });
    // A check the tutor writes live does not exist before it is asked.
    expect(allBlocks(doc).filter((b) => b.kind === "check" && b.shows)).toEqual([]);
    // The worked example is among its part's examples, its picture before its instruction,
    // and nothing of its answer before the lesson shows it.
    expect(doc.sections.at(-1)!.title).toBe("Worked example: bar chart");
    expect(doc.sections.at(-1)!.blocks).toEqual([
      { kind: "heading", text: "Examples" },
      {
        kind: "task",
        worked: true,
        state: "ahead",
        heading: "Worked example",
        images: [{ assetId: "lab-M1", title: "" }],
        passage: "",
        lines: [],
        instruction: "Describe the graph: prepare 25 s, speak 40 s",
        feedback: null,
        answer: [],
        model: "",
        why: "",
      },
    ]);
    expect(doc.closing).toEqual({ saidWell: [], practise: [], nextTime: [] });
  });

  it("lists a diagram's labelled parts under its title, in the order the board draws them", () => {
    const figure = {
      id: "t1c1b9",
      kind: "diagram",
      title: "Forces on the box",
      shapes: [
        { id: "box", shape: "rect", x: 50, y: 30, w: 22, h: 14, label: "box" },
        { id: "t", shape: "triangle", points: [[20, 50], [40, 50], [20, 35]], corners: ["A", "B", "C"] },
      ],
      connectors: [{ from: "box", direction: "down", label: "weight W" }, { from: "box", to: "t" }],
      labels: [{ x: 50, y: 5, text: "at rest" }],
      axes: null,
    };
    const plan = structuredClone(DESCRIBE);
    const first = plan.targets[0].chunks[0].points[0];
    first.board = [...first.board, figure];
    const doc = buildNotesDocument({ blueprint: plan, engine: null, learnerName: null, date: DATE });
    expect(allBlocks(doc)).toContainEqual({
      kind: "list",
      title: "Forces on the box",
      items: ["box", "A B C", "weight W", "at rest"],
      flow: false,
      marks: [{ kind: "highlight", text: "Forces on the box" }],
    });
  });

  it("holds what this learner was taught, the instances put up, and the checks as they heard them with what a good answer shows", () => {
    const doc = buildNotesDocument({
      blueprint: DESCRIBE,
      engine: SNAPSHOT,
      learnerName: null,
      date: DATE,
    });
    const t1 = doc.sections[0];
    expect(t1.outcome).toBe("Mastered on your own.");
    expect(rules(t1.blocks)).toEqual(
      [...chunk(DESCRIBE, "t1c1").points, ...chunk(DESCRIBE, "t1c2").points].map((p) => p.text),
    );
    const kinds = t1.blocks.map((b) => b.kind);
    // Each point's board; then, under their heading, the chart the chunk's check was worked
    // on and the check, then the target check, worked on the learner's own words.
    expect(kinds).toEqual([
      "rule",
      "list",
      "rule",
      "list",
      "rule",
      "list",
      "heading",
      "image",
      "check",
      "check",
    ]);
    expect(t1.blocks[6]).toEqual({ kind: "heading", text: "Your answers" });
    // Each right on its own: the feedback the answer got.
    const own = { kind: "own", said: "", added: [], watch: "" };
    expect(t1.blocks.at(-2)).toEqual({
      kind: "check",
      question: "You said you look for the highs and lows: which bar would you lead with?",
      answer: "",
      shows: says(chunk(DESCRIBE, "t1c2").check),
      feedback: own,
    });
    expect(t1.blocks.at(-1)).toEqual({
      kind: "check",
      question: "So what does this task ask of you?",
      answer: "",
      shows: says(target(DESCRIBE, "t1").targetCheck),
      feedback: own,
    });

    // t2 begun: only its first chunk.
    const t2 = doc.sections.find((s) => s.title === "How marks are awarded")!;
    expect(rules(t2.blocks)).toEqual(chunk(DESCRIBE, "t2c1").points.map((p) => p.text));
    expect(t2.outcome).toBe("Begun, not finished.");

    // t3: the chunk they showed is set down by its points alone; the taught one with its
    // board, its case and its check as first asked, on that case (asked again, "And 2007
    // to 2015?" is not what the case above answers alone); the check still open is not there.
    const t3 = doc.sections.find((s) => s.title.startsWith("Step 1"))!;
    expect(rules(t3.blocks)).toEqual(
      [...chunk(DESCRIBE, "t3c1").points, ...chunk(DESCRIBE, "t3c2").points].map((p) => p.text),
    );
    expect(t3.blocks.map((b) => b.kind)).toEqual([
      "rule",
      "rule",
      "rule",
      "rule",
      "table",
      "heading",
      "example",
      "heading",
      "check",
    ]);
    // Answered with help: completed, with nothing of theirs to quote (no answer of theirs kept).
    expect(t3.blocks.at(-1)).toEqual({
      kind: "check",
      question: "Is 2010 a single year or a period?",
      answer: "",
      shows: says(chunk(DESCRIBE, "t3c2").check),
      feedback: { kind: "completed", said: "", added: [], watch: "" },
    });
    expect(t3.outcome).toBe("Mastered with help.");

    expect(doc.closing.practise).toEqual([target(DESCRIBE, "t3").displayTitle]);
    expect(doc.closing.nextTime).toEqual([
      target(DESCRIBE, "t4").displayTitle,
      target(DESCRIBE, "t10").displayTitle,
    ]);
    expect(doc.closing.saidWell).toEqual([
      {
        said: "The hotel bars are the tallest everywhere.",
        asked: "You said you look for the highs and lows: which bar would you lead with?",
      },
    ]);
  });

  it("asks the document's own questions in their place, with the document's keys once asked", () => {
    const withQuestions = {
      ...DESCRIBE,
      targets: DESCRIBE.targets.map((t) =>
        t.id === "t4"
          ? {
              ...t,
              documentQuestions: [
                {
                  id: "t4q1",
                  blockId: "P30",
                  prompt: "Which feature stands out most?",
                  chunk: "t4c1",
                  stage: "chunk",
                  key: { expected: "The hotel bars", accept: [], criteria: [], cites: ["P30"] },
                  media: ["M1"],
                },
                {
                  id: "t4q2",
                  blockId: "P31",
                  prompt: "Name two key points.",
                  chunk: "",
                  stage: "practice",
                  key: {
                    expected: "Hotels lead; camping is lowest",
                    accept: [],
                    criteria: [],
                    cites: ["P31"],
                  },
                  media: [],
                },
                {
                  id: "t4q3",
                  blockId: "P32",
                  prompt: "What do you notice first?",
                  chunk: "",
                  stage: "practice",
                  key: null,
                  media: [],
                },
              ],
            }
          : t,
      ),
    };
    const before = buildNotesDocument({
      blueprint: withQuestions,
      engine: null,
      learnerName: null,
      date: DATE,
    });
    const t4 = before.sections.find((s) => s.title.startsWith("Step 2"))!;
    const checks = t4.blocks.filter((b) => b.kind === "check");
    // A question with no key in the document is asked ungraded, and has no answer to set down;
    // the others are listed with no key before the lesson asks them.
    expect(checks).toEqual([
      { kind: "check", question: "Which feature stands out most?", answer: "" },
      { kind: "check", question: "Name two key points.", answer: "" },
    ]);
    // The questions come after the part's teaching, under their heading: the chunk's
    // question first, then the practice one; the question's picture goes up with it.
    const lastRule = t4.blocks.findLastIndex((b) => b.kind === "rule");
    const heading = t4.blocks.findIndex((b) => b.kind === "heading" && b.text === "Questions to try");
    expect(heading).toBeGreaterThan(lastRule);
    expect(t4.blocks.indexOf(checks[0])).toBeGreaterThan(heading);
    expect(t4.blocks.indexOf(checks[1])).toBeGreaterThan(t4.blocks.indexOf(checks[0]));
    expect(t4.blocks[t4.blocks.indexOf(checks[0]) - 1]).toEqual({
      kind: "image",
      assetId: "lab-M1",
      title: "",
    });

    const engine = {
      ...SNAPSHOT,
      targets: {
        policyVersion: "test",
        targets: [
          state("t4", "in_progress", ["t4c1"], [["t4c1", "taught"]], [["t4q1", "independent"]]),
        ],
      },
      checksAsked: [
        {
          check_id: "t4q1",
          target_id: "t4",
          chunk_id: "t4c1",
          question: "Which feature stands out most?",
          // The document's own question keeps its words on the sheet, whatever its line.
          line: "Which feature stands out?",
          result: "independent",
        },
      ],
    };
    const during = buildNotesDocument({
      blueprint: withQuestions,
      engine,
      learnerName: null,
      date: DATE,
    });
    const asked = during.sections.flatMap((s) => s.blocks).filter((b) => b.kind === "check");
    expect(asked).toEqual([
      {
        kind: "check",
        question: "Which feature stands out most?",
        answer: "The hotel bars",
        feedback: { kind: "own", said: "", added: [], watch: "" },
      },
    ]);
  });

  it("sets down nothing a stored plan made for the lesson, nor a check worked on it", () => {
    // A plan compiled before the compiler stopped making cases and examples: its made
    // example and made case are absent, and so is t3c2k, worked on t3c1k's made case.
    const stored = fixture("read-aloud.v3.json");
    const t3 = target(stored, "t3");
    t3.chunks[0].check!.case!.kind = "made";
    const made = "A reader trips on one word and finishes the phrase.";
    t3.chunks[1].examples = [{ ...t3.chunks[1].examples[0], id: "t3c2x1", kind: "made", text: made, use: "" }];
    const asked = {
      ...SNAPSHOT,
      targets: {
        policyVersion: "test",
        targets: [
          state(
            "t3",
            "in_progress",
            ["t3c1", "t3c1kc", "t3c2", "t3c2x1"],
            [
              ["t3c1", "taught"],
              ["t3c2", "taught"],
            ],
            [["t3c2k", "independent"]],
          ),
        ],
      },
      checksAsked: [
        {
          check_id: "t3c2k",
          target_id: "t3",
          chunk_id: "t3c2",
          question: "What should the broken reader do?",
          result: "independent",
        },
      ],
    };
    for (const engine of [null, asked]) {
      const blocks = allBlocks(buildNotesDocument({ blueprint: stored, engine, learnerName: null, date: DATE }));
      expect(blocks.some((b) => (b.kind === "example" || b.kind === "case") && b.text === made)).toBe(false);
      expect(blocks.some((b) => b.kind === "case" && b.text === t3.chunks[0].check!.case!.text)).toBe(false);
      expect(blocks.some((b) => b.kind === "check" && b.question === "What should the broken reader do?")).toBe(false);
    }
  });

  it("sets down the document's own cases and examples, none of them made for the lesson", () => {
    const doc = buildNotesDocument({
      blueprint: READ_ALOUD,
      engine: null,
      learnerName: null,
      date: DATE,
    });
    const shown = allBlocks(doc).filter((b) => b.kind === "example" || b.kind === "case");
    // Each part's examples, then its chunks' checks' cases and its target check's: a case is
    // one to work on, never an example.
    const expected = READ_ALOUD.targets
      .flatMap((t) => [
        ...t.chunks.flatMap((c) =>
          c.examples.map((e) => ({ kind: "example" as const, text: e.text.trim(), use: e.use.trim(), made: false })),
        ),
        ...t.chunks.flatMap((c) =>
          c.check?.case ? [{ kind: "case" as const, text: c.check.case.text.trim(), worked: false }] : [],
        ),
        ...(t.targetCheck?.case ? [{ kind: "case" as const, text: t.targetCheck.case.text.trim(), worked: false }] : []),
      ])
      .filter((e) => e.text);
    expect(shown).toEqual(expected);
    expect(shown.filter((b) => b.kind === "case").length).toBe(4);
    const points = READ_ALOUD.targets.flatMap((t) =>
      t.chunks.flatMap((c) => c.points.map((p) => p.text)),
    );
    expect(rules(allBlocks(doc))).toEqual(points);
  });

  it("prints a live check with what a good answer shows, and the picture beside it", async () => {
    const doc = buildNotesDocument({
      blueprint: DESCRIBE,
      engine: SNAPSHOT,
      learnerName: "Asha",
      date: DATE,
    });
    const pixel = Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
      "base64",
    );
    const bytes = await renderNotesPdf(
      doc,
      new Map([["lab-M1", { bytes: new Uint8Array(pixel), contentType: "image/png" }]]),
    );
    const pdf = await getDocumentProxy(Uint8Array.from(bytes));
    const text = (await extractText(pdf, { mergePages: true })).text.replace(/\s+/g, " ");
    expect(text).toContain("Quick check");
    expect(text).toContain("which bar would you lead with?");
    expect(text).toContain("What a good answer shows:");
    expect(text).toContain(says(chunk(DESCRIBE, "t1c2").check)[1]);
    expect(text).not.toContain("Answer: •");
  });

  // Live, 5 Nov 2026 (session c97eccc0): t1c2k was asked on its case ("A or B?"), then
  // reopened under a question of the tutor's own about planning, which the learner answered
  // right. The sheet printed the planning question above Option B's key, and the closing
  // quoted the planning answer as right with nothing to say what it answered.
  const AB = "Which of those two options does the job this task asks for, A or B?";
  const PLAN =
    "Twenty-five seconds to study and forty seconds to speak hold for every image, so what does the learner have to plan before the speaking begins?";
  const ROUTE = "The route, so the order I'll speak in, and my first sentence ready to go.";

  it("sets a check down as first asked, on its case, never as a later question put on it", () => {
    const first = SNAPSHOT.checksAsked[0];
    const engine = {
      ...SNAPSHOT,
      checksAsked: [{ ...first, question: AB }, { ...first, question: PLAN }, ...SNAPSHOT.checksAsked.slice(1)],
    };
    const doc = buildNotesDocument({ blueprint: DESCRIBE, engine, learnerName: "Asha", date: DATE });
    const checks = doc.sections[0].blocks.filter((b) => b.kind === "check");
    expect(checks[0]).toMatchObject({ kind: "check", question: AB, answer: "", shows: says(chunk(DESCRIBE, "t1c2").check) });
    expect(checks.some((b) => b.kind === "check" && b.question === PLAN)).toBe(false);
  });

  // TCY, 6 Nov 2026: "really long questions are written on the board". A check the tutor
  // writes live goes up as a short line of the question's own words while the voice asks it
  // whole (the asking is c1011c5e's, turn 2); the sheet prints that line, the question written.
  const ASKED =
    "So, on that case: why does reading every label and number from left to right miss what the task actually asks you to do, and what should the learner do with an academic visual instead?";
  const LINE = "Why does reading every label miss the task, and what instead?";

  it("prints a check written live as its line on the board, else as heard", async () => {
    const first = SNAPSHOT.checksAsked[0];
    const rest = SNAPSHOT.checksAsked.slice(1);
    const lined = {
      ...SNAPSHOT,
      checksAsked: [{ ...first, question: ASKED, line: LINE }, ...rest],
    };
    const doc = buildNotesDocument({
      blueprint: DESCRIBE,
      engine: lined,
      learnerName: "Asha",
      date: DATE,
    });
    const checks = doc.sections[0].blocks.filter((b) => b.kind === "check");
    expect(checks[0]).toMatchObject({
      kind: "check",
      question: LINE,
      answer: "",
      shows: says(chunk(DESCRIBE, "t1c2").check),
    });
    const pdf = await getDocumentProxy(Uint8Array.from(await renderNotesPdf(doc)));
    const text = (await extractText(pdf, { mergePages: true })).text.replace(/\s+/g, " ");
    expect(text).toContain(`Quick check: ${LINE}`);
    expect(text).not.toContain("So, on that case");
    // No line went up for it (cut before it was heard, or a checkpoint that keeps none).
    const unlined = { ...SNAPSHOT, checksAsked: [{ ...first, question: ASKED }, ...rest] };
    const heard = buildNotesDocument({
      blueprint: DESCRIBE,
      engine: unlined,
      learnerName: "Asha",
      date: DATE,
    });
    expect(heard.sections[0].blocks.filter((b) => b.kind === "check")[0]).toMatchObject({
      question: ASKED,
    });
  });

  it("quotes each right answer under the question it answered", async () => {
    const engine = {
      ...SNAPSHOT,
      echoes: [{ title: "Understanding the task", said: ROUTE, right: true, used: false, asked: PLAN }],
    };
    const doc = buildNotesDocument({ blueprint: DESCRIBE, engine, learnerName: "Asha", date: DATE });
    expect(doc.closing.saidWell).toEqual([{ said: ROUTE, asked: PLAN }]);
    const pdf = await getDocumentProxy(Uint8Array.from(await renderNotesPdf(doc)));
    const text = (await extractText(pdf, { mergePages: true })).text.replace(/\s+/g, " ");
    expect(text).toContain(`${PLAN} “${ROUTE}”`);
  });
});
