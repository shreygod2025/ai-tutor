"use client";

import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import { LIMITS } from "@tutor/contracts";
import { commandBounds, revealDurationMs, Shape, unionRect, type CameraRect, type NativeShape } from "@/lib/canvas/NativeSvgAdapter";
import { BoardHand } from "@/components/tutor/BoardHand";
import { pictureCopyPlace, QuestionPictureCopy, type ScreenSpan } from "@/components/tutor/QuestionPictureCopy";
import type { LessonMediaEvent } from "@/lib/media/lessonMedia";
import { useTutorSessionStore } from "@/store/useTutorSessionStore";

export interface BoardGroup { id: string; shapes: NativeShape[]; bounds: CameraRect; label: string }

/** The ops a pen mark is made of: a highlight, ring, underline, arrow, pointer box or free stroke. */
const MARK_OPS: ReadonlySet<string> = new Set(["highlight", "ellipse", "polyline", "freehand", "arrow", "rect"]);

interface BoardBatch { id: string; shapes: NativeShape[]; bounds: CameraRect; host: string | null }

const batchOf = (shape: NativeShape): string => shape.batchId ?? shape.id;

function inflate(rect: CameraRect, by: number): CameraRect {
  return { x: rect.x - by, y: rect.y - by, w: rect.w + by * 2, h: rect.h + by * 2 };
}

function touches(a: CameraRect, b: CameraRect): boolean {
  return a.x <= b.x + b.w && b.x <= a.x + a.w && a.y <= b.y + b.h && b.y <= a.y + a.h;
}

function overlapArea(a: CameraRect, b: CameraRect): number {
  const w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
  const h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
  return Math.max(0, w) * Math.max(0, h);
}

// Board snapshots are fresh arrays, so one layout per snapshot serves the groups and the camera.
const batchCache = new WeakMap<readonly NativeShape[], { size: number; last: NativeShape | undefined; batches: BoardBatch[] }>();

/**
 * Every batch in write order with its box. A batch of strokes only that lands on content
 * written before it is a pen mark on that content, and `host` names the content batch.
 * Anything else, including strokes that land on nothing, is content.
 */
function boardBatches(shapes: readonly NativeShape[]): BoardBatch[] {
  const cached = batchCache.get(shapes);
  if (cached && cached.size === shapes.length && cached.last === shapes.at(-1)) return cached.batches;
  const found = new Map<string, { shapes: NativeShape[]; bounds: CameraRect; strokesOnly: boolean }>();
  for (const shape of shapes) {
    const bounds = commandBounds(shape.command);
    if (!bounds) continue;
    const id = batchOf(shape);
    const stroke = MARK_OPS.has(shape.command.op);
    const batch = found.get(id);
    if (batch) {
      batch.shapes.push(shape);
      batch.bounds = unionRect(batch.bounds, bounds);
      batch.strokesOnly &&= stroke;
    } else found.set(id, { shapes: [shape], bounds, strokesOnly: stroke });
  }
  const reach = LIMITS.canvas.cameraPadding / 4;
  const content: BoardBatch[] = [];
  const batches = [...found].map(([id, { shapes: members, bounds, strokesOnly }]) => {
    let host: string | null = null;
    if (strokesOnly) {
      // The content it covers most; on a tie, the later of the two.
      let best = -1;
      for (const candidate of content) {
        if (!touches(bounds, inflate(candidate.bounds, reach))) continue;
        const score = overlapArea(inflate(bounds, reach), candidate.bounds);
        if (score >= best) { best = score; host = candidate.id; }
      }
    }
    const batch = { id, shapes: members, bounds, host };
    if (!host) content.push(batch);
    return batch;
  });
  batchCache.set(shapes, { size: shapes.length, last: shapes.at(-1), batches });
  return batches;
}

/** The content group a pen mark belongs to, or null when `shape` is content itself. */
export function annotationHost(shape: NativeShape, shapes: readonly NativeShape[]): string | null {
  const id = batchOf(shape);
  return boardBatches(shapes).find((batch) => batch.id === id)?.host ?? null;
}

/**
 * One published semantic block stays one camera target, including every column, and a pen
 * mark stays with the block it marks. Groups read in page order, top to bottom.
 */
