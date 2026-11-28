"use client";

import { LIMITS } from "@tutor/contracts";
import { BoardHand } from "@/components/tutor/BoardHand";
import React from "react";
import { BoardViewport } from "@/components/tutor/BoardViewport";
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { prefetchedLessonImage, prefetchLessonImage, type LessonMediaEvent } from "@/lib/media/lessonMedia";
import { ledgerNow, tutorLog } from "@/lib/ui/log";
import { useTutorSessionStore } from "@/store/useTutorSessionStore";

import {
  computeTutorShapeId,
  normalizePoint,
  validateTutorDrawCommand,
  type ApplyStats,
  type BoardShape,
  type CanvasCommandApplier,
  type EllipseCommand,
  type HighlightCommand,
  type NormalizedTutorCommand,
  type PolylineCommand,
  type TextCommand,
  type TutorDrawCommand,
} from "./CanvasPort";
import { inkCaughtUp, inkCommitted, type InkCommit } from "./inkLedger";

export interface FrameScheduler {
  request(callback: () => void): number;
  cancel(handle: number): void;
  now(): number;
}

export const defaultFrameScheduler: FrameScheduler = {
  request: (callback) =>
    typeof requestAnimationFrame === "function"
      ? requestAnimationFrame(callback)
      : (setTimeout(callback, 0) as unknown as number),
  cancel: (handle) =>
    typeof cancelAnimationFrame === "function"
      ? cancelAnimationFrame(handle)
      : clearTimeout(handle as unknown as ReturnType<typeof setTimeout>),
  now: () => (typeof performance === "undefined" ? Date.now() : performance.now()),
};

export interface NativeShape extends BoardShape {
  readonly committedAtMs?: number;
  /**
   * The shape's ink time when the pen writes it faster than its own (`revealMs` or the
   * estimate): its batch was paced to end with its words, or the pen caught up while it
   * was still running or waiting (`NativeSvgCanvasApplier.pace`, `catchUp`). Unset while
   * it keeps its own time.
   */
  readonly revealDurationMs?: number;
  readonly mediaState?: { acknowledged: "ready" | "unseen" | "error" | null };
  readonly revealClock?: BoardInkClock;
}

/** The ink time a shape's components animate over: the paced one when there is one. */
export function shapeInkMs(shape: Pick<NativeShape, "command" | "revealDurationMs">): number | undefined {
  if (shape.revealDurationMs !== undefined) return shape.revealDurationMs;
  return shape.command.op === "text" ? shape.command.revealMs : undefined;
}

/** A pause excludes wall time, including if a responsive layout remounts ink. */
export class BoardInkClock {
  private pausedAt: number | null = null;
  private excludedMs = 0;
  constructor(private readonly wallTime: () => number = () => Date.now()) {}
  now(): number { return (this.pausedAt ?? this.wallTime()) - this.excludedMs; }
  setPaused(paused: boolean): void {
    if (paused && this.pausedAt === null) this.pausedAt = this.wallTime();
    if (!paused && this.pausedAt !== null) { this.excludedMs += this.wallTime() - this.pausedAt; this.pausedAt = null; }
  }
}

export class NativeSvgStore {
  readonly revealClock = new BoardInkClock();
  private shapes = new Map<string, NativeShape>();
  private listeners = new Set<() => void>();
  private revision = 0;

  has(id: string): boolean { return this.shapes.has(id); }
  size(): number { return this.shapes.size; }
  snapshot(): readonly NativeShape[] { return [...this.shapes.values()]; }
  version(): number { return this.revision; }
  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };
  put(shape: NativeShape): void { this.shapes.set(shape.id, shape); this.emit(); }
  /** Move a shape's ink window: when it starts and how long it takes (the pen caught up). */
  retime(id: string, committedAtMs: number, revealDurationMs: number): void {
    const shape = this.shapes.get(id);
    if (shape === undefined) return;
    this.shapes.set(id, { ...shape, committedAtMs, revealDurationMs });
    this.emit();
  }
  delete(ids: readonly string[]): void {
    let changed = false;
    for (const id of ids) changed = this.shapes.delete(id) || changed;
    if (changed) this.emit();
  }
  clear(): void { if (this.shapes.size > 0) { this.shapes.clear(); this.emit(); } }
  private emit(): void { this.revision += 1; for (const listener of this.listeners) listener(); }
}

/* -------------------------------------------------------------------------- */
/* W2-T13 — camera follow (BP5 "Mobile and accessibility")                     */
/* -------------------------------------------------------------------------- */

/*
 * WHAT GOES WRONG WITHOUT THIS, and it is not clipping.
 *
 * The root `<svg>` below is a FIXED `0 0 boardWidth boardHeight` window with
 * `preserveAspectRatio="… meet"`, so the whole board is always in frame — ink never
 * leaves the viewport. It becomes ILLEGIBLE instead. On a 375 px handset the board
 * region is roughly 342x224 CSS px, which fits the full 1280x720 board at a scale
 * of about 0.267: the worker's 30-unit teaching text lands at about 8 CSS px.
 *
 * So "new ink stays in view on a phone viewport" is a legibility bar, not a
 * visibility one, and the fix is a MOVING SUB-RECTANGLE of the same board — the
 * viewBox brackets what is being written now, padded, clamped to the board and to a
 * minimum size so it can never zoom past readable or past the board's edges.
 *
 * THREE THINGS THIS MUST NOT DISTURB, and does not:
 *
 *   1. COORDINATES. Every command stays in absolute board units. The worker's
 *      erase list (`publish.py`) names shapes by `computeTutorShapeId`, which reads
 *      only `batchId` and `commandIndex` — never geometry — so no camera position
 *      can perturb an id.
 *   2. THE MAIN THREAD. The viewBox is written IMPERATIVELY, one `setAttribute`
 *      per frame from a node reference, exactly as `CharacterStage` writes the
 *      mouth. Holding it in React state would re-run `store.snapshot()` and
 *      re-render every shape on every camera step, on the thread that also decodes
 *      the audio — which is a missed barge-in (ADR-003, P-R21).
 *   3. REDUCED MOTION. BP5: "Reduced-motion preferences disable decorative
 *      transitions, not teaching ink." The camera still moves; it steps instead of
 *      easing, so nothing slides across the screen.
 */

/** A rectangle in board units. Same axes as every draw command. */
export interface CameraRect {
  readonly x: number;
  readonly y: number;
  readonly w: number;
  readonly h: number;
}

export interface CameraOptions {
  readonly boardWidth: number;
  readonly boardHeight: number;
  /** Breathing room around the focused ink, in board units. */
  readonly padding: number;
  /** The narrowest the viewBox may get — the zoom ceiling, and the legibility floor. */
  readonly minWidth: number;
  /** How many recently committed shapes stay in frame. The window that scrolls. */
  readonly recentShapes: number;
  /** Ease duration. Zero, or reduced motion, steps instead. */
  readonly easeMs: number;
  /** Below this much movement the camera holds still, so it does not jitter. */
  readonly settleUnits: number;
}

/*
 * INTEGRATION POINT (W2-T13): these five numbers belong in limits.json.
 *
 * `padding`, `minWidth`, `recentShapes`, `easeMs` and `settleUnits` are VALUES, so
 * by the repo's first rule they belong in `packages/contracts/limits.json` under
 * `canvas` — adding KEYS to an existing section needs no `limits.py` edit, since
 * `LIMIT_SECTIONS` mirrors sections rather than keys. That file belongs to another
 * lane this week, so the numbers below are a FALLBACK and the read is the switch:
 * add the five keys to `limits.json` and `limits.ts` and every one of them is
 * picked up here with no further edit. Until then this block is the only place in
 * the repo that spells them, and no value here duplicates one limits.json owns.
 *
 * `minWidth` is half the board on purpose: it doubles the rendered scale on a
 * 375 px handset (about 0.53 rather than 0.27), which takes the worker's 30-unit
 * text from roughly 8 CSS px to roughly 16.
 */
