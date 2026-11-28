/**
 * The lesson notes as a document, built from what the lesson IS rather than from what
 * the board drew.
 *
 * A learner's notes are a study sheet: the lesson's big idea, one numbered section per
 * part that was taught, each headed by its learning objective (its goal), with its rules in
 * plain words, its board notes with the words the tutor highlighted or ringed, its examples,
 * and its quick checks WITH their answers; then what this learner said well, what to
 * practise, and what is left for next time. Every line comes from the plan the session is
 * pinned to (`lesson/blueprint.py`) and the session's checkpoint (`LessonEngine.snapshot`),
 * so the sheet is the lesson the learner actually had, not a screenshot of strokes. No id of
 * either is printed, nothing the lesson did not teach, and no answer a task held back before
 * its reveal.
 *
 * Three plan shapes are read, each a sheet of the same form:
 *
 * - A plan of teaching chunks (`BlueprintV3`, what the worker teaches): its learning
 *   targets, one part each, in the order the document's sections name them, organised as
 *   TCY's academic team asked (TCY #32: by learning objective, with the methods, the key
 *   examples, the feedback and the practice): each target's chunks as taught, their points
 *   with their board items; then its examples (the instances put up, pictures included, the
 *   tutor's own illustrations labelled so, and the worked example demonstrated with its
 *   model answer and why it works); then the checks the tutor asked, as the learner heard
 *   them, each with what a good answer shows (the check's criteria) or the document's key,
 *   and the feedback the answer got (completed, corrected, taught); then the document's tasks
 *   it put up, each with the feedback its attempt got and the answers its reveal showed
 *   (`buildFromChunks`).
 * - A plan of learning targets with explain points and practice items (`schemaVersion` 2),
 *   which the sessions taught before the chunks keep (`buildFromTargets`).
 * - The segment-shaped plan, which the sessions taught before that keep
 *   (`buildFromSegments`).
 *
 * Pure: no I/O, no browser. `renderNotes` draws it; the routes assemble its inputs.
 */
import { z } from "zod";

import { LIMITS } from "@tutor/contracts";

/* -------------------------------------------------------------------------- */
/* What comes in: the blueprint and the engine's snapshot, as stored           */
/* -------------------------------------------------------------------------- */

const Text = z.string().default("");
const Strings = z.array(z.string()).default([]);

/**
 * A diagram's elements, read only for their words: the figure itself is the board's
 * (`tutor_agent/diagram.py`), and the notes list its labelled parts. Anything unreadable
 * is no part rather than a failed sheet.
 */
const DiagramElements = z.array(z.record(z.unknown())).catch([]);

const BoardItemSchema = z
  .object({
    id: Text,
    kind: z.enum(["note", "key_points", "flow", "table", "groups", "diagram"]),
    title: Text,
    text: Text,
    lines: Strings,
    steps: Strings,
    headers: Strings,
    rows: z.array(z.array(z.string())).default([]),
    groups: z.array(z.object({ name: Text, items: Strings }).passthrough()).default([]),
    shapes: DiagramElements.default([]),
    connectors: DiagramElements.default([]),
    labels: DiagramElements.default([]),
    axes: z.object({ plots: DiagramElements.default([]) }).passthrough().nullable().catch(null).default(null),
    highlight: Text,
    circle: Text,
    /** The step (1-based) the tutor says it in; 0 when the plan did not say. */
    step: z.number().int().default(0),
  })
  .passthrough();

const QuestionSchema = z
  .object({
    kind: Text,
    question: Text,
    prompt: Text,
    expected: Text,
    accept: Strings,
    document: z.boolean().default(false),
  })
  .passthrough();

const StepSchema = z
  .object({
    id: Text,
    point: Text,
    engage: QuestionSchema.nullable().default(null),
    reteach: Text,
    media: Strings,
  })
  .passthrough();

const SegmentSchema = z
  .object({
    id: z.string(),
    title: Text,
    keyIdea: Text,
    objective: Text,
    priority: Text,
    steps: z.array(StepSchema).default([]),
    example: z.object({ quote: Text, use: Text, made: z.boolean().default(false) }).passthrough().nullable().default(null),
    board: z.array(BoardItemSchema).default([]),
    quiz: z.array(QuestionSchema).default([]),
    check: QuestionSchema,
  })
  .passthrough();

export const NotesBlueprintSchema = z
  .object({
    title: Text,
    subtitle: Text,
    goal: Text,
    locale: Text,
    segments: z.array(SegmentSchema).default([]),
    media: z
      .array(z.object({ id: Text, kind: z.enum(["audio", "image"]), assetId: Text, title: Text }).passthrough())
      .default([]),
  })
  .passthrough();

export type NotesBlueprint = z.infer<typeof NotesBlueprintSchema>;

/** The engine's own snapshot, as `LessonEngine.snapshot` writes it into the checkpoint. */
export const EngineSnapshotSchema = z
  .object({
    said: z.record(z.array(z.string())).default({}),
    outcomes: z.record(z.object({ result: Text }).passthrough()).default({}),
    known: Strings,
    dropped: Strings,
    echoes: z.array(z.object({ title: Text, said: Text, right: z.boolean(), asked: Text }).passthrough()).default([]),
    adhocTexts: Strings,
  })
  .passthrough();

export type EngineSnapshot = z.infer<typeof EngineSnapshotSchema>;

/* A plan of learning targets (`schemaVersion` 2) and its engine's snapshot. */

const ExplainPointSchema = z
  .object({ id: z.string(), point: Text, board: z.array(BoardItemSchema).default([]), media: Strings })
  .passthrough();

const TargetExampleSchema = z.object({ text: Text, origin: Text, use: Text, point: Text }).passthrough();

const PracticeItemSchema = z
  .object({
    id: z.string(),
    stage: Text,
    origin: Text,
    prompt: Text,
    key: z.object({ expected: Text }).passthrough().nullable().default(null),
  })
  .passthrough();

/**
 * The document's task (`blueprint.Task`): what it shows (`stimulus`: a picture, a passage; its
 * `hiddenText`, a transcript, held back until the reveal), its instruction and its board
 * jot, its items, and the answers it holds back until `reveal`: the key, the model answer
 * and why it works. A worked example (`role`) is demonstrated unless the document sets it
 * to be tried first (`tryFirst`).
 */
const TaskSchema = z
  .object({
    id: z.string(),
    role: Text,
    tryFirst: z.boolean().default(false),
    heading: Text,
    instruction: Text,
    board: Text,
    stimulus: z
      .object({ kind: Text, media: Strings, text: Text, hiddenText: Text, options: Strings })
      .passthrough()
      .default({}),
    items: z.array(z.object({ prompt: Text, key: Text, accepted: Strings }).passthrough()).default([]),
    key: Text,
    modelResponse: Text,
    whyItWorks: Text,
    reveal: Text,
  })
  .passthrough();

const TargetSchema = z
  .object({
    id: z.string(),
    capability: Text,
    displayTitle: Text,
    sourceHeading: Text,
    explain: z.array(ExplainPointSchema).default([]),
    examples: z.array(TargetExampleSchema).default([]),
    items: z.array(PracticeItemSchema).default([]),
    tasks: z.array(TaskSchema).default([]),
  })
  .passthrough();

const SectionSchema = z.object({ heading: Text, treatment: Text, targetIds: Strings }).passthrough();

export const NotesPlanSchema = z
  .object({
    title: Text,
    subtitle: Text,
    goal: Text,
    sections: z.array(SectionSchema),
    targets: z.array(TargetSchema),
    media: NotesBlueprintSchema.shape.media,
  })
  .passthrough();

export type NotesPlan = z.infer<typeof NotesPlanSchema>;

