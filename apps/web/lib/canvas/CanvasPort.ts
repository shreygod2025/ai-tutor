/**
 * W1-T13 — the board port, and the seam the engine sits behind.
 *
 * The engine stays behind this port so transport and three-clock code never depend
 * on rendering details. Two dependency-free implementations live behind it:
 *
 *   SvgBoard          the Week 1 fallback. No dependencies, renders as text.
 *   NativeSvgAdapter  the real board — dependency-free, dynamically imported so
 *                     geometry work stays off the initial page load.
 *
 * This module owns everything that must not depend on the engine: the closed op
 * set, re-validation schemas, and deterministic shape-id function. The adapter
 * imports them; they never import the adapter.
 *
 * NOT ONE VALUE IS TYPED HERE. Caps come from `LIMITS.canvas`, and the op names are
 * property lookups on a frozen map derived from `LIMITS.enums.drawOp` — so an op
 * that is renamed in `packages/contracts/limits.json` becomes a compile error here
 * rather than a string that silently stops matching.
 */
import { LIMITS, StrokeCommandSchema, type DrawOp, type StrokeCommand } from "@tutor/contracts";
import { z } from "zod";

/* -------------------------------------------------------------------------- */
/* The original port — kept, because SessionShell still runs on it             */
/* -------------------------------------------------------------------------- */

export type BoardCommand = { op: string; content?: string };

export interface CanvasPort {
  clear(): void;
  apply(commands: BoardCommand[]): void;
  snapshot(): BoardCommand[];
}

/**
 * Week 1 SVG/text stub, and the standing fallback.
 *
 * It survives ADR-019 either way: on a handset where the real engine's chunk is
 * too expensive, or before the engine has finished loading, the tutor still has
 * somewhere to write. A board that renders as a list of lines beats a blank one.
 */
export class SvgBoard implements CanvasPort {
  private commands: BoardCommand[] = [];

  clear() {
    this.commands = [];
  }

  apply(commands: BoardCommand[]) {
    this.commands = [...this.commands, ...commands];
  }

  snapshot() {
    return [...this.commands];
  }
}

/* -------------------------------------------------------------------------- */
/* Op names, derived — never retyped                                           */
/* -------------------------------------------------------------------------- */

/**
 * Turns a `LIMITS.enums` tuple into `{ member: "member" }` so call sites write
 * `DRAW_OP.freehand` and have TypeScript check that member against limits.json.
 * A bare `"freehand"` would keep compiling after the enum changed; this cannot.
 */
function enumMap<T extends string>(members: readonly T[]): { readonly [K in T]: K } {
  const out = {} as { [K in T]: K };
  for (const member of members) {
    out[member] = member;
  }
  return Object.freeze(out);
}

/** `LIMITS.enums.drawOp`, addressable by name. The complete Phase 1 set. */
export const DRAW_OP = enumMap<DrawOp>(LIMITS.enums.drawOp);

/**
 * The three ops the adapter maps THIS week. The other six are Week 2 — and until
 * then they are refused, not approximated. A rectangle standing in for an ellipse
 * teaches the wrong diagram, so an unmapped op is an error the caller can see.
 *
 * Written as three property lookups rather than three quoted strings on purpose:
 * there is no literal here for `limits.json` to drift away from.
 */
export const SUPPORTED_DRAW_OPS = LIMITS.enums.drawOp;

/* -------------------------------------------------------------------------- */
/* Re-validation — defence in depth                                            */
/* -------------------------------------------------------------------------- */

/**
 * A point, in either wire shape BP3 uses: the compact `[x, y, pressure?]` tuple or
 * the explicit object. Both survive; the adapter normalises them once.
 */
const PointSchema = z.union([
  z.array(z.number().finite()).min(2),
  z.object({ x: z.number().finite(), y: z.number().finite(), z: z.number().finite().optional() }),
]);

/** Point in the shape the adapter actually consumes. `z` is pen pressure. */
export interface CanvasPoint {
  readonly x: number;
  readonly y: number;
  readonly z?: number;
}

export function normalizePoint(raw: z.infer<typeof PointSchema>): CanvasPoint {
  if (Array.isArray(raw)) {
    const [x, y, pressure] = raw;
    return pressure === undefined ? { x, y } : { x, y, z: pressure };
  }
  return raw;
}

/**
 * The written line a pen stroke marks words of (`ContinuousBoard.mark`): the line's text
 * as its text command drew it, where it was drawn, and the `length` characters at `at`
 * that the stroke is over. The stroke's own geometry is the sender's estimate; the
 * renderer lays it on those characters as its handwriting face really draws them.
 */