export const DEFAULT_CAMERA_OPTIONS: CameraOptions = Object.freeze({
  boardWidth: LIMITS.canvas.boardWidth,
  boardHeight: LIMITS.canvas.boardHeight,
  padding: LIMITS.canvas.cameraPadding,
  minWidth: LIMITS.canvas.cameraMinWidth,
  recentShapes: LIMITS.canvas.cameraRecentShapes,
  easeMs: LIMITS.canvas.cameraEaseMs,
  settleUnits: LIMITS.canvas.cameraSettleUnits,
});

/** The whole board — where the camera starts, and where `reset()` returns it. */
export function fullBoardRect(options: CameraOptions = DEFAULT_CAMERA_OPTIONS): CameraRect {
  return { x: 0, y: 0, w: options.boardWidth, h: options.boardHeight };
}

export function unionRect(a: CameraRect, b: CameraRect): CameraRect {
  const x = Math.min(a.x, b.x);
  const y = Math.min(a.y, b.y);
  return { x, y, w: Math.max(a.x + a.w, b.x + b.w) - x, h: Math.max(a.y + a.h, b.y + b.h) - y };
}

/** Rough advance width per character, as a fraction of the font size. */
const TEXT_ADVANCE_RATIO = LIMITS.canvas.textAdvanceRatio;
/** Line box height, as a fraction of the font size. */
const TEXT_LINE_RATIO = 1.25;
/** What `Shape` falls back to when a text command carries no `fontSize`. */
export const TEXT_DEFAULT_SIZE = 24;

export interface BoardTextLayout {
  readonly lines: readonly string[];
  readonly lineHeight: number;
  readonly bounds: CameraRect;
}

/** DOM-free wrapping keeps rendering, camera bounds, and rejection deterministic. */
export function layoutBoardText(
  command: Extract<NativeShape["command"], { op: "text" }>,
): BoardTextLayout | null {
  const size = command.fontSize ?? TEXT_DEFAULT_SIZE;
  const lineHeight = size * TEXT_LINE_RATIO;
  const availableWidth = LIMITS.canvas.boardWidth - command.x;
  const maxCharacters = Math.floor(availableWidth / (size * TEXT_ADVANCE_RATIO));
  const maxLines = Math.floor((LIMITS.canvas.maxDocumentHeight - (command.y - size)) / lineHeight);
  if (maxCharacters < 1 || maxLines < 1 || command.y - size < 0) return null;

  const lines: string[] = [];
  for (const paragraph of command.text.split(/\r?\n/)) {
    const words = paragraph.trim().split(/\s+/).filter(Boolean);
    if (words.length === 0) {
      lines.push("");
      continue;
    }
    let current = "";
    for (const word of words) {
      let remainder = word;
      while (remainder.length > maxCharacters) {
        if (current) {
          lines.push(current);
          current = "";
        }
        lines.push(remainder.slice(0, maxCharacters));
        remainder = remainder.slice(maxCharacters);
      }
      const candidate = current ? `${current} ${remainder}` : remainder;
      if (candidate.length <= maxCharacters) current = candidate;
      else {
        lines.push(current);
        current = remainder;
      }
    }
    if (current) lines.push(current);
  }
  if (lines.length === 0 || lines.length > maxLines) return null;
  const widest = Math.max(...lines.map((line) => line.length));
  return {
    lines,
    lineHeight,
    bounds: {
      x: command.x,
      y: command.y - size,
      w: widest * size * TEXT_ADVANCE_RATIO,
      h: lines.length * lineHeight,
    },
  };
}

/**
 * The board-space box one committed shape occupies.
 *
 * Text is an ESTIMATE — measuring a glyph run needs layout, and a layout read here
 * would be exactly the main-thread cost this design avoids. An estimate is enough:
 * it decides where to point a camera, not where to draw anything, and it is padded
 * afterwards regardless.
 */
export function commandBounds(command: NativeShape["command"]): CameraRect | null {
  switch (command.op) {
    case "freehand":
    case "polyline":
    case "highlight": {
      const pts = command.points.map((point) => normalizePoint(point as never));
      if (pts.length === 0) return null;
      const xs = pts.map((point) => point.x);
      const ys = pts.map((point) => point.y);
      const x = Math.min(...xs);
      const y = Math.min(...ys);
      return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y };
    }
    case "rect":
    case "ellipse":
    case "image":
      return { x: command.x, y: command.y, w: command.w, h: command.h };
    case "arrow": {
      const x = Math.min(command.x1, command.x2);
      const y = Math.min(command.y1, command.y2);
      return { x, y, w: Math.abs(command.x2 - command.x1), h: Math.abs(command.y2 - command.y1) };
    }
    case "text": {
      return layoutBoardText(command)?.bounds ?? null;
    }
  }
}

function clampTo(value: number, low: number, high: number): number {
  return Math.min(high, Math.max(low, value));
}

/**
 * Turn a focus rectangle into the viewBox that shows it.
 *
 * Pad it, force it to at least `minWidth` and to the BOARD'S OWN ASPECT RATIO, cap
 * it at the board, then centre it on the focus and slide it back inside the board's
 * bounds. Matching the board aspect is what keeps `preserveAspectRatio` behaving
 * exactly as it does today at full zoom — the letterboxing is unchanged, only the
 * window moved.
 */
export function cameraViewBox(
  focus: CameraRect,
  options: CameraOptions = DEFAULT_CAMERA_OPTIONS,
): CameraRect {
  const aspect = options.boardWidth / options.boardHeight;
  const padded = {
    x: focus.x - options.padding,
    y: focus.y - options.padding,
    w: focus.w + options.padding * 2,
    h: focus.h + options.padding * 2,
  };
  let w = Math.max(padded.w, options.minWidth);
  let h = Math.max(padded.h, options.minWidth / aspect);
  if (w / h > aspect) {
    h = w / aspect;
  } else {
    w = h * aspect;
  }
  if (w > options.boardWidth || h > options.boardHeight) {
    w = options.boardWidth;
    h = options.boardHeight;
  }
  const centreX = padded.x + padded.w / 2;
  const centreY = padded.y + padded.h / 2;
  return {
    x: clampTo(centreX - w / 2, 0, options.boardWidth - w),
    y: clampTo(centreY - h / 2, 0, options.boardHeight - h),
    w,
    h,
  };
}

/** Two decimals is finer than a board unit is worth, and keeps the attribute short. */
function roundUnits(value: number): number {
  return Math.round(value * 100) / 100;
}

export function formatViewBox(rect: CameraRect): string {
  return `${roundUnits(rect.x)} ${roundUnits(rect.y)} ${roundUnits(rect.w)} ${roundUnits(rect.h)}`;
}

function rectDrift(a: CameraRect, b: CameraRect): number {
  return Math.max(
    Math.abs(a.x - b.x),
    Math.abs(a.y - b.y),
    Math.abs(a.w - b.w),
    Math.abs(a.h - b.h),
  );
}

/** True when `inner` is entirely inside `outer`. The literal "stays in view" test. */
export function rectContains(outer: CameraRect, inner: CameraRect): boolean {
  return (
    inner.x >= outer.x &&
    inner.y >= outer.y &&
    inner.x + inner.w <= outer.x + outer.w &&
    inner.y + inner.h <= outer.y + outer.h
  );
}

function lerpRect(from: CameraRect, to: CameraRect, t: number): CameraRect {
  return {
    x: from.x + (to.x - from.x) * t,
    y: from.y + (to.y - from.y) * t,
    w: from.w + (to.w - from.w) * t,
    h: from.h + (to.h - from.h) * t,
  };
}

function prefersReducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

/**
 * The camera. It owns one string — the root `<svg>`'s `viewBox` — and nothing else.
 *
 * `write` is a sink rather than a node so this class can be driven with no DOM,
 * which is how the acceptance test measures a 375 px viewport without a browser.
 */
export class BoardCamera {
  private readonly options: CameraOptions;
  private readonly recent: CameraRect[] = [];
  private view: CameraRect;
  private from: CameraRect;
  private target: CameraRect;
  private startedAt = 0;
  private frame: number | null = null;
  private disposed = false;

