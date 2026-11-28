import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { anchoredStroke, Shape, type NativeShape } from "@/lib/canvas/NativeSvgAdapter";
import { normalizePoint, validateTutorDrawCommand } from "@/lib/canvas/CanvasPort";

/**
 * Live session c9c94fa7 (ledger 20.1, screenshots 06 and 11): the tutor's pen on words
 * already written (`ContinuousBoard.mark`) was drawn where a character-width estimate put
 * the words, not where the handwriting face drew them. "intro –", the last words of its
 * line, was highlighted past the line's end; "From that case," and every slot of the route
 * notes right of their words and wider. The stroke now carries its line and the phrase's
 * place in it, and the browser lays it on the measured ink.
 */
const LINE = "Route notes for a chart on holiday accommodation: intro –";
/** The worker's stroke for "intro –", as `ContinuousBoard.mark` sends it for this line. */
const INTRO: Extract<NativeShape["command"], { op: "highlight" }> = {
  op: "highlight",
  points: [{ x: 786.5, y: 56.5 }, { x: 893.0, y: 55.5 }],
  color: "#fde047",
  size: 22,
  on: { text: LINE, x: 64, y: 64, fontSize: 25, at: LINE.indexOf("intro –"), length: "intro –".length },
};

describe("the pen on words already written", () => {
  it("carries its line and the phrase's place in it through validation", () => {
    const checked = validateTutorDrawCommand(INTRO);
    expect(checked.ok).toBe(true);
    if (checked.ok && checked.command.op === "highlight") expect(checked.command.on).toEqual(INTRO.on);
    expect(validateTutorDrawCommand({ ...INTRO, on: { ...INTRO.on, length: 0 } }).ok).toBe(false);
    const ring = { op: "ellipse", x: 770, y: 40, w: 125, h: 35, on: INTRO.on };
    expect(validateTutorDrawCommand(ring).ok).toBe(true);
  });

  it("lays the stroke on the phrase where the face really drew it, not on the estimate", () => {
    // The session's handwriting drew the line about 556 px wide: "intro –" ends it.
    const measured = { x: 490, w: 66 };
    const placed = anchoredStroke(INTRO, measured);
    const [start, end] = placed.points.map((point) => normalizePoint(point));
    expect(start.x).toBeCloseTo(64 + 490 - 25 * 0.1);
    expect(end.x).toBeCloseTo(64 + 490 + 66 + 25 * 0.1);
    // Within the line's ink, where the estimate ran past its end.
    expect(end.x).toBeLessThan(normalizePoint(INTRO.points[0]).x);
    expect("on" in placed).toBe(false);
    // Unmeasured, the estimate stands.
    expect(anchoredStroke(INTRO, null).points).toEqual(INTRO.points);
    // A ring and an underline are laid on the same box.
    const ring = anchoredStroke({ op: "ellipse", x: 770, y: 40, w: 125, h: 35, on: INTRO.on }, measured);
    expect(ring.x).toBeCloseTo(64 + 490 - 25 * 0.35);
    expect(ring.w).toBeCloseTo(66 + 25 * 0.7);
    const under = anchoredStroke({ op: "polyline", points: [{ x: 1, y: 1 }, { x: 2, y: 2 }], on: INTRO.on }, measured);
    expect(normalizePoint(under.points[1]).x).toBeCloseTo(64 + 490 + 66);
  });

  it("measures against a copy of the line drawn in the board's own face, hidden", () => {
    const markup = renderToStaticMarkup(<svg><Shape shape={{ id: "mark", command: INTRO, committedAtMs: Date.now() }} /></svg>);
    expect(markup).toContain('data-board-anchored="highlight"');
    expect(markup).toContain('visibility="hidden"');
    expect(markup).toContain(LINE);
    // A stroke with no anchor is drawn as sent.
    const plain = renderToStaticMarkup(<svg><Shape shape={{ id: "plain", command: { ...INTRO, on: undefined }, committedAtMs: Date.now() }} /></svg>);
    expect(plain).not.toContain("data-board-anchored");
  });
});
