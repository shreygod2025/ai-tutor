/**
 * A batch drawn as its words are heard carries the time those words take (its rows'
 * `revealMs`): the pen writes the batch one shape after another, the hand's travel and its
 * bullets and rules included, and paces it to end with its words. When the pen is still
 * busy with earlier ink by more than `penCatchUpMs`, it catches up by writing faster, never
 * more than `penMaxSpeedup` times: nothing snaps. Pictures are never on the pen's queue.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LIMITS } from "@tutor/contracts";
import type { NormalizedTutorCommand } from "@/lib/canvas/CanvasPort";
import { shapePhases } from "@/lib/canvas/boardHand";
import {
  fastestInkMs,
  NativeSvgCanvasApplier,
  NativeSvgStore,
  revealDurationMs,
  shapeInkMs,
  textInkMs,
  type FrameScheduler,
  type NativeShape,
} from "@/lib/canvas/NativeSvgAdapter";

/** Never fires on its own; the test drives frames with flushFrame(). */
const manual: FrameScheduler = { request: () => 1, cancel: () => {}, now: () => 0 };
/** Long enough that its estimate is the reveal cap. */
const LONG = "x".repeat(LIMITS.canvas.maxTextLength / 4);
const TRAVEL = LIMITS.canvas.penTravelMs;
const FASTEST = LIMITS.canvas.penMaxSpeedup;

function item(batchId: string, index: number, command: Record<string, unknown>): NormalizedTutorCommand {
  return {
    command: command as never,
    meta: { batchId, commandIndex: index, syncEpochUs: "1", audioSegmentId: "seg_1" },
  };
}
const note = (text: string, extra: Record<string, unknown> = {}) => ({ op: "text", text, x: 10, y: 30, ...extra });
/** A list's bullet: a small ring the pen draws before the row (about 40 ms at the pen's pace). */
const bullet = { op: "ellipse", x: 20, y: 40, w: 12, h: 12 };
/** A table cell's rule: an outline the pen draws (about 1.3 s at the pen's pace). */
const rule = { op: "rect", x: 20, y: 40, w: 400, h: 224 };

function logged(spy: ReturnType<typeof vi.spyOn>, event: string): Record<string, unknown>[] {
  return spy.mock.calls
    .filter((call: unknown[]) => call[0] === "[tutor]" && call[1] === event)
    .map((call: unknown[]) => call[2] as Record<string, unknown>);
}

const startOf = (shape: NativeShape) => shape.committedAtMs ?? 0;
const inkOf = (shape: NativeShape) => revealDurationMs(shape.command, shape.revealDurationMs);
const endOf = (shape: NativeShape) => startOf(shape) + inkOf(shape);

/** One pen: no two handwritten shapes are written at once. */
function expectOnePen(shapes: readonly NativeShape[]): void {
  const pen = shapes.filter((shape) => shape.command.op !== "image").sort((a, b) => startOf(a) - startOf(b));
  for (let index = 1; index < pen.length; index += 1) {
    expect(startOf(pen[index])).toBeGreaterThanOrEqual(endOf(pen[index - 1]) - 1e-6);
  }
}

/** Nothing snaps: every shape takes at least `fastestInkMs`, at most `penMaxSpeedup` times faster than its own time. */
function expectNoSnap(shapes: readonly NativeShape[]): void {
  for (const shape of shapes) {
    expect(inkOf(shape)).toBeGreaterThanOrEqual(fastestInkMs(shape.command) - 1e-6);
    expect(inkOf(shape)).toBeGreaterThanOrEqual(revealDurationMs(shape.command) / FASTEST - 1e-6);
  }
}

type Row = readonly ["row", number, number] | readonly ["bullet"] | readonly ["rule"];

/**
 * The board of a local session on 969098e (10 Nov 2026, cc1fbcd4, Describe Image), as its
 * browser ledger recorded it: when each batch arrived (seconds) and its shapes, a text row
 * by its characters and `revealMs`. Each row's `revealMs` there was the whole rest of its
 * sentence; 19 of 46 shapes found the pen behind (median 2.5 s, at most 4.6 s), and 17 rows
 * meant to take more than a second were squeezed into about 200 ms.
 */