  constructor(
    private readonly write: (viewBox: string) => void,
    options: Partial<CameraOptions> = {},
    private readonly scheduler: FrameScheduler = defaultFrameScheduler,
    private readonly reduceMotion: boolean = prefersReducedMotion(),
  ) {
    this.options = { ...DEFAULT_CAMERA_OPTIONS, ...options };
    this.view = fullBoardRect(this.options);
    this.from = this.view;
    this.target = this.view;
  }

  /** Where the camera is right now, in board units. */
  viewBox(): CameraRect {
    return this.view;
  }

  /** Where it is heading. Equal to `viewBox()` once a move has settled. */
  targetViewBox(): CameraRect {
    return this.target;
  }

  /**
   * Follow the shapes just committed.
   *
   * The window is the last `recentShapes` boxes, so old ink scrolls off and the
   * camera trails the writing instead of growing monotonically to the whole board.
   */
  follow(bounds: readonly CameraRect[]): void {
    if (this.disposed || bounds.length === 0) {
      return;
    }
    for (const rect of bounds) {
      this.recent.push(rect);
    }
    while (this.recent.length > this.options.recentShapes) {
      this.recent.shift();
    }
    const focus = this.recent.reduce(unionRect);
    const next = cameraViewBox(focus, this.options);
    if (rectDrift(next, this.target) <= this.options.settleUnits) {
      return;
    }
    this.retarget(next);
  }

  /** Back to the whole board. What `clearBoard()` calls. */
  reset(): void {
    if (this.disposed) {
      return;
    }
    this.recent.length = 0;
    this.retarget(fullBoardRect(this.options));
  }

  dispose(): void {
    this.disposed = true;
    if (this.frame !== null) {
      this.scheduler.cancel(this.frame);
      this.frame = null;
    }
  }

  private retarget(next: CameraRect): void {
    this.from = this.view;
    this.target = next;
    this.startedAt = this.scheduler.now();
    if (this.reduceMotion || this.options.easeMs <= 0) {
      this.view = next;
      this.paint();
      return;
    }
    this.schedule();
  }

  private schedule(): void {
    if (this.disposed || this.frame !== null) {
      return;
    }
    this.frame = this.scheduler.request(() => this.step());
  }

  private step(): void {
    this.frame = null;
    if (this.disposed) {
      return;
    }
    const t = clampTo((this.scheduler.now() - this.startedAt) / this.options.easeMs, 0, 1);
    // Ease-out: the camera arrives early in the move, so the writing is legible for
    // most of the transition rather than at the end of it.
    this.view = lerpRect(this.from, this.target, 1 - (1 - t) * (1 - t));
    this.paint();
    if (t < 1) {
      this.schedule();
    }
  }

  /** One attribute write. No layout read, no React commit. */
  private paint(): void {
    this.write(formatViewBox(this.view));
  }
}

export class NativeSvgCanvasApplier implements CanvasCommandApplier {
  private queue: NormalizedTutorCommand[] = [];
  private frame: number | null = null;
  private disposed = false;
  private applied = 0;
  private duplicates = 0;
  private readonly rejected: string[] = [];
  /**
   * When the most recently committed text line finishes writing, on the ink clock.
   * The next shape starts there, so a batch of lines is written one after another.
   */
  private revealCursorMs = Number.NEGATIVE_INFINITY;
  /**
   * The batch the pen is writing and its pace (`pace`): how many times faster than their own
   * time its shapes are written, or null for the pen's own pace (no `revealMs`).
   */
  private pacing: { readonly batchId: string; readonly speed: number | null } | null = null;
  /** Each queued command's validation, done once: when its batch is paced or it is committed. */
  private readonly checked = new WeakMap<NormalizedTutorCommand, ReturnType<typeof validateTutorDrawCommand>>();
  /** This frame's commits, logged once the frame's budget is spent (`inkLedger.ts`). */
  private committed: InkCommit[] = [];

  constructor(
    readonly store: NativeSvgStore,
    private readonly scheduler: FrameScheduler = defaultFrameScheduler,
    /**
     * W2-T13. Optional and last, so every existing call site — and every existing
     * test — constructs an applier with no camera and behaves exactly as before.
     * A board with no camera is the pre-W2-T13 board, which is the state this
     * task's cut order says must keep working.
     */
    private readonly camera: BoardCamera | null = null,
  ) {}

  applyCommands(commands: readonly NormalizedTutorCommand[]): void {
    if (!this.disposed && commands.length > 0) { this.queue.push(...commands); this.schedule(); }
  }
  deleteShapes(shapeIds: readonly string[]): void { if (!this.disposed) this.store.delete(shapeIds); }
  clearBoard(): void {
    if (!this.disposed) {
      this.queue = [];
      this.store.clear();
      this.revealCursorMs = Number.NEGATIVE_INFINITY;
      this.pacing = null;
      // Nothing left to follow: back to the whole board rather than a window onto
      // ink that is no longer there.
      this.camera?.reset();
    }
  }
  pendingCount(): number { return this.queue.length; }
  stats(): ApplyStats {
    return { applied: this.applied, pending: this.queue.length, rejected: [...this.rejected], duplicates: this.duplicates };
  }
  snapshot(): readonly NativeShape[] { return this.store.snapshot(); }
  dispose(): void {
    this.disposed = true;
    this.queue = [];
    if (this.frame !== null) this.scheduler.cancel(this.frame);
    this.frame = null;
  }
  flushFrame(): void { this.tick(); }
  private schedule(): void {
    if (!this.disposed && this.frame === null && this.queue.length > 0) this.frame = this.scheduler.request(() => this.tick());
  }
  private tick(): void {
    this.frame = null;
    if (this.disposed || this.queue.length === 0) return;
    const startedAt = this.scheduler.now();
    let spent = 0;
    // W2-T13: what was committed THIS frame, for the camera. Collected rather than
    // followed per shape so one frame of ink is one camera move, not twelve.
    const drawn: CameraRect[] = [];
    while (this.queue.length > 0 && spent < LIMITS.canvas.maxApplyPerFrame) {
      if (spent > 0 && this.scheduler.now() - startedAt >= LIMITS.canvas.maxApplyMsPerFrame) break;
      const item = this.queue.shift();
      if (item) {
        const bounds = this.commit(item);
        if (bounds !== null) drawn.push(bounds);
      }
      spent += 1;
    }
    // After the budgeted loop, never inside it: the camera must not be able to
    // spend any of `maxApplyMsPerFrame`.
    if (drawn.length > 0) this.camera?.follow(drawn);
    // The ledger likewise: logging spends none of the frame's budget.
    const committed = this.committed;
    this.committed = [];
    for (const commit of committed) inkCommitted(commit);
    this.schedule();
  }
  private check(item: NormalizedTutorCommand): ReturnType<typeof validateTutorDrawCommand> {
    let checked = this.checked.get(item);
    if (checked === undefined) {
      checked = validateTutorDrawCommand(item.command);
      this.checked.set(item, checked);
    }
    return checked;
  }
  /** Returns the committed shape's board-space box, or null if nothing was drawn. */
  private commit(item: NormalizedTutorCommand): CameraRect | null {
    const checked = this.check(item);
    if (!checked.ok) { this.rejected.push(checked.error); return null; }
    if (checked.command.op === "erase") {
      this.store.delete(checked.command.shapeIds);
      this.applied += 1;
      // An erase that leaves the board empty is a new board (the learner asked to start
      // the lesson again): the camera and the pen start over, as `clearBoard()` does.
      if (this.store.size() === 0) {
        this.revealCursorMs = Number.NEGATIVE_INFINITY;
        this.pacing = null;
        this.camera?.reset();
      }
      return null;
    }
    if (checked.command.op === "text" && layoutBoardText(checked.command) === null) {
      this.rejected.push("invalid_command:board_content_too_large");
      return null;
    }
    const id = computeTutorShapeId(item.meta);
    if (this.store.has(id)) { this.duplicates += 1; return null; }
    if (this.store.size() >= LIMITS.canvas.maxTotalShapes) { this.rejected.push(`board_full:${item.meta.batchId}`); return null; }
    const clockNowMs = this.store.revealClock.now();
    const picture = checked.command.op === "image";
    // A batch drawn as its words are heard is paced, once, as its first shape is committed:
    // the pen catches up if it is behind, and the batch is fitted to its words (`pace`).
    if (!picture && this.pacing?.batchId !== item.meta.batchId) this.pacing = this.pace(clockNowMs, item.meta.batchId, checked.command);
    const speed = picture ? null : this.pacing?.speed ?? null;
    // One stroke at a time, like a pen: each shape starts when the one before it has been
    // written or drawn, so a table, chart or flow builds up in drawing order. A picture is
    // put up, not handwritten: it starts the moment its batch is released and fades in
    // while the pen carries on, and it neither waits for the pen nor holds it.
    const startsAtMs = picture ? clockNowMs : Math.max(clockNowMs, this.revealCursorMs);
    const ownMs = revealDurationMs(checked.command);
    const durationMs = speed === null ? ownMs : Math.max(fastestInkMs(checked.command), ownMs / speed);
    // The gap is the hand's: it lifts, travels and changes tool before the next ink starts.
    if (!picture) this.revealCursorMs = startsAtMs + durationMs + LIMITS.canvas.penTravelMs / (speed ?? 1);
    this.store.put({ id, command: checked.command, batchId: item.meta.batchId, committedAtMs: startsAtMs, revealClock: this.store.revealClock, ...(durationMs !== ownMs ? { revealDurationMs: durationMs } : {}), ...(picture ? { mediaState: { acknowledged: null } } : {}) });
    this.applied += 1;
    this.committed.push({
      id,
      batchId: item.meta.batchId,
      audioSegmentId: item.meta.audioSegmentId,
      op: checked.command.op,
      // The ink clock less its paused time, moved onto the ledger's wall clock.
      startsAtMs: ledgerNow() + (startsAtMs - clockNowMs),
      durationMs,
      ...(checked.command.op === "text" ? { chars: checked.command.text.length, revealMs: checked.command.revealMs ?? null } : {}),
    });
    return commandBounds(checked.command);
  }