export function groupBoardShapes(shapes: readonly NativeShape[]): BoardGroup[] {
  const owner = new Map(boardBatches(shapes).map((batch) => [batch.id, batch.host ?? batch.id]));
  const groups = new Map<string, BoardGroup>();
  for (const shape of shapes) {
    const bounds = commandBounds(shape.command);
    const id = owner.get(batchOf(shape));
    if (!bounds || !id) continue;
    const group = groups.get(id);
    const label = shape.command.op === "text" ? shape.command.text : "";
    if (group) {
      group.shapes.push(shape);
      group.bounds = unionRect(group.bounds, bounds);
      if (!group.label && label) group.label = label;
    } else groups.set(id, { id, shapes: [shape], bounds, label });
  }
  return [...groups.values()].sort((a, b) => a.bounds.y - b.bounds.y || a.bounds.x - b.bounds.x);
}

export function readableGroupScale(group: BoardGroup): number {
  const fonts = group.shapes.flatMap((shape) => shape.command.op === "text" ? [shape.command.fontSize ?? 24] : []);
  const floor = LIMITS.canvas.readableMinWidth / LIMITS.canvas.boardWidth;
  return fonts.length ? Math.max(floor, LIMITS.canvas.minReadableFontPx / Math.min(...fonts)) : floor;
}

/**
 * The shape whose writing started most recently on the ink clock, and when the next
 * queued shape starts. Shapes starting together resolve to the later one, so a box
 * and its label resolve to the label.
 */
export function writingFront(shapes: readonly NativeShape[], now: number): { current: NativeShape | undefined; nextStartMs: number | null } {
  let current: NativeShape | undefined;
  let nextStartMs: number | null = null;
  for (const shape of shapes) {
    const start = shape.committedAtMs ?? Number.NEGATIVE_INFINITY;
    if (start <= now) {
      if (!current || start >= (current.committedAtMs ?? Number.NEGATIVE_INFINITY)) current = shape;
    } else if (nextStartMs === null || start < nextStartMs) nextStartMs = start;
  }
  return { current, nextStartMs };
}

export interface CameraFocus {
  /** What the camera keeps in view, in board units. */
  readonly box: CameraRect | null;
  /** The reading group that holds it. */
  readonly groupId: string | null;
  /** The shape it is on. */
  readonly shapeId: string | null;
  /** True while the camera looks at a pen mark rather than at the content being written. */
  readonly glance: boolean;
  /**
   * True while `box` is a question and the case it asks on, kept in view together: the
   * camera shows the whole of it, or the case first when it is taller than the view.
   */
  readonly hold: boolean;
  /**
   * While `hold`: the picture the question is asked on, when its case is a picture on the
   * board (`questionPicture`), and the question's own rows. When the two do not fit in the
   * view together the camera follows the question, and a copy of the picture stands beside it.
   */
  readonly picture: NativeShape | null;
  readonly question: CameraRect | null;
  /** When, on the ink clock, the focus can next change: a stroke starts or a glance ends. */
  readonly nextWakeMs: number | null;
}

/** How far a case's first line may sit from the `caseTop` its question names, in board units. */
const CASE_TOP_SLACK = 1;

/**
 * The case and the question asked on it, as one box: from the top of the content drawn at
 * the `caseTop` the question's line names (the case's first line, or its picture) down to
 * that line. Null for any other line, or when nothing drawn begins there.
 */
export function caseRegion(line: NativeShape, content: readonly NativeShape[]): CameraRect | null {
  const command = line.command;
  if (command.op !== "text" || typeof command.caseTop !== "number") return null;
  const box = commandBounds(command);
  const top = command.caseTop;
  if (!box) return null;
  let first: CameraRect | null = null;
  for (const shape of content) {
    const y = "y" in shape.command ? shape.command.y : undefined;
    if (typeof y !== "number" || Math.abs(y - top) > CASE_TOP_SLACK) continue;
    const bounds = commandBounds(shape.command);
    if (bounds && bounds.y < box.y && (!first || bounds.y < first.y)) first = bounds;
  }
  return first ? unionRect(first, box) : null;
}

/**
 * The picture a question line is asked on: the lesson image drawn at the `caseTop` its line
 * names, above the line (`ContinuousBoard.top_of` names a picture by its frame's `y`). Null
 * for a question on words, for a line asked on nothing, and for any other line.
 */
export function questionPicture(line: NativeShape, content: readonly NativeShape[]): NativeShape | null {
  const command = line.command;
  if (command.op !== "text" || typeof command.caseTop !== "number") return null;
  const box = commandBounds(command);
  if (!box) return null;
  const top = command.caseTop;
  for (let index = content.length - 1; index >= 0; index -= 1) {
    const shape = content[index];
    if (shape.command.op === "image" && Math.abs(shape.command.y - top) <= CASE_TOP_SLACK && shape.command.y < box.y) return shape;
  }
  return null;
}

