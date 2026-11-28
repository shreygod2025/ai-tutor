import { describe, expect, it } from "vitest";
import { LIMITS } from "@tutor/contracts";
import { annotationHost, cameraFocus, followResumeDelay, followScrollTop, groupBoardShapes, holdScrollTop, sectionFollowTop } from "@/components/tutor/BoardViewport";
import { commandBounds, revealDurationMs, type NativeShape } from "@/lib/canvas/NativeSvgAdapter";

const SIZE = 25;

/** A note the tutor writes: one batch, one line. */
function note(id: string, y: number, committedAtMs: number, text = id, batchId = id): NativeShape {
  return { id, batchId, committedAtMs, command: { op: "text", x: 64, y, text, fontSize: SIZE } };
}

/** What `ContinuousBoard.mark` sends: one highlighter stroke, its own batch, over words already written. */
function highlight(id: string, y: number, committedAtMs: number): NativeShape {
  return { id, batchId: id, committedAtMs, command: { op: "highlight", points: [{ x: 70, y: y - SIZE * 0.3 }, { x: 330, y: y - SIZE * 0.34 }], color: LIMITS.canvas.markHighlightColor, size: SIZE } };
}

describe("board camera: content is home, marks are glances", () => {
  const heading = note("heading", 150, 0, "Order matters more than isolated keywords.");
  const later = note("later", 1500, 9_000, "Lock the first five to seven words.");
  const mark = highlight("mark", 150, 21_000);
  const glanceEnds = 21_000 + revealDurationMs(mark.command) + LIMITS.canvas.cameraGlanceHoldMs;

  it("glances at a mark on an older line, then goes home after the hold", () => {
    const shapes = [heading, later, mark];
    expect(cameraFocus(shapes, 16_000)).toMatchObject({ groupId: "later", shapeId: "later", glance: false, nextWakeMs: 21_000 });
    const glancing = cameraFocus(shapes, 21_001);
    expect(glancing).toMatchObject({ groupId: "heading", shapeId: "mark", glance: true, nextWakeMs: glanceEnds });
    expect(glancing.box).toEqual(commandBounds(mark.command));
    // The mark is the turn's last ink, and still the board does not stay parked on it.
    expect(cameraFocus(shapes, glanceEnds)).toMatchObject({ groupId: "later", shapeId: "later", glance: false, nextWakeMs: null });
    expect(cameraFocus(shapes, glanceEnds).box).toEqual(commandBounds(later.command));
  });

  it("gives the camera back to new content during a glance at once", () => {
    const question = note("question", 1580, 22_000, "Question: which words do you lock first?");
    const shapes = [heading, later, mark, question];
    expect(glanceEnds).toBeGreaterThan(22_000);
    expect(cameraFocus(shapes, 21_500)).toMatchObject({ shapeId: "mark", glance: true, nextWakeMs: 22_000 });
    expect(cameraFocus(shapes, 22_000)).toMatchObject({ groupId: "question", shapeId: "question", glance: false, nextWakeMs: null });
  });

  it("keeps a mark with the note it marks, so a phone shows two notes, not three", () => {
    const shapes = [heading, later, mark];
    expect(annotationHost(mark, shapes)).toBe("heading");
    expect(annotationHost(later, shapes)).toBeNull();
    const groups = groupBoardShapes(shapes);
    expect(groups.map((group) => group.id)).toEqual(["heading", "later"]);
    expect(groups[0].shapes.map((shape) => shape.id)).toEqual(["heading", "mark"]);

    // A pointer box over a picture is a mark on the picture; strokes that land on nothing are content.
    const picture: NativeShape = { id: "picture", batchId: "picture", committedAtMs: 0, command: { op: "image", assetId: "0123456789abcdef0123456789abcdef", x: 64, y: 400, w: 600, h: 330 } };
    const pointer: NativeShape = { id: "pointer", batchId: "pointer", committedAtMs: 1, command: { op: "rect", x: 150, y: 450, w: 180, h: 90 } };
    const sketch: NativeShape = { id: "sketch", batchId: "sketch", committedAtMs: 2, command: { op: "arrow", x1: 600, y1: 1100, x2: 900, y2: 1100 } };
    const board = [picture, pointer, sketch];
    expect(annotationHost(pointer, board)).toBe("picture");
    expect(annotationHost(sketch, board)).toBeNull();
    expect(groupBoardShapes(board).map((group) => group.id)).toEqual(["picture", "sketch"]);
  });

  it("puts a list row written late under its own list, not at the bottom", () => {
    const list = [note("title", 150, 0, "Three traits", "list"), note("row-1", 210, 1, "Content", "list"), note("row-2", 270, 2, "Pronunciation", "list")];
    const below = note("below", 600, 3, "A note written after the list");
    const lateRow = note("row-3", 330, 4, "Oral fluency", "list-row-3");
    expect(groupBoardShapes([...list, below, lateRow]).map((group) => group.id)).toEqual(["list", "list-row-3", "below"]);
    // A late row is content, never a glance: the camera follows it home.
    expect(cameraFocus([...list, below, lateRow], 5)).toMatchObject({ groupId: "list-row-3", glance: false });
  });

  it("counts the board's top padding and resumes following once the reader lets go", () => {
    const box = { x: 64, y: 400, w: 400, h: 31 };
    const offset = LIMITS.canvas.cameraPadding;
    // Without the padding the line looks in view; with it, it sits under the fold.
    expect(followScrollTop(box, 1, 0, 450, 0)).toBeNull();
    expect(followScrollTop(box, 1, 0, 450, 0, offset)).toBe(offset + 400 - 450 / 3);
    const idle = LIMITS.canvas.followIdleResumeMs;
    expect(followResumeDelay(9_000 + 1, 9_000, idle)).toBe(idle - 1);
    expect(followResumeDelay(9_000 + idle, 9_000, idle)).toBe(0);
  });

  it("aims a phone's camera at the pen inside a tall note, not at the note's top", () => {
    const pad = LIMITS.canvas.cameraPadding / 4;
    const group = { x: 64, y: 1100, w: 800, h: 1900 };
    const pen = { x: 64, y: 2900, w: 400, h: 31 };
    const scale = 0.5;
    const canvasWidth = (group.w + pad * 2) * scale;
    const canvasTop = 600;
    const clientHeight = 700;
    // The note's top is on screen and the note fills it, but the pen is far below the fold.
    expect(sectionFollowTop(pen, group, canvasTop, canvasWidth, canvasTop, clientHeight))
      .toBe(canvasTop + (pen.y - group.y + pad) * scale - LIMITS.canvas.cameraPadding * scale - clientHeight / 3);
    // A pen already on screen leaves the camera where it is.
    expect(sectionFollowTop({ ...pen, y: group.y + 90 }, group, canvasTop, canvasWidth, canvasTop, clientHeight)).toBeNull();
  });
});