/** A target's state as the engine checkpoints it (`TargetStates.to_json`). */
const TargetStateSchema = z
  .object({
    target_id: z.string(),
    status: Text,
    delivered: Strings,
    items: z.array(z.object({ item_id: z.string(), result: Text }).passthrough()).default([]),
    flags: Strings,
  })
  .passthrough();

export const TargetsSnapshotSchema = z
  .object({
    targets: z.object({ targets: z.array(TargetStateSchema).default([]) }).passthrough().nullable().default(null),
    tasksDone: Strings,
    echoes: EngineSnapshotSchema.shape.echoes,
    adhocTexts: Strings,
  })
  .passthrough();

/* A plan of teaching chunks (`BlueprintV3`) and its engine's snapshot. */

const PointSchema = z.object({ id: z.string(), text: Text, board: z.array(BoardItemSchema).default([]) }).passthrough();

/** A real instance of a chunk's idea: a picture (`media`, no text) or the document's words. */
const ChunkExampleSchema = z
  .object({ id: z.string(), kind: Text, text: Text, media: Strings, use: Text })
  .passthrough();

/** The case a check is worked on: a picture or the document's words. */
const PracticeCaseSchema = z
  .object({ id: z.string(), kind: Text, text: Text, media: Strings })
  .passthrough();

/** What a check verifies, never a question: the tutor writes the question from it live. */
const CheckIntentSchema = z
  .object({
    id: z.string(),
    intent: Text,
    criteria: z.array(z.object({ id: Text, says: Text }).passthrough()).default([]),
    uses: Text,
    case: PracticeCaseSchema.nullable().default(null),
  })
  .passthrough();

const ChunkSchema = z
  .object({
    id: z.string(),
    points: z.array(PointSchema).default([]),
    examples: z.array(ChunkExampleSchema).default([]),
    check: CheckIntentSchema.nullable().default(null),
  })
  .passthrough();

/** The document's own question, asked word for word, with the document's key or none. */
const DocumentQuestionSchema = z
  .object({
    id: z.string(),
    prompt: Text,
    chunk: Text,
    stage: Text,
    key: z.object({ expected: Text }).passthrough().nullable().default(null),
    media: Strings,
  })
  .passthrough();

const ChunkTargetSchema = z
  .object({
    id: z.string(),
    capability: Text,
    displayTitle: Text,
    sourceHeading: Text,
    // Required: a target with chunks is what tells this shape from the one before it.
    chunks: z.array(ChunkSchema),
    targetCheck: CheckIntentSchema.nullable().default(null),
    documentQuestions: z.array(DocumentQuestionSchema).default([]),
    /** The wrong ideas the target invites, by id: an answer corrected for one is told it. */
    misconceptions: z.array(z.object({ id: z.string(), wrongIdea: Text }).passthrough()).default([]),
    tasks: z.array(TaskSchema).default([]),
  })
  .passthrough();

export const NotesChunkPlanSchema = z
  .object({
    title: Text,
    subtitle: Text,
    goal: Text,
    sections: z.array(SectionSchema),
    targets: z.array(ChunkTargetSchema),
    media: NotesBlueprintSchema.shape.media,
  })
  .passthrough();

export type NotesChunkPlan = z.infer<typeof NotesChunkPlanSchema>;

/** A target's state as the engine checkpoints it (`TargetState.to_json`): its chunks and checks. */
const ChunkTargetStateSchema = z
  .object({
    target_id: z.string(),
    status: Text,
    delivered: Strings,
    chunks: z.array(z.object({ chunk_id: z.string(), status: Text }).passthrough()).default([]),
    /**
     * Each check asked: its best result, the help moves on its last asking (`complete`, an
     * answer in the right direction completed; `correct`, a wrong one set right and taught)
     * and the miss classes of its wrong answers (`blank`: "I don't know").
     */
    checks: z
      .array(z.object({ check_id: z.string(), result: Text, help: Strings, misses: Strings }).passthrough())
      .default([]),
    flags: Strings,
    /** The help moves spent on the target, each charged to a miss class or `shown`. */
    remediation: Strings,
    /** Fresh askings of the deciding check after a right answer that needed help. */
    confirmations: z.number().int().default(0),
  })
  .passthrough();

export const ChunksSnapshotSchema = z
  .object({
    targets: z.object({ targets: z.array(ChunkTargetStateSchema).default([]) }).passthrough().nullable().default(null),
    /**
     * Every check asked, in order, as the learner heard it (`snapshot()["checksAsked"]`): its
     * question whole, which was graded, and the line the board showed for it ("" when none went up).
     */
    checksAsked: z
      .array(
        z
          .object({
            check_id: z.string(),
            target_id: Text,
            chunk_id: z.string().nullable().default(null),
            question: Text,
            line: Text,
            result: Text,
          })
          .passthrough(),
      )
      .default([]),
    /** The instances put up on the board, by example id. */
    instancesShown: Strings,
    tasksDone: Strings,
    // What the sheet reads of the tasks and the ledger is read leniently: a field it cannot
    // read leaves that part of the sheet out, never the sheet.
    /** The tasks put up (a worked example demonstrated, a practice task presented), by id. */
    tasksPut: Strings.catch([]),
    /** The tasks the learner attempted, by id, and each item attempted as `<task id>:<item>`. */
    taskAttempted: Strings.catch([]),
    /** Each attempted task's latest assessment: what was good and what to fix next. */
    taskOutcomes: z.record(z.object({ verdict: Text, good: Text, fix: Text }).passthrough()).default({}).catch({}),
    /**
     * The question-level ledger (`LearningEvidence.snapshot`): per check, the criteria its
     * answers met and missed, the target's misconception matched, and each answer's verdict.
     */
    learningEvidence: z
      .object({
        questions: z
          .array(
            z
              .object({
                question_id: z.string(),
                verdicts: Strings,
                met_criteria: Strings,
                missing_criteria: Strings,
                misconception: Text,
                /** Help (an answer completed or set right) was given on the question. */
                assisted: z.boolean().default(false),
              })
              .passthrough(),
          )
          .default([]),
      })
      .passthrough()
      .nullable()
      .default(null)
      .catch(null),
    echoes: EngineSnapshotSchema.shape.echoes,
    adhocTexts: Strings,
  })
  .passthrough();

/* -------------------------------------------------------------------------- */
/* What comes out: the sheet                                                   */
/* -------------------------------------------------------------------------- */

export interface NotesMark {
  readonly kind: "highlight" | "circle";
  readonly text: string;
}

export type NotesBlock =
  | { readonly kind: "rule"; readonly text: string }
  | { readonly kind: "note"; readonly text: string; readonly marks: readonly NotesMark[] }
  | { readonly kind: "list"; readonly title: string; readonly items: readonly string[]; readonly flow: boolean; readonly marks: readonly NotesMark[] }
  | { readonly kind: "table"; readonly title: string; readonly headers: readonly string[]; readonly rows: readonly (readonly string[])[]; readonly marks: readonly NotesMark[] }
  | { readonly kind: "groups"; readonly title: string; readonly groups: readonly { readonly name: string; readonly items: readonly string[] }[]; readonly marks: readonly NotesMark[] }
  | { readonly kind: "example"; readonly text: string; readonly use: string; readonly made: boolean }
  /**
   * The case a check is worked on (a picture, a passage, a sample answer: always the
   * document's own), printed above its check: the one the learner worked on (`worked`), or
   * before the lesson one to work on.
   */
  | { readonly kind: "case"; readonly text: string; readonly worked: boolean }
  /**
   * A question asked, with its answer: the key's for a question written ahead, or for a
   * check the tutor wrote live, what a good answer shows (`shows`, its criteria) and no
   * `answer`; and, in a learner's lesson, the feedback their answer got (`feedback`).
   */
  | {
      readonly kind: "check";
      readonly question: string;
      readonly answer: string;
      readonly shows?: readonly string[];
      readonly feedback?: NotesFeedback;
    }
  /** A picture; `caption` is what to notice in it, for one shown as an example. */
  | { readonly kind: "image"; readonly assetId: string; readonly title: string; readonly caption?: string }
  /**
   * A group of a part's blocks, after what it teaches: its examples, the learner's answers
   * (before the lesson, its questions) and its practice (TCY #32: notes organised by learning
   * objective, with the methods, the key examples, the feedback and the practice).
   */
  | { readonly kind: "heading"; readonly text: string }
  | NotesTask;

