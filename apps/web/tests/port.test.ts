import { describe, expect, it } from "vitest";
import {
  commandFitsBoard,
  computeTutorShapeId,
  validateTutorDrawCommand,
  SUPPORTED_DRAW_OPS,
  DRAW_OP,
} from "@/lib/canvas/CanvasPort";
import { LIMITS } from "@tutor/contracts";

describe("deterministic shape ids", () => {
  it("is a pure function of batch identity", () => {
    const meta = { batchId: "batch_01H", commandIndex: 3, syncEpochUs: "17233700001", audioSegmentId: "seg_1" };
    const a = computeTutorShapeId(meta);
    const b = computeTutorShapeId({ ...meta, syncEpochUs: "99999999" , audioSegmentId: "seg_other" });
    expect(a).toBe("tutor_batch_01H_3");
    expect(b).toBe(a); // epoch/segment do not participate
  });
  it("gives every command in a batch a distinct id", () => {
    const ids = [0, 1, 2].map((i) =>
      computeTutorShapeId({ batchId: "b1", commandIndex: i, syncEpochUs: "1", audioSegmentId: "s" }),
    );
    expect(new Set(ids).size).toBe(3);
  });
});

describe("complete tutor draw operation set", () => {
  it("maps every operation from the shared limits", () => {
    expect([...SUPPORTED_DRAW_OPS]).toEqual([
      "freehand", "polyline", "rect", "ellipse", "arrow", "text", "highlight", "erase", "image",
    ]);
  });
  it("accepts a valid text command", () => {
    const out = validateTutorDrawCommand({ op: DRAW_OP.text, text: "Subject", x: 12, y: 20 });
    expect(out.ok).toBe(true);
  });
  it("accepts all Week 2 operation payloads", () => {
    const commands = [
      { op: DRAW_OP.polyline, points: [[0, 0], [1, 1]] },
      { op: DRAW_OP.ellipse, x: 0, y: 0, w: 10, h: 10 },
      { op: DRAW_OP.arrow, x1: 0, y1: 0, x2: 10, y2: 10 },
      { op: DRAW_OP.highlight, points: [[0, 0], [1, 1]] },
      { op: DRAW_OP.erase, shapeIds: ["tutor_b_0"] },
      { op: DRAW_OP.image, assetId: "asset-1", x: 0, y: 0, w: 10, h: 10 },
    ];
    expect(commands.every((command) => validateTutorDrawCommand(command).ok)).toBe(true);
  });
  it("refuses an op outside the closed set", () => {
    expect(validateTutorDrawCommand({ op: "video" })).toEqual({ ok: false, error: "unsupported_op:video" });
  });
  it("refuses an oversize stroke", () => {
    const points = Array.from({ length: 1001 }, (_, i) => [i, i]);
    const out = validateTutorDrawCommand({ op: DRAW_OP.freehand, points });
    expect(out.ok).toBe(false);
  });

  it("rejects arbitrary image URLs", () => {
    expect(validateTutorDrawCommand({ op: DRAW_OP.image, url: "https://example.com/x.png", x: 0, y: 0, w: 10, h: 10 }).ok).toBe(false);
  });

  it("rejects geometry crossing every board edge", () => {
    const width = LIMITS.canvas.boardWidth;
    const height = LIMITS.canvas.maxDocumentHeight;
    const commands = [
      { op: DRAW_OP.rect, x: -1, y: 0, w: 1, h: 1 },
      { op: DRAW_OP.ellipse, x: width, y: 0, w: 1, h: 1 },
      { op: DRAW_OP.image, assetId: "asset", x: 0, y: height, w: 1, h: 1 },
      { op: DRAW_OP.arrow, x1: 0, y1: 0, x2: width + 1, y2: height },
      { op: DRAW_OP.freehand, points: [[0, 0], [width, height + 1]] },
      { op: DRAW_OP.text, text: "outside", x: width + 1, y: height },
    ];
    expect(commands.every((command) => !validateTutorDrawCommand(command).ok)).toBe(true);
  });

  it("accepts geometry exactly touching the logical board edge", () => {
    expect(commandFitsBoard({ op: DRAW_OP.rect, x: 0, y: 0, w: LIMITS.canvas.boardWidth, h: LIMITS.canvas.boardHeight })).toBe(true);
    expect(commandFitsBoard({ op: DRAW_OP.arrow, x1: 0, y1: 0, x2: LIMITS.canvas.boardWidth, y2: LIMITS.canvas.boardHeight })).toBe(true);
  });
});