  /**
   * How the batch whose first shape is `command` is written. A batch drawn as its words are
   * heard (a text row with `revealMs`) has a window: its rows' `revealMs`, summed, which the
   * worker measured to end where the next ink is due. Its shapes, written one after another
   * with the hand's travel between them, are sped up just enough to end with that window,
   * never more than `penMaxSpeedup` times (`fastestInkMs`). When the pen is still busy with
   * earlier ink by more than `penCatchUpMs`, it catches up first, and the batch starts as
   * soon as that ink ends. A batch without `revealMs` keeps the pen's own pace.
   */
  private pace(nowMs: number, batchId: string, command: TutorDrawCommand): { batchId: string; speed: number | null } {
    const commands = [command];
    for (const queued of this.queue) {
      if (queued.meta.batchId !== batchId) continue;
      const checked = this.check(queued);
      if (checked.ok && checked.command.op !== "image" && checked.command.op !== "erase") commands.push(checked.command);
    }
    const rows = commands.filter((each) => each.op === "text" && each.revealMs !== undefined);
    if (rows.length === 0) return { batchId, speed: null };
    const behindMs = this.revealCursorMs - nowMs;
    if (behindMs > LIMITS.canvas.penCatchUpMs) this.catchUp(nowMs, batchId, behindMs);
    const windowMs = rows.reduce((total, row) => total + (row.op === "text" ? row.revealMs ?? 0 : 0), 0);
    const ownMs = commands.reduce((total, each) => total + revealDurationMs(each), 0) + LIMITS.canvas.penTravelMs * (commands.length - 1);
    const roomMs = nowMs + windowMs - Math.max(nowMs, this.revealCursorMs);
    const speed = roomMs > 0 ? Math.min(LIMITS.canvas.penMaxSpeedup, Math.max(1, ownMs / roomMs)) : LIMITS.canvas.penMaxSpeedup;
    return { batchId, speed };
  }

  /**
   * The pen is behind: the handwriting still running, or still waiting its turn, is sped up
   * toward ending `penCatchUpMs` from now, one shape after another as before. No shape goes
   * faster than `fastestInkMs` allows or slower than it was going, so a backlog longer than
   * `penMaxSpeedup` times the budget takes longer than the budget instead of snapping. A
   * shape already being written keeps the progress it has (its start moves back on paper,
   * not on screen). Pictures are left where they are: a picture is not handwriting and is
   * never on the pen's queue. Each retimed shape is logged with its new window
   * (`ink.catch_up`, with `catchUpMs`, when the backlog now ends), so the ledger stays true.
   */
  private catchUp(nowMs: number, batchId: string, behindMs: number): void {
    const budgetMs = LIMITS.canvas.penCatchUpMs;
    const ratio = budgetMs / behindMs;
    const travelMs = LIMITS.canvas.penTravelMs / LIMITS.canvas.penMaxSpeedup;
    /** A gap the hand travels, shortened by `ratio` but never below its fastest travel. */
    const sooner = (gapMs: number) => Math.min(gapMs, Math.max(gapMs * ratio, travelMs));
    const backlog = this.store.snapshot()
      .filter((shape) => shape.committedAtMs !== undefined && shape.command.op !== "image")
      .map((shape) => ({ shape, startsAtMs: shape.committedAtMs ?? 0, durationMs: revealDurationMs(shape.command, shape.revealDurationMs) }))
      .filter((ink) => ink.startsAtMs + ink.durationMs > nowMs)
      .sort((a, b) => a.startsAtMs - b.startsAtMs);
    const retimed: { id: string; startsAtMs: number; durationMs: number }[] = [];
    // Where the pen is free on the new plan, and where the shape before ended on the old.
    let cursorMs = nowMs;
    let endedMs = nowMs;
    for (const ink of backlog) {
      const fastestMs = fastestInkMs(ink.shape.command);
      const endsAtMs = ink.startsAtMs + ink.durationMs;
      let startsAtMs: number;
      let durationMs: number;
      if (ink.startsAtMs < nowMs) {
        const progress = (nowMs - ink.startsAtMs) / ink.durationMs;
        const leftMs = endsAtMs - nowMs;
        const soonerMs = Math.min(leftMs, Math.max(leftMs * ratio, (1 - progress) * fastestMs));
        durationMs = soonerMs / (1 - progress);
        startsAtMs = nowMs - progress * durationMs;
        cursorMs = Math.max(cursorMs, nowMs + soonerMs);
      } else {
        startsAtMs = cursorMs + sooner(Math.max(0, ink.startsAtMs - endedMs));
        durationMs = Math.min(ink.durationMs, Math.max(ink.durationMs * ratio, fastestMs));
        cursorMs = startsAtMs + durationMs;
      }
      endedMs = Math.max(endedMs, endsAtMs);
      this.store.retime(ink.shape.id, startsAtMs, durationMs);
      retimed.push({ id: ink.shape.id, startsAtMs: ledgerNow() + (startsAtMs - nowMs), durationMs });
    }
    this.revealCursorMs = cursorMs + sooner(Math.max(0, this.revealCursorMs - endedMs));
    inkCaughtUp({ batchId, behindMs, budgetMs, catchUpMs: this.revealCursorMs - nowMs, shapes: retimed });
  }
}