/**
 * The feedback an answer to a check got, from the checkpoint's records: right on their own
 * (`own`), right on their own when asked again after help (`later`), in the right direction
 * and completed (`completed`, with what the tutor `added`), wrong and set right and taught
 * (`corrected`, with the wrong idea to `watch` for when it was one the plan names), or not
 * known and taught (`taught`). `said` is their answer, whole, for one completed or corrected.
 */
export interface NotesFeedback {
  readonly kind: "own" | "later" | "completed" | "corrected" | "taught";
  readonly said: string;
  readonly added: readonly string[];
  readonly watch: string;
}

/**
 * One of the document's tasks as this learner had it: a worked example `demonstrated` (its
 * model answer and why it works shown, nothing attempted), a task `tried` (with the feedback
 * the attempt got, and the answers its reveal showed), one put up and `left` untried, or,
 * before the lesson, one `ahead` (no answer of it shown). Its picture or passage comes before
 * its instruction, as the board put them up.
 */
export interface NotesTask {
  readonly kind: "task";
  readonly worked: boolean;
  readonly state: "demonstrated" | "tried" | "left" | "ahead";
  readonly heading: string;
  readonly images: readonly { readonly assetId: string; readonly title: string }[];
  readonly passage: string;
  /** The task's options and items, as the document prints them. */
  readonly lines: readonly string[];
  /** The instruction as the board jotted it, else as written. */
  readonly instruction: string;
  readonly feedback: { readonly good: string; readonly fix: string } | null;
  /** The key, each item's, and a transcript the reveal showed. */
  readonly answer: readonly string[];
  readonly model: string;
  readonly why: string;
}

export type SectionStatus = "taught" | "briefed";

export interface NotesSection {
  readonly number: number;
  readonly title: string;
  readonly objective: string;
  readonly keyIdea: string;
  /** `briefed`: the part was only touched on (the plan's `brief` treatment); its objective is not shown. */
  readonly status: SectionStatus;
  /**
   * What happened to the part in this learner's lesson, said under its title: its target's
   * result (mastered on their own, with help, shown, begun); "" before the lesson or for a
   * part only taught.
   */
  readonly outcome: string;
  readonly blocks: readonly NotesBlock[];
}

export interface NotesDocument {
  readonly title: string;
  readonly subtitle: string;
  readonly learner: string;
  readonly date: string;
  readonly bigIdea: string;
  readonly sections: readonly NotesSection[];
  /** Lines the tutor wrote on its own during the lesson, in order. */
  readonly ownNotes: readonly string[];
  readonly closing: {
    /** Their right answers, each whole, with the question it answered as they heard it ("" when unknown). */
    readonly saidWell: readonly NotesSaidWell[];
    readonly practise: readonly string[];
    readonly nextTime: readonly string[];
  };
}

/** A right answer in the learner's own words and the question it answered. */
export interface NotesSaidWell {
  readonly said: string;
  readonly asked: string;
}

export interface NotesInput {
  readonly blueprint: unknown;
  /** `checkpoint.lesson.engine` from the session's checkpoint; null before the first turn. */
  readonly engine: unknown | null;
  readonly learnerName: string | null;
  readonly date: Date;
  /**
   * The learner's turns from the session's journal, whole and in order: an answer the
   * engine kept cut short (`maxEchoWords`) is quoted from here, whole.
   */
  readonly learnerTurns?: readonly string[];
}

/* -------------------------------------------------------------------------- */
/* Building                                                                    */
/* -------------------------------------------------------------------------- */

const UNGRADED = new Set(["check_in", "personal"]);

function marksOf(item: z.infer<typeof BoardItemSchema>): NotesMark[] {
  const marks: NotesMark[] = [];
  // The board's own rule: a titled item has its title highlighted; a note keeps its
  // highlight phrase; a ring is there only where one was picked.
  if (item.kind !== "note" && item.title.trim()) marks.push({ kind: "highlight", text: item.title.trim() });
  else if (item.highlight.trim()) marks.push({ kind: "highlight", text: item.highlight.trim() });
  if (item.circle.trim()) marks.push({ kind: "circle", text: item.circle.trim() });
  return marks;
}

/**
 * A table's title, or "" when it only writes out the table's header row, a cell per column
 * between bars (live, 5 Nov 2026, session e4a587d2: "Criterion | Score | What the score
 * reflects" over a table whose header row says the same); the board draws none either
 * (`board.table_title`).
 */
export function tableTitle(title: string, headers: readonly string[]): string {
  const cells = title.split("|").map((cell) => cell.trim());
  return headers.length > 1 && cells.length === headers.length && cells.every(Boolean) ? "" : title;
}

function boardBlock(item: z.infer<typeof BoardItemSchema>): NotesBlock | null {
  const marks = marksOf(item);
  switch (item.kind) {
    case "note":
      return item.text.trim() ? { kind: "note", text: item.text.trim(), marks } : null;
    case "key_points":
      return item.lines.length ? { kind: "list", title: item.title, items: item.lines, flow: false, marks } : null;
    case "flow":
      return item.steps.length ? { kind: "list", title: item.title, items: item.steps, flow: true, marks } : null;
    case "table":
      return item.headers.length && item.rows.length
        ? { kind: "table", title: tableTitle(item.title, item.headers), headers: item.headers, rows: item.rows, marks }
        : null;
    case "groups":
      return item.groups.length
        ? { kind: "groups", title: item.title, groups: item.groups.map((g) => ({ name: g.name, items: g.items })), marks }
        : null;
    case "diagram": {
      const parts = diagramParts(item);
      return parts.length ? { kind: "list", title: item.title, items: parts, flow: false, marks } : null;
    }
  }
}

/** A word or number a diagram writes, as text; anything else is nothing. */
function written(value: unknown): string {
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return typeof value === "string" ? value.split(/\s+/).filter(Boolean).join(" ") : "";
}

/**
 * A diagram's labelled parts in the order the board draws them: its shapes (a shape named
 * only by its corners is its corners), the plots on its axes, its connectors and force
 * arrows, its free labels.
 */
function diagramParts(item: z.infer<typeof BoardItemSchema>): string[] {
  const corners = (shape: Record<string, unknown>) =>
    Array.isArray(shape.corners) ? shape.corners.map(written).filter(Boolean).join(" ") : "";
  return [
    ...item.shapes.map((shape) => written(shape.label) || corners(shape)),
    ...(item.axes?.plots ?? []).map((plot) => written(plot.label)),
    ...item.connectors.map((link) => written(link.label)),
    ...item.labels.map((label) => written(label.text) || written(label.label)),
  ].filter(Boolean);
}

/** The board items of step `part`, exactly as `blueprint.step_board` deals them out. */
function stepBoard(segment: z.infer<typeof SegmentSchema>, part: number): z.infer<typeof BoardItemSchema>[] {
  const board = segment.board;
  const last = segment.steps.length - 1;
  if (board.some((item) => item.step)) {
    const mine = board.filter((item) => item.step === part + 1);
    if (part === last) mine.push(...board.filter((item) => !(item.step >= 1 && item.step <= last + 1)));
    return mine;
  }
  if (part < last) return board.slice(part, part + 1);
  return board.slice(last);
}