const MEASURED: readonly (readonly [number, readonly Row[]])[] = [
  [52.45, [["row", 28, 1678], ["row", 56, 3357]]],
  [57.74, [["row", 11, 1613], ["bullet"], ["row", 21, 3080]]],
  [62.68, [["bullet"], ["row", 29, 3248], ["bullet"], ["row", 19, 2128]]],
  [68.31, [["bullet"], ["row", 19, 2457], ["bullet"], ["row", 14, 1810]]],
  [78.61, [["row", 25, 2271], ["row", 37, 3361]]],
  // "That visual can be a graph, a chart, a table, a map, a diagram or a photograph.":
  // a token before each item, each row over the rest of the sentence.
  [86.5, [["row", 16, 4002], ["bullet"], ["row", 5, 1250]]],
  [87.25, [["bullet"], ["row", 5, 4502]]],
  [88.0, [["bullet"], ["row", 5, 3752]]],
  [88.75, [["bullet"], ["row", 3, 3001]]],
  [89.76, [["bullet"], ["row", 7, 2501]]],
  [91.05, [["bullet"], ["row", 10, 1251]]],
  // "So here is the job, in two columns.": a table, three rows and eight cell rules.
  [92.0, [["row", 7, 1226], ["rule"], ["rule"], ["row", 8, 1401], ["row", 4, 701], ["rule"], ["rule"], ["rule"], ["rule"], ["rule"], ["rule"]]],
  // One sentence, two notes.
  [98.8, [["row", 22, 6197]]],
  [103.42, [["row", 20, 1914]]],
  [107.32, [["row", 20, 2130]]],
  [112.23, [["row", 28, 2901]]],
  [120.12, [["row", 56, 3498], ["row", 56, 3498]]],
];

/**
 * The same board as the worker now times it: a row's words end where its sentence's next
 * token is (`SpeechMarkerTimeline.window`), so the six list rows share their sentence and
 * the first of the two notes ends where the second is due.
 */
function wordsToTheNextToken(measured: typeof MEASURED): typeof MEASURED {
  const rest = [5252, 4502, 3752, 3001, 2501, 1251];
  const rows = (batch: readonly Row[]) => batch.filter((row): row is ["row", number, number] => row[0] === "row");
  return measured.map(([at, batch], index) => {
    const listed = index - 5;
    const windowMs = listed >= 0 && listed < rest.length
      ? rest[listed] - (rest[listed + 1] ?? 0)
      : index === 12 ? 6197 - 1914 : null;
    if (windowMs === null) return [at, batch] as const;
    const chars = rows(batch).reduce((total, row) => total + row[1], 0);
    return [at, batch.map((row) => (row[0] === "row" ? ["row", row[1], Math.round((windowMs * row[1]) / chars)] as const : row))] as const;
  });
}

function command(row: Row, index: number): Record<string, unknown> {
  if (row[0] === "bullet") return { ...bullet, y: 40 + index * 40 };
  if (row[0] === "rule") return rule;
  return note("w".repeat(row[1]), { y: 60 + index * 40, revealMs: row[2] });
}

/** Replays `board` through a fresh pen, each batch committed the moment it arrives. */
function replay(board: typeof MEASURED, setNow: (ms: number) => void) {
  const store = new NativeSvgStore();
  const applier = new NativeSvgCanvasApplier(store, manual);
  const first = board[0][0];
  const batches = board.map(([at, rows], index) => {
    const arrivedMs = Math.round((at - first) * 1000);
    setNow(arrivedMs);
    applier.applyCommands(rows.map((row, place) => item(`b${index}`, place, command(row, place))));
    applier.flushFrame();
    const windowMs = rows.reduce((total, row) => total + (row[0] === "row" ? row[2] : 0), 0);
    return { batchId: `b${index}`, arrivedMs, windowMs };
  });
  const shapes = store.snapshot();
  return batches.map((batch) => {
    const own = shapes.filter((shape) => shape.batchId === batch.batchId);
    return { ...batch, own, startsMs: Math.min(...own.map(startOf)), endsMs: Math.max(...own.map(endOf)) };
  });
}

