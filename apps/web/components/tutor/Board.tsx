"use client";

/**
 * W1-T22 — the board zone: the engine, its loading window, and its fallback.
 *
 * This component does not know rendering details. The dependency-free SVG engine
 * enters through `loadNativeCanvasAdapter()` in `lib/canvas/CanvasPort`, using a
 * dynamic import so the lesson shell and microphone controls paint first.
 *
 * Two things happen while that chunk is in flight, and both matter on a phone on
 * cellular:
 *
 *   1. The tutor may already be writing. STROKE_BATCH does not wait for a
 *      download, so something has to accept commands from the first frame.
 *   2. The chunk may never arrive. A board that renders as a list of lines beats a
 *      blank rectangle, and the lesson keeps going either way.
 *
 * `TextFallbackApplier` covers both. It is installed immediately, it buffers what
 * it is given, and on handover it replays that buffer into the real applier. The
 * replay is safe precisely because shape ids are derived from batch identity
 * (`computeTutorShapeId`), so applying a batch twice produces the same shapes and
 * adds nothing — the same property that makes a reconnect harmless.
 *
 * NOT ONE VALUE IS TYPED HERE. The board's ceilings are `LIMITS.canvas`.
 */
import { LIMITS } from "@tutor/contracts";
import { useEffect, useState, type ComponentType, type RefObject } from "react";

import {
  computeTutorShapeId,
  loadNativeCanvasAdapter,
  validateTutorDrawCommand,
  type ApplyStats,
  type BoardShape,
  type CanvasCommandApplier,
  type NormalizedTutorCommand,
  type NativeCanvasAdapterModule,
} from "@/lib/canvas/CanvasPort";
import { tutorLog } from "@/lib/ui/log";
import type { LessonMediaEvent } from "@/lib/media/lessonMedia";

/** Typed without importing the module: `import type` of a `typeof import()` alias. */
type TutorBoardComponent = ComponentType<Parameters<NativeCanvasAdapterModule["TutorBoard"]>[0]>;

/* -------------------------------------------------------------------------- */
/* The fallback                                                                */
/* -------------------------------------------------------------------------- */

/** One line of the text board, plus the id that makes it de-duplicable. */
interface BoardLine {
  readonly id: string;
  readonly text: string;
}

/** What a command looks like when there is no canvas to draw it on. */
function describeCommand(item: NormalizedTutorCommand): string | null {
  const checked = validateTutorDrawCommand(item.command);
  if (!checked.ok) {
    return null;
  }
  const command = checked.command;
  switch (command.op) {
    case "text": return command.text;
    case "rect": return `▭ box ${Math.round(command.w)}×${Math.round(command.h)}`;
    case "ellipse": return `◯ ellipse ${Math.round(command.w)}×${Math.round(command.h)}`;
    case "arrow": return "→ arrow";
    case "image": return `▧ image ${command.assetId}`;
    case "erase": return `⌫ erase ${command.shapeIds.length} item(s)`;
    default: return `✎ ${command.points.length} points`;
  }
}

/**
 * The text fallback applier, used whenever the SVG engine is absent.
 *
 * It implements the same `CanvasCommandApplier` port the engine does, so nothing
 * upstream — the three-clock manager especially — can tell which one it is talking
 * to. `deleteShapes` and `clearBoard` exist because the port declares them; note
 * that barge-in calls NEITHER (see `SessionShell`), because committed ink survives
 * an interruption.
 */
export class TextFallbackApplier implements CanvasCommandApplier {
  private readonly lines: BoardLine[] = [];
  private readonly seen = new Set<string>();
  private readonly buffer: NormalizedTutorCommand[] = [];
  private readonly onChange: (lines: readonly BoardLine[]) => void;
  private rejected: string[] = [];
  private duplicates = 0;
  private disposed = false;

  constructor(onChange: (lines: readonly BoardLine[]) => void) {
    this.onChange = onChange;
  }

  applyCommands(commands: readonly NormalizedTutorCommand[]): void {
    if (this.disposed || commands.length === 0) {
      return;
    }
    let changed = false;
    for (const item of commands) {
      const id = computeTutorShapeId(item.meta);
      if (this.seen.has(id)) {
        this.duplicates += 1;
        continue;
      }
      if (this.lines.length >= LIMITS.canvas.maxTotalShapes) {
        this.rejected.push(`board_full:${item.meta.batchId}`);
        continue;
      }
      const text = describeCommand(item);
      if (text === null) {
        this.rejected.push(`not_mapped_week_1:${String(item.command.op)}`);
        continue;
      }
      this.seen.add(id);
      this.buffer.push(item);
      this.lines.push({ id, text });
      changed = true;
    }
    if (changed) {
      this.onChange([...this.lines]);
    }
  }

  /** Everything accepted so far, for replay into the real engine on handover. */
  replayable(): readonly NormalizedTutorCommand[] {
    return this.buffer;
  }

  /** The accepted commands as shapes, minus anything since deleted. */
  snapshot(): readonly BoardShape[] {
    return this.buffer.flatMap((item) => {
      const id = computeTutorShapeId(item.meta);
      const checked = validateTutorDrawCommand(item.command);
      return this.seen.has(id) && checked.ok && checked.command.op !== "erase"
        ? [{ id, command: checked.command, batchId: item.meta.batchId }]
        : [];
    });
  }

  deleteShapes(shapeIds: readonly string[]): void {
    for (const id of shapeIds) {
      const at = this.lines.findIndex((line) => line.id === id);
      if (at >= 0) {
        this.lines.splice(at, 1);
        this.seen.delete(id);
      }
    }
    this.onChange([...this.lines]);
  }