/**
 * A question with its answer; `keyed` false before the lesson, when it has not been asked:
 * the question is listed and its key is not (no question's key before it is asked).
 */
function checkBlock(question: z.infer<typeof QuestionSchema>, keyed: boolean): NotesBlock | null {
  if (UNGRADED.has(question.kind)) return null;
  const asked = (question.question || question.prompt).trim();
  const answer = question.expected.trim();
  if (!asked || !answer) return null;
  return { kind: "check", question: asked, answer: keyed ? answer : "" };
}

function firstLine(text: string): string {
  return text.split(/\r?\n/)[0]?.trim() ?? "";
}

function sectionBlocks(
  segment: z.infer<typeof SegmentSchema>,
  mediaById: ReadonlyMap<string, { assetId: string; title: string; kind: string }>,
  stepsTaught: number,
  checksAsked: boolean,
  keyed: boolean,
): NotesBlock[] {
  const blocks: NotesBlock[] = [];
  const steps = segment.steps.slice(0, stepsTaught);
  steps.forEach((step, index) => {
    if (step.point.trim()) blocks.push({ kind: "rule", text: step.point.trim() });
    for (const mediaId of step.media) {
      const media = mediaById.get(mediaId);
      if (media && media.kind === "image" && media.assetId) blocks.push({ kind: "image", assetId: media.assetId, title: media.title });
    }
    for (const item of stepBoard(segment, index)) {
      const block = boardBlock(item);
      if (block) blocks.push(block);
    }
    if (step.engage) {
      const check = checkBlock(step.engage, keyed);
      if (check) blocks.push(check);
    }
  });
  if (stepsTaught >= segment.steps.length && segment.example && segment.example.quote.trim()) {
    blocks.push({ kind: "example", text: segment.example.quote.trim(), use: segment.example.use.trim(), made: segment.example.made });
  }
  if (checksAsked) {
    for (const question of [...segment.quiz, segment.check]) {
      const check = checkBlock(question, keyed);
      if (check) blocks.push(check);
    }
  }
  return blocks;
}

