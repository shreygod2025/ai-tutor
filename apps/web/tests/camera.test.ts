/**
 * W2-T13 acceptance — camera follow.
 *
 * The Done clause is "new ink stays in view on a phone viewport", and the trap in
 * it is that ink is ALREADY always in view: the pre-camera board is a fixed
 * `0 0 1280 720` viewBox with `preserveAspectRatio="… meet"`, so everything is on
 * screen and unreadable. The bar is therefore legibility, and these tests measure
 * it the way the browser would — CSS pixels per board unit — rather than asserting
 * that a rectangle exists.
 *
 * The reference viewport is a 375x812 handset, which is the narrowest device
 * `globals.css` is written for. At `@media (max-width: 699px)` the board region is
 * `top: 6rem; bottom: 12rem; left/right: 0.75rem`, so at a 16 px root the box is
 * 351 x 524 CSS px. Those two numbers are the only thing this file assumes about
 * the layout, and they are derived from the stylesheet rather than guessed.
 */
import { describe, expect, it } from "vitest";
import { LIMITS } from "@tutor/contracts";

import type { NormalizedTutorCommand } from "@/lib/canvas/CanvasPort";
import {
  BoardCamera,
  DEFAULT_CAMERA_OPTIONS,
  NativeSvgCanvasApplier,
  NativeSvgStore,
  cameraViewBox,
  commandBounds,
  formatViewBox,
  fullBoardRect,
  rectContains,
  unionRect,
  type CameraRect,
  type FrameScheduler,
} from "@/lib/canvas/NativeSvgAdapter";
import { manualFrames } from "./support/frames";

/* --- the reference phone ---------------------------------------------------- */

const PHONE_BOARD_CSS_WIDTH = 351;
const PHONE_BOARD_CSS_HEIGHT = 524;

/*
 * TWO THRESHOLDS, because a long line and a short line have different ceilings and
 * pretending otherwise would be a fudged test.
 *
 * A full teaching line — 38 characters at the worker's `fontSize: 30` — is about
 * 660 board units wide, which is HALF the board. No camera can show all of it
 * larger than roughly half the board's width allows, so the ceiling for a long line
 * is about 1.7x the full-board scale, and that is physics rather than a tuning
 * failure. A short line fits inside the `minWidth` floor and gets the full 2x.
 *
 * `LEGIBLE_CSS_PX` is the floor for the worst case (the long line): 12 CSS px is
 * the usual minimum for body text on a handset. `COMFORTABLE_CSS_PX` is what the
 * `minWidth` floor guarantees whenever the ink is small enough to zoom to it.
 */
const LEGIBLE_CSS_PX = 12;
const COMFORTABLE_CSS_PX = 16;
/** Worker teaching text is `fontSize: 30` (see `publish.py`). */
const WORKER_FONT_SIZE = 30;

/** What `preserveAspectRatio="… meet"` resolves to: CSS px per board unit. */
function meetScale(viewBox: CameraRect): number {
  return Math.min(PHONE_BOARD_CSS_WIDTH / viewBox.w, PHONE_BOARD_CSS_HEIGHT / viewBox.h);
}

/* --- a driveable clock ------------------------------------------------------ */

function manualScheduler() {
  let nowMs = 0;
  const queue: (() => void)[] = [];
  const scheduler: FrameScheduler = {
    request: (callback) => {
      queue.push(callback);
      return queue.length;
    },
    cancel: () => {
      queue.length = 0;
    },
    now: () => nowMs,
  };
  return {
    scheduler,
    advance(ms: number) {
      nowMs += ms;
    },
    runFrame() {
      const next = queue.shift();
      next?.();
    },
    pending: () => queue.length,
  };
}

function sink() {
  const writes: string[] = [];
  return { writes, write: (viewBox: string) => writes.push(viewBox) };
}

/** A `text` command the way `publish.py` writes teaching lines. */
function textCommand(index: number, text = "The present perfect joins past and now") {
  return {
    command: { op: "text", text, x: 64, y: 96 + index * 48, fontSize: 30 },
    meta: {
      batchId: "batch_01",
      commandIndex: index,
      syncEpochUs: "1723370000000000",
      audioSegmentId: "seg_1",
    },
  } as unknown as NormalizedTutorCommand;
}

/* -------------------------------------------------------------------------- */