/** A colour the worker sent, or the fallback: a hex code or a CSS colour name, nothing else. */
export function color(raw: string | undefined, fallback = "#172033"): string {
  return raw && /^(#[0-9a-f]{3,8}|[a-z-]+)$/i.test(raw) ? raw : fallback;
}
/** A stroke's points as the `points` attribute of a polyline. */
export function points(command: { points: readonly unknown[] }): string {
  return command.points.map((point) => normalizePoint(point as never)).map(({ x, y }) => `${x},${y}`).join(" ");
}
/**
 * How long a text's ink takes. `inkMs`, when there is one, is the measured span of the
 * sentence the text is written with (its `revealMs`, or the caught-up time), so the pen
 * finishes with the voice; without it the character estimate stands, capped at
 * `LIMITS.canvas.inkRevealMaxMs`.
 */
export function inkRevealTiming(characterCount: number, committedAtMs: number | undefined, now = Date.now(), inkMs?: number) {
  const durationMs = inkMs !== undefined
    ? Math.max(1, inkMs)
    : Math.min(LIMITS.canvas.inkRevealMaxMs, characterCount / LIMITS.session.slides.inkCharsPerSecond * 1000);
  // Negative while the shape waits for the line before it to finish writing.
  const elapsedMs = committedAtMs === undefined ? durationMs : now - committedAtMs;
  return { durationMs, elapsedMs, finished: elapsedMs >= durationMs };
}

/** How fast the pen draws `command`, in board units a second: a box is ruled, faster than a hand writes. */
function penSpeed(command: TutorDrawCommand): number {
  return command.op === "rect" ? LIMITS.canvas.penBoxPixelsPerSecond : LIMITS.canvas.penPixelsPerSecond;
}

/** How far the pen travels to draw `command`, in board units. */
function penDistance(command: TutorDrawCommand): number {
  switch (command.op) {
    case "rect":
      return 2 * (command.w + command.h);
    case "ellipse":
      return (Math.PI * (command.w + command.h)) / 2;
    case "arrow":
      return Math.hypot(command.x2 - command.x1, command.y2 - command.y1);
    case "polyline":
    case "freehand":
    case "highlight": {
      const path = command.points.map((point) => normalizePoint(point as never));
      return path.slice(1).reduce((total, point, index) => total + Math.hypot(point.x - path[index].x, point.y - path[index].y), 0);
    }
    default:
      return 0;
  }
}

/**
 * Reveal timing for a drawn shape: its pen distance at `LIMITS.canvas.penPixelsPerSecond`
 * (a box's outline at `LIMITS.canvas.penBoxPixelsPerSecond`: ruled, not handwritten),
 * capped, or `inkMs` once the pen has caught up. A picture is not drawn: it fades in over
 * `LIMITS.canvas.imageFadeMs`.
 */
export function strokeRevealTiming(command: TutorDrawCommand, committedAtMs: number | undefined, now = Date.now(), inkMs?: number) {
  const durationMs = command.op === "image"
    ? LIMITS.canvas.imageFadeMs
    : inkMs !== undefined
    ? Math.max(1, inkMs)
    : Math.max(1, Math.min(LIMITS.canvas.inkRevealMaxMs, (penDistance(command) / penSpeed(command)) * 1000));
  const elapsedMs = committedAtMs === undefined ? durationMs : now - committedAtMs;
  return { durationMs, elapsedMs, finished: elapsedMs >= durationMs };
}

/**
 * The time a text's own letters take when its whole ink (letters, then each mark after a
 * hand's travel) must fit `inkMs`: the marks keep their pen time and the letters take what
 * is left, so the pen finishes with the voice even when it rings or highlights a phrase
 * after writing it. Undefined without `inkMs`: the estimate stands.
 */
export function textInkMs(command: TextCommand, inkMs: number | undefined): number | undefined {
  if (inkMs === undefined) return undefined;
  return Math.max(1, inkMs - textMarksMs(command));
}

/** The time a text's own marks take after its letters, each a hand's travel apart. */
function textMarksMs(command: TextCommand): number {
  return placeTextMarks(command).reduce((total, mark) => total + mark.durationMs + LIMITS.canvas.penTravelMs, 0);
}

/**
 * How long `command` holds the pen before the next shape may start. `inkMs` is a
 * caught-up time; without it a text's `revealMs` is used when it carries one.
 */
export function revealDurationMs(command: TutorDrawCommand, inkMs?: number): number {
  if (command.op === "erase") return 0;
  if (command.op === "text") {
    const textMs = inkRevealTiming(command.text.length, 0, 0, textInkMs(command, inkMs ?? command.revealMs)).durationMs;
    return markWindows(textMs, placeTextMarks(command)).at(-1)?.endMs ?? textMs;
  }
  return strokeRevealTiming(command, 0, 0, inkMs).durationMs;
}

/**
 * The least time `command` may hold the pen when the pen writes faster than its own time
 * (a batch paced to its words, or the pen catching up): `LIMITS.canvas.penMaxSpeedup`
 * times faster at most, a text's marks at their own time. A row drawn with its words is
 * also never written faster than `penMaxSpeedup` times a hand's pace
 * (`LIMITS.session.slides.inkCharsPerSecond`), however short its words: it is written,
 * never snapped.
 */
export function fastestInkMs(command: TutorDrawCommand): number {
  if (command.op !== "text") return revealDurationMs(command) / LIMITS.canvas.penMaxSpeedup;
  const marksMs = textMarksMs(command);
  const lettersMs = revealDurationMs(command) - marksMs;
  const handMs = command.revealMs === undefined ? 0 : (command.text.length / LIMITS.session.slides.inkCharsPerSecond) * 1000;
  return Math.max(lettersMs, handMs) / LIMITS.canvas.penMaxSpeedup + marksMs;
}

/** Layout effects do nothing on the server; there the estimate is all there is. */
const useLayoutEffectOnClient = typeof window === "undefined" ? useEffect : useLayoutEffect;

/** A marked phrase, placed: which line it is on, where along it, and the stroke that marks it. */
export interface PlacedMark { kind: "highlight" | "circle"; text: string; line: number; x: number; w: number; d: string; points: readonly { x: number; y: number }[]; durationMs: number }

/** When each mark is drawn, counted from the text's commit: after the text, a hand's travel apart. */
export function markWindows(textDurationMs: number, marks: readonly PlacedMark[]): { startMs: number; endMs: number }[] {
  let cursor = textDurationMs;
  return marks.map((mark) => {
    const startMs = cursor + LIMITS.canvas.penTravelMs;
    cursor = startMs + mark.durationMs;
    return { startMs, endMs: cursor };
  });
}

/** A hand-drawn ring round a box: a loop that starts upper left, closes in slightly and overshoots its start. */
export function ringPoints(x: number, y: number, w: number, h: number): { x: number; y: number }[] {
  const steps = 40;
  const sweep = Math.PI * 2 * 1.1;
  return Array.from({ length: steps + 1 }, (_, index) => {
    const t = index / steps;
    const angle = -2.5 + sweep * t;
    const grow = 1.06 - 0.1 * t;
    return { x: x + w / 2 + (w / 2) * grow * Math.cos(angle), y: y + h / 2 + (h / 2) * grow * Math.sin(angle) };
  });
}

export function ringPath(x: number, y: number, w: number, h: number): string {
  const points = ringPoints(x, y, w, h);
  const round = (value: number) => Math.round(value * 10) / 10;
  let d = `M${round(points[0].x)},${round(points[0].y)}`;
  for (let index = 1; index < points.length - 1; index += 1) {
    const here = points[index];
    const next = points[index + 1];
    d += ` Q${round(here.x)},${round(here.y)} ${round((here.x + next.x) / 2)},${round((here.y + next.y) / 2)}`;
  }
  const last = points[points.length - 1];
  return `${d} L${round(last.x)},${round(last.y)}`;
}

/**
 * Where each mark of a text command goes. `measure` reads the phrase's real extent from the
 * rendered ink; without it the character estimate stands in. Timing always comes from the
 * estimate, so the writing queue is the same whether or not the ink has been measured yet.
 */
export function placeTextMarks(
  command: TutorDrawCommand,
  measure?: (line: number, start: number, length: number) => { x: number; w: number } | null,
): PlacedMark[] {
  if (command.op !== "text" || !command.marks?.length) return [];
  const layout = layoutBoardText(command);
  if (!layout) return [];
  const size = command.fontSize ?? TEXT_DEFAULT_SIZE;
  const advance = size * TEXT_ADVANCE_RATIO;
  const placed: PlacedMark[] = [];
  for (const mark of command.marks) {
    const phrase = mark.text.trim().toLowerCase();
    const line = layout.lines.findIndex((text) => text.toLowerCase().includes(phrase));
    if (!phrase || line < 0) continue;
    const start = layout.lines[line].toLowerCase().indexOf(phrase);
    const estimate = { x: start * advance, w: phrase.length * advance };
    const box = measure?.(line, start, phrase.length) ?? estimate;
    const left = command.x + box.x;
    const baseline = command.y + layout.lineHeight * line;
    const ring = mark.kind === "circle";
    const swipe = [{ x: left - size * 0.1, y: baseline - size * 0.3 }, { x: left + box.w + size * 0.1, y: baseline - size * 0.34 }];
    const points = ring ? ringPoints(left - size * 0.35, baseline - size * 0.95, box.w + size * 0.7, size * 1.4) : swipe;
    const d = ring
      ? ringPath(left - size * 0.35, baseline - size * 0.95, box.w + size * 0.7, size * 1.4)
      : `M${swipe[0].x},${swipe[0].y} L${swipe[1].x},${swipe[1].y}`;
    const travel = ring ? (Math.PI * (estimate.w + size * 2.1)) / 2 * 1.1 : estimate.w;
    // A mark is deliberate: the hand moves at half its writing speed.
    const durationMs = Math.max(1, Math.min(LIMITS.canvas.inkRevealMaxMs, (travel / (LIMITS.canvas.penPixelsPerSecond / 2)) * 1000));
    placed.push({ kind: mark.kind, text: mark.text, line, x: left, w: box.w, d, points, durationMs });
  }
  return placed;
}

/** One highlighter swipe or pen ring, drawn after its line has been written. */
function TextMarkInk({ mark, size, clock, startMs }: { mark: PlacedMark; size: number; clock: BoardInkClock | undefined; startMs: number | undefined }) {
  // The hand that draws it is the board's one hand (`BoardHand`), on the same clock.
  // eslint-disable-next-line react-hooks/exhaustive-deps -- read once per window: again when the pen catches up
  const now = useMemo(() => clock?.now() ?? Date.now(), [startMs]);
  const finished = startMs === undefined || now >= startMs + mark.durationMs;
  // Hidden until its turn: a waiting round-capped stroke would otherwise show as a dot.
  const motion = finished ? {} : { pathLength: 1, className: "board-mark-reveal", style: { animationDuration: `${mark.durationMs}ms`, animationDelay: `${(startMs ?? now) - now}ms` } };
  const highlight = mark.kind === "highlight";
  return <g data-board-mark={mark.kind}>
    {highlight
      ? <path {...motion} d={mark.d} fill="none" stroke={LIMITS.canvas.markHighlightColor} strokeWidth={size * 1.05} strokeOpacity="0.55" strokeLinecap="butt" style={{ ...motion.style, mixBlendMode: "multiply" }} />
      : <path {...motion} d={mark.d} fill="none" stroke={LIMITS.canvas.markCircleColor} strokeWidth={Math.max(2.5, size / 9)} strokeLinecap="round" strokeLinejoin="round" />}
  </g>;
}

function WritingText({ shape }: { shape: NativeShape & { command: Extract<NativeShape["command"], { op: "text" }> } }) {
  const clipId = useId().replace(/:/g, "");
  const c = shape.command;
  const layout = layoutBoardText(c);
  // Fixed at mount, and again when the pen catches up and moves this shape's window.
  const inkMs = shapeInkMs(shape);
  const timing = useMemo(
    () => inkRevealTiming(c.text.length, shape.committedAtMs, shape.revealClock?.now(), textInkMs(c, inkMs)),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the clock is read once per window
    [c, shape.committedAtMs, inkMs],
  );
  // The pen must stop where the text ends. The character estimate runs long, so the
  // real rendered width is measured before paint and the estimate is only a fallback.
  const textNodes = useRef<(SVGTextElement | null)[]>([]);
  const [measured, setMeasured] = useState<readonly number[] | null>(null);
  // Marks are placed from the estimate first, then from the ink once it can be measured.
  const [placedMarks, setPlacedMarks] = useState<readonly PlacedMark[]>(() => placeTextMarks(c));
  // The wipe and the pen share one width and one clock, so the text appears exactly
  // under the dot. When the clock runs out the clip is dropped altogether, so an
  // estimate that ran short can never leave the tail of a note hidden.
  const [done, setDone] = useState(timing.finished);
  useEffect(() => {
    if (done) return;
    const remaining = Math.max(0, timing.durationMs - timing.elapsedMs) + 60;
    const handle = setTimeout(() => setDone(true), remaining);
    return () => clearTimeout(handle);
  }, [done, timing]);
  useLayoutEffectOnClient(() => {
    if (timing.finished && !c.marks?.length) return;
    let alive = true;
    const read = () => {
      if (!alive) return;
      const widths = textNodes.current.map((node) => {
        try { return node?.getComputedTextLength?.() ?? Number.NaN; } catch { return Number.NaN; }
      });
      if (!timing.finished && widths.some((value) => Number.isFinite(value) && value > 0)) setMeasured(widths);
      if (c.marks?.length) setPlacedMarks(placeTextMarks(c, (line, start, length) => {
        const node = textNodes.current[line];
        try {
          const w = node?.getSubStringLength?.(start, length);
          const x = start > 0 ? node?.getSubStringLength?.(0, start) : 0;
          return w !== undefined && x !== undefined && Number.isFinite(w) && Number.isFinite(x) && w > 0 ? { x, w } : null;
        } catch { return null; }
      }));
    };
    read();
    // The handwriting face can arrive after first paint; measure again once it has.
    if (typeof document !== "undefined") void document.fonts?.ready.then(read);
    return () => { alive = false; };
  }, [timing.finished, c]);
  if (!layout) return null;
  const size = c.fontSize ?? TEXT_DEFAULT_SIZE;
  let preceding = 0;
  return <g data-ink-reveal={done ? "complete" : "writing"}>
    {layout.lines.map((line, index) => {
      const fraction = line.length / Math.max(1, c.text.length);
      const duration = Math.max(1, timing.durationMs * fraction);
      const delay = timing.durationMs * preceding / Math.max(1, c.text.length) - timing.elapsedMs;
      preceding += line.length;
      const y = c.y + layout.lineHeight * index;
      const real = measured?.[index];
      const estimate = line.length * size * TEXT_ADVANCE_RATIO;
      const width = Math.min(real !== undefined && Number.isFinite(real) && real > 0 ? real : estimate, LIMITS.canvas.boardWidth - c.x);
      const style = { animationDuration: `${duration}ms`, animationDelay: `${delay}ms`, "--ink-width": `${width}px` } as React.CSSProperties;
      return <g key={index}>
        {!done ? <defs><clipPath id={`${clipId}-${index}`} clipPathUnits="userSpaceOnUse"><rect className="board-writing-mask" x={c.x - size / 8} y={y - size} width={width + size / 4} height={layout.lineHeight} style={style} /></clipPath></defs> : null}
        <text ref={(node) => { textNodes.current[index] = node; }} x={c.x} y={y} fill={color(c.color)} fontSize={size} fontFamily="system-ui, sans-serif" clipPath={done ? undefined : `url(#${clipId}-${index})`}><tspan>{line}</tspan></text>
      </g>;
    })}
    {placedMarks.map((mark, index) => {
      const startMs = shape.committedAtMs === undefined ? undefined : shape.committedAtMs + markWindows(timing.durationMs, placedMarks)[index].startMs;
      return <TextMarkInk key={`${mark.kind}-${index}`} mark={mark} size={size} clock={shape.revealClock} startMs={startMs} />;
    })}
  </g>;
}

/** The slice of the rendered `<image>` node the receipt needs. */
export interface BoardImageNode {
  readonly isConnected: boolean;
  scrollIntoView(options: ScrollIntoViewOptions): void;
  getBoundingClientRect(): { width: number; height: number; top: number; bottom: number; left: number; right: number };
}

/** Whether a rendered box is actually on the learner's screen. */
export function boardImageOnScreen(node: BoardImageNode, viewport: { innerWidth: number; innerHeight: number; visible: boolean }): boolean {
  const rect = node.getBoundingClientRect();
  return viewport.visible && rect.width > 0 && rect.height > 0
    && rect.bottom > 0 && rect.top < viewport.innerHeight && rect.right > 0 && rect.left < viewport.innerWidth;
}

/**
 * What the board reports for a picture: `ready` once its bitmap is on the learner's screen,
 * `unseen` when it loaded but is not on screen (a hidden tab), `error` when it could not be
 * loaded. The worker hears `media_ready` for the first and `media_error` for the others:
 * either ends the wait of the turn that shows the picture. Only `error` shows the board's
 * "unavailable" frame with its Retry.
 */
export type BoardImageReceipt = "ready" | "unseen" | "error";

/**
 * From a loaded picture to its receipt: await its decode, bring it on screen, let it paint,
 * then report it. The lesson cursor is deliberately not consulted: the worker holds the
 * first audio of the turn that shows the picture (bounded) until this receipt, keyed by
 * `assetId`, and a cursor that moved between the picture's arrival and its decode must not
 * swallow it. Only an unmounted picture reports nothing.
 */
export async function settleBoardImage(
  image: {
    decode(): Promise<void>;
    node(): BoardImageNode | null;
    alive(): boolean;
    /** Resolves after the picture has had a frame to paint. */
    painted(): Promise<void>;
    onScreen(node: BoardImageNode): boolean;
  },
  notify: (receipt: BoardImageReceipt) => Promise<void>,
): Promise<void> {
  try {
    await image.decode();
    const node = image.node();
    if (!image.alive() || !node) return;
    node.scrollIntoView({ behavior: "instant", block: "center", inline: "nearest" });
    await image.painted();
    if (!image.alive() || !node.isConnected) return;
    await notify(image.onScreen(node) ? "ready" : "unseen");
  } catch {
    if (image.alive()) await notify("error");
  }
}

function LessonBoardImage({ shape, fade, onMediaEvent }: { shape: NativeShape & { command: Extract<NativeShape["command"], { op: "image" }> }; fade: boolean; onMediaEvent?: (event: LessonMediaEvent) => Promise<boolean> }) {
  const c = shape.command;
  const imageNode = useRef<SVGImageElement>(null);
  // Sent with the receipt for the record; it never gates the receipt.
  const stepAtMount = useRef(useTutorSessionStore.getState().cursor?.stepId).current;
  const acknowledgement = useRef(shape.mediaState ?? { acknowledged: null });
  const [failed, setFailed] = useState(acknowledgement.current.acknowledged === "error");
  const [attempt, setAttempt] = useState(0);
  // The picture's one fetch, started when its batch arrived (`prefetchLessonImage`): the
  // `<image>` shows the same object URL the decode read, so the asset is asked for once.
  const [href, setHref] = useState<string | undefined>(() => prefetchedLessonImage(c.assetId));
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const notify = async (receipt: BoardImageReceipt) => {
    if (receipt === "error") setFailed(true);
    const ready = receipt === "ready";
    if (acknowledgement.current.acknowledged === receipt || !onMediaEvent) return;
    acknowledgement.current.acknowledged = receipt;
    tutorLog.info("image.receipt", { t: ledgerNow(), assetId: c.assetId, receipt });
    if (!await onMediaEvent({ action: ready ? "media_ready" : "media_error", assetId: c.assetId, stepId: stepAtMount }).catch(() => false)) {
      acknowledgement.current.acknowledged = null;
      if (alive.current) setFailed(true);
    }
  };
  useEffect(() => {
    if (href !== undefined || failed) return;
    let current = true;
    prefetchLessonImage(c.assetId).then(
      (url) => { if (current && alive.current) setHref(url); },
      () => { if (current && alive.current) void notify("error"); },
    );
    return () => { current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- a retry is a new attempt
  }, [c.assetId, attempt, href, failed]);
  if (failed) return <g role="group" aria-label="Question image unavailable"><rect x={c.x} y={c.y} width={c.w} height={c.h} fill="#fff4ec" stroke="#b15c43" /><text x={c.x + 12} y={c.y + 30} fill="#743a29" fontSize={20}>Question image unavailable</text><foreignObject x={c.x + 12} y={c.y + 40} width={Math.max(1, c.w - 24)} height={Math.max(1, c.h - 40)}><button type="button" className="board-image-retry" onClick={() => { setFailed(false); setHref(undefined); setAttempt((value) => value + 1); }}>Retry image</button></foreignObject></g>;
  // Its place on the board is kept while its bytes are on their way; nothing is shown.
  if (href === undefined) return <g data-image-loading="true" />;
  // A picture is put up, not handwritten: it fades in the moment it is here.
  const motion = fade ? { className: "board-image-fade", style: { animationDuration: `${LIMITS.canvas.imageFadeMs}ms` } } : {};
  return <image ref={imageNode} key={attempt} href={href} x={c.x} y={c.y} width={c.w} height={c.h} preserveAspectRatio="xMidYMid meet" {...motion} onLoad={() => void settleBoardImage({
    decode: () => prefetchLessonImage(c.assetId).then(() => undefined),
    node: () => imageNode.current,
    alive: () => alive.current,
    painted: () => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))),
    onScreen: (node) => boardImageOnScreen(node, { innerWidth: window.innerWidth, innerHeight: window.innerHeight, visible: document.visibilityState === "visible" }),
  }, notify)} onError={() => void notify("error")}><title>{c.alt ?? "Tutor-provided image"}</title></image>;
}

