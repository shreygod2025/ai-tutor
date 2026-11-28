/**
 * A plan of learning targets (`schemaVersion` 2, as earlier sessions keep it) for the
 * notes tests: a skipped title section, a section taught by one target with two explain
 * points, a picture, a board note and both kinds of example, and a section taught by two
 * targets, one with a document task. Its engine snapshot is what `LessonEngine.snapshot` checkpoints.
 */
import { LIMITS } from "@tutor/contracts";

const board = (id: string, text: string) => ({
  id, kind: "note", title: "", text, lines: [], steps: [], headers: [], rows: [], groups: [], highlight: "steady", circle: "",
});

export const THOUGHT_GROUPS = {
  schemaVersion: LIMITS.lesson.blueprintSchemaVersion,
  compilerVersion: LIMITS.lesson.compilerVersion,
  pedagogyVersion: "test",
  sourceDigest: "d".repeat(64),
  title: "Read Aloud",
  subtitle: "Reading in thought groups",
  goal: "Read a passage at a steady pace, pausing between thought groups.",
  gist: "",
  locale: "en",
  sections: [
    { blockIds: ["b1"], heading: "PTE Read Aloud", treatment: "skip", reason: "the title", targetIds: [] },
    { blockIds: ["b2"], heading: "Not a race", treatment: "in_depth", reason: "the core idea", targetIds: ["t1"] },
    { blockIds: ["b3", "b4"], heading: "Thought groups", treatment: "in_depth", reason: "the method", targetIds: ["t2", "t3"] },
  ],
  targets: [
    {
      id: "t1",
      kind: "concept",
      capability: "Explain why fluency is a steady pace, not speed",
      evidence: "says pace, not speed",
      displayTitle: "Not a race",
      sources: [{ blockId: "b2", role: "teach" }],
      explain: [
        { id: "t1p1", point: "Fluency means a steady pace, not speaking fast.", cites: ["b2"], board: [board("t1b1", "Fluency = steady pace")], media: ["M1"] },
        { id: "t1p2", point: "Rushing hides the words the examiner listens for.", cites: ["b2"], board: [], media: [] },
      ],
      examples: [
        { text: "Astronomy is a multifaceted scientific discipline", origin: "source", cites: ["b2"], use: "Notice the flow.", point: "t1p1" },
        { text: "I walk home / after school.", origin: "illustrative", cites: ["b2"], use: "", point: "" },
      ],
      items: [
        { id: "t1e", stage: "entry", origin: "grounded", kind: "explain", prompt: "What does fluency mean?", key: { expected: "A steady pace", cites: ["b2"] } },
        { id: "t1g", stage: "guided", origin: "grounded", kind: "explain", prompt: "Why is fluency not speed?", key: { expected: "Because a steady pace keeps every word clear", cites: ["b2"] } },
        { id: "t1i", stage: "independent", origin: "illustrative", kind: "predict", prompt: "Read: I like tea.", key: { expected: "I like tea", cites: ["b2"] } },
      ],
      misconceptions: [],
      tasks: [],
    },
    {
      id: "t2",
      kind: "skill",
      capability: "Mark the thought groups in a sentence",
      evidence: "marks the pauses",
      displayTitle: "Thought groups",
      sources: [{ blockId: "b3", role: "teach" }],
      explain: [{ id: "t2p1", point: "A thought group is words said together as one idea.", cites: ["b3"], board: [], media: [] }],
      examples: [],
      items: [
        { id: "t2m", stage: "mastery", origin: "source", kind: "produce", prompt: "Mark the pauses: The train left early.", key: { expected: "The train / left early.", cites: ["b3"] } },
      ],
      misconceptions: [],
      tasks: [
        {
          id: "task1", kind: "read_aloud", heading: "Practice Task 1", instruction: "Read the passage aloud.\nYou have 40 seconds.",
          key: "", modelResponse: "Climate change / is a pressing issue.", reveal: "after_attempt",
        },
        { id: "task2", kind: "read_aloud", heading: "Practice Task 2", instruction: "Read it again.", key: "secret", modelResponse: "", reveal: "never" },
      ],
    },
    {
      id: "t3",
      kind: "skill",
      capability: "Pause at punctuation",
      evidence: "pauses at commas",
      displayTitle: "Pauses at punctuation",
      sources: [{ blockId: "b4", role: "teach" }],
      explain: [{ id: "t3p1", point: "A comma is a short pause.", cites: ["b4"], board: [], media: [] }],
      examples: [],
      items: [],
      misconceptions: [],
      tasks: [],
    },
  ],
  media: [{ id: "M1", kind: "image", assetId: "asset-chart", title: "Image 1", about: "a bar chart" }],
};

const state = (target_id: string, status: string, delivered: string[], items: { item_id: string; result: string }[], flags: string[] = []) => ({
  target_id, status, stage: "done", item_id: null, pending: "", delivered,
  items: items.map((item) => ({ stage: "guided", attempts: 1, helped: false, misses: [], ...item })),
  remediation: [], return_to: null, confirmations: 0, flags, retrievals: [], started_at: 0, closed_at: null,
});

/** The engine's snapshot partway through: t1 taught and checked with help, t2 begun, t3 not reached. */
export const THOUGHT_GROUPS_SNAPSHOT = {
  schemaVersion: LIMITS.lesson.blueprintSchemaVersion,
  index: 1,
  stage: "explain",
  targets: {
    policyVersion: "test",
    targets: [
      state("t1", "assisted", ["t1p1", "example:0", "t1p2", "example:1"], [{ item_id: "t1g", result: "assisted" }], ["retrieve"]),
      state("t2", "in_progress", ["t2p1"], [{ item_id: "t2m", result: "unassessed" }]),
      state("t3", "unseen", [], []),
    ],
  },
  tasksDone: [],
  echoes: [
    { title: "Not a race", said: "steady, not fast", right: true, used: false },
    { title: "Not a race", said: "faster is better", right: false, used: false },
  ],
  adhocTexts: ["Pause at commas"],
};