  clearBoard(): void {
    this.lines.length = 0;
    this.buffer.length = 0;
    this.seen.clear();
    this.onChange([]);
  }

  /** Nothing is deferred here — the fallback has no frame budget to spend. */
  pendingCount(): number {
    return 0;
  }

  stats(): ApplyStats {
    return {
      applied: this.lines.length,
      pending: 0,
      rejected: [...this.rejected],
      duplicates: this.duplicates,
    };
  }

  dispose(): void {
    this.disposed = true;
  }
}

/* -------------------------------------------------------------------------- */
/* Component                                                                   */
/* -------------------------------------------------------------------------- */

export interface BoardProps {
  /**
   * Populated with whichever applier is currently live — the fallback first, the
   * engine once its chunk has landed. Pass the same ref to
   * `ThreeClockSyncManager.canvasApplierRef`.
   */
  applierRef: RefObject<CanvasCommandApplier | null>;
  /** Set false to stay on the text fallback (tests, and a measured-bundle build). */
  engineEnabled?: boolean;
  /**
   * ADR-028: the board sits OVER the slide (transparent background, no border,
   * no "empty" copy) so `draw_on_slide` charts land in the slide's writing area.
   */
  overlay?: boolean;
  /**
   * W2-T13's camera follow. Off in overlay mode: the slide is the frame, and a
   * zooming viewBox would move the chart away from the words it belongs to.
   */
  cameraEnabled?: boolean;
  continuous?: boolean;
  onMediaEvent?: (event: LessonMediaEvent) => Promise<boolean>;
}

type EngineStatus = "loading" | "ready" | "unavailable";

export function Board({
  applierRef,
  engineEnabled = true,
  overlay = false,
  cameraEnabled = !overlay,
  continuous = false,
  onMediaEvent,
}: BoardProps) {
  const [lines, setLines] = useState<readonly BoardLine[]>([]);
  const [engine, setEngine] = useState<TutorBoardComponent | null>(null);
  const [status, setStatus] = useState<EngineStatus>(engineEnabled ? "loading" : "unavailable");
  const [fallback, setFallback] = useState<TextFallbackApplier | null>(null);

  /* Install the fallback synchronously on mount: the tutor may write immediately. */
  useEffect(() => {
    const applier = new TextFallbackApplier(setLines);
    setFallback(applier);
    applierRef.current = applier;
    return () => {
      applier.dispose();
      if (applierRef.current === applier) {
        applierRef.current = null;
      }
    };
  }, [applierRef]);

  /* Then pull the engine's chunk. */
  useEffect(() => {
    if (!engineEnabled) {
      return;
    }
    let live = true;
    loadNativeCanvasAdapter()
      .then((module) => {
        if (!live) {
          return;
        }
        setEngine(() => module.TutorBoard as TutorBoardComponent);
        setStatus("ready");
        tutorLog.info("board.engine_ready");
      })
      .catch((reason: unknown) => {
        if (live) {
          // The lesson does not stop because a chunk did not download. The text
          // board stays installed and keeps taking ink.
          tutorLog.error("board.engine_unavailable", { reason: String(reason) });
          setStatus("unavailable");
        }
      });
    return () => {
      live = false;
    };
  }, [engineEnabled]);

  const Engine = engine;

  return (
    <section
      className={`board${overlay ? " board--overlay" : ""}`}
      data-engine={status}
      data-overlay={overlay}
      role="region"
      aria-label={
        status === "ready" ? "Tutor teaching board" : lines.length === 0
          ? "Tutor board, empty"
          : `Tutor board showing ${lines.length} item(s). Latest: ${lines[lines.length - 1].text}`
      }
    >
      {Engine !== null ? (
        <Engine
          className="board__engine"
          cameraEnabled={cameraEnabled}
          continuous={continuous}
          onMediaEvent={onMediaEvent}
          transparent={overlay}
          onApplierReady={(applier: CanvasCommandApplier | null) => {
            if (applier === null) {
              // The engine unmounted. Fall back rather than leaving a dead ref.
              applierRef.current = fallback;
              return;
            }
            // Handover. The replay is idempotent by shape id, so anything the
            // fallback already accepted lands on the real board exactly once.
            const buffered = fallback?.replayable() ?? [];
            if (buffered.length > 0) {
              applier.applyCommands(buffered);
            }
            applierRef.current = applier;
          }}
        />
      ) : null}

      {/*
       * The text board stays mounted underneath. It is the visible surface until
       * the engine is ready, and the only one if the engine never arrives.
       */}
      <div className="board__text" aria-hidden={status === "ready"} data-hidden={status === "ready"}>
        {lines.length === 0 ? (
          overlay ? null : (
            <p className="board__empty">
              {status === "loading" ? "Preparing the board…" : "The tutor has not written yet."}
            </p>
          )
        ) : (
          <ol className="board__lines">
            {lines.map((line) => (
              <li key={line.id}>{line.text}</li>
            ))}
          </ol>
        )}
      </div>
    </section>
  );
}

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W1-T22): the engine decision, and what it does not change */
/* -------------------------------------------------------------------------- */
/*
 * Swapping engines means changing the one dynamic import in `CanvasPort` — not
 * this file, which only knows a component that reports a `CanvasCommandApplier`.
 *
 * Whatever wins, three things stay true: the fallback above stays shipped (it is
 * the answer to a failed download, not a stopgap), the applier keeps its per-frame
 * budget (`LIMITS.canvas.maxApplyPerFrame` / `maxApplyMsPerFrame`) because a long
 * task here is a missed barge-in, and student ink is still not a Phase 1 feature —
 * the board is read-only and every tutor shape is locked.
 */