/** A pen stroke the worker anchored to words of a written line (`on`). */
type AnchoredCommand = HighlightCommand | EllipseCommand | PolylineCommand;

/**
 * A pen stroke on words already written, laid where those words really are. The worker
 * (`ContinuousBoard.mark`) sends a stroke whose geometry it estimated from a character
 * width, and the line and the phrase's place in it (`on`); `box` is that phrase's extent
 * along the line as the board's handwriting face draws it. Without it the estimate stands.
 * The estimate drifts with the phrase's place in its line (live, 5 Nov 2026, session
 * c9c94fa7: "intro –", the end of its line, was highlighted past the line's end). The
 * stroke is returned without its anchor.
 */
export function anchoredStroke<C extends AnchoredCommand>(command: C, box: { x: number; w: number } | null): C {
  const { on, ...stroke } = command;
  if (!on || !box) return stroke as C;
  const size = on.fontSize;
  const left = on.x + box.x;
  const baseline = on.y;
  switch (command.op) {
    case "highlight":
      return { ...stroke, points: [{ x: left - size * 0.1, y: baseline - size * 0.3 }, { x: left + box.w + size * 0.1, y: baseline - size * 0.34 }] } as C;
    case "ellipse":
      return { ...stroke, x: left - size * 0.35, y: baseline - size * 0.95, w: box.w + size * 0.7, h: size * 1.4 } as C;
    default:
      return { ...stroke, points: [{ x: left, y: baseline + size * 0.15 }, { x: left + box.w, y: baseline + size * 0.2 }] } as C;
  }
}