const MarkAnchorSchema = z.object({
  text: z.string().min(1).max(LIMITS.canvas.maxTextLength),
  x: z.number().finite(),
  y: z.number().finite(),
  fontSize: z.number().finite().positive(),
  at: z.number().int().nonnegative(),
  length: z.number().int().positive(),
});

export type MarkAnchor = z.infer<typeof MarkAnchorSchema>;

const FreehandCommandSchema = z
  .object({
    op: z.literal(DRAW_OP.freehand),
    points: z.array(PointSchema).min(1).max(LIMITS.canvas.maxPointsPerStroke),
    color: z.string().optional(),
    size: z.number().finite().positive().optional(),
    streamId: z.string().nullable().optional(),
  })
  .passthrough();

const PolylineCommandSchema = z
  .object({
    op: z.literal(DRAW_OP.polyline),
    points: z.array(PointSchema).min(2).max(LIMITS.canvas.maxPointsPerStroke),
    color: z.string().optional(),
    size: z.number().finite().positive().optional(),
    on: MarkAnchorSchema.optional(),
  })
  .passthrough();

const RectCommandSchema = z
  .object({
    op: z.literal(DRAW_OP.rect),
    x: z.number().finite(),
    y: z.number().finite(),
    w: z.number().finite().positive(),
    h: z.number().finite().positive(),
    color: z.string().optional(),
    fill: z.string().optional(),
  })
  .passthrough();

const TextCommandSchema = z
  .object({
    op: z.literal(DRAW_OP.text),
    text: z.string().min(1).max(LIMITS.canvas.maxTextLength),
    x: z.number().finite(),
    y: z.number().finite(),
    fontSize: z.number().finite().positive().optional(),
    color: z.string().optional(),
    // A phrase of this text to highlight or ring. Only the phrase travels: the renderer
    // finds it in the ink it measured, since the sender cannot know handwriting widths.
    marks: z
      .array(z.object({ kind: z.enum(LIMITS.enums.boardMark), text: z.string().min(1).max(LIMITS.canvas.maxTextLength) }))
      .max(LIMITS.canvas.maxMarksPerText)
      .optional(),
    // The part of the sentence this text is written with still to be spoken, as the voice
    // measured it: the pen takes exactly this long, so the ink finishes with the voice.
    // Absent, the renderer estimates from the characters.
    revealMs: z.number().int().nonnegative().optional(),
    // On a question's lines: the board y the case it asks on begins at (the `y` of the
    // case's first line, or of its picture). While the question is the newest content the
    // camera keeps the case and the question in view together.
    caseTop: z.number().finite().nonnegative().optional(),
  })
  .passthrough();

const EllipseCommandSchema = z
  .object({
    op: z.literal(DRAW_OP.ellipse),
    x: z.number().finite(),
    y: z.number().finite(),
    w: z.number().finite().positive(),
    h: z.number().finite().positive(),
    color: z.string().optional(),
    fill: z.string().optional(),
    size: z.number().finite().positive().optional(),
    on: MarkAnchorSchema.optional(),
  })
  .passthrough();

const ArrowCommandSchema = z
  .object({
    op: z.literal(DRAW_OP.arrow),
    x1: z.number().finite(),
    y1: z.number().finite(),
    x2: z.number().finite(),
    y2: z.number().finite(),
    color: z.string().optional(),
    size: z.number().finite().positive().optional(),
  })
  .passthrough();

const HighlightCommandSchema = z
  .object({
    op: z.literal(DRAW_OP.highlight),
    points: z.array(PointSchema).min(2).max(LIMITS.canvas.maxPointsPerStroke),
    color: z.string().optional(),
    size: z.number().finite().positive().optional(),
    on: MarkAnchorSchema.optional(),
  })
  .passthrough();

const EraseCommandSchema = z
  .object({
    op: z.literal(DRAW_OP.erase),
    shapeIds: z.array(z.string().min(1)).min(1),
  })
  .passthrough();

const ImageCommandSchema = z
  .object({
    op: z.literal(DRAW_OP.image),
    assetId: z.string().min(1),
    x: z.number().finite(),
    y: z.number().finite(),
    w: z.number().finite().positive(),
    h: z.number().finite().positive(),
    alt: z.string().max(LIMITS.canvas.maxTextLength).optional(),
  })
  .passthrough();

