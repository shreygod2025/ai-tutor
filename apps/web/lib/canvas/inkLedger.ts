/**
 * The board's half of the ink-against-voice ledger (`scripts/ink-sync-measure.py`).
 *
 * `ink.arrive` is logged when a STROKE_BATCH envelope reaches the page; `ink.commit` when
 * the board commits one of its shapes and gives it a place on the pen's timeline;
 * `ink.catch_up` when the pen, behind a batch drawn as its words are heard, speeds up the
 * ink still running or waiting, with each retimed shape's new window (it replaces the
 * window that shape's `ink.commit` gave). All carry `t` on `ledgerNow()`, the clock
 * `voice.onset` / `voice.offset` are on, so ink can be read against the voice. Logging
 * only: nothing here is read back for drawing.
 */
import { LIMITS } from "@tutor/contracts";

import { ledgerNow, tutorLog } from "@/lib/ui/log";

/** When each batch reached the page, by batch id, for its shapes' `waitMs`. */
const arrivals = new Map<string, number>();

/** Log a STROKE_BATCH's arrival and remember when it came. */
export function inkArrived(batch: {
  readonly batchId: string;
  readonly audioSegmentId: string;
  readonly commands: readonly unknown[];
}): void {
  const t = ledgerNow();
  arrivals.set(batch.batchId, t);
  // A board holds at most maxTotalShapes shapes, so it never has more batches than that.
  if (arrivals.size > LIMITS.canvas.maxTotalShapes) {
    const oldest = arrivals.keys().next().value;
    if (oldest !== undefined) arrivals.delete(oldest);
  }
  tutorLog.info("ink.arrive", {
    t,
    batchId: batch.batchId,
    audioSegmentId: batch.audioSegmentId,
    shapes: batch.commands.length,
  });
}

/** One committed shape: where it starts on the wall clock and how long its ink runs. */
export interface InkCommit {
  readonly id: string;
  readonly batchId: string;
  readonly audioSegmentId: string;
  readonly op: string;
  /** When its ink starts, on `ledgerNow()`. */
  readonly startsAtMs: number;
  /** How long it holds the pen: the reveal, and a text's marks after it. */
  readonly durationMs: number;
  /** Characters of a text command. */
  readonly chars?: number;
  /** A text's measured span from the worker (`revealMs`), or null when it was estimated. */
  readonly revealMs?: number | null;
}

/** Log one committed shape, with how long after its batch arrived its ink starts. */
export function inkCommitted(commit: InkCommit): void {
  const arrived = arrivals.get(commit.batchId);
  const startsAtMs = Math.round(commit.startsAtMs);
  tutorLog.info("ink.commit", {
    t: ledgerNow(),
    id: commit.id,
    batchId: commit.batchId,
    audioSegmentId: commit.audioSegmentId,
    op: commit.op,
    ...(commit.chars === undefined ? {} : { chars: commit.chars }),
    ...(commit.revealMs === undefined ? {} : { revealMs: commit.revealMs }),
    startsAtMs,
    durationMs: Math.round(commit.durationMs),
    waitMs: arrived === undefined ? null : startsAtMs - arrived,
  });
}

/**
 * The pen caught up for batch `batchId`: how far behind it was, the budget it aimed at,
 * how long the ink it was behind with now takes (`catchUpMs`: the budget, or longer when
 * that ink would otherwise go faster than `penMaxSpeedup`), and each retimed window.
 */
export function inkCaughtUp(catchUp: {
  readonly batchId: string;
  readonly behindMs: number;
  readonly budgetMs: number;
  readonly catchUpMs: number;
  readonly shapes: readonly { readonly id: string; readonly startsAtMs: number; readonly durationMs: number }[];
}): void {
  tutorLog.info("ink.catch_up", {
    t: ledgerNow(),
    batchId: catchUp.batchId,
    behindMs: Math.round(catchUp.behindMs),
    budgetMs: catchUp.budgetMs,
    catchUpMs: Math.round(catchUp.catchUpMs),
    shapes: catchUp.shapes.map((shape) => ({
      id: shape.id,
      startsAtMs: Math.round(shape.startsAtMs),
      durationMs: Math.round(shape.durationMs),
    })),
  });
}
