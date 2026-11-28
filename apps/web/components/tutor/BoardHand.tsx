"use client";

import React, { useEffect, useRef } from "react";
import { LIMITS } from "@tutor/contracts";
import { easeInOut, handTarget, shapePhases, type HandPhase, type HandPoint } from "@/lib/canvas/boardHand";
import type { NativeShape } from "@/lib/canvas/NativeSvgAdapter";
import { PenGlyph } from "@/components/tutor/BoardPenGlyph";

/** How many of the newest shapes can still matter to the hand: the one being drawn and its neighbours. */
const RECENT = 6;

/**
 * The board's one hand. It is on the ink while a stroke is drawn, and whenever what it is
 * aiming at changes (the next line, a phrase to highlight, the next shape) it lifts, glides
 * there over `penTravelMs` and cross-fades between pen and highlighter on the way, so a tool
 * never pops in or out. It is moved by writing two attributes per frame, not by React.
 */
export function BoardHand({ shapes }: { shapes: readonly NativeShape[] }) {
  const root = useRef<SVGGElement>(null);
  const pen = useRef<SVGGElement>(null);
  const marker = useRef<SVGGElement>(null);
  const latest = useRef(shapes);
  latest.current = shapes;

  useEffect(() => {
    const cache = new Map<string, { phases: HandPhase[]; measured: boolean; inkWindow: string }>();
    let position: HandPoint | null = null;
    let aim = "";
    let glide: { from: HandPoint; startedAt: number } | null = null;
    let mix = 0;
    let lastFrame = performance.now();
    let frame = 0;

    const phasesOf = (shape: NativeShape): HandPhase[] => {
      // A shape the pen sped up after it was committed has a new window: phased again.
      const inkWindow = `${shape.committedAtMs}:${shape.revealDurationMs}`;
      const known = cache.get(shape.id);
      if (known?.measured && known.inkWindow === inkWindow) return known.phases;
      // Text is measured from the ink actually rendered; until it is, the estimate stands in.
      const nodes = shape.command.op === "text"
        ? [...(root.current?.ownerSVGElement?.querySelectorAll<SVGTextElement>(`[data-shape-id="${CSS.escape(shape.id)}"] text`) ?? [])]
        : [];
      const widths = nodes.map((node) => { try { return node.getComputedTextLength(); } catch { return Number.NaN; } });
      const measured = shape.command.op !== "text" || (widths.length > 0 && widths.every((value) => Number.isFinite(value) && value > 0));
      const phases = shapePhases(shape, widths, measured ? (line, start, length) => {
        try {
          const w = nodes[line]?.getSubStringLength(start, length);
          const x = start > 0 ? nodes[line]?.getSubStringLength(0, start) : 0;
          return w !== undefined && x !== undefined && Number.isFinite(w) && Number.isFinite(x) && w > 0 ? { x, w } : null;
        } catch { return null; }
      } : undefined);
      cache.set(shape.id, { phases, measured, inkWindow });
      return phases;
    };

    const tick = () => {
      frame = requestAnimationFrame(tick);
      const node = root.current;
      if (!node) return;
      const all = latest.current;
      const clock = all.find((shape) => shape.revealClock)?.revealClock;
      const now = clock?.now() ?? Date.now();
      const wall = performance.now();
      const dt = Math.min(100, wall - lastFrame);
      lastFrame = wall;
      const target = handTarget(all.slice(-RECENT).flatMap(phasesOf), now);
      if (!target) { node.style.opacity = "0"; return; }
      if (position === null) position = target.point;
      if (target.key !== aim) {
        aim = target.key;
        glide = { from: position, startedAt: wall };
      }
      let lift = target.resting ? 0.25 : 0;
      if (glide) {
        const k = (wall - glide.startedAt) / LIMITS.canvas.penTravelMs;
        if (k >= 1) { glide = null; position = target.point; }
        else {
          const eased = easeInOut(k);
          const distance = Math.hypot(target.point.x - glide.from.x, target.point.y - glide.from.y);
          position = { x: glide.from.x + (target.point.x - glide.from.x) * eased, y: glide.from.y + (target.point.y - glide.from.y) * eased };
          // A real hand lifts off the page to travel; a short hop barely lifts at all.
          lift = Math.max(lift, Math.sin(Math.PI * k) * Math.min(1, distance / (LIMITS.canvas.penLift * 6)));
        }
      } else position = target.point;
      // The tools cross-fade at the pace of the glide, so neither ever pops.
      const wanted = target.tool === "marker" ? 1 : 0;
      mix += (wanted - mix) * Math.min(1, dt / (LIMITS.canvas.penTravelMs / 2.5));
      if (Math.abs(wanted - mix) < 0.01) mix = wanted;
      node.style.opacity = "1";
      node.setAttribute("transform", `translate(${position.x.toFixed(1)},${(position.y - lift * LIMITS.canvas.penLift).toFixed(1)})`);
      node.dataset.resting = String(target.resting && !glide);
      if (pen.current) pen.current.style.opacity = String(1 - mix);
      if (marker.current) marker.current.style.opacity = String(mix);
    };
    frame = requestAnimationFrame(tick);
    // The handwriting face can arrive after the first measurement; measure again once it has.
    if (typeof document !== "undefined") void document.fonts?.ready.then(() => cache.clear());
    return () => cancelAnimationFrame(frame);
  }, []);

  return <g ref={root} className="board-hand" aria-hidden="true" style={{ opacity: 0 }}>
    <g ref={pen}><PenGlyph /></g>
    <g ref={marker} style={{ opacity: 0 }}><PenGlyph kind="marker" /></g>
  </g>;
}