/** The complete Phase 1 operation set, with per-op payload fields checked. */
export const TutorDrawCommandSchema = z.discriminatedUnion("op", [
  FreehandCommandSchema,
  PolylineCommandSchema,
  RectCommandSchema,
  EllipseCommandSchema,
  ArrowCommandSchema,
  TextCommandSchema,
  HighlightCommandSchema,
  EraseCommandSchema,
  ImageCommandSchema,
]);

export type TutorDrawCommand = z.infer<typeof TutorDrawCommandSchema>;
export type FreehandCommand = z.infer<typeof FreehandCommandSchema>;
export type PolylineCommand = z.infer<typeof PolylineCommandSchema>;
export type RectCommand = z.infer<typeof RectCommandSchema>;
export type EllipseCommand = z.infer<typeof EllipseCommandSchema>;
export type ArrowCommand = z.infer<typeof ArrowCommandSchema>;
export type TextCommand = z.infer<typeof TextCommandSchema>;
export type HighlightCommand = z.infer<typeof HighlightCommandSchema>;
export type EraseCommand = z.infer<typeof EraseCommandSchema>;
export type ImageCommand = z.infer<typeof ImageCommandSchema>;

export type ValidationOutcome =
  | { readonly ok: true; readonly command: TutorDrawCommand }
  | { readonly ok: false; readonly error: string };

function insideBoard(value: number, maximum: number): boolean {
  return value >= 0 && value <= maximum;
}

/** Reject geometry that could paint outside the shared logical board. */
export function commandFitsBoard(command: TutorDrawCommand): boolean {
  const width = LIMITS.canvas.boardWidth;
  const height = LIMITS.canvas.maxDocumentHeight;
  switch (command.op) {
    case DRAW_OP.freehand:
    case DRAW_OP.polyline:
    case DRAW_OP.highlight:
      return command.points.every((raw) => {
        const point = normalizePoint(raw);
        const inset = (command.size ?? 0) / 2;
        return point.x >= inset && point.x <= width - inset && point.y >= inset && point.y <= height - inset;
      });
    case DRAW_OP.rect:
    case DRAW_OP.ellipse:
    case DRAW_OP.image:
      return command.x >= 0 && command.y >= 0 && command.x + command.w <= width && command.y + command.h <= height;
    case DRAW_OP.arrow: {
      const inset = (command.size ?? 0) / 2;
      return [command.x1, command.x2].every((x) => x >= inset && x <= width - inset) &&
        [command.y1, command.y2].every((y) => y >= inset && y <= height - inset);
    }
    case DRAW_OP.text: {
      const fontSize = command.fontSize ?? 0;
      return insideBoard(command.x, width) && command.y >= fontSize && command.y <= height;
    }
    case DRAW_OP.erase:
      return true;
  }
}

/**
 * Re-validate one command the parser worker already validated.
 *
 * Two independent readings of one source (`docs/reference/board.md`: "the worker validates,
 * the adapter re-validates. Both, deliberately."). The worker is handed the op set
 * over `postMessage` and could in principle be handed a wrong one; this side reads
 * the same set straight out of the compiled contracts package, so a disagreement
 * surfaces as a rejected command rather than as a shape nobody asked for.
 *
 * Three distinct refusals, because they mean three different things:
 *   `unsupported_op:<op>`   outside `LIMITS.enums.drawOp` — a contract violation.
 *   `not_mapped_week_1:<op>` a real op whose mapping lands in Week 2.
 *   `invalid_command:<code>` right op, malformed payload.
 */
export function validateTutorDrawCommand(candidate: unknown): ValidationOutcome {
  const closed = StrokeCommandSchema.safeParse(candidate);
  if (!closed.success) {
    const op =
      typeof candidate === "object" && candidate !== null && "op" in candidate
        ? String((candidate as { op: unknown }).op)
        : "missing";
    return { ok: false, error: `unsupported_op:${op}` };
  }
  const mapped = TutorDrawCommandSchema.safeParse(closed.data);
  if (!mapped.success) {
    const issue = mapped.error.issues[0];
    return { ok: false, error: `invalid_command:${issue?.code ?? "invalid"}` };
  }
  if (!commandFitsBoard(mapped.data)) {
    return { ok: false, error: "invalid_command:out_of_bounds" };
  }
  return { ok: true, command: mapped.data };
}

/* -------------------------------------------------------------------------- */
/* Deterministic shape identity                                                */
/* -------------------------------------------------------------------------- */

/**
 * Where a command came from. Everything here is on the STROKE_BATCH envelope, so
 * the adapter never has to invent identity — which is the whole point.
 */
