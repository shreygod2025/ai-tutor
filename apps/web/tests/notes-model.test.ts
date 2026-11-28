/**
 * The notes model (acceptance check 9): the sheet is the lesson the learner had, built
 * from the plan and the engine's snapshot, with the answers only to what was asked. A plan
 * of learning targets with explain points and an earlier segment-shaped plan, which older
 * sessions keep, both give a full sheet. The plan of teaching chunks the worker teaches is
 * `notes-chunks.test.ts`'s.
 */
import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

import { buildNotesDocument } from "@/lib/notes/notesModel";
import { repoPath } from "@/lib/repoRoot";

import { ARTICLES } from "./support/articles";
import { THOUGHT_GROUPS, THOUGHT_GROUPS_SNAPSHOT } from "./support/thoughtGroups";

const DATE = new Date(2026, 10, 3);

describe("the notes of a plan of learning targets", () => {
  it("is the whole plan before the lesson begins: every section taught, its points, board, pictures, examples and questions, no key before it is asked", () => {
    const doc = buildNotesDocument({ blueprint: THOUGHT_GROUPS, engine: null, learnerName: "Asha", date: DATE });
    expect(doc.title).toBe("Read Aloud");
    expect(doc.subtitle).toBe("Reading in thought groups");
    expect(doc.bigIdea).toMatch(/steady pace/);
    // The skipped title section is no part of the sheet.
    // One part per target, in the order the sections name them: two targets teach the
    // second section, and each is a part of its own.
    expect(doc.sections.map((s) => [s.number, s.title])).toEqual([[1, "Not a race"], [2, "Thought groups"], [3, "Pauses at punctuation"]]);
    const [race, groups, pauses] = doc.sections;
    expect(race.objective).toBe("Explain why fluency is a steady pace, not speed");
    expect(race.blocks.map((b) => b.kind)).toEqual(["rule", "image", "note", "example", "rule", "example", "check"]);
    expect(race.blocks[1]).toEqual({ kind: "image", assetId: "asset-chart", title: "Image 1" });
    expect(race.blocks[2]).toEqual({ kind: "note", text: "Fluency = steady pace", marks: [{ kind: "highlight", text: "steady" }] });
    expect(race.blocks[3]).toEqual({ kind: "example", text: "Astronomy is a multifaceted scientific discipline", use: "Notice the flow.", made: false });
    expect(race.blocks[5]).toMatchObject({ kind: "example", made: true });
    // The entry check and the illustrative drill are no quick check; the guided one is, with its answer.
    // Nothing is asked before the lesson: the question is listed, its key is not.
    expect(race.blocks[6]).toEqual({ kind: "check", question: "Why is fluency not speed?", answer: "" });
    // Each part has its own goal; a task is listed with no answer, a task never revealed is not.
    expect(groups.objective).toBe("Mark the thought groups in a sentence");
    expect(groups.blocks).toEqual([
      { kind: "rule", text: "A thought group is words said together as one idea." },
      { kind: "check", question: "Mark the pauses: The train left early.", answer: "" },
      { kind: "check", question: "Practice Task 1", answer: "" },
    ]);
    expect(pauses.objective).toBe("Pause at punctuation");
    expect(pauses.blocks).toEqual([{ kind: "rule", text: "A comma is a short pause." }]);
    expect(JSON.stringify(doc)).not.toContain("secret");
    expect(doc.closing).toEqual({ saidWell: [], practise: [], nextTime: [] });
  });

  it("holds what this learner was taught and asked, and lists the rest for next time", () => {
    const doc = buildNotesDocument({ blueprint: THOUGHT_GROUPS, engine: THOUGHT_GROUPS_SNAPSHOT, learnerName: null, date: DATE });
    const [race, groups] = doc.sections;
    expect(race.blocks.map((b) => b.kind)).toEqual(["rule", "image", "note", "example", "rule", "example", "check"]);
    // The question still open has no answer on the sheet, and the task not run is not there.
    expect(groups.blocks).toEqual([{ kind: "rule", text: "A thought group is words said together as one idea." }]);
    expect(groups.objective).toBe("Mark the thought groups in a sentence");
    expect(doc.closing.nextTime).toEqual(["Pauses at punctuation"]);
    // What to practise is the plan's parts, never the learner's own words.
    expect(doc.closing.practise).toEqual(["Not a race"]);
    expect(doc.closing.saidWell.map((s) => s.said)).toEqual(["steady, not fast"]);
    expect(doc.ownNotes).toEqual(["Pause at commas"]);
    // Each part says what happened to it.
    expect(race.outcome).toBe("Mastered with help.");
    expect(groups.outcome).toBe("Begun, not finished.");
    expect(race.status).toBe("taught");
  });

  it("prints a note of the tutor's own once: never again under \"Also on the board\" when the sheet prints it above", () => {
    // Live, 5 Nov 2026 (session 99897a8e): the tutor wrote an example already up as one of
    // its own; the board refused it, and the sheet printed it in its part and in the aside.
    const engine = { ...THOUGHT_GROUPS_SNAPSHOT, adhocTexts: ["astronomy is a multifaceted, scientific discipline.", "Pause at commas", "Pause at commas"] };
    const doc = buildNotesDocument({ blueprint: THOUGHT_GROUPS, engine, learnerName: null, date: DATE });
    expect(doc.sections[0].blocks).toContainEqual(expect.objectContaining({ kind: "example", text: "Astronomy is a multifaceted scientific discipline" }));
    expect(doc.ownNotes).toEqual(["Pause at commas"]);
  });

  it("says what a target is about when the learner already knew it, and that they mastered it on their own", () => {
    const engine = {
      ...THOUGHT_GROUPS_SNAPSHOT,
      targets: {
        policyVersion: "test",
        targets: [
          { ...THOUGHT_GROUPS_SNAPSHOT.targets.targets[0], status: "mastered", delivered: [], items: [{ item_id: "t1g", stage: "independent", attempts: 1, helped: false, misses: [], result: "independent" }], flags: ["expert"] },
        ],
      },
    };
    const doc = buildNotesDocument({ blueprint: THOUGHT_GROUPS, engine, learnerName: null, date: DATE });
    expect(doc.sections).toHaveLength(1);
    // Not "briefed": the plan teaches it in depth; the learner had it.
    expect(doc.sections[0].status).toBe("taught");
    expect(doc.sections[0].outcome).toBe("Mastered on your own.");
    // Its goal says what it is about; no rule repeats it.
    expect(doc.sections[0].objective).toBe("Explain why fluency is a steady pace, not speed");
    expect(doc.sections[0].blocks).toEqual([
      { kind: "check", question: "Why is fluency not speed?", answer: "Because a steady pace keeps every word clear" },
    ]);
    expect(doc.closing.nextTime).toEqual(["Thought groups", "Pauses at punctuation"]);
  });

  it("briefs only a part the plan treats as brief", () => {
    const brief = {
      ...THOUGHT_GROUPS,
      sections: THOUGHT_GROUPS.sections.map((section) =>
        section.heading === "Not a race" ? { ...section, treatment: "brief" } : section,
      ),
    };
    const doc = buildNotesDocument({ blueprint: brief, engine: null, learnerName: null, date: DATE });
    expect(doc.sections.map((section) => [section.title, section.status])).toEqual([
      ["Not a race", "briefed"],
      ["Thought groups", "taught"],
      ["Pauses at punctuation", "taught"],
    ]);
  });

  // Live, 3 Nov 2026 (run15): the learner needed six turns on the first part, answering
  // "I don't know." and "Speaking and reading." on the way, and the sheet called the part
  // briefed, listed those two replies to practise, and quoted the right answers cut at the
  // engine's echo length.
  it("labels a part by what happened, practises only the plan's parts, and quotes answers whole", () => {
    const opening = "A short text appears, I prepare for about 30 to 40 seconds, and after the tone I read";
    const turns = [
      "Keeping a steady flow. I stumble on long words and then I stop and restart.",
      `${opening} it aloud once.`,
      "I don't know.",
      "Speaking and reading.",
      "It shows I can recognise the written words and turn them into clear, fluent speech, so it counts for both.",
      "The swallowed syllable lowers Pronunciation, the long pause lowers Oral Fluency, and the skipped word lowers Content.",
    ];
    const engine = {
      ...THOUGHT_GROUPS_SNAPSHOT,
      targets: {
        policyVersion: "test",
        targets: [
          {
            ...THOUGHT_GROUPS_SNAPSHOT.targets.targets[0],
            status: "assisted",
            delivered: [],
            flags: ["expert", "retrieve"],
            items: [
              { item_id: "t1e", stage: "entry", attempts: 1, helped: false, misses: [], result: "independent" },
              { item_id: "t1g", stage: "guided", attempts: 3, helped: true, misses: ["blank", "partial"], result: "assisted" },
            ],
          },
        ],
      },
      echoes: [
        { title: "Not a race", said: opening, right: true, used: false },
        { title: "Not a race", said: "I don't know.", right: false, used: false },
        { title: "Not a race", said: "Speaking and reading.", right: false, used: false },
        { title: "Not a race", said: "It shows I can recognise the written words and turn them into clear, fluent speech, so it counts", right: true, used: false },
        { title: "Not a race", said: "The swallowed syllable lowers Pronunciation, the long pause lowers Oral Fluency, and the skipped word lowers Content.", right: true, used: false },
      ],
    };
    const doc = buildNotesDocument({ blueprint: THOUGHT_GROUPS, engine, learnerName: "Asha", date: DATE, learnerTurns: turns });
    expect(doc.sections[0].status).toBe("taught");
    expect(doc.sections[0].outcome).toBe("Mastered with help.");
    expect(doc.closing.practise).toEqual(["Not a race"]);
    expect(doc.closing.saidWell.map((s) => s.said)).toEqual([turns[1], turns[4], turns[5]]);

    // With no journal (an erased session, an old one): a cut answer is quoted to its last
    // whole sentence, or not at all.
    const bare = buildNotesDocument({ blueprint: THOUGHT_GROUPS, engine, learnerName: "Asha", date: DATE });
    expect(bare.closing.saidWell.map((s) => s.said)).toEqual([turns[5]]);
    const twoSentences = { ...engine, echoes: [{ title: "Not a race", said: "Content counts the words. Oral Fluency is the rhythm and the rate of the reading that the learner", right: true, used: false }] };
    expect(buildNotesDocument({ blueprint: THOUGHT_GROUPS, engine: twoSentences, learnerName: null, date: DATE }).closing.saidWell)
      .toEqual([{ said: "Content counts the words.", asked: "" }]);
  });

  it("reads a plan of learning targets as an earlier session was taught it", () => {
    // The real-path harness's lesson as it was before the redesign (schemaVersion 2): the
    // shape the sessions taught before it keep, which their notes are still built from.
    const plan = JSON.parse(readFileSync(repoPath("apps/web/tests/fixtures/plan-v2.json"), "utf8"));
    const doc = buildNotesDocument({ blueprint: plan, engine: null, learnerName: null, date: DATE });
    const points = plan.targets.flatMap((t: { explain: { point: string }[] }) => t.explain.map((p) => p.point));
    const rules = doc.sections.flatMap((s) => s.blocks).filter((b) => b.kind === "rule").map((b) => b.kind === "rule" && b.text);
    expect(doc.sections.length).toBeGreaterThan(0);
    expect(rules).toEqual(points);
  });
});