/**
 * Measures the anchored phrase in the line as the board's face draws it (a hidden copy of
 * the line, in the same place and size as its text command drew it), then draws the stroke
 * there; once the handwriting face has arrived it measures again.
 */
function AnchoredMark({ shape }: { shape: NativeShape & { command: AnchoredCommand } }) {
  const c = shape.command;
  const on = c.on;
  const node = useRef<SVGTextElement | null>(null);
  const [box, setBox] = useState<{ x: number; w: number } | null>(null);
  useLayoutEffectOnClient(() => {
    if (!on) return;
    let alive = true;
    const read = () => {
      if (!alive) return;
      try {
        const text = node.current;
        const w = text?.getSubStringLength?.(on.at, on.length);
        const x = on.at > 0 ? text?.getSubStringLength?.(0, on.at) : 0;
        if (w !== undefined && x !== undefined && Number.isFinite(w) && Number.isFinite(x) && w > 0) setBox({ x, w });
      } catch {
        // The phrase is not where the anchor says: the estimate stands.
      }
    };
    read();
    if (typeof document !== "undefined") void document.fonts?.ready.then(read);
    return () => { alive = false; };
  }, [on?.text, on?.x, on?.y, on?.fontSize, on?.at, on?.length]);
  const placed = anchoredStroke(c, box);
  return <g data-board-anchored={c.op}>
    {on ? <text ref={node} x={on.x} y={on.y} fontSize={on.fontSize} fontFamily="system-ui, sans-serif" visibility="hidden" aria-hidden="true"><tspan>{on.text}</tspan></text> : null}
    <Shape shape={{ ...shape, command: placed }} />
  </g>;
}

