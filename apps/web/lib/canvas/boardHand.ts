/**
 * Where the tutor's hand is, and what it holds, at any moment on the ink clock.
 *
 * The board has ONE hand. Every piece of ink is a phase: a stretch of time in which the
 * hand travels a line (a written line of text, a box's outline, a highlighter swipe, a
 * ring). Between phases the ink timeline leaves `penTravelMs`, and the hand spends it
 * gliding to where the next stroke begins while the pen cross-fades into the highlighter
 * or back. Nothing here touches the DOM, so the timeline is the same in a test as on screen.
 */
import { LIMITS } from "@tutor/contracts";
import { normalizePoint, type TutorDrawCommand } from "./CanvasPort";
import { inkRevealTiming, layoutBoardText, markWindows, placeTextMarks, shapeInkMs, strokeRevealTiming, TEXT_DEFAULT_SIZE, textInkMs, type NativeShape } from "./NativeSvgAdapter";

export interface HandPoint { x: number; y: number }
export type HandTool = "pen" | "marker";
export interface HandPhase { key: string; startMs: number; endMs: number; tool: HandTool; points: readonly HandPoint[] }
export interface HandTarget { key: string; point: HandPoint; tool: HandTool; resting: boolean }

const ELLIPSE_STEPS = 48;

/** The line the hand travels to draw a stroke command, in board space; null when it writes instead. */
export function strokePoints(command: TutorDrawCommand): HandPoint[] | null {
  switch (command.op) {
    case "rect": {
      const { x, y, w, h } = command;
      return [{ x, y }, { x: x + w, y }, { x: x + w, y: y + h }, { x, y: y + h }, { x, y }];
    }
    case "ellipse":
      // The same start (three o'clock) and direction the outline itself is stroked in.
      return Array.from({ length: ELLIPSE_STEPS + 1 }, (_, index) => {
        const angle = (index / ELLIPSE_STEPS) * Math.PI * 2;
        return { x: command.x + command.w / 2 + (command.w / 2) * Math.cos(angle), y: command.y + command.h / 2 + (command.h / 2) * Math.sin(angle) };
      });
    case "arrow": return [{ x: command.x1, y: command.y1 }, { x: command.x2, y: command.y2 }];
    // A picture is put up, not drawn: the hand has nothing to do for it.
    case "freehand":
    case "polyline":
    case "highlight": {
      const path = command.points.map((point) => normalizePoint(point as never));
      return path.length < 2 ? null : path;
    }
    default: return null;
  }
}

/** The point `progress` (0..1) of the way along a polyline, by distance travelled. */
export function pointAlong(points: readonly HandPoint[], progress: number): HandPoint {
  if (points.length === 1) return points[0];
  const lengths = points.slice(1).map((point, index) => Math.hypot(point.x - points[index].x, point.y - points[index].y));
  let remaining = Math.min(1, Math.max(0, progress)) * lengths.reduce((total, length) => total + length, 0);
  for (let index = 0; index < lengths.length; index += 1) {
    if (remaining <= lengths[index] || index === lengths.length - 1) {
      const t = lengths[index] === 0 ? 0 : Math.min(1, remaining / lengths[index]);
      return { x: points[index].x + (points[index + 1].x - points[index].x) * t, y: points[index].y + (points[index + 1].y - points[index].y) * t };
    }
    remaining -= lengths[index];
  }
  return points[points.length - 1];
}

/**
 * Everything the hand does for one shape. `lineWidths` and `measureMark` carry what the
 * browser measured from the rendered ink; without them the character estimate stands in.
 */
export function shapePhases(
  shape: NativeShape,
  lineWidths?: readonly (number | undefined)[],
  measureMark?: Parameters<typeof placeTextMarks>[1],
): HandPhase[] {
  const start = shape.committedAtMs;
  const command = shape.command;
  if (start === undefined) return [];
  if (command.op !== "text") {
    const points = strokePoints(command);
    if (!points) return [];
    const { durationMs } = strokeRevealTiming(command, 0, 0, shape.revealDurationMs);
    return [{ key: shape.id, startMs: start, endMs: start + durationMs, tool: command.op === "highlight" ? "marker" : "pen", points }];
  }
  const layout = layoutBoardText(command);
  if (!layout) return [];
  const size = command.fontSize ?? TEXT_DEFAULT_SIZE;
  const textMs = inkRevealTiming(command.text.length, 0, 0, textInkMs(command, shapeInkMs(shape))).durationMs;
  const phases: HandPhase[] = [];
  let written = 0;
  layout.lines.forEach((line, index) => {
    const measured = lineWidths?.[index];
    const width = measured !== undefined && Number.isFinite(measured) && measured > 0 ? measured : line.length * size * LIMITS.canvas.textAdvanceRatio;
    const y = command.y + layout.lineHeight * index;
    const from = start + (textMs * written) / Math.max(1, command.text.length);
    written += line.length;
    const to = start + (textMs * written) / Math.max(1, command.text.length);
    phases.push({ key: `${shape.id}:line${index}`, startMs: from, endMs: Math.max(from + 1, to), tool: "pen", points: [{ x: command.x, y }, { x: command.x + width, y }] });
  });
  const marks = placeTextMarks(command, measureMark);
  markWindows(textMs, marks).forEach((window, index) => {
    phases.push({ key: `${shape.id}:mark${index}`, startMs: start + window.startMs, endMs: start + window.endMs, tool: marks[index].kind === "highlight" ? "marker" : "pen", points: marks[index].points });
  });
  return phases;
}

/**
 * What the hand aims at right now. Inside a phase it is on the ink; in the travel gap before
 * a phase it aims at that phase's first point (so it is already there when the ink starts);
 * otherwise it rests, as a pen, where the last ink ended.
 */
export function handTarget(phases: readonly HandPhase[], now: number): HandTarget | null {
  let last: HandPhase | null = null;
  let next: HandPhase | null = null;
  for (const phase of phases) {
    if (now >= phase.startMs && now < phase.endMs) {
      return { key: phase.key, point: pointAlong(phase.points, (now - phase.startMs) / (phase.endMs - phase.startMs)), tool: phase.tool, resting: false };
    }
    if (phase.endMs <= now && (!last || phase.endMs >= last.endMs)) last = phase;
    if (phase.startMs > now && (!next || phase.startMs < next.startMs)) next = phase;
  }
  if (next && next.startMs - now <= LIMITS.canvas.penTravelMs * 2) return { key: next.key, point: next.points[0], tool: next.tool, resting: false };
  if (last) return { key: `${last.key}:rest`, point: last.points[last.points.length - 1], tool: "pen", resting: true };
  return null;
}

/** Slow out of the last stroke and into the next: a hand, not a cursor. */
export function easeInOut(t: number): number {
  const k = Math.min(1, Math.max(0, t));
  return k < 0.5 ? 2 * k * k : 1 - ((-2 * k + 2) ** 2) / 2;
}