/** A question's rows, as one box: the text of the line's batch asked on the same case. */
function questionRows(line: NativeShape, content: readonly NativeShape[]): CameraRect | null {
  const command = line.command;
  if (command.op !== "text") return null;
  let rows = commandBounds(command);
  for (const shape of content) {
    const other = shape.command;
    if (shape === line || batchOf(shape) !== batchOf(line) || other.op !== "text" || other.caseTop !== command.caseTop) continue;
    const bounds = commandBounds(other);
    if (bounds && rows) rows = unionRect(rows, bounds);
  }
  return rows;
}

/**
 * Content is home, marks are glances. Home is the newest content on the board: the last
 * delivered that has started. For handwriting that is the line being written, since the pen
 * writes in delivery order; a picture is put up the moment it arrives, ahead of lines still
 * queued from before it, and stays home until content delivered after it starts. A pen mark
 * that starts after home (a highlight or ring on an earlier line) holds the camera until
 * `LIMITS.canvas.cameraGlanceHoldMs` after it is drawn; then the camera goes home. New
 * content takes the camera back at once.
 *
 * A question asked on a case already up names where the case begins (`caseTop`): while that
 * question is home, home is the case and the question together (`caseRegion`, `hold`), so
 * the learner answers with both in view, until new content starts. A mark is still a glance
 * and comes back to it.
 */
export function cameraFocus(shapes: readonly NativeShape[], now: number): CameraFocus {
  const hosts = new Map<string, string>();
  for (const batch of boardBatches(shapes)) if (batch.host) hosts.set(batch.id, batch.host);
  const content = shapes.filter((shape) => !hosts.has(batchOf(shape)));
  const front = writingFront(content, now);
  let home: NativeShape | undefined;
  for (let index = content.length - 1; index >= 0 && !home; index -= 1) {
    if ((content[index].committedAtMs ?? Number.NEGATIVE_INFINITY) <= now) home = content[index];
  }
  home ??= content.at(-1);
  const homeStart = home?.committedAtMs ?? Number.NEGATIVE_INFINITY;
  let nextWakeMs = front.nextStartMs;
  const wake = (at: number) => { nextWakeMs = nextWakeMs === null ? at : Math.min(nextWakeMs, at); };
  let glance: NativeShape | undefined;
  let glanceEnd = 0;
  for (const shape of shapes) {
    const start = shape.committedAtMs;
    if (start === undefined || !hosts.has(batchOf(shape))) continue;
    if (start > now) { wake(start); continue; }
    if (start <= homeStart) continue;
    const end = start + revealDurationMs(shape.command, shape.revealDurationMs) + LIMITS.canvas.cameraGlanceHoldMs;
    if (end > now && (!glance || start >= (glance.committedAtMs ?? start))) { glance = shape; glanceEnd = end; }
  }
  if (glance) wake(glanceEnd);
  const focus = glance ?? home;
  const region = !glance && home ? caseRegion(home, content) : null;
  const picture = region && home ? questionPicture(home, content) : null;
  return {
    box: region ?? (focus ? commandBounds(focus.command) : null),
    groupId: glance ? hosts.get(batchOf(glance)) ?? null : home ? batchOf(home) : null,
    shapeId: focus?.id ?? null,
    glance: Boolean(glance),
    hold: Boolean(region),
    picture,
    question: picture && home ? questionRows(home, content) : null,
    nextWakeMs,
  };
}

/**
 * What the camera keeps in view while a question is home. A question asked on a case already
 * up holds the case and the question together (`hold`). When the case is a picture and the
 * two do not fit in the view together (`fits` false), the camera follows the question alone,
 * and a small copy of the picture stands beside it (`QuestionPictureCopy`): the learner reads
 * the question and sees the picture without scrolling between them.
 */
export function heldAim(focus: Pick<CameraFocus, "box" | "hold" | "picture" | "question">, fits: boolean): { box: CameraRect | null; together: boolean } {
  if (focus.hold && focus.picture && focus.question && !fits) return { box: focus.question, together: false };
  return { box: focus.box, together: focus.hold };
}

/**
 * Where to scroll so a held case and its question, from `top` to `bottom` in the scrolled
 * content (padding included), are in view, or null when they already are: the least scroll
 * that shows the whole of them, or the case at the top when they are taller than the view.
 */
export function holdScrollTop(top: number, bottom: number, scrollTop: number, clientHeight: number): number | null {
  if (top >= scrollTop && bottom <= scrollTop + clientHeight) return null;
  if (bottom - top > clientHeight || top < scrollTop) return Math.max(0, top);
  return Math.max(0, bottom - clientHeight);
}