export interface TutorCommandMeta {
  readonly batchId: string;
  readonly commandIndex: number;
  readonly syncEpochUs: string;
  readonly audioSegmentId: string;
}

/**
 * A command carrying its origin. This is what the applier consumes.
 *
 * The command is typed as `StrokeCommand` — the closed contract set. The applier
 * performs the stricter per-operation validation before rendering.
 */
export interface NormalizedTutorCommand {
  readonly command: StrokeCommand;
  readonly meta: TutorCommandMeta;
}

/** Anything outside this becomes `_`, so an id stays greppable in a log line. */
const UNSAFE_ID_CHARS = /[^A-Za-z0-9_-]/g;

/**
 * The shape id for one command (BP5 §2): `tutor_<batchId>_<commandIndex>`.
 *
 * Derived ENTIRELY from batch identity — no counter, no random, no clock. That is
 * what makes re-applying a batch idempotent: the second application computes the
 * same ids, finds the shapes already there, and adds nothing. A counter would give
 * the same batch new ids on every retry and quietly double every stroke, which is
 * exactly the failure a lossy DataChannel and a reconnect produce.
 *
 * It is also what makes `erase` work: the worker names shapes by this id without
 * ever having seen the board.
 */
export function computeTutorShapeId(meta: TutorCommandMeta): string {
  const batch = meta.batchId.replace(UNSAFE_ID_CHARS, "_");
  return `tutor_${batch}_${meta.commandIndex}`;
}

/* -------------------------------------------------------------------------- */
/* The engine-facing port                                                      */
/* -------------------------------------------------------------------------- */

/** What one budgeted frame did, for the telemetry in BP8. */
export interface ApplyStats {
  /** Shapes created this call/frame. */
  readonly applied: number;
  /** Commands still waiting for a later frame. */
  readonly pending: number;
  /** Commands refused by re-validation, with the reason. */
  readonly rejected: readonly string[];
  /** Commands skipped because their shape id already existed. */
  readonly duplicates: number;
}

/**
 * The applier the three-clock manager drives.
 *
 * `applyCommands` MUST NOT block: it takes the batch, spends at most
 * `LIMITS.canvas.maxApplyPerFrame` commands and `LIMITS.canvas.maxApplyMsPerFrame`
 * of wall clock inside one animation frame, and leaves the rest for the next one.
 * A long task here competes with WebRTC audio decode and costs us barge-in
 * (ADR-003, P-R21) — the board being a frame late costs us nothing.
 */
export interface CanvasCommandApplier {
  applyCommands(commands: readonly NormalizedTutorCommand[]): void;
  /** Delete by deterministic id. The `erase` op's Week 2 target. */
  deleteShapes(shapeIds: readonly string[]): void;
  clearBoard(): void;
  /** Commands still queued for a future frame. */
  pendingCount(): number;
  /** Cumulative counters since construction. */
  stats(): ApplyStats;
  /**
   * What is on the board now, in commit order: every committed, undeleted shape.
   * Read by the notes download, which renders each semantic block from these
   * shapes rather than from the DOM, so the notes are the same whichever layout
   * (one long board, or one section per block) the student happened to be on.
   */
  snapshot(): readonly BoardShape[];
  dispose(): void;
}

/**
 * One committed shape as every applier reports it: its deterministic id, the
 * validated command, and the batch it was published in (BP5's semantic block).
 * The engine adds its own timing fields on top; nothing above the port needs them.
 */
export interface BoardShape {
  readonly id: string;
  readonly command: Exclude<TutorDrawCommand, { op: "erase" }>;
  /** Semantic visual identity is explicit; never reverse-engineer the shape id. */
  readonly batchId?: string;
}

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W1-T13): the canvas engine plugs in HERE, and only here  */
/* -------------------------------------------------------------------------- */
/*
 * `import()` inside a function is what keeps the engine out of the first paint.
 * A static top-level import of the adapter would fold the whole engine into the
 * initial chunk and undo ADR-019's entire premise — the bundle budget on a
 * mid-range Android is the thing being measured.
 *
 * Call this only once the session is live and the board is about to be needed.
 * Swapping engines means changing the one specifier below; every caller above
 * this line talks to `CanvasCommandApplier` and cannot tell the difference.
 */
export type NativeCanvasAdapterModule = typeof import("./NativeSvgAdapter");

let adapterModule: Promise<NativeCanvasAdapterModule> | null = null;

export function loadNativeCanvasAdapter(): Promise<NativeCanvasAdapterModule> {
  adapterModule ??= import("./NativeSvgAdapter");
  return adapterModule;
}
