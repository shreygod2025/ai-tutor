import React from "react";
import { LIMITS } from "@tutor/contracts";

/**
 * The writing tool, drawn with its tip at the origin and its body rising to the upper
 * right, the way a right hand holds it. A leaf component: the shape renderer and the
 * board's resting pen both draw it, so it imports nothing from either.
 */
export function PenGlyph({ kind = "pen", scale = LIMITS.canvas.penScale }: { kind?: "pen" | "marker"; scale?: number }) {
  if (kind === "marker") {
    // A highlighter: a wide chisel tip and a stubby translucent-yellow barrel.
    return <g className="board-pen-glyph" transform={`scale(${scale}) rotate(38)`} aria-hidden="true">
      <path d="M-7 0 L7 0 L9 -12 L-9 -12 Z" fill="#f2c94c" stroke="#a5851f" strokeWidth="1" />
      <rect x="-12" y="-62" width="24" height="50" rx="5" fill="#ffe27a" stroke="#a5851f" strokeWidth="1.2" />
      <rect x="-12" y="-74" width="24" height="14" rx="4" fill="#3b3a36" />
    </g>;
  }
  return <g className="board-pen-glyph" transform={`scale(${scale}) rotate(38)`} aria-hidden="true">
    <path d="M0 0 L-4.5 -13 L4.5 -13 Z" fill="#2a2d33" />
    <path d="M-4.5 -13 L4.5 -13 L6 -20 L-6 -20 Z" fill="#c9ccd3" />
    <rect x="-6" y="-78" width="12" height="58" rx="2.5" fill="#2f5d8a" />
    <rect x="-6" y="-78" width="4" height="58" rx="2" fill="#ffffff" opacity="0.18" />
    <rect x="-6" y="-88" width="12" height="11" rx="3" fill="#1d3d5c" />
    <rect x="5" y="-84" width="2.4" height="30" rx="1.2" fill="#1d3d5c" />
  </g>;
}