/**
 * How long until the board may follow the pen again after the reader touched it: nothing
 * once `idleMs` has passed since the gesture, else what is left of it.
 */
export function followResumeDelay(now: number, lastGesture: number, idleMs: number): number {
  return Math.max(0, idleMs - (now - lastGesture));
}

/**
 * Where to scroll so `box` is in view with room below it, or null when it already is.
 * `offset` is how far down the scrolled content the board itself starts (the viewport's
 * own top padding): without it a line just under the fold counted as in view.
 */
export function followScrollTop(box: CameraRect, scale: number, scrollTop: number, clientHeight: number, padding: number, offset = 0): number | null {
  const top = offset + box.y * scale - padding;
  const bottom = offset + (box.y + box.h) * scale + padding;
  if (top >= scrollTop && bottom <= scrollTop + clientHeight) return null;
  // The pen sits in the upper third, so what it writes next has room below it.
  return Math.max(0, top - clientHeight / 3);
}

/**
 * The phone layout's follow target: `box` inside its own reading group, whose canvas starts
 * `canvasTop` down the scrolled content and is drawn `canvasWidth` wide. The camera aims at
 * the pen, not at the group's top, so a tall group never leaves the pen below the fold.
 */
export function sectionFollowTop(box: CameraRect, group: CameraRect, canvasTop: number, canvasWidth: number, scrollTop: number, clientHeight: number): number | null {
  const pad = LIMITS.canvas.cameraPadding / 4;
  const scale = canvasWidth / (group.w + pad * 2);
  const inGroup = { x: box.x - group.x + pad, y: box.y - group.y + pad, w: box.w, h: box.h };
  return followScrollTop(inGroup, scale, scrollTop, clientHeight, LIMITS.canvas.cameraPadding * scale, canvasTop);
}

function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function ArrowMarker() {
  return <defs><marker id="tutor-arrow" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto"><path d="M0,0 L0,6 L9,3 z" fill="context-stroke" /></marker></defs>;
}

