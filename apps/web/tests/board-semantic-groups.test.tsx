import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { LIMITS } from "@tutor/contracts";
import { followResumeDelay, followScrollTop, groupBoardShapes, readableGroupScale, writingFront } from "@/components/tutor/BoardViewport";
import { BoardHand } from "@/components/tutor/BoardHand";
import { easeInOut, handTarget, pointAlong, shapePhases, strokePoints } from "@/lib/canvas/boardHand";
import { BoardInkClock, inkRevealTiming, NativeSvgCanvasApplier, NativeSvgStore, placeTextMarks, revealDurationMs, ringPath, Shape, strokeRevealTiming, type NativeShape } from "@/lib/canvas/NativeSvgAdapter";
import { validateTutorDrawCommand } from "@/lib/canvas/CanvasPort";
import { manualFrames } from "./support/frames";

describe("semantic board composition", () => {
  it("frames every column of the active semantic block, including when commits are interleaved", () => {
    const shapes: NativeShape[] = [
      { id: "no-parsable-convention", batchId: "compare", command: { op: "text", x: 60, y: 100, text: "Input", fontSize: 22 } },
      { id: "another", batchId: "compare", command: { op: "rect", x: 760, y: 110, w: LIMITS.canvas.boardWidth / 4, h: LIMITS.canvas.boardHeight / 4 } },
      { id: "middle", batchId: "note", command: { op: "text", x: 60, y: 420, text: "Review the evidence", fontSize: 24 } },
      { id: "last-cell", batchId: "compare", command: { op: "text", x: 790, y: 150, text: "Output", fontSize: 22 } },
    ];
    const groups = groupBoardShapes(shapes);
    expect(groups).toHaveLength(2);
    expect(groups[0].shapes).toHaveLength(3);
    expect(groups[0].bounds.x).toBe(60);
    expect(groups[0].bounds.x + groups[0].bounds.w).toBe(760 + LIMITS.canvas.boardWidth / 4);
    expect(groups[0].bounds.y).toBeLessThanOrEqual(100);
    expect(22 * readableGroupScale(groups[0])).toBeGreaterThanOrEqual(LIMITS.canvas.minReadableFontPx);
  });

  it("stores batch identity and original commit timing once, including duplicate delivery", () => {
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manualFrames);
    const commands = [{ command: { op: "text" as const, x: 60, y: 100, text: "Read the full idea." }, meta: { batchId: "visual-1", commandIndex: 0, syncEpochUs: "1", audioSegmentId: "voice-1" } }];
    const now = vi.spyOn(Date, "now").mockReturnValue(100);
    applier.applyCommands(commands); applier.flushFrame();
    now.mockReturnValue(LIMITS.canvas.inkRevealMaxMs * 2);
    applier.applyCommands(commands); applier.flushFrame();
    expect(store.snapshot()[0]).toMatchObject({ batchId: "visual-1", committedAtMs: 100 });
    expect(store.size()).toBe(1);
    now.mockRestore();
  });

  it("caps reveal delay and does not reanimate old ink after a responsive remount", () => {
    const time = inkRevealTiming(LIMITS.canvas.maxTextLength, 100, 100);
    expect(time.durationMs).toBe(LIMITS.canvas.inkRevealMaxMs);
    expect(time.finished).toBe(false);
    const old: NativeShape = { id: "old", batchId: "notes", committedAtMs: 100, command: { op: "text", x: 60, y: 100, text: "The same meaning can use different words." } };
    const markup = renderToStaticMarkup(<svg><Shape shape={old} /></svg>);
    expect(markup).toContain('data-ink-reveal="complete"');
    expect(markup).not.toContain("board-writing-mask");
    const now = vi.spyOn(Date, "now").mockReturnValue(100);
    const fresh = renderToStaticMarkup(<svg><Shape shape={old} /></svg>);
    expect(fresh).toContain("board-writing-mask");
    now.mockRestore();
  });

  it("writes the lines of one batch one after another, not all at once", () => {
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manualFrames);
    const now = vi.spyOn(Date, "now").mockReturnValue(LIMITS.canvas.inkRevealMaxMs);
    const meta = (commandIndex: number) => ({ batchId: "notes", commandIndex, syncEpochUs: "1", audioSegmentId: "voice-1" });
    const firstLine = "IELTS listening includes diagrams";
    const secondLine = "and flowcharts to follow";
    applier.applyCommands([
      { command: { op: "text" as const, x: 60, y: 100, text: firstLine }, meta: meta(0) },
      { command: { op: "ellipse" as const, x: 40, y: 130, w: 12, h: 12 }, meta: meta(1) },
      { command: { op: "text" as const, x: 60, y: 140, text: secondLine }, meta: meta(2) },
      { command: { op: "text" as const, x: 60, y: 180, text: "last" }, meta: meta(3) },
    ]);
    applier.flushFrame();
    const [first, dot, second, third] = store.snapshot();
    const start = LIMITS.canvas.inkRevealMaxMs;
    const firstDuration = inkRevealTiming(firstLine.length, 0, 0).durationMs;
    const secondDuration = inkRevealTiming(secondLine.length, 0, 0).durationMs;
    expect(first.committedAtMs).toBe(start);
    // Between strokes the hand gets time to lift and travel, so ink never starts without it.
    const travel = LIMITS.canvas.penTravelMs;
    expect(dot.committedAtMs).toBe(start + firstDuration + travel);
    const dotDuration = revealDurationMs(dot.command);
    expect(dotDuration).toBeGreaterThan(0);
    expect(second.committedAtMs).toBe(start + firstDuration + dotDuration + travel * 2);
    expect(third.committedAtMs).toBe(start + firstDuration + dotDuration + secondDuration + travel * 3);
    expect(inkRevealTiming(secondLine.length, second.committedAtMs, start).elapsedMs).toBeLessThan(0);
    expect(renderToStaticMarkup(<svg><Shape shape={dot} /></svg>)).toContain("board-shape-draw");
    expect(renderToStaticMarkup(<svg><Shape shape={first} /></svg>)).toContain("board-writing-mask");
    now.mockRestore();
  });

  it("follows the line being written, not the newest delivery", () => {
    const line = (id: string, y: number, committedAtMs: number): NativeShape => ({ id, batchId: "notes", committedAtMs, command: { op: "text", x: 6, y, text: id } });
    const shapes = [line("first", 10, 0), line("second", 40, 5), line("third", 70, 9)];
    expect(writingFront(shapes, 6)).toMatchObject({ current: { id: "second" }, nextStartMs: 9 });
    expect(writingFront(shapes, 9).current?.id).toBe("third");
    expect(writingFront(shapes, 9).nextStartMs).toBeNull();
  });

  it("scrolls only when the pen leaves the view, keeping room below it", () => {
    const box = { x: 6, y: 90, w: 40, h: 3 };
    expect(followScrollTop(box, 1, 80, 60, 6)).toBeNull();
    expect(followScrollTop(box, 1, 0, 60, 6)).toBe(90 - 6 - 60 / 3);
  });

  it("counts the viewport's own top padding, so a line just under the fold is followed", () => {
    const box = { x: 6, y: 90, w: 40, h: 3 };
    // In view by the board's own coordinates, but the board starts 20 further down.
    expect(followScrollTop(box, 1, 45, 60, 6)).toBeNull();
    expect(followScrollTop(box, 1, 45, 60, 6, 20)).toBe(20 + 90 - 6 - 60 / 3);
  });

  it("follows the pen again once the reader has left the board alone long enough", () => {
    expect(followResumeDelay(10_000, 9_000, 6_000)).toBe(5_000);
    expect(followResumeDelay(16_000, 9_000, 6_000)).toBe(0);
    expect(followResumeDelay(10_000, 0, 6_000)).toBe(0);
  });

  it("has one hand: on the ink while it is drawn, travelling to the next stroke in the gap, resting after", () => {
    const travel = LIMITS.canvas.penTravelMs;
    const note: NativeShape = { id: "note", committedAtMs: 1000, command: { op: "text", x: 64, y: 100, text: "You have fifteen seconds.", fontSize: 25, marks: [{ kind: "highlight", text: "fifteen seconds" }] } };
    const textMs = inkRevealTiming(note.command.op === "text" ? note.command.text.length : 0, 0, 0).durationMs;
    const phases = shapePhases(note, [200], () => ({ x: 80, w: 110 }));
    expect(phases.map((phase) => [phase.key, phase.tool])).toEqual([["note:line0", "pen"], ["note:mark0", "marker"]]);
    // The swipe starts a hand's travel after the writing ends, and the queue waits for it.
    expect(phases[1].startMs).toBe(1000 + textMs + travel);
    expect(revealDurationMs(note.command)).toBe(phases[1].endMs - 1000);

    // Half way through the line the pen is half way along the measured ink.
    expect(handTarget(phases, 1000 + textMs / 2)).toMatchObject({ key: "note:line0", tool: "pen", point: { x: 64 + 100, y: 100 }, resting: false });
    // In the gap it already aims at where the highlighter will start, holding the highlighter.
    const gap = handTarget(phases, 1000 + textMs + travel / 2);
    expect(gap).toMatchObject({ key: "note:mark0", tool: "marker", resting: false });
    expect(gap?.point.x).toBeCloseTo(64 + 80 - 2.5);
    // Afterwards it rests where the last ink ended, as a pen again.
    expect(handTarget(phases, phases[1].endMs + 5000)).toMatchObject({ tool: "pen", resting: true, point: phases[1].points[1] });

    expect(strokePoints({ op: "text", x: 10, y: 40, text: "written, not traced" })).toBeNull();
    const ring = strokePoints({ op: "ellipse", x: 100, y: 50, w: 80, h: 40 })!;
    expect(ring[0]).toEqual({ x: 180, y: 70 });
    expect(pointAlong([{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 10, y: 10 }], 0.75)).toEqual({ x: 10, y: 5 });
    expect(easeInOut(0)).toBe(0);
    expect(easeInOut(0.5)).toBeCloseTo(0.5);
    expect(easeInOut(1)).toBe(1);
    // The hand is one element for the whole board, never one per stroke.
    expect(renderToStaticMarkup(<svg><Shape shape={note} /></svg>)).not.toContain("board-hand");
    expect(renderToStaticMarkup(<svg><BoardHand shapes={[note]} /></svg>).match(/board-hand/g)).toHaveLength(1);
  });

  it("highlights and rings a phrase where the ink really is, after the line is written", () => {
    const note: Extract<NativeShape["command"], { op: "text" }> = { op: "text", x: 64, y: 100, text: "You have fifteen seconds to answer.", fontSize: 25, marks: [{ kind: "highlight", text: "Fifteen Seconds" }, { kind: "circle", text: "answer" }] };
    expect(validateTutorDrawCommand(note).ok).toBe(true);
    expect(validateTutorDrawCommand({ ...note, marks: [{ kind: "underline", text: "answer" }] }).ok).toBe(false);
    expect(validateTutorDrawCommand({ ...note, marks: Array.from({ length: LIMITS.canvas.maxMarksPerText + 1 }, () => ({ kind: "circle", text: "answer" })) }).ok).toBe(false);

    const estimated = placeTextMarks(note);
    expect(estimated.map((mark) => mark.kind)).toEqual(["highlight", "circle"]);
    // The browser's own measurement replaces the character estimate; the timing does not move.
    const measured = placeTextMarks(note, () => ({ x: 80, w: 120 }));
    expect(measured[0]).toMatchObject({ x: 64 + 80, w: 120, durationMs: estimated[0].durationMs });
    expect(measured[0].d).toMatch(/^M\d/);
    expect(placeTextMarks({ ...note, marks: [{ kind: "circle", text: "not written here" }] })).toEqual([]);
    // A ring is one stroke that overshoots where it began, the way a hand draws it.
    expect(ringPath(0, 0, 100, 40).split("Q").length).toBeGreaterThan(30);

    // The next line waits for the marks, so the pen is never in two places.
    expect(revealDurationMs(note)).toBeCloseTo(revealDurationMs({ ...note, marks: undefined }) + estimated[0].durationMs + estimated[1].durationMs + LIMITS.canvas.penTravelMs * 2);
    const markup = renderToStaticMarkup(<svg><Shape shape={{ id: "n", command: note, committedAtMs: Date.now() }} /></svg>);
    expect(markup).toContain('data-board-mark="highlight"');
    expect(markup).toContain('data-board-mark="circle"');
  });

  it("draws boxes with a pen at a steady speed, and puts a picture up instead of drawing it", () => {
    const side = LIMITS.canvas.penPixelsPerSecond / 8;
    const small = { op: "rect" as const, x: 0, y: 0, w: side, h: side };
    const large = { ...small, w: side * 2, h: side * 2 };
    expect(strokeRevealTiming(large, 0, 0).durationMs).toBeCloseTo(2 * strokeRevealTiming(small, 0, 0).durationMs);
    // A box is ruled, not handwritten: its outline goes at penBoxPixelsPerSecond, so a
    // table's eight cells keep to the sentence that puts them up (live, 10 Nov 2026,
    // session 7f2b7a7a: eight cells at the hand's pace held the next note back 4.5 s).
    expect(strokeRevealTiming(small, 0, 0).durationMs).toBeCloseTo((4 * side / LIMITS.canvas.penBoxPixelsPerSecond) * 1000);
    expect(LIMITS.canvas.penBoxPixelsPerSecond).toBeGreaterThan(LIMITS.canvas.penPixelsPerSecond);
    const ring = { op: "ellipse" as const, x: 0, y: 0, w: side, h: side };
    expect(strokeRevealTiming(ring, 0, 0).durationMs).toBeCloseTo(((Math.PI * side) / LIMITS.canvas.penPixelsPerSecond) * 1000);
    const now = vi.spyOn(Date, "now").mockReturnValue(0);
    const box: NativeShape = { id: "box", committedAtMs: 0, command: small };
    expect(renderToStaticMarkup(<svg><Shape shape={box} /></svg>)).toContain("board-shape-draw");
    const picture: NativeShape = { id: "picture", committedAtMs: 0, command: { op: "image", assetId: "0123456789abcdef0123456789abcdef", x: 0, y: 0, w: side, h: side } };
    const markup = renderToStaticMarkup(<svg><Shape shape={picture} /></svg>);
    // Not wiped in behind the pen at its pen speed: it fades in over imageFadeMs once its
    // bytes are here (tests/board-pictures.test.tsx).
    expect(markup).not.toContain("board-writing-mask");
    expect(strokeRevealTiming(picture.command, 0, 0).durationMs).toBe(LIMITS.canvas.imageFadeMs);
    now.mockRestore();
  });

  it("shows an arrowhead only once the pen reaches the end of the arrow", () => {
    const arrow = { op: "arrow" as const, x1: 0, y1: 0, x2: LIMITS.canvas.penPixelsPerSecond / 4, y2: 0 };
    const now = vi.spyOn(Date, "now").mockReturnValue(0);
    const drawing = renderToStaticMarkup(<svg><Shape shape={{ id: "a", committedAtMs: 0, command: arrow }} /></svg>);
    expect(drawing).toContain("board-stroke-reveal");
    expect(drawing).toContain("board-shape-appear");
    expect(drawing).not.toContain("tutor-arrow");
    now.mockRestore();
    const finished = renderToStaticMarkup(<svg><Shape shape={{ id: "b", command: arrow }} /></svg>);
    expect(finished).toContain("tutor-arrow");
    expect(finished).not.toContain("board-shape-appear");
  });

  it("preserves partial ink across pause, phone rotation, and resume", () => {
    let wall = 0;
    const clock = new BoardInkClock(() => wall);
    wall = LIMITS.canvas.inkRevealMaxMs / 4;
    clock.setPaused(true);
    wall += LIMITS.canvas.inkRevealMaxMs * 3;
    const remounted = inkRevealTiming(LIMITS.canvas.maxTextLength, 0, clock.now());
    expect(remounted.finished).toBe(false);
    expect(remounted.elapsedMs).toBe(LIMITS.canvas.inkRevealMaxMs / 4);
    clock.setPaused(false);
    wall += LIMITS.canvas.inkRevealMaxMs / 4;
    expect(inkRevealTiming(LIMITS.canvas.maxTextLength, 0, clock.now()).elapsedMs).toBe(LIMITS.canvas.inkRevealMaxMs / 2);
  });
});