describe("W2-T13 acceptance: new ink stays in view, and is legible, on a phone", () => {
  it("the pre-camera full board is the failure this task exists to fix", () => {
    const scale = meetScale(fullBoardRect());
    // The whole board fits — nothing is clipped — and the worker's 30-unit text
    // lands well under the legibility floor. That is the actual symptom.
    expect(scale).toBeLessThan(0.3);
    expect(WORKER_FONT_SIZE * scale).toBeLessThan(LEGIBLE_CSS_PX);
    // For the record, and so a regression here is unmistakable: about 8 CSS px.
    expect(WORKER_FONT_SIZE * scale).toBeLessThan(9);
  });

  it("keeps a full-width teaching line in the frame, and readable", () => {
    const written = sink();
    const camera = new BoardCamera(written.write, {}, manualScheduler().scheduler, true);
    const ink = commandBounds(textCommand(3).command as never);
    expect(ink).not.toBeNull();

    camera.follow([ink as CameraRect]);

    expect(rectContains(camera.viewBox(), ink as CameraRect)).toBe(true);
    const scale = meetScale(camera.viewBox());
    expect(WORKER_FONT_SIZE * scale).toBeGreaterThanOrEqual(LEGIBLE_CSS_PX);
    // A line this long is already half the board wide, so 1.6x is the honest
    // ceiling — see the note on the thresholds above.
    expect(scale).toBeGreaterThan(meetScale(fullBoardRect()) * 1.6);
    expect(written.writes.length).toBeGreaterThan(0);
  });

  it("doubles a short line, which is what the minWidth floor guarantees", () => {
    const camera = new BoardCamera(sink().write, {}, manualScheduler().scheduler, true);
    const ink = commandBounds(textCommand(2, "Present perfect").command as never) as CameraRect;
    camera.follow([ink]);

    expect(rectContains(camera.viewBox(), ink)).toBe(true);
    const scale = meetScale(camera.viewBox());
    expect(WORKER_FONT_SIZE * scale).toBeGreaterThanOrEqual(COMFORTABLE_CSS_PX);
    expect(scale).toBeGreaterThanOrEqual(meetScale(fullBoardRect()) * 2);
    // And it stopped at the floor rather than zooming further into a short line.
    expect(camera.viewBox().w).toBeCloseTo(DEFAULT_CAMERA_OPTIONS.minWidth, 6);
  });

  it("keeps a whole run of lines in view as the tutor writes down the board", () => {
    const camera = new BoardCamera(sink().write, {}, manualScheduler().scheduler, true);
    const recent: CameraRect[] = [];
    for (let index = 0; index < 6; index += 1) {
      const bounds = commandBounds(textCommand(index).command as never) as CameraRect;
      recent.push(bounds);
      camera.follow([bounds]);
    }
    // The line just written is the one that must be visible.
    expect(rectContains(camera.viewBox(), recent[recent.length - 1])).toBe(true);
    expect(WORKER_FONT_SIZE * meetScale(camera.viewBox())).toBeGreaterThanOrEqual(LEGIBLE_CSS_PX);
  });

  it("never leaves the board and never zooms past the whole board", () => {
    const corners: CameraRect[] = [
      { x: 0, y: 0, w: 10, h: 10 },
      { x: LIMITS.canvas.boardWidth - 10, y: LIMITS.canvas.boardHeight - 10, w: 10, h: 10 },
      { x: 0, y: LIMITS.canvas.boardHeight - 10, w: 10, h: 10 },
    ];
    for (const focus of corners) {
      const view = cameraViewBox(focus);
      expect(view.x).toBeGreaterThanOrEqual(0);
      expect(view.y).toBeGreaterThanOrEqual(0);
      expect(view.x + view.w).toBeLessThanOrEqual(LIMITS.canvas.boardWidth + 0.001);
      expect(view.y + view.h).toBeLessThanOrEqual(LIMITS.canvas.boardHeight + 0.001);
      expect(view.w).toBeGreaterThanOrEqual(DEFAULT_CAMERA_OPTIONS.minWidth - 0.001);
    }
  });

  it("keeps the board's own aspect ratio, so preserveAspectRatio behaves as before", () => {
    const aspect = LIMITS.canvas.boardWidth / LIMITS.canvas.boardHeight;
    for (const focus of [
      { x: 100, y: 100, w: 20, h: 400 },
      { x: 100, y: 100, w: 905, h: 20 },
      { x: 0, y: 0, w: LIMITS.canvas.boardWidth, h: LIMITS.canvas.boardHeight },
    ]) {
      const view = cameraViewBox(focus);
      expect(view.w / view.h).toBeCloseTo(aspect, 6);
    }
  });

  it("shows the whole board when the ink spans it", () => {
    const view = cameraViewBox({ x: 0, y: 0, w: LIMITS.canvas.boardWidth, h: LIMITS.canvas.boardHeight });
    expect(view).toEqual(fullBoardRect());
  });
});