describe("the pen keeps to the voice", () => {
  let now = 0;
  let info: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    now = 0;
    vi.spyOn(Date, "now").mockImplementation(() => now);
    info = vi.spyOn(console, "info").mockImplementation(() => {});
  });
  afterEach(() => vi.restoreAllMocks());

  it("writes a note over its measured words instead of the character estimate", () => {
    const measured = note("Fluency means a steady, unhurried pace.", { revealMs: 1750 });
    expect(revealDurationMs(note(LONG) as never)).toBe(LIMITS.canvas.inkRevealMaxMs);
    expect(revealDurationMs(measured as never)).toBe(1750);
    // A mark fits inside the span: the letters take what the mark leaves.
    const marked = note("Fluency means a steady pace", { revealMs: 1750, marks: [{ kind: "highlight", text: "steady pace" }] });
    expect(revealDurationMs(marked as never)).toBe(1750);
    expect(textInkMs(marked as never, 1750)).toBeLessThan(1750);
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manual);
    applier.applyCommands([item("measured", 0, measured), item("later", 0, note("next"))]);
    applier.flushFrame();
    const [first, second] = store.snapshot();
    expect(shapeInkMs(first)).toBe(1750);
    expect(first.revealDurationMs).toBeUndefined();
    // Ink without `revealMs` keeps the pen's own pace, after the hand's travel.
    expect(second.committedAtMs).toBe(1750 + TRAVEL);
    expect(second.revealDurationMs).toBeUndefined();
    const commits = logged(info, "ink.commit");
    expect(commits[0]).toMatchObject({ startsAtMs: 0, durationMs: 1750, revealMs: 1750 });
    expect(commits[1]).toMatchObject({ revealMs: null });
    // The hand writes it over the same span.
    const phases = shapePhases(first);
    expect(phases.at(-1)?.endMs).toBeCloseTo(1750, 6);
  });

  it("writes a batch's rows one after another, bullet and travel inside its words, the first never snapped", () => {
    // Measured (cc1fbcd4): a row, a bullet, a row, over 1613 + 3080 ms of words. The second
    // row found the pen "behind" by the first and squeezed it into 186 ms.
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manual);
    const rows = [note("w".repeat(11), { revealMs: 1613 }), bullet, note("w".repeat(21), { y: 70, revealMs: 3080 })];
    applier.applyCommands(rows.map((row, index) => item("list", index, row)));
    applier.flushFrame();
    const [first, dot, second] = store.snapshot();
    const windowMs = 1613 + 3080;
    const ownMs = rows.reduce((total, row) => total + revealDurationMs(row as never), 0) + 2 * TRAVEL;
    const speed = ownMs / windowMs;
    expect(speed).toBeGreaterThan(1);
    expect(speed).toBeLessThan(FASTEST);
    // In order, a hand's travel apart, at one pace...
    expect(first.committedAtMs).toBe(0);
    expect(inkOf(first)).toBeCloseTo(1613 / speed, 6);
    expect(startOf(dot)).toBeCloseTo(endOf(first) + TRAVEL / speed, 6);
    expect(startOf(second)).toBeCloseTo(endOf(dot) + TRAVEL / speed, 6);
    expect(inkOf(second)).toBeCloseTo(3080 / speed, 6);
    // ...ending with its words, and the pen never thought itself behind.
    expect(endOf(second)).toBeCloseTo(windowMs, 6);
    expect(logged(info, "ink.catch_up")).toHaveLength(0);
    expectOnePen(store.snapshot());
    expectNoSnap(store.snapshot());
    // The ledger carries each shape's paced window.
    const commits = logged(info, "ink.commit");
    expect(commits.map((commit) => commit.startsAtMs)).toEqual([first, dot, second].map((shape) => Math.round(startOf(shape))));
    expect(commits[2]).toMatchObject({ durationMs: Math.round(3080 / speed), revealMs: 3080 });
  });

  it("speeds the pen up when it is behind, at most penMaxSpeedup times, and starts the note when it is free", () => {
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manual);
    // Two estimated notes at t=0: the second waits behind the first, serially.
    applier.applyCommands([item("earlier", 0, note(LONG)), item("earlier", 1, note(LONG))]);
    applier.flushFrame();
    const natural = LIMITS.canvas.inkRevealMaxMs;
    // One second in, a note arrives as its words are heard.
    now = 1000;
    applier.applyCommands([item("voice", 0, note("anchored", { revealMs: 1750 }))]);
    applier.flushFrame();
    const [first, second, anchored] = store.snapshot();
    const behind = 2 * natural + 2 * TRAVEL - 1000;
    // The note being written keeps its progress and goes on at the fastest the pen goes.
    expect(first.revealDurationMs).toBeCloseTo(natural / FASTEST, 6);
    expect((1000 - startOf(first)) / inkOf(first)).toBeCloseTo(1000 / natural, 6);
    // The waiting one starts after it, a fast hand's travel apart, written as fast as allowed.
    expect(startOf(second)).toBeCloseTo(endOf(first) + TRAVEL / FASTEST, 6);
    expect(second.revealDurationMs).toBeCloseTo(natural / FASTEST, 6);
    // Behind by more than the pen can make up at its fastest: the note waits for the pen
    // instead of being written over the backlog, and is written at the fastest too.
    expect(startOf(anchored)).toBeCloseTo(endOf(second) + TRAVEL / FASTEST, 6);
    expect(inkOf(anchored)).toBeCloseTo(1750 / FASTEST, 6);
    expectOnePen(store.snapshot());
    expectNoSnap(store.snapshot());
    const commits = logged(info, "ink.commit");
    expect(commits[2]).toMatchObject({ batchId: "voice", startsAtMs: Math.round(startOf(anchored)), durationMs: Math.round(1750 / FASTEST), revealMs: 1750 });
    // The ledger carries each retimed shape's new window and how long catching up takes.
    const [caught] = logged(info, "ink.catch_up");
    expect(caught).toMatchObject({ batchId: "voice", behindMs: Math.round(behind), budgetMs: LIMITS.canvas.penCatchUpMs, catchUpMs: Math.round(startOf(anchored) - 1000) });
    expect((caught.shapes as { id: string }[]).map((shape) => shape.id)).toEqual([first.id, second.id]);
    expect((caught.shapes as { startsAtMs: number }[])[1].startsAtMs).toBe(Math.round(startOf(second)));
  });

  it("catches up within penCatchUpMs when a little faster is enough", () => {
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manual);
    applier.applyCommands([item("earlier", 0, note("w".repeat(14), { revealMs: 1000 }))]);
    applier.flushFrame();
    // Seven tenths in, the next note's words start while the row still has 300 ms to go.
    now = 700;
    applier.applyCommands([item("voice", 0, note("w".repeat(20), { y: 70, revealMs: 1500 }))]);
    applier.flushFrame();
    const [row, next] = store.snapshot();
    // The row speeds up for what is left of it, and the next note starts within the budget...
    expect(endOf(row)).toBeLessThan(1000);
    expect(startOf(next)).toBeLessThanOrEqual(700 + LIMITS.canvas.penCatchUpMs + 1e-6);
    // ...and ends with its own words.
    expect(endOf(next)).toBeCloseTo(700 + 1500, 6);
    expectOnePen(store.snapshot());
    expectNoSnap(store.snapshot());
  });

  it("leaves the pen alone within the budget, for ink without revealMs, and for a picture", () => {
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manual);
    applier.applyCommands([item("a", 0, note("short"))]);
    applier.flushFrame();
    const shortMs = revealDurationMs(note("short") as never);
    // Within penCatchUpMs of the pen being free: the anchored note queues behind it, and
    // ends with its words.
    now = shortMs + TRAVEL - LIMITS.canvas.penCatchUpMs + 1;
    applier.applyCommands([item("b", 0, note("anchored", { revealMs: 900 }))]);
    applier.flushFrame();
    const [, queued] = store.snapshot();
    expect(queued.committedAtMs).toBe(shortMs + TRAVEL);
    expect(endOf(queued)).toBeCloseTo(now + 900, 6);
    // Ink without `revealMs` always queues at its own pace, however far behind the pen is.
    now = 0;
    const other = new NativeSvgCanvasApplier(new NativeSvgStore(), manual);
    other.applyCommands([item("c", 0, note(LONG)), item("c", 1, note("plain"))]);
    other.flushFrame();
    expect(other.snapshot()[1].committedAtMs).toBe(LIMITS.canvas.inkRevealMaxMs + TRAVEL);
    expect(other.snapshot().map((shape) => shape.revealDurationMs)).toEqual([undefined, undefined]);
    expect(logged(info, "ink.catch_up")).toHaveLength(0);
    // A picture waiting behind handwriting is not retimed when the pen catches up.
    const pictures = new NativeSvgStore();
    const board = new NativeSvgCanvasApplier(pictures, manual);
    board.applyCommands([
      item("d", 0, note(LONG)),
      item("d", 1, { op: "image", assetId: "asset-1", x: 0, y: 0, w: 40, h: 30 }),
    ]);
    board.flushFrame();
    const pictureAt = pictures.snapshot()[1].committedAtMs;
    now = 500;
    board.applyCommands([item("e", 0, note("anchored", { revealMs: 800 }))]);
    board.flushFrame();
    const [, picture] = pictures.snapshot();
    expect(picture.committedAtMs).toBe(pictureAt);
    expect(picture.revealDurationMs).toBeUndefined();
  });

  it("writes a row whose words are too short for it at a fast hand's pace, never in a blink", () => {
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manual);
    const row = note("Describe Image: the overview", { revealMs: 120 });
    applier.applyCommands([item("short", 0, row)]);
    applier.flushFrame();
    const [written] = store.snapshot();
    const handMs = (row.text.length / LIMITS.session.slides.inkCharsPerSecond) * 1000;
    expect(inkOf(written)).toBeCloseTo(handMs / FASTEST, 6);
  });

  it("replays the measured board, timed to the next token: the pen stays with the voice and nothing snaps", () => {
    const batches = replay(wordsToTheNextToken(MEASURED), (ms) => { now = ms; });
    const shapes = batches.flatMap((batch) => batch.own);
    expectOnePen(shapes);
    expectNoSnap(shapes);
    // Every batch starts within twice penCatchUpMs of its words, where the measured pen was
    // up to 4.6 s behind them.
    for (const batch of batches) expect(batch.startsMs - batch.arrivedMs).toBeLessThanOrEqual(2 * LIMITS.canvas.penCatchUpMs);
    // A batch that fits its words at penMaxSpeedup ends with them; only the table, eleven
    // shapes in a sentence of 3.3 s, runs past its words, at the pen's fastest.
    const late = batches.filter((batch) => batch.endsMs - (batch.arrivedMs + batch.windowMs) > LIMITS.canvas.penCatchUpMs);
    expect(late.map((batch) => batch.batchId)).toEqual(["b11"]);
    expect(late[0].own.every((shape) => Math.abs(inkOf(shape) - fastestInkMs(shape.command)) < 1e-6)).toBe(true);
    // The pen caught up rarely, and never from far behind.
    const caught = logged(info, "ink.catch_up");
    expect(caught.length).toBeLessThanOrEqual(5);
    for (const each of caught) expect(each.behindMs as number).toBeLessThanOrEqual(2 * LIMITS.canvas.penCatchUpMs);
  });

  it("never snaps when several rows arrive close together, each over the rest of one sentence", () => {
    // The measured timing, before the worker ended a row's words at the next token: the
    // list's rows each claim the rest of the sentence. The pen falls behind, but writes
    // every row at most penMaxSpeedup times faster, one at a time.
    const batches = replay(MEASURED, (ms) => { now = ms; });
    const shapes = batches.flatMap((batch) => batch.own);
    expectOnePen(shapes);
    expectNoSnap(shapes);
    // The measured pen wrote 17 rows each meant to take over a second in about 200 ms.
    const rows = shapes.filter((shape) => shape.command.op === "text");
    expect(rows.filter((shape) => revealDurationMs(shape.command) > 1000 && inkOf(shape) < 400)).toEqual([]);
  });
});
