/**
 * The board's half of the ink-against-voice ledger (`lib/canvas/inkLedger.ts`): a batch's
 * arrival and each committed shape's start and run, on the ledger's wall clock. Logging
 * only: the shapes and their timing are what they were without it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LIMITS } from "@tutor/contracts";
import type { NormalizedTutorCommand, TutorDrawCommand } from "@/lib/canvas/CanvasPort";
import { inkArrived } from "@/lib/canvas/inkLedger";
import {
  NativeSvgCanvasApplier,
  NativeSvgStore,
  revealDurationMs,
} from "@/lib/canvas/NativeSvgAdapter";
import { manualFrames } from "./support/frames";

const WALL = 1_760_000_000_000;

function batch(batchId: string, texts: readonly string[]): NormalizedTutorCommand[] {
  return texts.map((text, index) => ({
    command: { op: "text", text, x: 10, y: 30 } as never,
    meta: { batchId, commandIndex: index, syncEpochUs: "1723370000123456", audioSegmentId: "seg_1" },
  }));
}

function logged(spy: ReturnType<typeof vi.spyOn>, event: string): Record<string, unknown>[] {
  return spy.mock.calls
    .filter((call: unknown[]) => call[0] === "[tutor]" && call[1] === event)
    .map((call: unknown[]) => call[2] as Record<string, unknown>);
}

describe("ink ledger", () => {
  let now = WALL;
  let info: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    now = WALL;
    vi.spyOn(Date, "now").mockImplementation(() => now);
    info = vi.spyOn(console, "info").mockImplementation(() => {});
  });
  afterEach(() => vi.restoreAllMocks());

  it("logs a batch's arrival with its segment and shape count", () => {
    inkArrived({ batchId: "b_arrive", audioSegmentId: "seg_1", commands: [{}, {}] });
    expect(logged(info, "ink.arrive")).toEqual([
      { t: WALL, batchId: "b_arrive", audioSegmentId: "seg_1", shapes: 2 },
    ]);
  });

  it("logs each committed shape's wall-clock start, run and wait after the frame", () => {
    const texts = ["Heat lifts water.", "Then it cools."];
    const commands = batch("b_commit", texts);
    inkArrived({ batchId: "b_commit", audioSegmentId: "seg_1", commands });
    now = WALL + LIMITS.canvas.penTravelMs; // the batch was released and committed later
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manualFrames);
    applier.applyCommands(commands);
    expect(logged(info, "ink.commit")).toEqual([]);
    applier.flushFrame();

    const first = revealDurationMs(commands[0].command as TutorDrawCommand);
    const second = revealDurationMs(commands[1].command as TutorDrawCommand);
    const secondStart = Math.round(now + first + LIMITS.canvas.penTravelMs);
    expect(logged(info, "ink.commit")).toEqual([
      {
        t: now, id: "tutor_b_commit_0", batchId: "b_commit", audioSegmentId: "seg_1", op: "text",
        chars: texts[0].length, revealMs: null, startsAtMs: now, durationMs: Math.round(first),
        waitMs: LIMITS.canvas.penTravelMs,
      },
      {
        t: now, id: "tutor_b_commit_1", batchId: "b_commit", audioSegmentId: "seg_1", op: "text",
        chars: texts[1].length, revealMs: null, startsAtMs: secondStart, durationMs: Math.round(second),
        waitMs: secondStart - WALL,
      },
    ]);
    // The ledger reads the pen's timeline; it does not move it.
    expect(store.snapshot().map((shape) => shape.committedAtMs)).toEqual([
      now, now + first + LIMITS.canvas.penTravelMs,
    ]);
  });

  it("logs no wait for a batch it never saw arrive, and nothing for a duplicate", () => {
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manualFrames);
    applier.applyCommands(batch("b_unseen", ["A note."]));
    applier.flushFrame();
    applier.applyCommands(batch("b_unseen", ["A note."]));
    applier.flushFrame();
    const commits = logged(info, "ink.commit");
    expect(commits).toHaveLength(1);
    expect(commits[0]).toMatchObject({ id: "tutor_b_unseen_0", waitMs: null });
  });
});