describe("W2-T13: every drawable op has a bounding box", () => {
  it("covers all eight, and text accounts for the SVG baseline", () => {
    expect(commandBounds({ op: "rect", x: 10, y: 20, w: 30, h: 40 } as never)).toEqual({
      x: 10,
      y: 20,
      w: 30,
      h: 40,
    });
    expect(commandBounds({ op: "ellipse", x: 1, y: 2, w: 3, h: 4 } as never)).toEqual({
      x: 1,
      y: 2,
      w: 3,
      h: 4,
    });
    expect(commandBounds({ op: "image", assetId: "a", x: 5, y: 6, w: 7, h: 8 } as never)).toEqual({
      x: 5,
      y: 6,
      w: 7,
      h: 8,
    });
    expect(commandBounds({ op: "arrow", x1: 90, y1: 10, x2: 10, y2: 90 } as never)).toEqual({
      x: 10,
      y: 10,
      w: 80,
      h: 80,
    });
    for (const op of ["freehand", "polyline", "highlight"]) {
      expect(
        commandBounds({ op, points: [[10, 20], [40, 5], { x: 25, y: 60 }] } as never),
      ).toEqual({ x: 10, y: 5, w: 30, h: 55 });
    }
    // Baseline: the glyph box starts one font size ABOVE the command's `y`.
    const text = commandBounds({ op: "text", text: "abc", x: 0, y: 100, fontSize: 40 } as never);
    expect(text?.y).toBe(60);
    expect(text?.h).toBeGreaterThan(40);
    expect(text?.w).toBeGreaterThan(0);
  });

  it("unions two boxes into the one that contains both", () => {
    expect(unionRect({ x: 0, y: 0, w: 10, h: 10 }, { x: 20, y: 30, w: 10, h: 10 })).toEqual({
      x: 0,
      y: 0,
      w: 30,
      h: 40,
    });
  });
});

describe("W2-T13: the camera is a bounded transform, not a re-render", () => {
  it("writes one viewBox string, and nothing else", () => {
    const written = sink();
    const camera = new BoardCamera(written.write, {}, manualScheduler().scheduler, true);
    camera.follow([{ x: 600, y: 3 * 100, w: 40, h: 40 }]);
    expect(written.writes).toHaveLength(1);
    expect(written.writes[0]).toBe(formatViewBox(camera.viewBox()));
    expect(written.writes[0].split(" ")).toHaveLength(4);
  });

  it("steps straight to the target under reduced motion, with no frame loop", () => {
    const clock = manualScheduler();
    const written = sink();
    const camera = new BoardCamera(written.write, {}, clock.scheduler, true);
    camera.follow([{ x: 600, y: 3 * 100, w: 40, h: 40 }]);
    expect(clock.pending()).toBe(0);
    expect(camera.viewBox()).toEqual(camera.targetViewBox());
  });

  it("eases over the frame scheduler otherwise, and lands exactly on the target", () => {
    const clock = manualScheduler();
    const written = sink();
    const camera = new BoardCamera(written.write, {}, clock.scheduler, false);
    camera.follow([{ x: 907, y: 500, w: 40, h: 40 }]);

    expect(clock.pending()).toBe(1);
    clock.advance(DEFAULT_CAMERA_OPTIONS.easeMs / 2);
    clock.runFrame();
    // Mid-flight: moved, but not arrived.
    expect(camera.viewBox()).not.toEqual(fullBoardRect());
    expect(camera.viewBox()).not.toEqual(camera.targetViewBox());

    clock.advance(DEFAULT_CAMERA_OPTIONS.easeMs);
    clock.runFrame();
    expect(camera.viewBox()).toEqual(camera.targetViewBox());
    // And it parks: no frame is left queued once it has arrived.
    expect(clock.pending()).toBe(0);
  });

  it("holds still for movement below the settle threshold", () => {
    const written = sink();
    const camera = new BoardCamera(written.write, {}, manualScheduler().scheduler, true);
    camera.follow([{ x: 600, y: 3 * 100, w: 40, h: 40 }]);
    const after = written.writes.length;
    camera.follow([{ x: 600 + DEFAULT_CAMERA_OPTIONS.settleUnits / 4, y: 3 * 100, w: 40, h: 40 }]);
    expect(written.writes).toHaveLength(after);
  });

  it("returns to the whole board when the board is cleared", () => {
    const written = sink();
    const camera = new BoardCamera(written.write, {}, manualScheduler().scheduler, true);
    camera.follow([{ x: 907, y: 500, w: 40, h: 40 }]);
    camera.reset();
    expect(camera.viewBox()).toEqual(fullBoardRect());
  });

  it("stops writing once disposed", () => {
    const written = sink();
    const camera = new BoardCamera(written.write, {}, manualScheduler().scheduler, true);
    camera.dispose();
    camera.follow([{ x: 907, y: 500, w: 40, h: 40 }]);
    camera.reset();
    expect(written.writes).toHaveLength(0);
  });
});