/** A question line asked on a case that begins at board y `caseTop` (`ContinuousBoard.write`). */
function question(id: string, y: number, committedAtMs: number, caseTop: number): NativeShape {
  const line = note(id, y, committedAtMs, `Question: ${id}`);
  return { ...line, command: { ...line.command, caseTop } as NativeShape["command"] };
}

// Live, 5 Nov 2026 (session 99897a8e, the Describe Image PDF): t3c1k's case went up at
// y=1923, a whole run of notes under it, and its question 81 s later at y=3467. The board
// followed the question; the pen's point-back on the case was a glance of a few seconds, and
// the learner answered with the case out of sight. A question line now names where its case
// begins, and while it is home the camera keeps both in view.
describe("board camera: a question asked on a case holds the case and the question", () => {
  const caseLines = [note("case-1", 1923, 0, "An image shows a line graph titled", "case"), note("case-2", 1963, 1, "'Average household spending on transport'.", "case")];
  const between = note("notes", 2559, 2, "Content: accuracy, coverage, relationships");
  const asked = question("asked", 3467, 10_000, 1923);
  const pointBack = highlight("point-back", 1923, 10_500);

  it("keeps the case and the question in view together while the question is home", () => {
    const focus = cameraFocus([...caseLines, between, asked], 12_000);
    expect(focus).toMatchObject({ groupId: "asked", shapeId: "asked", glance: false, hold: true });
    const caseBox = commandBounds(caseLines[0].command)!;
    const questionBox = commandBounds(asked.command)!;
    expect(focus.box?.y).toBe(caseBox.y);
    expect((focus.box?.y ?? 0) + (focus.box?.h ?? 0)).toBe(questionBox.y + questionBox.h);
  });

  it("comes back to the case and the question after the pen's point-back, not to the question alone", () => {
    // Changes nothing about a mark: it is still a glance, and the camera still goes home
    // after it ("the board does not stay parked on a mark", above). Home is the held pair.
    const shapes = [...caseLines, between, asked, pointBack];
    expect(cameraFocus(shapes, 10_600)).toMatchObject({ shapeId: "point-back", glance: true, hold: false });
    const back = 10_500 + revealDurationMs(pointBack.command) + LIMITS.canvas.cameraGlanceHoldMs;
    expect(cameraFocus(shapes, back)).toMatchObject({ shapeId: "asked", glance: false, hold: true, nextWakeMs: null });
  });

  it("lets new ink take the camera on at once", () => {
    const next = note("next", 3600, 40_000, "past for completed dates");
    expect(cameraFocus([...caseLines, between, asked, next], 40_001)).toMatchObject({ shapeId: "next", hold: false });
  });

  it("holds nothing for a question on no case on the board, or a line with no case", () => {
    expect(cameraFocus([between, question("alone", 3467, 5, 1923)], 6)).toMatchObject({ hold: false });
    expect(cameraFocus([...caseLines, between], 6)).toMatchObject({ hold: false });
  });

  it("scrolls the least that shows the pair, and puts the case at the top when the pair is taller than the view", () => {
    // In whole units of 50 px: the view is 14 tall and scrolled 6 down.
    const at = (units: number) => units * 50;
    const [scrolled, view] = [at(6), at(14)];
    // In view: nothing moves.
    expect(holdScrollTop(at(8), at(18), scrolled, view)).toBeNull();
    // Below the fold and it fits: its bottom at the view's bottom, its top still in view.
    expect(holdScrollTop(at(12), at(22), scrolled, view)).toBe(at(8));
    // Above the view and it fits: its top at the view's top.
    expect(holdScrollTop(at(2), at(10), scrolled, view)).toBe(at(2));
    // Taller than the view: the case first.
    expect(holdScrollTop(at(12), at(32), scrolled, view)).toBe(at(12));
  });
});