const SNAPSHOT = {
  said: { s1: ["point one", "point two"], s2: ["point"] },
  outcomes: { s1: { result: "independent" }, s2: { result: "shown" }, s3: { result: "" } },
  known: [],
  dropped: [],
  echoes: [
    { title: "A & An: One of Many", said: "an MBA because it sounds like em", right: true },
    { title: "The: The One We Both Know", said: "because the dog is new", right: false },
  ],
  adhocTexts: ["An hour: silent h"],
};

describe("the notes document", () => {
  it("is the whole plan before the lesson begins", () => {
    const doc = buildNotesDocument({ blueprint: ARTICLES, engine: null, learnerName: "Asha", date: new Date(2026, 9, 9) });
    expect(doc.title).toBe("English Articles: A, An, & The");
    expect(doc.bigIdea).toMatch(/pointers/);
    expect(doc.learner).toBe("Asha");
    expect(doc.sections.map((s) => s.title)).toEqual(["A & An: One of Many", "The: The One We Both Know", "No Article"]);
    expect(doc.closing.nextTime).toEqual([]);
  });

  it("holds what was taught, in order, with the board's marks and the answers to what was asked", () => {
    const doc = buildNotesDocument({ blueprint: ARTICLES, engine: SNAPSHOT, learnerName: null, date: new Date(2026, 9, 9) });
    const [first, second] = doc.sections;
    expect(doc.sections).toHaveLength(2);
    expect(first.number).toBe(1);
    expect(first.blocks.map((b) => b.kind)).toEqual(["rule", "note", "rule", "note", "table", "example", "check"]);
    const golden = first.blocks[3];
    expect(golden.kind === "note" && golden.marks).toEqual([{ kind: "circle", text: "SOUND" }]);
    const table = first.blocks[4];
    expect(table.kind === "table" && table.rows[1]).toEqual(["Hour", "An", "The 'h' is silent"]);
    const check = first.blocks[6];
    expect(check.kind === "check" && check.answer).toMatch(/An MBA/);
    // A check-in has no answer and is never a quick check on the sheet.
    expect(first.blocks.filter((b) => b.kind === "check")).toHaveLength(1);
    expect(second.blocks.map((b) => b.kind)).toEqual(["rule", "note", "example", "check"]);
  });

  it("lists the unreached part for next time, the shown part to practise, and the learner's right answers", () => {
    const doc = buildNotesDocument({ blueprint: ARTICLES, engine: SNAPSHOT, learnerName: null, date: new Date(2026, 9, 9) });
    expect(doc.closing.nextTime).toEqual(["No Article"]);
    // The part to practise by its name; a wrong answer of the learner's is not a topic.
    expect(doc.closing.practise).toEqual(["The: The One We Both Know"]);
    expect(doc.closing.saidWell.map((s) => s.said)).toEqual(["an MBA because it sounds like em"]);
    expect(doc.ownNotes).toEqual(["An hour: silent h"]);
  });

  it("briefs a part the learner showed they already knew instead of teaching it", () => {
    const engine = { ...SNAPSHOT, said: { s1: ["point one", "point two"] }, outcomes: { s1: { result: "independent" }, s2: { result: "known" } }, known: ["s2"] };
    const doc = buildNotesDocument({ blueprint: ARTICLES, engine, learnerName: null, date: new Date(2026, 9, 9) });
    const briefed = doc.sections.find((s) => s.title.startsWith("The:"));
    expect(briefed?.status).toBe("briefed");
    expect(briefed?.blocks).toEqual([{ kind: "rule", text: "The points at a specific thing both speaker and listener know." }]);
    expect(doc.closing.nextTime).toEqual(["No Article"]);
  });

  it("refuses a blueprint that is not one", () => {
    expect(() => buildNotesDocument({ blueprint: { segments: "no" }, engine: null, learnerName: null, date: new Date() })).toThrow();
  });
});