export function Shape({ shape, onMediaEvent }: { shape: NativeShape; onMediaEvent?: (event: LessonMediaEvent) => Promise<boolean> }) {
  const c = shape.command;
  const timing = useMemo(
    () => strokeRevealTiming(c, shape.committedAtMs, shape.revealClock?.now(), shape.revealDurationMs),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the clock is read once per window
    [c, shape.committedAtMs, shape.revealDurationMs],
  );
  const motion = { animationDuration: `${timing.durationMs}ms`, animationDelay: `${-timing.elapsedMs}ms` };
  const stroke = timing.finished ? {} : { pathLength: 1, className: "board-stroke-reveal", style: motion };
  // Boxes and circles are drawn as a pen outline first, then filled.
  const outline = timing.finished ? {} : { pathLength: 1, className: "board-shape-draw", style: motion };
  switch (c.op) {
    case "freehand": return <polyline {...stroke} points={points(c)} fill="none" stroke={color(c.color)} strokeWidth={c.size ?? 3} strokeLinecap="round" strokeLinejoin="round" />;
    case "polyline":
      if (c.on) return <AnchoredMark shape={{ ...shape, command: c }} />;
      return <polyline {...stroke} points={points(c)} fill="none" stroke={color(c.color)} strokeWidth={c.size ?? 2} strokeLinecap="round" strokeLinejoin="round" />;
    case "rect": return <rect {...outline} x={c.x} y={c.y} width={c.w} height={c.h} fill={color(c.fill, "transparent")} stroke={color(c.color)} />;
    case "ellipse":
      if (c.on) return <AnchoredMark shape={{ ...shape, command: c }} />;
      return <ellipse {...outline} cx={c.x + c.w / 2} cy={c.y + c.h / 2} rx={c.w / 2} ry={c.h / 2} fill={color(c.fill, "transparent")} stroke={color(c.color)} strokeWidth={c.size ?? 2} />;
    case "arrow": {
      const width = c.size ?? 2;
      if (timing.finished) return <line x1={c.x1} y1={c.y1} x2={c.x2} y2={c.y2} stroke={color(c.color)} strokeWidth={width} markerEnd="url(#tutor-arrow)" />;
      // A marker is not clipped by the pen reveal, so while the shaft is being drawn the
      // head is its own triangle that appears when the pen reaches the end.
      const angle = Math.atan2(c.y2 - c.y1, c.x2 - c.x1);
      const back = width * 9;
      const spread = width * 3;
      const baseX = c.x2 - back * Math.cos(angle);
      const baseY = c.y2 - back * Math.sin(angle);
      const head = `${c.x2},${c.y2} ${baseX - spread * Math.sin(angle)},${baseY + spread * Math.cos(angle)} ${baseX + spread * Math.sin(angle)},${baseY - spread * Math.cos(angle)}`;
      return <g>
        <line {...stroke} x1={c.x1} y1={c.y1} x2={c.x2} y2={c.y2} stroke={color(c.color)} strokeWidth={width} />
        <polygon className="board-shape-appear" points={head} fill={color(c.color)} style={{ animationDelay: `${timing.durationMs - timing.elapsedMs}ms` }} />
      </g>;
    }
    case "text": {
      return <WritingText shape={{ ...shape, command: c }} />;
    }
    case "highlight":
      if (c.on) return <AnchoredMark shape={{ ...shape, command: c }} />;
      return <polyline {...stroke} points={points(c)} fill="none" stroke={color(c.color, "#fde047")} strokeWidth={c.size ?? 18} strokeOpacity="0.42" strokeLinecap="round" strokeLinejoin="round" />;
    case "image":
      // A picture is put up, not handwritten: fresh on the board, it fades in when its
      // bytes are here, while the pen keeps writing.
      return <LessonBoardImage shape={{ ...shape, command: c }} fade={!timing.finished} onMediaEvent={onMediaEvent} />;
  }
}

export interface TutorBoardProps {
  onApplierReady: (applier: CanvasCommandApplier | null) => void;
  className?: string;
  /**
   * W2-T13's camera follow. On by default; set false and the board is exactly the
   * fixed full-board viewBox it was before, which is what makes this task
   * deletable in one commit (it is first in this week's cut order).
   */
  cameraEnabled?: boolean;
  /**
   * ADR-028: no white backing rect, so the board can sit over a slide and only
   * the ink shows. Default keeps the standalone whiteboard exactly as it was.
   */
  transparent?: boolean;
  continuous?: boolean;
  onMediaEvent?: (event: LessonMediaEvent) => Promise<boolean>;
}

export function TutorBoard({ onApplierReady, className, cameraEnabled = true, transparent = false, continuous = false, onMediaEvent }: TutorBoardProps) {
  const storeRef = useRef<NativeSvgStore | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const readyRef = useRef(onApplierReady);
  readyRef.current = onApplierReady;
  storeRef.current ??= new NativeSvgStore();
  const store = storeRef.current;
  useSyncExternalStore(store.subscribe, () => store.version(), () => 0);
  useEffect(() => {
    store.revealClock.setPaused(useTutorSessionStore.getState().visualReleasePaused);
    return useTutorSessionStore.subscribe((state) => state.visualReleasePaused, (paused) => store.revealClock.setPaused(paused));
  }, [store]);
  useEffect(() => {
    // ONE APPLIER PER MOUNT, created inside the effect. React StrictMode (on by
    // default in dev) and Fast Refresh run mount -> cleanup -> mount; an applier
    // memoised in a ref was disposed by that first cleanup and then handed back
    // on the second mount, where `applyCommands` silently dropped every command
    // for the rest of the session. The store is the thing that must survive
    // remounts (it holds the ink); the applier is disposable and cheap.
    //
    // W2-T13. The camera writes ONE attribute on the node below and touches no
    // React state, so a camera move costs one `setAttribute` rather than a
    // re-render of every shape in the store (ADR-003). It is created and disposed
    // with the applier, so an unmount cannot leave a frame callback running.
    const camera = cameraEnabled && !continuous
      ? new BoardCamera((viewBox) => svgRef.current?.setAttribute("viewBox", viewBox))
      : null;
    const applier = new NativeSvgCanvasApplier(store, defaultFrameScheduler, camera);
    readyRef.current(applier);
    return () => { applier.dispose(); camera?.dispose(); readyRef.current(null); };
  }, [cameraEnabled, continuous, store]);
  const shapes = store.snapshot();
  if (continuous) return <BoardViewport shapes={shapes} className={className} onMediaEvent={onMediaEvent} />;
  return (
    /*
     * The `viewBox` here is the SERVER-RENDERED starting frame: the whole board,
     * exactly as before. From the first committed shape onward the camera owns this
     * attribute and writes it imperatively — which is why it is not React state.
     * `preserveAspectRatio` is unchanged because the camera keeps the board's own
     * aspect ratio, so the letterboxing behaves identically at every zoom.
     */
    <svg ref={svgRef} className={className} viewBox={`0 0 ${LIMITS.canvas.boardWidth} ${LIMITS.canvas.boardHeight}`} preserveAspectRatio="xMidYMin meet" role="img" aria-label="Tutor whiteboard">
      <defs><marker id="tutor-arrow" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto"><path d="M0,0 L0,6 L9,3 z" fill="context-stroke" /></marker></defs>
      {transparent ? null : <rect width="100%" height="100%" fill="#fff" />}
      {shapes.map((shape) => <g key={shape.id} data-shape-id={shape.id}><Shape shape={shape} onMediaEvent={onMediaEvent} /></g>)}
      <BoardHand shapes={shapes} />
    </svg>
  );
}

export function createNativeSvgApplier(
  store: NativeSvgStore,
  scheduler?: FrameScheduler,
  camera?: BoardCamera | null,
): NativeSvgCanvasApplier {
  return new NativeSvgCanvasApplier(store, scheduler, camera ?? null);
}