/** Camera state is local: reviewing notes must never move the lesson cursor. */
export function BoardViewport({ shapes, className, onMediaEvent }: {
  shapes: readonly NativeShape[]; className?: string; onMediaEvent?: (event: LessonMediaEvent) => Promise<boolean>;
}) {
  const viewport = useRef<HTMLDivElement>(null);
  const descriptionId = useId();
  const svg = useRef<SVGSVGElement>(null);
  const groupNodes = useRef(new Map<string, HTMLElement>());
  const groupScrollPositions = useRef(new Map<string, number>());
  const reviewAnchor = useRef<string | null>(null);
  const [width, setWidth] = useState(LIMITS.canvas.boardWidth);
  const [zoom, setZoom] = useState(1);
  const [overview, setOverview] = useState(false);
  const [following, setFollowing] = useState(true);
  const visualPaused = useTutorSessionStore((state) => state.visualReleasePaused);
  const drag = useRef<{ x: number; y: number; left: number; top: number } | null>(null);
  const groups = useMemo(() => groupBoardShapes(shapes), [shapes]);
  // Follow the pen, not the newest delivery: the lines of one batch are written one
  // after another, so the latest committed shape can be far ahead of what is said.
  const clock = shapes.find((shape) => shape.revealClock)?.revealClock;
  const [clockTick, setClockTick] = useState(0);
  const { focus, penId } = useMemo(() => {
    const now = clock?.now() ?? Date.now();
    return { focus: cameraFocus(shapes, now), penId: (writingFront(shapes, now).current ?? shapes.at(-1))?.id };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shapes, clock, clockTick]);
  const latest = groups.find((group) => group.id === focus.groupId);
  const focusBox = focus.box ?? latest?.bounds ?? null;
  const handGroupId = groups.find((group) => group.shapes.some((shape) => shape.id === penId))?.id;
  // A reading column can leave the board narrower than its readable document
  // width even on desktop. Use semantic groups there, not a clipped full canvas.
  const narrow = width < Math.max(LIMITS.canvas.cameraMinWidth, LIMITS.canvas.readableMinWidth) && !overview;
  const bottom = Math.max(LIMITS.canvas.boardHeight, ...groups.map((group) => group.bounds.y + group.bounds.h));
  const height = Math.min(LIMITS.canvas.maxDocumentHeight, bottom + LIMITS.canvas.boardHeight / 2);
  const current = { box: focusBox, group: latest, narrow, hold: focus.hold, picture: focus.picture, question: focus.question, shapeId: focus.shapeId };
  const view = useRef(current);
  view.current = current;
  // The reader's scroll always wins. `autoScrolling` marks the board's own camera moves
  // so they are not mistaken for the reader; `followLocked` is the Follow button off.
  const autoScrolling = useRef(false);
  const followLocked = useRef(false);
  const settleTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const resumeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const boardScale = () => (svg.current?.getBoundingClientRect().width ?? LIMITS.canvas.boardWidth) / LIMITS.canvas.boardWidth;
  /** Where the board starts inside the scrolled content: the viewport's top padding. */
  const boardOffset = (node: HTMLDivElement): number => {
    const board = svg.current;
    return board ? board.getBoundingClientRect().top - node.getBoundingClientRect().top + node.scrollTop : 0;
  };
  /** Where board `y` of `group` sits in the scrolled content on a phone, in pixels; null when its canvas is not mounted. */
  const groupY = (node: HTMLDivElement, group: BoardGroup, y: number): number | null => {
    const canvas = groupNodes.current.get(group.id)?.querySelector("svg");
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const pad = LIMITS.canvas.cameraPadding / 4;
    const scale = rect.width / (group.bounds.w + pad * 2);
    return rect.top - node.getBoundingClientRect().top + node.scrollTop + (y - group.bounds.y + pad) * scale;
  };
  /** A held case and its question, from the case's top to the question's foot, in the scrolled content on a phone. */
  const heldSpan = (node: HTMLDivElement, box: CameraRect, group: BoardGroup): { top: number; bottom: number } | null => {
    // The case may be a note of its own above the question's: from its group to the question's.
    const caseGroup = groups.find((candidate) => candidate.bounds.y <= box.y && box.y <= candidate.bounds.y + candidate.bounds.h) ?? group;
    const top = groupY(node, caseGroup, box.y);
    const bottom = groupY(node, group, box.y + box.h);
    return top === null || bottom === null ? null : { top, bottom };
  };
  /** Whether a held case and its question fit in the view together, padding included. */
  const heldFits = (node: HTMLDivElement, box: CameraRect, group: BoardGroup, groupsLayout: boolean): boolean => {
    if (!groupsLayout) return (box.h + LIMITS.canvas.cameraPadding * 2) * boardScale() <= node.clientHeight;
    const span = heldSpan(node, box, group);
    return span === null || span.bottom - span.top + LIMITS.canvas.cameraPadding / 2 <= node.clientHeight;
  };
  /** Where the camera has to scroll to keep the focus in view, or null when it already is. */
  const followTarget = (node: HTMLDivElement): { left: number; top: number } | null => {
    const { group, narrow: groupsLayout } = view.current;
    if (!view.current.box || !group) return null;
    const { box, together: hold } = heldAim(view.current, heldFits(node, view.current.box, group, groupsLayout));
    if (!box) return null;
    if (groupsLayout) {
      if (hold) {
        const span = heldSpan(node, box, group);
        if (span === null) return null;
        const padding = LIMITS.canvas.cameraPadding / 4;
        const next = holdScrollTop(span.top - padding, span.bottom + padding, node.scrollTop, node.clientHeight);
        return next === null ? null : { left: node.scrollLeft, top: next };
      }
      const canvas = groupNodes.current.get(group.id)?.querySelector("svg");
      if (!canvas) return null;
      const rect = canvas.getBoundingClientRect();
      const top = sectionFollowTop(box, group.bounds, rect.top - node.getBoundingClientRect().top + node.scrollTop, rect.width, node.scrollTop, node.clientHeight);
      return top === null ? null : { left: node.scrollLeft, top };
    }
    const scale = boardScale();
    const padding = LIMITS.canvas.cameraPadding * scale;
    const left = box.x * scale;
    const right = (box.x + box.w) * scale;
    const nextLeft = left < node.scrollLeft || right > node.scrollLeft + node.clientWidth ? Math.max(0, left - padding) : node.scrollLeft;
    const offset = boardOffset(node);
    const nextTop = (hold
      ? holdScrollTop(offset + box.y * scale - padding, offset + (box.y + box.h) * scale + padding, node.scrollTop, node.clientHeight)
      : followScrollTop(box, scale, node.scrollTop, node.clientHeight, padding, offset)) ?? node.scrollTop;
    return nextLeft !== node.scrollLeft || nextTop !== node.scrollTop ? { left: nextLeft, top: nextTop } : null;
  };
  const penInView = (node: HTMLDivElement): boolean => Boolean(view.current.box && view.current.group) && followTarget(node) === null;
  // The copy of a held question's picture: shown and placed straight on its element as the
  // board scrolls, never through a render of the board.
  const copyRef = useRef<HTMLDivElement>(null);
  const navRef = useRef<HTMLElement>(null);
  /** Board `top`..`bottom` of the shape `shapeId`, on screen, from the top of the visible frame; null when it is not drawn. */
  const screenSpan = (node: HTMLDivElement, shapeId: string, top: number, bottom: number): ScreenSpan | null => {
    const id = typeof CSS !== "undefined" && typeof CSS.escape === "function" ? CSS.escape(shapeId) : shapeId;
    const owner = node.querySelector(`[data-shape-id="${id}"]`)?.closest("svg");
    const box = owner?.viewBox?.baseVal;
    if (!owner || !box || box.width <= 0) return null;
    const rect = owner.getBoundingClientRect();
    const scale = rect.width / box.width;
    const frame = node.getBoundingClientRect().top;
    return { top: rect.top - frame + (top - box.y) * scale, bottom: rect.top - frame + (bottom - box.y) * scale };
  };
  /** Shows the copy beside its question while the picture is out of view, and hides it otherwise. */
  const placeCopy = (node: HTMLDivElement) => {
    const copy = copyRef.current;
    if (!copy) return;
    const { picture, question, shapeId } = view.current;
    const image = picture?.command.op === "image" ? picture.command : null;
    const pictureSpan = picture && image ? screenSpan(node, picture.id, image.y, image.y + image.h) : null;
    const lineSpan = question && shapeId ? screenSpan(node, shapeId, question.y, question.y + question.h) : null;
    const frameHeight = node.clientHeight - (navRef.current?.offsetHeight ?? 0);
    const place = pictureSpan && lineSpan ? pictureCopyPlace(pictureSpan, lineSpan, frameHeight, LIMITS.canvas.cameraPadding / 4) : null;
    copy.dataset.shown = String(place !== null);
    if (!place) return;
    copy.dataset.above = String(place.above);
    copy.style.top = `${node.offsetTop + place.top}px`;
    copy.style.maxHeight = `${place.maxHeight}px`;
  };
  // When the reader last took the board. Once they leave it alone for long enough the
  // board follows again on its own; the reader never has to find the pen again by hand.
  const lastGesture = useRef(0);
  const takeControl = () => {
    autoScrolling.current = false;
    lastGesture.current = Date.now();
    setFollowing(false);
  };
  // A press that does not scroll is a tap, not a review: the board keeps the follow state
  // it had when the press began.
  const press = useRef<{ left: number; top: number; following: boolean } | null>(null);
  const beginPress = (node: HTMLDivElement) => {
    press.current = { left: node.scrollLeft, top: node.scrollTop, following };
    takeControl();
  };
  const endPress = (node: HTMLDivElement) => {
    const held = press.current;
    press.current = null;
    if (held?.following && node.scrollLeft === held.left && node.scrollTop === held.top) setFollowing(true);
  };
  const scheduleResume = (node: HTMLDivElement) => {
    if (resumeTimer.current) clearTimeout(resumeTimer.current);
    resumeTimer.current = setTimeout(() => {
      // Scrolled back to where the tutor is writing and left it there: follow again.
      if (!followLocked.current && penInView(node)) setFollowing(true);
    }, LIMITS.canvas.followResumeMs);
  };
  const cameraScroll = (node: HTMLDivElement, left: number, top: number) => {
    autoScrolling.current = true;
    if (settleTimer.current) clearTimeout(settleTimer.current);
    const settle = () => { autoScrolling.current = false; };
    node.addEventListener("scrollend", settle, { once: true });
    settleTimer.current = setTimeout(settle, LIMITS.canvas.autoScrollSettleMs);
    if (typeof node.scrollTo === "function") node.scrollTo({ left, top, behavior: prefersReducedMotion() ? "auto" : "smooth" });
    else { node.scrollLeft = left; node.scrollTop = top; }
  };

  useEffect(() => {
    const node = viewport.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      // Preserve a reviewed semantic group when the layout changes width.
      if (!following && !narrow) {
        const scale = (svg.current?.getBoundingClientRect().width ?? LIMITS.canvas.boardWidth) / LIMITS.canvas.boardWidth;
        reviewAnchor.current = [...groups].reverse().find((group) => group.bounds.y * scale <= node.scrollTop + node.clientHeight / 2)?.id ?? groups[0]?.id ?? null;
      }
      setWidth(node.clientWidth);
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, [following, groups, narrow]);

  useEffect(() => {
    // Wake when the next queued stroke starts or a glance ends, so the camera moves with the pen.
    if (focus.nextWakeMs === null) return;
    const wait = Math.max(0, focus.nextWakeMs - (clock?.now() ?? Date.now()));
    const timer = setTimeout(() => setClockTick((value) => value + 1), wait);
    return () => clearTimeout(timer);
  }, [focus.nextWakeMs, clock, clockTick]);

  useEffect(() => () => {
    if (settleTimer.current) clearTimeout(settleTimer.current);
    if (resumeTimer.current) clearTimeout(resumeTimer.current);
  }, []);

  useEffect(() => {
    // The reader has left the board alone long enough: follow again, whether or not more
    // ink is coming, so a question written just after a scroll is never left out of sight.
    if (following || followLocked.current || !focus.groupId) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const check = () => {
      if (followLocked.current) return;
      const wait = followResumeDelay(Date.now(), lastGesture.current, LIMITS.canvas.followIdleResumeMs);
      if (wait === 0) setFollowing(true);
      else timer = setTimeout(check, wait);
    };
    check();
    return () => { if (timer) clearTimeout(timer); };
  }, [following, focus.groupId]);

  useEffect(() => {
    // Following only: the camera never moves while the reader is in control.
    const node = viewport.current;
    if (!following || !node) return;
    const target = followTarget(node);
    if (target) cameraScroll(node, target.left, target.top);
  }, [following, focus.groupId, focus.shapeId, focus.hold, focusBox?.x, focusBox?.y, focusBox?.w, focusBox?.h, narrow, zoom, overview, width]);

  useEffect(() => {
    // The question, its picture or the layout changed: the copy is shown, moved or hidden.
    const node = viewport.current;
    if (node) placeCopy(node);
  });

  useEffect(() => {
    // After a resize or zoom, put the block the reader was reviewing back in view.
    const node = viewport.current;
    if (following || narrow || !node) return;
    const target = groups.find((group) => group.id === reviewAnchor.current);
    if (!target) return;
    const scale = boardScale();
    const top = followScrollTop(target.bounds, scale, node.scrollTop, node.clientHeight, LIMITS.canvas.cameraPadding * scale, boardOffset(node));
    if (top !== null) cameraScroll(node, node.scrollLeft, top);
  }, [width, zoom, overview]);

  return <>
    <div ref={viewport} className="board-viewport" data-reading-layout={narrow ? "groups" : "document"} data-ink-paused={visualPaused} role="region" tabIndex={0} aria-label="Lesson board. Scroll to review earlier notes."
      onWheel={takeControl}
      onTouchStart={(event) => beginPress(event.currentTarget)}
      onTouchEnd={(event) => endPress(event.currentTarget)}
      onTouchCancel={() => { press.current = null; }}
      onKeyDown={(event) => { if (["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "PageUp", "PageDown", "Home", "End", " "].includes(event.key)) takeControl(); }}
      onScroll={(event) => {
        const node = event.currentTarget;
        placeCopy(node);
        if (narrow && !following) {
          const top = node.getBoundingClientRect().top;
          reviewAnchor.current = groups.find((group) => { const rect = groupNodes.current.get(group.id)?.getBoundingClientRect(); return rect && rect.bottom > top; })?.id ?? null;
        }
        if (autoScrolling.current) return;
        // Only an explicit gesture (wheel, touch, keys, drag, a scrollbar press) hands the
        // board to the reader. A bare scroll event can also be the tail of the board's own
        // smooth scroll outliving its settle timer, and treating that as the reader's made
        // the camera stop following notes for the rest of the lesson.
        scheduleResume(node);
      }}
      onPointerDown={(event) => {
        const node = event.currentTarget;
        // A press on the scrollbar is native scrolling; never turn it into a drag.
        if (event.target === node && (event.nativeEvent.offsetX >= node.clientWidth || event.nativeEvent.offsetY >= node.clientHeight)) { beginPress(node); return; }
        if (narrow || event.pointerType !== "mouse" || event.button !== 0 || (event.target as Element).closest("button, a, input")) return;
        beginPress(node);
        drag.current = { x: event.clientX, y: event.clientY, left: node.scrollLeft, top: node.scrollTop };
        node.setPointerCapture(event.pointerId);
      }}
      onPointerMove={(event) => {
        if (!drag.current) return;
        event.currentTarget.scrollLeft = drag.current.left - event.clientX + drag.current.x;
        event.currentTarget.scrollTop = drag.current.top - event.clientY + drag.current.y;
      }}
      onPointerUp={(event) => { drag.current = null; endPress(event.currentTarget); }}
      onPointerCancel={() => { drag.current = null; press.current = null; }}>
      {narrow ? <div className="board-reading-groups">
        {groups.map((group, index) => {
          const padding = LIMITS.canvas.cameraPadding / 4;
          const b = group.bounds;
          const groupWidth = b.w + padding * 2;
          const groupHeight = b.h + padding * 2;
          // A picture scales down to the screen; only text needs the readable minimum width.
          const hasImage = group.shapes.some((shape) => shape.command.op === "image");
          const minWidth = (hasImage ? Math.min(width, groupWidth) : groupWidth * readableGroupScale(group)) * Math.max(1, zoom);
          return <section key={group.id} ref={(node) => { if (node) groupNodes.current.set(group.id, node); else groupNodes.current.delete(group.id); }} className="board-reading-group" data-board-group={group.id} aria-label={group.label || `Lesson visual ${index + 1}`}>
            <div className="board-reading-group__label"><span>Note {index + 1}</span>{minWidth > width ? <span>Swipe to explore →</span> : null}</div>
            <div className="board-reading-group__canvas" role="region" tabIndex={0} aria-label="Scrollable lesson visual" ref={(node) => { if (node) node.scrollLeft = groupScrollPositions.current.get(group.id) ?? 0; }} onScroll={(event) => groupScrollPositions.current.set(group.id, event.currentTarget.scrollLeft)}>
              <svg className={className} viewBox={`${b.x - padding} ${b.y - padding} ${groupWidth} ${groupHeight}`} role="img" aria-label={group.label || "Tutor visual"} aria-describedby={`${descriptionId}-${index}`} style={{ width: minWidth, minWidth, height: "auto", display: "block" }}>
                <desc id={`${descriptionId}-${index}`}>{group.shapes.flatMap((shape) => shape.command.op === "text" ? [shape.command.text] : shape.command.op === "image" ? [shape.command.alt ?? "Question image"] : []).join(". ")}</desc>
                <ArrowMarker />
                {group.shapes.map((shape) => <g key={shape.id} data-shape-id={shape.id}><Shape shape={shape} onMediaEvent={onMediaEvent} /></g>)}
                {group.id === handGroupId ? <BoardHand shapes={group.shapes} /> : null}
              </svg>
            </div>
          </section>;
        })}
      </div> : <svg ref={svg} className={className} viewBox={`0 0 ${LIMITS.canvas.boardWidth} ${height}`} role="img" aria-label="Tutor whiteboard"
        style={{ width: `${zoom * 100}%`, minWidth: overview ? 0 : LIMITS.canvas.readableMinWidth * zoom, height: "auto", display: "block" }}>
        <desc>{shapes.flatMap((shape) => shape.command.op === "text" ? [shape.command.text] : []).join(". ")}</desc>
        <ArrowMarker />
        {shapes.map((shape) => <g key={shape.id} data-shape-id={shape.id} data-board-group={shape.batchId}><Shape shape={shape} onMediaEvent={onMediaEvent} /></g>)}
        <BoardHand shapes={shapes} />
      </svg>}
    </div>
    {focus.picture?.command.op === "image" ? <QuestionPictureCopy key={focus.picture.id} ref={copyRef} assetId={focus.picture.command.assetId} alt={focus.picture.command.alt} /> : null}
    <nav ref={navRef} className="board-navigation" aria-label="Board view">
      <button type="button" aria-label="Zoom out" disabled={zoom <= (narrow ? 1 : LIMITS.canvas.zoomMin)} onClick={() => setZoom((value) => Math.max(narrow ? 1 : LIMITS.canvas.zoomMin, value - LIMITS.canvas.zoomStep))}>−</button>
      <span aria-live="polite">{Math.round(Math.max(narrow ? 1 : 0, zoom) * 100)}%</span>
      <button type="button" aria-label="Zoom in" disabled={zoom >= LIMITS.canvas.zoomMax} onClick={() => setZoom((value) => Math.min(LIMITS.canvas.zoomMax, value + LIMITS.canvas.zoomStep))}>+</button>
      <button className="board-fit" type="button" aria-pressed={overview} onClick={() => { setOverview(!overview); setZoom(1); }}>{overview ? "Read notes" : "Fit overview"}</button>
      <button className="board-follow" type="button" aria-pressed={following} onClick={() => { followLocked.current = following; setFollowing(!following); }}>{following ? "Following tutor" : "Follow tutor"}</button>
    </nav>
  </>;
}