describe("W2-T13: the applier drives the camera without changing anything else", () => {
  it("follows the ink it committed this frame, and keeps deterministic ids", () => {
    const written = sink();
    const camera = new BoardCamera(written.write, {}, manualFrames, true);
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manualFrames, camera);

    applier.applyCommands([textCommand(0), textCommand(1)]);
    applier.flushFrame();

    // One camera move for the whole frame's worth of ink, not one per shape.
    expect(written.writes).toHaveLength(1);
    expect(store.snapshot().map((shape) => shape.id)).toEqual([
      "tutor_batch_01_0",
      "tutor_batch_01_1",
    ]);
    const ink = commandBounds(textCommand(1).command as never) as CameraRect;
    expect(rectContains(camera.viewBox(), ink)).toBe(true);
  });

  it("is a no-op with no camera — the pre-W2-T13 board, unchanged", () => {
    const written = sink();
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manualFrames);
    applier.applyCommands([textCommand(0)]);
    applier.flushFrame();
    expect(written.writes).toHaveLength(0);
    expect(store.size()).toBe(1);
  });

  it("does not move for a rejected or duplicate command", () => {
    const written = sink();
    const camera = new BoardCamera(written.write, {}, manualFrames, true);
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manualFrames, camera);

    applier.applyCommands([{ command: { op: "spline" }, meta: textCommand(0).meta } as never]);
    applier.flushFrame();
    expect(written.writes).toHaveLength(0);

    applier.applyCommands([textCommand(0)]);
    applier.flushFrame();
    const afterFirst = written.writes.length;
    applier.applyCommands([textCommand(0)]);
    applier.flushFrame();
    expect(written.writes).toHaveLength(afterFirst);
  });

  it("resets the camera when the board is cleared", () => {
    const written = sink();
    const camera = new BoardCamera(written.write, {}, manualFrames, true);
    const applier = new NativeSvgCanvasApplier(new NativeSvgStore(), manualFrames, camera);
    applier.applyCommands([textCommand(4)]);
    applier.flushFrame();
    applier.clearBoard();
    expect(camera.viewBox()).toEqual(fullBoardRect());
  });

  it("starts the camera and the pen over when an erase empties the board", () => {
    // The learner asked to start the lesson again: the worker erases every shape it drew,
    // and the restarted lesson's first line is written at the top, at once.
    const written = sink();
    const camera = new BoardCamera(written.write, {}, manualFrames, true);
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manualFrames, camera);
    const erase = (shapeIds: string[], batchId: string) => ({
      command: { op: "erase", shapeIds },
      meta: { ...textCommand(0).meta, batchId, commandIndex: 0 },
    }) as unknown as NormalizedTutorCommand;
    applier.applyCommands([textCommand(0), textCommand(9)]);
    applier.flushFrame();
    const followed = camera.viewBox();
    expect(followed).not.toEqual(fullBoardRect());
    // An erase that leaves ink on the board moves nothing.
    applier.applyCommands([erase(["tutor_batch_01_0"], "batch_02")]);
    applier.flushFrame();
    expect(store.size()).toBe(1);
    expect(camera.viewBox()).toEqual(followed);
    applier.applyCommands([erase(["tutor_batch_01_9"], "batch_03")]);
    applier.flushFrame();
    expect(store.size()).toBe(0);
    expect(camera.viewBox()).toEqual(fullBoardRect());
    const first = { ...textCommand(0), meta: { ...textCommand(0).meta, batchId: "batch_04" } };
    applier.applyCommands([first as NormalizedTutorCommand]);
    applier.flushFrame();
    // Not queued behind the erased board's ink: it starts now on the ink clock.
    expect(store.snapshot()[0].committedAtMs).toBeLessThanOrEqual(store.revealClock.now());
  });
});
