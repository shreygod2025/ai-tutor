import { describe, expect, it } from "vitest";
import { LIMITS } from "@tutor/contracts";
import { computeTutorShapeId, type NormalizedTutorCommand } from "@/lib/canvas/CanvasPort";
import { NativeSvgCanvasApplier, NativeSvgStore, type FrameScheduler } from "@/lib/canvas/NativeSvgAdapter";
import { manualFrames } from "./support/frames";

function batch(batchId: string, count: number): NormalizedTutorCommand[] {
  return Array.from({ length: count }, (_, index) => ({
    command: { op: "text", text: `line ${index}`, x: 10, y: 30 } as any,
    meta: { batchId, commandIndex: index, syncEpochUs: "1723370000123456", audioSegmentId: "seg_1" },
  }));
}

describe("W1-T13 acceptance: same batch twice", () => {
  it("yields identical ids and no duplicates", () => {
    const editor = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(editor, manualFrames);

    applier.applyCommands(batch("batch_01H", 3));
    applier.flushFrame();
    const first = editor.snapshot().map((shape) => shape.id).sort();

    applier.applyCommands(batch("batch_01H", 3));
    applier.flushFrame();
    const second = editor.snapshot().map((shape) => shape.id).sort();

    expect(first).toEqual(["tutor_batch_01H_0", "tutor_batch_01H_1", "tutor_batch_01H_2"]);
    expect(second).toEqual(first);
    expect(editor.size()).toBe(3);
    expect(applier.stats().applied).toBe(3);
    expect(applier.stats().duplicates).toBe(3);
  });

  it("derives every id from computeTutorShapeId", () => {
    const editor = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(editor, manualFrames);
    applier.applyCommands(batch("b", 2));
    applier.flushFrame();
    for (const index of [0, 1]) {
      const id = computeTutorShapeId({ batchId: "b", commandIndex: index, syncEpochUs: "1", audioSegmentId: "s" });
      expect(editor.has(id)).toBe(true);
    }
  });
});

describe("W1-T13 per-frame budget", () => {
  it("applies at most maxApplyPerFrame and leaves the rest for the next frame", () => {
    const editor = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(editor, manualFrames);
    const total = LIMITS.canvas.maxApplyPerFrame * 3;
    applier.applyCommands(batch("big", total));

    expect(applier.pendingCount()).toBe(total);
    applier.flushFrame();
    expect(editor.size()).toBe(LIMITS.canvas.maxApplyPerFrame);
    expect(applier.pendingCount()).toBe(total - LIMITS.canvas.maxApplyPerFrame);
    applier.flushFrame();
    applier.flushFrame();
    expect(editor.size()).toBe(total);
    expect(applier.pendingCount()).toBe(0);
  });

  it("stops early when the frame's millisecond budget is spent", () => {
    const editor = new NativeSvgStore();
    let t = 0;
    const slow: FrameScheduler = { request: () => 1, cancel: () => {}, now: () => (t += LIMITS.canvas.maxApplyMsPerFrame) };
    const applier = new NativeSvgCanvasApplier(editor, slow);
    applier.applyCommands(batch("slow", LIMITS.canvas.maxApplyPerFrame));
    applier.flushFrame();
    // First command always runs; the clock then reports the budget as spent.
    expect(editor.size()).toBe(1);
    expect(applier.pendingCount()).toBe(LIMITS.canvas.maxApplyPerFrame - 1);
  });
});

describe("W2-T11 complete rendering", () => {
  it("accepts every draw op and applies erase", () => {
    const editor = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(editor, manualFrames);
    applier.applyCommands([
      ...[
        { op: "freehand", points: [[0, 0], [1, 1]] },
        { op: "polyline", points: [[0, 0], [1, 1]] },
        { op: "rect", x: 0, y: 0, w: 5, h: 5 },
        { op: "ellipse", x: 0, y: 0, w: 5, h: 5 },
        { op: "arrow", x1: 0, y1: 0, x2: 5, y2: 5 },
        { op: "text", text: "hello", x: 0, y: 30 },
        { op: "highlight", points: [[0, 0], [1, 1]] },
        { op: "image", assetId: "asset-1", x: 0, y: 0, w: 5, h: 5 },
      ].map((command, commandIndex) => ({ command: command as any, meta: { batchId: "all", commandIndex, syncEpochUs: "1", audioSegmentId: "s" } })),
    ]);
    applier.flushFrame();
    expect(editor.size()).toBe(8);
    applier.applyCommands([{ command: { op: "erase", shapeIds: ["tutor_all_0"] } as any, meta: { batchId: "erase", commandIndex: 0, syncEpochUs: "2", audioSegmentId: "s" } }]);
    applier.flushFrame();
    expect(editor.size()).toBe(7);
    expect(applier.stats().rejected).toEqual([]);
  });

  it("refuses an op outside the closed set", () => {
    const editor = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(editor, manualFrames);
    applier.applyCommands([
      { command: { op: "sparkle" } as any,
        meta: { batchId: "b3", commandIndex: 0, syncEpochUs: "1", audioSegmentId: "s" } },
    ]);
    applier.flushFrame();
    expect(applier.stats().rejected).toEqual(["unsupported_op:sparkle"]);
  });
});