function dedupe(values: readonly string[]): string[] {
  const seen = new Set<string>();
  return values.filter((value) => {
    const key = value.trim().toLowerCase();
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** A line's words, whatever their case, spacing or punctuation: the same line printed twice is one. */
function identity(text: string): string {
  return text.toLowerCase().replace(/[^\p{L}\p{N}\s]/gu, " ").split(/\s+/).filter(Boolean).join(" ");
}

/** Every line the sections print, as `identity` reads it. */
function printed(sections: readonly NotesSection[]): Set<string> {
  const lines = sections.flatMap((section) => section.blocks.flatMap((block): string[] => {
    switch (block.kind) {
      case "rule":
      case "note":
        return [block.text];
      case "example":
        return [block.text, block.use];
      case "case":
        return [block.text];
      case "check":
        return [block.question, block.answer, ...(block.shows ?? [])];
      case "list":
        return [block.title, ...block.items];
      case "table":
        return [block.title, ...block.headers, ...block.rows.flat()];
      case "groups":
        return [block.title, ...block.groups.flatMap((group) => [group.name, ...group.items])];
      case "image":
        return [block.title, block.caption ?? ""];
      case "heading":
        return [];
      case "task":
        return [block.passage, ...block.lines, block.instruction, ...block.answer, block.model];
    }
  }));
  return new Set(lines.map(identity).filter(Boolean));
}

/** A tag of the turn's markup (`<speech>`, `</speech>`), never a word of a note. */
const MARKUP = /<\/?[a-z][a-z_-]*>/gi;

/**
 * The tutor's own notes the sheet prints under "Also on the board": each once, with no
 * markup of the turn's in it, and none already printed above (live, 5 Nov 2026: an example
 * the tutor wrote again, which the board refused as already up, was printed in its part and
 * again in the aside; lab, 12 Nov 2026, Read Aloud: a note written across two of the turn's
 * speech parts printed "forced.</speech> <speech>Better").
 */
function ownNotesOf(texts: readonly string[], sections: readonly NotesSection[]): string[] {
  const above = printed(sections);
  const clean = texts.map((text) => text.replace(MARKUP, " ").replace(SPACES, " ").trim());
  return dedupe(clean).filter((text) => !above.has(identity(text)));
}

/**
 * The sheet for one session. With an engine snapshot it holds what was taught, briefed
 * and checked, in the learner's own order; without one (the lesson has not begun) it is
 * the whole plan, which is what a learner reads before a class. A plan of learning
 * targets is read by its targets, an earlier segment-shaped one by its segments.
 */
export function buildNotesDocument(input: NotesInput): NotesDocument {
  const chunked = NotesChunkPlanSchema.safeParse(input.blueprint);
  if (chunked.success) return buildFromChunks(chunked.data, input);
  const plan = NotesPlanSchema.safeParse(input.blueprint);
  return plan.success ? buildFromTargets(plan.data, input) : buildFromSegments(input);
}

const SPACES = /\s+/g;
/** A sentence's end: a full stop, a question or an exclamation, and a closing quote or bracket. */
const SENTENCE_END = /[.!?]["'\u2019\u201d)\]]*(?=\s|$)/g;

/**
 * The learner's answer as the notes quote it: whole, or not at all. The engine keeps an
 * answer cut to `LIMITS.lesson.teach.maxEchoWords` words; one that long may have been cut,
 * and is quoted from the journal's turn it begins, else up to its last whole sentence,
 * else left out. A shorter one is the whole answer.
 */
function wholeAnswer(said: string, turns: readonly string[]): string | null {
  const text = said.replace(SPACES, " ").trim();
  if (!text) return null;
  if (text.split(" ").length < LIMITS.lesson.teach.maxEchoWords) return text;
  const turn = turns.map((t) => t.replace(SPACES, " ").trim()).find((t) => t.startsWith(text));
  if (turn) return turn;
  const ends = [...text.matchAll(SENTENCE_END)];
  const last = ends.at(-1);
  return last?.index !== undefined ? text.slice(0, last.index + last[0].length) : null;
}

/**
 * The closing block. What they said well is their right answers, each whole, under the
 * question each answered: a right answer is right for its question, and quoted alone it
 * reads as an answer to whatever check the sheet shows (live, 5 Nov 2026: "The route, so
 * the order I'll speak in" stood under a sheet whose check asked for Option B). What to
 * practise is the parts of the lesson that need it, by the plan's names, never the
 * learner's own words.
 */
function closingOf(
  echoes: EngineSnapshot["echoes"],
  practise: readonly string[],
  nextTime: readonly string[],
  turns: readonly string[],
): NotesDocument["closing"] {
  const seen = new Set<string>();
  const saidWell: NotesSaidWell[] = [];
  for (const echo of echoes) {
    const said = echo.right ? wholeAnswer(echo.said, turns) : null;
    const key = said?.trim().toLowerCase() ?? "";
    if (!said || !key || seen.has(key)) continue;
    seen.add(key);
    saidWell.push({ said, asked: echo.asked.replace(SPACES, " ").trim() });
  }
  return { saidWell, practise: dedupe(practise), nextTime: dedupe(nextTime) };
}

function dateOf(date: Date): string {
  return date.toLocaleDateString("en-IN", { year: "numeric", month: "long", day: "numeric" });
}

type Target = z.infer<typeof TargetSchema>;
type TargetState = z.infer<typeof TargetStateSchema>;
type MediaById = ReadonlyMap<string, { assetId: string; title: string; kind: string }>;

/** `teaching.py`'s receipt names: an explain point by its id, an example by its place. */
const exampleRef = (index: number) => `example:${index}`;
/** Statuses that leave a target to practise: answered only with help, or shown. */
const TO_PRACTISE = new Set(["assisted", "shown"]);

/**
 * What happened to a target, as its part of the sheet says it (`TargetStates` status):
 * nothing for one only taught (a brief or reference part asks nothing) or before the lesson.
 */
const OUTCOMES: Readonly<Record<string, string>> = {
  mastered: "Mastered on your own.",
  assisted: "Mastered with help.",
  shown: "The answer was shown to you.",
  in_progress: "Begun, not finished.",
  skipped: "Begun, not finished.",
};

/**
 * A target mastered on the last asking of its check, unaided, after help on the way (an
 * earlier asking that needed help, a hint, an answer shown): mastered, and not all on
 * their own (live, 5 Nov 2026, session e4a587d2: t2's check took a scaffold and a
 * correction before the fresh asking they answered whole, and the sheet said "Mastered on
 * your own").
 */
const MASTERED_AFTER_HELP = "Mastered on your own at the last try, after help along the way.";

/** What happened to a target, as its record has it. */
function outcomeOf(state: SheetState): string {
  const helped = (state.confirmations ?? 0) > 0 || (state.remediation ?? []).length > 0;
  if (state.status === "mastered" && helped) return MASTERED_AFTER_HELP;
  return OUTCOMES[state.status] ?? "";
}

/** The plan's treatment of a part taught briefly. */
const BRIEF = "brief";

/** What a learner reads a target as: its title, else the document's heading, else what it teaches. */
function targetName(target: SheetTarget): string {
  return target.displayTitle.trim() || target.sourceHeading.trim() || target.capability.trim();
}

/**
 * One target as the learner had it: each explain point delivered, with its pictures, its
 * board items and the examples that show it; the target's own examples; then the questions
 * it asked that were answered, and the tasks it ran, with their answers. Without a
 * snapshot, everything the plan teaches, and the document's own and grounded questions.
 */
function targetBlocks(
  target: Target,
  state: TargetState | null,
  engine: z.infer<typeof TargetsSnapshotSchema> | null,
  mediaById: MediaById,
): NotesBlock[] {
  const delivered = new Set(state?.delivered ?? []);
  const shown = (ref: string) => engine === null || delivered.has(ref);
  const blocks: NotesBlock[] = [];
  const example = (index: number): NotesBlock | null => {
    const found = target.examples[index];
    if (!found?.text.trim() || !shown(exampleRef(index))) return null;
    return { kind: "example", text: found.text.trim(), use: found.use.trim(), made: found.origin === "illustrative" };
  };
  const points = new Set(target.explain.map((point) => point.id));
  for (const point of target.explain) {
    if (!shown(point.id)) continue;
    if (point.point.trim()) blocks.push({ kind: "rule", text: point.point.trim() });
    blocks.push(...images(point.media, mediaById));
    for (const item of point.board) {
      const block = boardBlock(item);
      if (block) blocks.push(block);
    }
    target.examples.forEach((candidate, index) => {
      const block = candidate.point === point.id ? example(index) : null;
      if (block) blocks.push(block);
    });
  }
  target.examples.forEach((candidate, index) => {
    const block = points.has(candidate.point) ? null : example(index);
    if (block) blocks.push(block);
  });
  const answered = new Map((state?.items ?? []).map((record) => [record.item_id, record.result]));
  for (const item of target.items) {
    const asked = item.prompt.trim();
    const answer = item.key?.expected.trim() ?? "";
    if (!asked || !answer) continue;
    if (engine !== null ? (answered.get(item.id) ?? "unassessed") === "unassessed"
        : item.origin === "illustrative" || item.stage === "entry" || item.stage === "retrieval") continue;
    // Before the lesson nothing is asked yet: the question is listed, its key is not.
    blocks.push({ kind: "check", question: asked, answer: engine === null ? "" : answer });
  }
  blocks.push(...taskBlocks(target.tasks, engine === null ? null : new Set(engine.tasksDone)));
  return blocks;
}

function mediaOf(media: NotesPlan["media"]): MediaById {
  return new Map(media.map((m) => [m.id, { assetId: m.assetId, title: m.title, kind: m.kind }]));
}

function images(ids: readonly string[], mediaById: MediaById): NotesBlock[] {
  return ids.flatMap((id) => {
    const media = mediaById.get(id);
    return media?.kind === "image" && media.assetId ? [{ kind: "image" as const, assetId: media.assetId, title: media.title }] : [];
  });
}

/**
 * The document's tasks a target ran, with their answers; before the lesson, all of them,
 * none with its answer.
 */
function taskBlocks(tasks: readonly z.infer<typeof TaskSchema>[], done: ReadonlySet<string> | null): NotesBlock[] {
  return tasks.flatMap((task) => {
    const asked = task.heading.trim() || firstLine(task.instruction);
    const answer = task.key.trim() || task.modelResponse.trim();
    if (!asked || !answer || task.reveal === "never" || (done !== null && !done.has(task.id))) return [];
    return [{ kind: "check" as const, question: asked, answer: done === null ? "" : answer }];
  });
}

/** What the sheet reads of a target and its state, whatever the plan's shape. */
interface SheetTarget {
  readonly id: string;
  readonly capability: string;
  readonly displayTitle: string;
  readonly sourceHeading: string;
}

interface SheetState {
  readonly status: string;
  readonly flags: readonly string[];
  /** The help spent on the target, and fresh askings after help (a chunk plan's state). */
  readonly remediation?: readonly string[];
  readonly confirmations?: number;
}

interface SheetPlan<T extends SheetTarget> {
  readonly title: string;
  readonly subtitle: string;
  readonly goal: string;
  readonly sections: readonly z.infer<typeof SectionSchema>[];
  readonly targets: readonly T[];
}

/**
 * The sheet of a plan of learning targets: one part per target the lesson reached, in the
 * order the document's sections name them (a target is set down once, where the first
 * section that names it stands; one no section names comes last), each headed by the
 * target's own name, as the board heads it, with its own goal and what happened to it.
 * A section several targets teach gives each its own part (live, 5 Nov 2026, session
 * 9f706d84: Steps 2–3 were set down under Step 1's heading with no heading of their own,
 * the two goals joined as one), and a target is named as the lesson named it, never by
 * the first section it stands in ("Describe Image" headed What the task asks). A part is
 * briefed only when every section that names its target is brief. A target the lesson
 * never reached (`reached`) is for next time; one answered only with help, shown, or left
 * because the learner moved on is to practise. `blocksOf` is a target's own part of the
 * sheet, by the plan's shape. A part taught is headed by its goal (its `objective`); a part
 * briefed, whose goal is not printed, says what it is when nothing of it was taught.
 */
function sheetOf<T extends SheetTarget, S extends SheetState>(
  plan: SheetPlan<T>,
  input: NotesInput,
  engine: { readonly echoes: EngineSnapshot["echoes"]; readonly adhocTexts: readonly string[] } | null,
  states: ReadonlyMap<string, S>,
  reached: (target: T, state: S | null) => boolean,
  blocksOf: (target: T, state: S | null) => NotesBlock[],
): NotesDocument {
  const byId = new Map(plan.targets.map((target) => [target.id, target]));
  // Each target's treatments, by the sections that name it, in the order it first stands.
  const treatments = new Map<string, string[]>();
  for (const section of plan.sections) {
    if (section.treatment === "skip") continue;
    for (const id of section.targetIds) {
      if (byId.has(id)) treatments.set(id, [...(treatments.get(id) ?? []), section.treatment]);
    }
  }
  for (const target of plan.targets) if (!treatments.has(target.id)) treatments.set(target.id, []);

  const sections: NotesSection[] = [];
  const practise: string[] = [];
  const nextTime: string[] = [];
  for (const [id, treatment] of treatments) {
    const target = byId.get(id)!;
    const state = states.get(target.id) ?? null;
    if (engine !== null && !reached(target, state)) {
      nextTime.push(targetName(target));
      continue;
    }
    if (state && (TO_PRACTISE.has(state.status) || (state.status === "skipped" && state.flags.includes("moved_on")))) {
      practise.push(targetName(target));
    }
    const blocks = blocksOf(target, state);
    const status: SectionStatus = treatment.length && treatment.every((each) => each === BRIEF) ? "briefed" : "taught";
    // A briefed target whose explanation was passed over (the learner showed they had it):
    // its sheet says what it is. A taught one says so in its goal.
    if (status === "briefed" && !blocks.some((block) => block.kind === "rule")) {
      blocks.unshift({ kind: "rule", text: target.capability.trim() });
    }
    sections.push({
      number: sections.length + 1,
      title: targetName(target),
      objective: target.capability.trim(),
      keyIdea: "",
      status,
      outcome: state ? outcomeOf(state) : "",
      blocks: blocks.filter((block) => block.kind !== "rule" || block.text),
    });
  }

  return {
    title: plan.title.trim() || "Lesson notes",
    subtitle: plan.subtitle.trim(),
    learner: (input.learnerName ?? "").trim(),
    date: dateOf(input.date),
    bigIdea: plan.goal.trim(),
    sections,
    ownNotes: ownNotesOf(engine?.adhocTexts ?? [], sections),
    closing: closingOf(engine?.echoes ?? [], practise, nextTime, input.learnerTurns ?? []),
  };
}

/** The sheet of a plan of learning targets with explain points and practice items. */
function buildFromTargets(plan: NotesPlan, input: NotesInput): NotesDocument {
  const engine = input.engine === null || input.engine === undefined ? null : TargetsSnapshotSchema.parse(input.engine);
  const mediaById = mediaOf(plan.media);
  const states = new Map((engine?.targets?.targets ?? []).map((state) => [state.target_id, state]));
  return sheetOf(
    plan,
    input,
    engine,
    states,
    (_, state) => state !== null && state.status !== "unseen" && (state.delivered.length > 0 || state.items.length > 0),
    (target, state) => targetBlocks(target, state, engine, mediaById),
  );
}

type ChunkTarget = z.infer<typeof ChunkTargetSchema>;
type ChunkTargetState = z.infer<typeof ChunkTargetStateSchema>;
type CheckAsked = z.infer<typeof ChunksSnapshotSchema>["checksAsked"][number];

/** A chunk the learner was not taught because they showed it: checked first and right, or credited. */
const PASSED_OVER = new Set(["passed", "credited"]);

/**
 * Instance kinds no lesson teaches (`LIMITS.lesson.compile.retiredInstanceKinds`: one the
 * compiler made where the document had none). A stored plan's example or case of one is set
 * down nowhere, and neither is a check worked on such a case, as the worker reads the plan.
 */
const RETIRED_KINDS: ReadonlySet<string> = new Set(LIMITS.lesson.compile.retiredInstanceKinds);
const retired = (kind: string | undefined): boolean => kind !== undefined && RETIRED_KINDS.has(kind);
/** The example kind that is the tutor's own illustration of an idea, written in full on the board. */
const ILLUSTRATION = "illustration";

/** What a check the tutor wrote live is answered by: what a good answer shows. */
function criteriaOf(check: z.infer<typeof CheckIntentSchema> | null): string[] {
  return (check?.criteria ?? []).map((criterion) => criterion.says.trim()).filter(Boolean);
}

/** The headings of a part's groups, after what it teaches (`NotesBlock` `heading`). */
export const GROUPS = {
  examples: "Examples",
  /** In a learner's lesson: the checks they answered, each with the feedback it got. */
  answers: "Your answers",
  /** Before the lesson: the document's questions and the cases to work on. */
  questions: "Questions to try",
  practice: "Practice",
} as const;

/** The task role of a worked example (`enums.taskRole`): demonstrated unless tried first. */
const WORKED = "worked";
/** A task's reveal that never shows its key, transcript or model (`enums.taskReveal`). */
const NEVER = "never";
/** A task's reveal that waits for every item's answer (`enums.taskReveal`). */
const AFTER_ANSWERS = "after_answers";
/** The miss class of an answer that was no attempt: "I don't know" (`lesson.pedagogy.missClasses`). */
const BLANK = "blank";

type Task = z.infer<typeof TaskSchema>;
type Snapshot = z.infer<typeof ChunksSnapshotSchema>;
type Evidence = NonNullable<Snapshot["learningEvidence"]>["questions"][number];

/** `heading` over `blocks` when there are any. */
function grouped(heading: string, blocks: readonly NotesBlock[]): NotesBlock[] {
  return blocks.length ? [{ kind: "heading", text: heading }, ...blocks] : [];
}

/** Text compared by its words alone, whatever its spacing. */
const words = (text: string) => text.replace(SPACES, " ").trim();

/**
 * The feedback an answer to a check got, from the checkpoint's records: its check's best
 * result and the misses on it (`record`), and the question's ledger (`evidence`): the
 * criteria its answer missed, given when it was completed, and the wrong idea it showed,
 * set right when it was corrected (TCY #7: a miss is met once, completed or corrected and
 * taught, and the lesson goes on). `said` is their answer, quoted for one completed or
 * corrected; an "I don't know" is not quoted, and nothing of a right answer is (the closing
 * block quotes those).
 */
function feedbackOf(
  record: ChunkTargetState["checks"][number] | undefined,
  evidence: Evidence | undefined,
  criteria: ReadonlyMap<string, string>,
  wrongIdeas: ReadonlyMap<string, string>,
  said: string,
): NotesFeedback | null {
  if (!record) return null;
  const none = { said: "", added: [] as string[], watch: "" };
  switch (record.result) {
    case "independent":
      return { ...none, kind: evidence?.assisted ? "later" : "own" };
    case "assisted": {
      const added = (evidence?.missing_criteria ?? []).flatMap((id) => criteria.get(id) ?? []);
      return { ...none, kind: "completed", said, added };
    }
    case "shown":
      if (record.misses.length && record.misses.every((miss) => miss === BLANK)) return { ...none, kind: "taught" };
      return { ...none, kind: "corrected", said, watch: wrongIdeas.get(evidence?.misconception ?? "") ?? "" };
    default:
      return null;
  }
}

/** The answers a task's reveal showed this learner, and its model answer and why it works. */
interface Revealed {
  readonly answer: string[];
  readonly model: string;
  readonly why: string;
}

/**
 * What a task showed of its answers, as the engine reveals them (`_task_reveal_items`): for a
 * worked example demonstrated, all of it; for a task tried, each attempted item's key, and
 * the task's key, transcript and model answer once every item was attempted; nothing for a
 * task whose reveal is `never`, nor for an `after_answers` task with an item unanswered. A
 * key that is the passage itself (a read-aloud's) is the passage, printed above it.
 */
function revealedOf(task: Task, attempted: ReadonlySet<string>, demonstrated: boolean): Revealed {
  const none: Revealed = { answer: [], model: "", why: "" };
  if (task.reveal === NEVER) return none;
  const count = Math.max(1, task.items.length);
  const done = (n: number) => demonstrated || attempted.has(`${task.id}:${n}`);
  const all = Array.from({ length: count }, (_, n) => n).every(done);
  if (task.reveal === AFTER_ANSWERS && task.items.length && !all) return none;
  const passage = identity(task.stimulus.text);
  const keys = task.items.flatMap((item, n) => {
    if (!done(n) || !item.key.trim()) return [];
    const label = task.items.length > 1 ? `${n + 1}. ` : "";
    const also = item.accepted.length ? ` (also: ${item.accepted.join(", ")})` : "";
    return [`${label}${item.key.trim()}${also}`];
  });
  if (task.key.trim() && (task.items.length <= 1 || all)) keys.push(task.key.trim());
  if (all && task.stimulus.hiddenText.trim()) keys.push(task.stimulus.hiddenText.trim());
  return {
    answer: dedupe(keys).filter((key) => identity(key) !== passage),
    model: all ? task.modelResponse.trim() : "",
    why: all ? task.whyItWorks.trim() : "",
  };
}

/**
 * One of the target's tasks as this learner had it (`NotesTask`), or null for one the lesson
 * never put up. Before the lesson every task is ahead, with none of its answers. Its picture
 * and its passage come first, as the board put them up before its instruction.
 */
function taskOf(task: Task, engine: Snapshot | null, mediaById: MediaById): NotesTask | null {
  const instruction = task.board.trim() || task.instruction.trim();
  if (!instruction) return null;
  const worked = task.role === WORKED;
  const attempted = new Set(engine?.taskAttempted ?? []);
  const put = engine !== null && [engine.tasksPut, engine.tasksDone, engine.taskAttempted].some((ids) => ids.includes(task.id));
  if (engine !== null && !put) return null;
  const state: NotesTask["state"] = engine === null ? "ahead"
    : attempted.has(task.id) ? "tried"
    : worked && !task.tryFirst ? "demonstrated"
    : "left";
  const revealed = state === "tried" || state === "demonstrated"
    ? revealedOf(task, attempted, state === "demonstrated")
    : { answer: [], model: "", why: "" };
  const outcome = state === "tried" ? engine?.taskOutcomes[task.id] : undefined;
  const feedback = outcome && (outcome.good.trim() || outcome.fix.trim())
    ? { good: outcome.good.trim(), fix: outcome.fix.trim() }
    : null;
  return {
    kind: "task",
    worked,
    state,
    heading: task.heading.trim(),
    images: images(task.stimulus.media, mediaById).flatMap((block) =>
      block.kind === "image" ? [{ assetId: block.assetId, title: block.title }] : []),
    passage: task.stimulus.text.trim(),
    lines: [
      ...task.stimulus.options.map((option) => option.trim()),
      ...task.items.map((item, n) => (item.prompt.trim() ? `${n + 1}. ${item.prompt.trim()}` : "")),
    ].filter(Boolean),
    instruction,
    feedback,
    ...revealed,
  };
}

/** What a part of the sheet reads of the lesson beyond its target's own state. */
interface ChunkContext {
  readonly engine: Snapshot | null;
  readonly mediaById: MediaById;
  readonly turns: readonly string[];
}

/**
 * One target of a plan of teaching chunks as the learner had it, organised as TCY's academic
 * team asked (TCY #32): what it teaches, then its examples, the learner's answers with their
 * feedback, and its practice, each group under its heading.
 *
 * What it teaches is each chunk in order, its points with their board items when it was
 * taught (its points alone when the learner showed it and it was passed over). Its examples
 * are the instances put up for its chunks (a picture with what to notice in it, the
 * document's words, an illustration of the tutor's own, labelled so) and its worked example
 * demonstrated, with its model answer and why it works. Its answers are the checks asked on
 * it, in the order of its chunks and then its own: a check is set down as the learner first
 * heard it, on its own case, once it was answered: a check the tutor wrote live as its line
 * on the board, with what a good answer shows (its criteria), the document's question in its
 * words with the document's key; each with the feedback the answer got. A later asking
 * (another case after a shown answer, fresh words after help, or a question of the tutor's
 * put on the same check) is not what the case above it and its criteria answer. Its practice
 * is the document's tasks it put up, each with its picture or passage first, the feedback
 * the attempt got and the answers the reveal showed. Without a snapshot, everything the plan
 * teaches, the document's own questions with their keys and its tasks, none with an answer
 * of its own; a live check exists only once it is asked.
 */
function chunkTargetBlocks(target: ChunkTarget, state: ChunkTargetState | null, context: ChunkContext): NotesBlock[] {
  const { engine, mediaById } = context;
  const delivered = new Set(state?.delivered ?? []);
  const instances = new Set(engine?.instancesShown ?? []);
  const statuses = new Map((state?.chunks ?? []).map((record) => [record.chunk_id, record.status]));
  const records = new Map((state?.checks ?? []).map((record) => [record.check_id, record]));
  const evidence = new Map((engine?.learningEvidence?.questions ?? []).map((entry) => [entry.question_id, entry]));
  const wrongIdeas = new Map(target.misconceptions.map((m) => [m.id, m.wrongIdea.trim()]));
  const intents = new Map<string, z.infer<typeof CheckIntentSchema>>();
  for (const chunk of target.chunks) if (chunk.check) intents.set(chunk.check.id, chunk.check);
  if (target.targetCheck) intents.set(target.targetCheck.id, target.targetCheck);
  const retiredCases = new Set(
    [...intents.values()].flatMap((check) => (check.case && retired(check.case.kind) ? [check.case.id] : [])),
  );
  const onRetired = (check: z.infer<typeof CheckIntentSchema> | null | undefined) =>
    !!check && (retired(check.case?.kind) || retiredCases.has(check.uses));
  const questions = new Map(target.documentQuestions.map((question) => [question.id, question]));
  const pictured = new Set<string>();
  const teach: NotesBlock[] = [];
  const examples: NotesBlock[] = [];
  const answers: NotesBlock[] = [];
  const practice: NotesBlock[] = [];
  const picture = (ids: readonly string[], into: NotesBlock[], caption = "") => {
    for (const block of images(ids, mediaById)) {
      if (block.kind !== "image" || pictured.has(block.assetId)) continue;
      pictured.add(block.assetId);
      into.push(caption ? { ...block, caption } : block);
    }
  };
  // A check's practice case, set down once where its check is: before the lesson, every
  // case of the plan; during it, a case that went up.
  const setCases = new Set<string>();
  const practiceCase = (check: z.infer<typeof CheckIntentSchema> | null | undefined) => {
    const found = check?.case;
    if (!found || onRetired(check) || setCases.has(found.id)) return;
    if (engine !== null && !delivered.has(found.id) && !instances.has(found.id)) return;
    setCases.add(found.id);
    if (found.media.length) picture(found.media, answers);
    else if (found.text.trim()) {
      // The case the learner worked on, never an example of the tutor's (live, 5 Nov
      // 2026, session e4a587d2: each case printed as "Example (the tutor's)").
      answers.push({ kind: "case", text: found.text.trim(), worked: engine !== null });
    }
  };
  // Their answer to a check, whole, as they gave it: the first one the check did not take
  // as right.
  const saidTo = (question: string): string => {
    const heard = words(question);
    const echo = (engine?.echoes ?? []).find((each) => !each.right && words(each.asked) === heard);
    return echo ? (wholeAnswer(echo.said, context.turns) ?? "") : "";
  };
  const feedback = (entry: CheckAsked, criteria: ReadonlyMap<string, string>) => {
    const found = feedbackOf(records.get(entry.check_id), evidence.get(entry.check_id), criteria, wrongIdeas, saidTo(entry.question));
    return found ? { feedback: found } : {};
  };
  // The document's own question with the document's key once it has been asked in the
  // session (`entry`); before that, the question alone: no question's key is printed before
  // the question is asked.
  const documentQuestion = (question: z.infer<typeof DocumentQuestionSchema>, asked: string, entry?: CheckAsked) => {
    const answer = question.key?.expected.trim() ?? "";
    if (!asked.trim() || !answer) return;
    picture(question.media, answers);
    answers.push({ kind: "check", question: asked.trim(), answer: entry ? answer : "", ...(entry ? feedback(entry, new Map()) : {}) });
  };

  // The checks asked of this target, each as first heard, once answered.
  const asked = new Map<string, CheckAsked>();
  for (const entry of engine?.checksAsked ?? []) {
    if (entry.target_id === target.id && entry.question.trim() && !asked.has(entry.check_id)) {
      asked.set(entry.check_id, entry);
    }
  }
  const answered = [...asked.values()].filter((entry) => entry.question.trim() && entry.result !== "unassessed");
  // The document's own question is set down in its words; a check the tutor wrote live, as
  // its line on the board, the question written, under its case and over what a good answer
  // shows (the whole asking, with its lead-in and its instructions, is speech), else as heard.
  const setDown = (entry: CheckAsked) => {
    const question = questions.get(entry.check_id);
    if (question) return documentQuestion(question, entry.question, entry);
    const intent = intents.get(entry.check_id) ?? null;
    if (onRetired(intent)) return;
    const shows = criteriaOf(intent);
    if (!shows.length) return;
    practiceCase(intent);
    const criteria = new Map((intent?.criteria ?? []).map((criterion) => [criterion.id, criterion.says.trim()]));
    answers.push({
      kind: "check",
      question: (entry.line.trim() || entry.question).trim(),
      answer: "",
      shows,
      ...feedback(entry, criteria),
    });
  };

  const chunkIds = new Set(target.chunks.map((chunk) => chunk.id));
  for (const chunk of target.chunks) {
    const taught = engine === null || delivered.has(chunk.id);
    const passedOver = !taught && PASSED_OVER.has(statuses.get(chunk.id) ?? "");
    for (const point of taught || passedOver ? chunk.points : []) {
      if (point.text.trim()) teach.push({ kind: "rule", text: point.text.trim() });
      if (!taught) continue;
      for (const item of point.board) {
        const block = boardBlock(item);
        if (block) teach.push(block);
      }
    }
    for (const example of chunk.examples) {
      if (retired(example.kind)) continue;
      if (engine !== null && !delivered.has(example.id) && !instances.has(example.id)) continue;
      if (example.media.length) picture(example.media, examples, example.use.trim());
      else if (example.text.trim()) {
        // The tutor's own illustration of an idea (`enums.exampleKind`) is set down as the tutor's.
        examples.push({ kind: "example", text: example.text.trim(), use: example.use.trim(), made: example.kind === ILLUSTRATION });
      }
    }
    if (engine === null) {
      practiceCase(chunk.check);
      for (const question of target.documentQuestions) {
        if (question.chunk === chunk.id) documentQuestion(question, question.prompt);
      }
    } else {
      for (const entry of answered) if (entry.chunk_id === chunk.id) setDown(entry);
    }
  }
  if (engine === null) {
    practiceCase(target.targetCheck);
    for (const question of target.documentQuestions) {
      if (!chunkIds.has(question.chunk)) documentQuestion(question, question.prompt);
    }
  } else {
    for (const entry of answered) if (!entry.chunk_id || !chunkIds.has(entry.chunk_id)) setDown(entry);
  }
  // A worked example demonstrated is one of the part's examples; every other task is its practice.
  for (const task of target.tasks) {
    const block = taskOf(task, engine, mediaById);
    if (block) (block.state === "demonstrated" || (block.state === "ahead" && block.worked && !task.tryFirst) ? examples : practice).push(block);
  }
  return [
    ...teach,
    ...grouped(GROUPS.examples, examples),
    ...grouped(engine === null ? GROUPS.questions : GROUPS.answers, answers),
    ...grouped(GROUPS.practice, practice),
  ];
}

/**
 * The sheet of a plan of teaching chunks (`BlueprintV3`). A target is reached once anything
 * of it was taught or asked, or one of its tasks was put up (live, 12 Nov 2026, lab Describe
 * Image: the learner's "another one" after the process diagram ran the maps task of the next
 * part, which the lesson had not reached).
 */
function buildFromChunks(plan: NotesChunkPlan, input: NotesInput): NotesDocument {
  const engine = input.engine === null || input.engine === undefined ? null : ChunksSnapshotSchema.parse(input.engine);
  const context: ChunkContext = { engine, mediaById: mediaOf(plan.media), turns: input.learnerTurns ?? [] };
  const states = new Map((engine?.targets?.targets ?? []).map((state) => [state.target_id, state]));
  const put = new Set([...(engine?.tasksPut ?? []), ...(engine?.tasksDone ?? []), ...(engine?.taskAttempted ?? [])]);
  return sheetOf(
    plan,
    input,
    engine,
    states,
    (target, state) =>
      target.tasks.some((task) => put.has(task.id)) ||
      (state !== null && state.status !== "unseen" &&
        (state.delivered.length > 0 || state.checks.length > 0 || state.chunks.some((chunk) => chunk.status !== "unseen"))),
    (target, state) => chunkTargetBlocks(target, state, context),
  );
}

/** The sheet of an earlier segment-shaped plan, for a session that was taught one. */
function buildFromSegments(input: NotesInput): NotesDocument {
  const blueprint = NotesBlueprintSchema.parse(input.blueprint);
  const engine = input.engine === null || input.engine === undefined ? null : EngineSnapshotSchema.parse(input.engine);
  const mediaById = new Map(blueprint.media.map((m) => [m.id, { assetId: m.assetId, title: m.title, kind: m.kind }]));

  const sections: NotesSection[] = [];
  const nextTime: string[] = [];
  const practise: string[] = [];
  blueprint.segments.forEach((segment, index) => {
    // A part's title is the document's own heading, or none: a part with no heading is
    // named in the notes by its idea.
    const name = segment.title.trim() || segment.keyIdea.trim();
    const outcome = engine?.outcomes[segment.id]?.result ?? "";
    const taughtSteps = engine ? (engine.said[segment.id] ?? []).length : segment.steps.length;
    const briefed = engine !== null && (outcome === "known" || engine.known.includes(segment.id));
    if (engine && taughtSteps === 0 && !briefed) {
      nextTime.push(name);
      return;
    }
    if (outcome === "shown" || outcome === "skipped") practise.push(name);
    const checksAsked = engine === null || outcome !== "";
    const blocks = briefed && taughtSteps === 0
      ? [{ kind: "rule", text: segment.keyIdea.trim() || firstLine(segment.steps[0]?.point ?? "") } as NotesBlock].filter((b) => b.kind === "rule" && b.text)
      : sectionBlocks(segment, mediaById, Math.max(1, taughtSteps), checksAsked, engine !== null);
    sections.push({
      number: index + 1,
      title: name,
      objective: segment.objective,
      keyIdea: segment.keyIdea,
      status: briefed && taughtSteps === 0 ? "briefed" : "taught",
      outcome: briefed && taughtSteps === 0 ? "You already had this one, so it was only briefed." : "",
      blocks,
    });
  });

  return {
    title: blueprint.title.trim() || "Lesson notes",
    subtitle: blueprint.subtitle.trim(),
    learner: (input.learnerName ?? "").trim(),
    date: dateOf(input.date),
    bigIdea: blueprint.goal.trim(),
    sections,
    ownNotes: ownNotesOf(engine?.adhocTexts ?? [], sections),
    closing: closingOf(engine?.echoes ?? [], practise, nextTime, input.learnerTurns ?? []),
  };
}
