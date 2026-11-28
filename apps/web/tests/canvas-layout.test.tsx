import { LIMITS } from "@tutor/contracts";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { layoutBoardText, Shape, type NativeShape } from "@/lib/canvas/NativeSvgAdapter";

function textShape(text: string, x = 0, y = LIMITS.canvas.boardHeight / 4): NativeShape {
  return { id: "text", command: { op: "text", text, x, y, fontSize: LIMITS.canvas.boardHeight / 24 } };
}

describe("browser board layout", () => {
  it("wraps long prose deterministically and keeps every line within the board", () => {
    const shape = textShape("A language tutor should wrap this sentence before it can leave the visible whiteboard.", LIMITS.canvas.boardWidth / 2);
    const first = layoutBoardText(shape.command as Extract<NativeShape["command"], { op: "text" }>);
    const second = layoutBoardText(shape.command as Extract<NativeShape["command"], { op: "text" }>);
    expect(first).toEqual(second);
    expect(first?.lines.length).toBeGreaterThan(1);
    expect((first?.bounds.x ?? 0) + (first?.bounds.w ?? 0)).toBeLessThanOrEqual(LIMITS.canvas.boardWidth);
    expect((first?.bounds.y ?? 0) + (first?.bounds.h ?? 0)).toBeLessThanOrEqual(LIMITS.canvas.boardHeight);
  });

  it("breaks an unbroken token and renders wrapped lines as tspans", () => {
    const shape = textShape("supercalifragilisticexpialidocious".repeat(LIMITS.enums.drawOp.length - 3), LIMITS.canvas.boardWidth * 3 / 4);
    const markup = renderToStaticMarkup(<svg><Shape shape={shape} /></svg>);
    expect((markup.match(/<tspan/g) ?? []).length).toBeGreaterThan(1);
  });

  it("rejects text whose wrapped lines cannot fit vertically", () => {
    const shape = textShape("word ".repeat(LIMITS.canvas.maxTextLength / 5), LIMITS.canvas.boardWidth * 3 / 4, LIMITS.canvas.maxDocumentHeight);
    expect(layoutBoardText(shape.command as Extract<NativeShape["command"], { op: "text" }>)).toBeNull();
  });

  it("keeps mixed Hindi and English text within the logical board", () => {
    const shape = textShape("यह एक English और हिन्दी mixed explanation है जो board के अंदर wrap होना चाहिए।", LIMITS.canvas.boardWidth / 2);
    const layout = layoutBoardText(shape.command as Extract<NativeShape["command"], { op: "text" }>);
    expect(layout).not.toBeNull();
    expect((layout?.bounds.x ?? 0) + (layout?.bounds.w ?? 0)).toBeLessThanOrEqual(LIMITS.canvas.boardWidth);
  });
});
