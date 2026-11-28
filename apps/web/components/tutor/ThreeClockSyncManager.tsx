"use client";

/**
 * W1-T12 — the three-clock join.
 *
 * This file's location is contract, not preference: it is pinned as
 * `LIMITS.paths.threeClockSyncManager`, and moving it means editing
 * `packages/contracts/limits.json` first.
 *
 * Three clocks have to agree — audio, ink, and mouth — and only one of them is
 * real. Audio is what the student hears; ink and visemes are guesses about where
 * that audio has got to. So this component never asks "has this arrived?", only
 * "has the sound this belongs to actually started?".
 *
 * BP0 §3.4's join rule, and it is a CONJUNCTION. A visual event is runnable iff:
 *
 *     audioSyncTags[audioSegmentId].playheadStartedAtMs !== null
 *     AND syncEpochUs > lastBargeInEpochUs
 *
 * Either half alone is a bug with a demo-visible symptom. Drop the first and the
 * board writes the sentence before the tutor says it. Drop the second and a
 * barge-in leaves the tutor drawing the answer it was interrupted out of.
 *
 * `LIMITS.canvas.skewEarlyMs` is the ONLY permitted lead, and it applies to the
 * fine-grained release inside a segment that has already started. Ink and mouth
 * never lead the voice across a segment boundary (P-R22): a segment that has not
 * begun playing releases nothing, no matter how early its envelope arrived.
 *
 * It renders no visible UI. It is a coordinator: it drains the store's queues, puts
 * stroke batches through the off-main-thread parser, and hands the survivors to the
 * canvas applier and the character runtime.
 *
 * NOT ONE VALUE IS TYPED HERE — the barge-in target and the skew allowance in
 * particular are imported, never spelled.
 */
import {
  LIMITS,
  type AudioSyncTagEnvelope,
  type CharacterCueEnvelope,
  type CharacterState,
  type StrokeBatchEnvelope,
  type StrokeCommand,
  type Viseme,
  type WordBoundary,
} from "@tutor/contracts";
import { useEffect, useRef, type RefObject } from "react";

import {
  CanvasParserClient,
  supportsCanvasParser,
  type ParsedBatch,
} from "@/lib/canvas/canvasParserClient";
import type { CanvasCommandApplier, NormalizedTutorCommand } from "@/lib/canvas/CanvasPort";
import type { MouthShape } from "@/lib/ui/lipSync";
import { tutorLog } from "@/lib/ui/log";
import {
  CHARACTER_STATE,
  isEpochAfter,
  useTutorSessionStore,
  type QueuedCharacterCue,
  type QueuedStrokeBatch,
  type TutorSessionState,
} from "@/store/useTutorSessionStore";

/** The path this file is pinned at. Imported, so the pin is checked, not narrated. */
export const THREE_CLOCK_SYNC_MANAGER_PATH = LIMITS.paths.threeClockSyncManager;

/** Microseconds per millisecond. The three clocks disagree about units, not time. */
const US_PER_MS = 1000;

/** `0n` is ES2020 syntax and this app targets ES2017, so the zero is constructed. */
const ZERO_US = BigInt(0);

/* -------------------------------------------------------------------------- */
/* The audio clock                                                             */
/* -------------------------------------------------------------------------- */

/**
 * One TTS segment, as the client knows it.
 *
 * `playheadStartedAtMs` is the whole point of this registry. An AUDIO_SYNC_TAG
 * announces a segment; it does not make it audible. Between those two moments the
 * segment exists, its ink has arrived, and none of it may be shown.
 */
export interface AudioSegment {
  readonly audioSegmentId: string;
  /** Segment origin on the shared epoch axis. Ink and cues are offsets from it. */
  readonly syncEpochUs: string;
  readonly durationUs: string;
  readonly wordBoundaries: readonly WordBoundary[];
  /** `performance.now()`-style ms when audio for this segment began. Null until then. */
  readonly playheadStartedAtMs: number | null;
}

/**
 * The segment registry, deliberately outside React and outside the Zustand store.
 *
 * Outside React because the LiveKit DataChannel handler and the `<audio>` element's
 * `playing` event both run on their own callbacks, and neither should have to reach
 * a component. Outside the store because playhead state changes on every frame of
 * audio and re-rendering the tree on that would put work back on the thread this
 * whole design is protecting (ADR-003).
 */
export class AudioSegmentClock {
  private readonly segments = new Map<string, AudioSegment>();
  private readonly listeners = new Set<() => void>();

  /** Record an AUDIO_SYNC_TAG. The segment is known, and still silent. */
  register(tag: AudioSyncTagEnvelope): void {
    const existing = this.segments.get(tag.audioSegmentId);
    this.segments.set(tag.audioSegmentId, {
      audioSegmentId: tag.audioSegmentId,
      syncEpochUs: tag.syncEpochUs,
      durationUs: tag.durationUs,
      wordBoundaries: tag.wordBoundaries ?? [],
      // A re-sent tag must not un-start a segment that is already audible.
      playheadStartedAtMs: existing?.playheadStartedAtMs ?? null,
    });
    this.emit();
  }

  /**
   * The moment the student can hear this segment. FIRST CALL WINS — a later call
   * would move the origin forward and make every already-released visual retroactively
   * early, which is the one direction P-R22 forbids.
   */
  markPlaying(audioSegmentId: string, atMs: number = defaultNow()): void {
    const existing = this.segments.get(audioSegmentId);
    if (existing !== undefined && existing.playheadStartedAtMs !== null) {
      return;
    }
    this.segments.set(audioSegmentId, {
      audioSegmentId,
      syncEpochUs: existing?.syncEpochUs ?? "0",
      durationUs: existing?.durationUs ?? "0",
      wordBoundaries: existing?.wordBoundaries ?? [],
      playheadStartedAtMs: atMs,
    });
    this.emit();
  }

  get(audioSegmentId: string): AudioSegment | undefined {
    return this.segments.get(audioSegmentId);
  }

  /** The join rule's first half, on its own. */
  hasStarted(audioSegmentId: string): boolean {
    const segment = this.segments.get(audioSegmentId);
    return segment !== undefined && segment.playheadStartedAtMs !== null;
  }

  /** How far into the segment the voice has got, in microseconds. Null if silent. */
  elapsedUs(audioSegmentId: string, nowMs: number = defaultNow()): bigint | null {
    const segment = this.segments.get(audioSegmentId);
    if (segment === undefined || segment.playheadStartedAtMs === null) {
      return null;
    }
    const elapsedMs = Math.max(0, nowMs - segment.playheadStartedAtMs);
    return BigInt(Math.round(elapsedMs * US_PER_MS));
  }

  /** End of session, or a full reconnect. Every segment is gone, silent included. */
  reset(): void {
    this.segments.clear();
    this.emit();
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  private emit(): void {
    for (const listener of this.listeners) {
      listener();
    }
  }
}

function defaultNow(): number {
  return typeof performance === "undefined" ? Date.now() : performance.now();
}

/**
 * The session's clock. A module singleton because there is exactly one audio
 * timeline per tab, and because the DataChannel router (W1-T20) needs to reach it
 * without a React context.
 */
export const audioSegmentClock = new AudioSegmentClock();

/* -------------------------------------------------------------------------- */
/* The join rule                                                               */
/* -------------------------------------------------------------------------- */

/** Why a queued visual is not running yet. `runnable` is the only state that draws. */
export type ReleaseVerdict =
  "runnable" | "segment_not_started" | "stale_after_barge_in" | "waiting_for_playhead";

export interface ReleaseInput {
  readonly audioSegmentId: string;
  readonly syncEpochUs: string;
  readonly lastBargeInEpochUs: string | null;
  readonly clock: AudioSegmentClock;
  readonly nowMs: number;
}

/**
 * BP0 §3.4, in full.
 *
 * The two mandatory conditions are ANDed and neither is negotiable. The third test
 * is BP0's "optional fine grain": once the segment is audible, an event whose epoch
 * sits later inside that segment waits for the playhead to reach it, minus
 * `LIMITS.canvas.skewEarlyMs`. That allowance is the only lead in the system and it
 * exists because a frame of ink drawn a hair early reads as responsive, while ink
 * drawn a hair late reads as a lag.
 *
 * `waiting_for_playhead` is distinct from `segment_not_started` on purpose: the
 * first resolves with the passage of time, so the caller keeps a frame loop alive;
 * the second resolves only when audio starts, so the caller can go back to sleep.
 */
export function releaseVerdict(input: ReleaseInput): ReleaseVerdict {
  const segment = input.clock.get(input.audioSegmentId);
  if (segment === undefined || segment.playheadStartedAtMs === null) {
    return "segment_not_started";
  }
  const barge = input.lastBargeInEpochUs;
  if (barge !== null && !isEpochAfter(input.syncEpochUs, barge)) {
    return "stale_after_barge_in";
  }
  const offsetUs = safeOffsetUs(input.syncEpochUs, segment.syncEpochUs);
  if (offsetUs === null || offsetUs <= ZERO_US) {
    return "runnable";
  }
  const elapsedUs = input.clock.elapsedUs(input.audioSegmentId, input.nowMs) ?? ZERO_US;
  const allowanceUs = BigInt(LIMITS.canvas.skewEarlyMs * US_PER_MS);
  return elapsedUs + allowanceUs >= offsetUs ? "runnable" : "waiting_for_playhead";
}

/**
 * A segment with no audio behind it — a board drawn between spoken turns
 * (`docs/reference/board.md`, "Release rule"). There is no playhead to wait for, so the
 * caller marks it playing the moment it is registered.
 */
export function isSilentSegment(tag: Pick<AudioSyncTagEnvelope, "durationUs">): boolean {
  return tag.durationUs === "0";
}

/** Both mandatory halves of the join rule, as one boolean. */
export function isRunnable(input: ReleaseInput): boolean {
  return releaseVerdict(input) === "runnable";
}

/** Offset of an event inside its segment. Null when either epoch is unparseable. */
function safeOffsetUs(epochUs: string, segmentEpochUs: string): bigint | null {
  try {
    return BigInt(epochUs) - BigInt(segmentEpochUs);
  } catch {
    return null;
  }
}

/* -------------------------------------------------------------------------- */
/* W2-T15 — the mouth's half of the same gate                                  */
/* -------------------------------------------------------------------------- */

/** Everything the gate needs that is not on the envelope itself. */
export interface CueReleaseContext {
  readonly clock: AudioSegmentClock;
  readonly lastBargeInEpochUs: string | null;
  readonly nowMs: number;
}

/**
 * W2-T15: whether a CHARACTER_CUE may move the mouth yet.
 *
 * It is `releaseVerdict` and nothing else — the SAME function the ink goes
 * through, called with the cue's own segment and epoch. That is the point of the
 * task, and it is why this is a two-line wrapper rather than a second rule: a cue
 * and a stroke batch that belong to the same segment must become runnable at the
 * same instant, or the mouth and the board disagree about where the voice is.
 *
 * It exists as a named export so the drain below and the acceptance test drive one
 * function rather than two copies of a conjunction.
 */
export function characterCueVerdict(
  envelope: Pick<CharacterCueEnvelope, "audioSegmentId" | "syncEpochUs">,
  context: CueReleaseContext,
): ReleaseVerdict {
  return releaseVerdict({
    audioSegmentId: envelope.audioSegmentId,
    syncEpochUs: envelope.syncEpochUs,
    lastBargeInEpochUs: context.lastBargeInEpochUs,
    clock: context.clock,
    nowMs: context.nowMs,
  });
}

/**
 * What a RELEASED cue does, and the only thing that moves the mouth.
 *
 * Split out from the release pass so the gate and its effect can be tested as the
 * pair they are: the acceptance bar for W2-T15 is "a cue whose segment has not
 * started does not apply", which is a statement about BOTH halves — the verdict,
 * and the fact that nothing else in this file can reach the controller.
 *
 * `setCharacterState` on the store runs whether or not a controller is mounted, so
 * the CSS state (`.character--speaking`) and the mouth stay on one signal.
 */
export function applyCharacterCue(
  envelope: CharacterCueEnvelope,
  controller: CharacterController | null,
): void {
  useTutorSessionStore.getState().setCharacterState(envelope.state);
  if (controller === null) {
    return;
  }
  controller.setState(envelope.state);
  if (envelope.visemes !== undefined && envelope.visemes.length > 0) {
    controller.applyVisemes(envelope.visemes);
  }
}

/* -------------------------------------------------------------------------- */
/* Telemetry                                                                   */
/* -------------------------------------------------------------------------- */

/**
 * One released visual, measured against the voice. Positive `leadMs` means the
 * visual ran ahead of the audio — the direction BP3 budgets and P-R22 bounds.
 */
export interface SkewSample {
  readonly clockName: "ink" | "mouth";
  readonly audioSegmentId: string;
  readonly syncEpochUs: string;
  readonly leadMs: number;
  /** `LIMITS.slo.inkAheadP95Ms` or `LIMITS.slo.mouthAheadP95Ms`, whichever applies. */
  readonly budgetMs: number;
  readonly withinBudget: boolean;
}

function measureLead(
  clockName: SkewSample["clockName"],
  audioSegmentId: string,
  syncEpochUs: string,
  clock: AudioSegmentClock,
  nowMs: number,
): SkewSample | null {
  const segment = clock.get(audioSegmentId);
  if (segment === undefined) {
    return null;
  }
  const offsetUs = safeOffsetUs(syncEpochUs, segment.syncEpochUs);
  if (offsetUs === null) {
    return null;
  }
  const elapsedUs = clock.elapsedUs(audioSegmentId, nowMs) ?? ZERO_US;
  const leadMs = Number(offsetUs - elapsedUs) / US_PER_MS;
  const budgetMs = clockName === "ink" ? LIMITS.slo.inkAheadP95Ms : LIMITS.slo.mouthAheadP95Ms;
  return {
    clockName,
    audioSegmentId,
    syncEpochUs,
    leadMs,
    budgetMs,
    withinBudget: leadMs <= budgetMs,
  };
}

/* -------------------------------------------------------------------------- */
/* Component                                                                   */
/* -------------------------------------------------------------------------- */

/** The 2D character runtime. Mouth only — there is no camera track in this product. */
export interface CharacterController {
  setState(state: CharacterState): void;
  /** A timed viseme track from a released cue; it takes the mouth over `setMouth`. */
  applyVisemes(visemes: readonly Viseme[]): void;
  /** The shape the voice meter heard this frame (`lib/ui/lipSync.ts`). */
  setMouth(shape: MouthShape): void;
  /** Whether the voice meter hears the voice; while it does not, the words move the mouth. */
  setVoiceMeter(live: boolean): void;
  /** Words of the tutor's that have just become audible (each tutor caption's new words). */
  speakWords(words: readonly string[]): void;
}

export interface ThreeClockSyncManagerProps {
  /** Where released ink goes. Null until the board engine's chunk has loaded. */
  canvasApplierRef: RefObject<CanvasCommandApplier | null>;
  /** Where released cues go. Optional: the store's character state is updated regardless. */
  characterControllerRef?: RefObject<CharacterController | null>;
  /** Defaults to the module singleton. Injectable for tests. */
  clock?: AudioSegmentClock;
  /** Off by default in SSR; set false to park the loop without unmounting. */
  enabled?: boolean;
  /** Per-release skew measurement, for the BP8 dashboards. */
  onSkewSample?: (sample: SkewSample) => void;
}

/** Stable sequence order for batches released in the same pass. */
export function orderStrokeBatches(batches: readonly QueuedStrokeBatch[]): QueuedStrokeBatch[] {
  return [...batches].sort(
    (left, right) =>
      left.envelope.sequence - right.envelope.sequence ||
      left.envelope.batchId.localeCompare(right.envelope.batchId),
  );
}

/**
 * Renders nothing. Mount it once inside the session tree.
 */
export function ThreeClockSyncManager({
  canvasApplierRef,
  characterControllerRef,
  clock = audioSegmentClock,
  enabled = true,
  onSkewSample,
}: ThreeClockSyncManagerProps): null {
  const frameRef = useRef<number | null>(null);
  const inFlightRef = useRef<Set<string>>(new Set());
  const strokeTailRef = useRef<Promise<void>>(Promise.resolve());
  const skewRef = useRef(onSkewSample);
  skewRef.current = onSkewSample;

  useEffect(() => {
    if (!enabled || typeof window === "undefined") {
      return;
    }

    let disposed = false;
    let resolveDisposed: (() => void) | null = null;
    const disposedPromise = new Promise<void>((resolve) => {
      resolveDisposed = resolve;
    });

    /* --- the parser ------------------------------------------------------- */

    const parser = supportsCanvasParser() ? new CanvasParserClient() : null;
    parser?.ready().catch((reason: unknown) => {
      // A parser that never initialises must not take the lesson with it: the
      // apply path below falls back to handing raw commands to the adapter, which
      // re-validates them anyway. The board degrades; the voice does not stop.
      tutorLog.warn("canvas.parser_unavailable", { reason: String(reason) });
    });

    /* --- release passes ---------------------------------------------------- */

    /** Runs one pass over both queues. Returns true if time alone will free more. */
    function pass(): boolean {
      const state = useTutorSessionStore.getState();
      if (state.visualReleasePaused) {
        return false;
      }
      const nowMs = defaultNow();
      const gate = (audioSegmentId: string, syncEpochUs: string): ReleaseVerdict =>
        releaseVerdict({
          audioSegmentId,
          syncEpochUs,
          lastBargeInEpochUs: state.lastBargeInEpochUs,
          clock,
          nowMs,
        });

      let waiting = false;

      const runnableStrokeIds = new Set<string>();
      for (const item of orderStrokeBatches(state.strokeQueue)) {
        const verdict = gate(item.envelope.audioSegmentId, item.envelope.syncEpochUs);
        waiting ||= verdict === "waiting_for_playhead";
        if (verdict !== "runnable") {
          // Global sequence is the application order for this session. Do not
          // overtake an earlier batch whose segment/playhead is not ready yet.
          break;
        }
        runnableStrokeIds.add(item.envelope.batchId);
      }
      const strokes = state.drainStrokeQueue({
        where: (item: QueuedStrokeBatch) => runnableStrokeIds.has(item.envelope.batchId),
      });

      const cues = state.drainCueQueue({
        where: (item: QueuedCharacterCue) => {
          // W2-T15: the mouth goes through the ink's gate, not a gate of its own.
          const verdict = characterCueVerdict(item.envelope, {
            clock,
            lastBargeInEpochUs: state.lastBargeInEpochUs,
            nowMs,
          });
          waiting ||= verdict === "waiting_for_playhead";
          return verdict === "runnable";
        },
      });

      // DataChannel delivery is reliable and ordered, but parser jobs are async.
      // Sort before scheduling and serialize the jobs so sequence N can never
      // apply after N+1 merely because its parse took longer.
      for (const item of orderStrokeBatches(strokes)) {
        queueStrokeBatch(item.envelope, nowMs);
      }
      for (const item of cues) {
        releaseCue(item.envelope, nowMs);
      }
      return waiting;
    }

    /* --- ink --------------------------------------------------------------- */

    function queueStrokeBatch(envelope: StrokeBatchEnvelope, nowMs: number): void {
      strokeTailRef.current = strokeTailRef.current
        .then(() => releaseStrokeBatch(envelope, nowMs))
        .catch((reason: unknown) => {
          tutorLog.error("canvas.ordered_release_error", {
            batchId: envelope.batchId,
            sequence: envelope.sequence,
            reason: String(reason),
          });
        });
    }

    async function waitUntilReleaseResumes(): Promise<boolean> {
      while (!disposed && useTutorSessionStore.getState().visualReleasePaused) {
        let unsubscribe = () => {};
        const resumed = new Promise<void>((resolve) => {
          unsubscribe = useTutorSessionStore.subscribe(
            (state: TutorSessionState) => state.visualReleasePaused,
            (paused) => {
              if (!paused) {
                resolve();
              }
            },
          );
        });
        await Promise.race([resumed, disposedPromise]);
        unsubscribe();
      }
      return !disposed;
    }

    async function releaseStrokeBatch(envelope: StrokeBatchEnvelope, nowMs: number): Promise<void> {
      if (!(await waitUntilReleaseResumes())) {
        return;
      }
      const sample = measureLead(
        "ink",
        envelope.audioSegmentId,
        envelope.syncEpochUs,
        clock,
        nowMs,
      );
      if (sample !== null) {
        skewRef.current?.(sample);
      }

      if (parser === null) {
        // No Web Worker in this runtime. The adapter re-validates every command, so
        // this path is safe — it is only slower, and it costs the main thread.
        applyCommands(envelope, envelope.commands);
        return;
      }

      if (inFlightRef.current.has(envelope.batchId)) {
        // Already inside the worker. A redelivered batch must not be parsed twice.
        return;
      }
      inFlightRef.current.add(envelope.batchId);
      try {
        const outcome = await parser.parseBatch(envelope);
        inFlightRef.current.delete(envelope.batchId);
        if (disposed || !(await waitUntilReleaseResumes())) {
          return;
        }
        if (outcome.status !== "parsed") {
          tutorLog.warn("canvas.parse_failed", { batchId: envelope.batchId, outcome });
          return;
        }
        if (outcome.errors.length > 0) {
          tutorLog.warn("canvas.commands_rejected", {
            batchId: envelope.batchId,
            errors: outcome.errors,
          });
        }
        // Re-check invalidation after parsing and after a possible pause.
        const latest = useTutorSessionStore.getState().lastBargeInEpochUs;
        if (latest !== null && !isEpochAfter(envelope.syncEpochUs, latest)) {
          tutorLog.info("canvas.dropped_after_barge_in", { batchId: envelope.batchId });
          return;
        }
        applyParsed(envelope, outcome);
      } catch (reason: unknown) {
        inFlightRef.current.delete(envelope.batchId);
        tutorLog.error("canvas.parse_error", { batchId: envelope.batchId, reason: String(reason) });
      }
    }

    function applyParsed(envelope: StrokeBatchEnvelope, parsed: ParsedBatch): void {
      applyCommands(envelope, parsed.commands);
    }

    function applyCommands(
      envelope: StrokeBatchEnvelope,
      commands: readonly StrokeCommand[],
    ): void {
      const applier = canvasApplierRef.current;
      if (applier === null) {
        tutorLog.warn("canvas.no_applier", {
          batchId: envelope.batchId,
          commands: commands.length,
        });
        return;
      }
      if (commands.length === 0) {
        return;
      }
      tutorLog.info("canvas.release", {
        batchId: envelope.batchId,
        commands: commands.length,
        segment: envelope.audioSegmentId,
      });
      const normalized: NormalizedTutorCommand[] = commands.map((command, index) => ({
        command,
        meta: {
          batchId: envelope.batchId,
          // Index within the batch IS the identity — the adapter derives its shape
          // id from it, so the same batch applied twice lands on the same shapes.
          commandIndex: index,
          syncEpochUs: envelope.syncEpochUs,
          audioSegmentId: envelope.audioSegmentId,
        },
      }));
      applier.applyCommands(normalized);
    }

    /* --- mouth ------------------------------------------------------------- */

    function releaseCue(envelope: CharacterCueEnvelope, nowMs: number): void {
      const sample = measureLead(
        "mouth",
        envelope.audioSegmentId,
        envelope.syncEpochUs,
        clock,
        nowMs,
      );
      if (sample !== null) {
        skewRef.current?.(sample);
      }
      applyCharacterCue(envelope, characterControllerRef?.current ?? null);
    }

    /* --- the loop ---------------------------------------------------------- */

    /*
     * A frame loop only while something is genuinely waiting on the playhead.
     * Events blocked on `segment_not_started` are woken by the clock instead, so
     * an idle session does not burn a frame callback per frame on a phone.
     */
    function tick(): void {
      frameRef.current = null;
      if (disposed) {
        return;
      }
      if (pass()) {
        schedule();
      }
    }

    function schedule(): void {
      if (disposed || frameRef.current !== null) {
        return;
      }
      frameRef.current = window.requestAnimationFrame(() => tick());
    }

    function wake(): void {
      if (disposed) {
        return;
      }
      if (pass()) {
        schedule();
      }
    }

    /* --- barge-in ---------------------------------------------------------- */

    /*
     * The store has already dropped every queued visual at or before this epoch
     * (`registerBargeIn`). What is left for this component is the work the store
     * cannot see: parse jobs already inside the worker, and the mouth, which must
     * stop talking and start listening.
     */
    function onBargeIn(epochUs: string | null): void {
      if (epochUs === null) {
        return;
      }
      const startedAtMs = defaultNow();
      inFlightRef.current.clear();
      parser?.abortAll(epochUs).catch(() => {
        // The worker is gone; terminate() has already rejected its pending work.
      });
      useTutorSessionStore.getState().setCharacterState(CHARACTER_STATE.listening);
      characterControllerRef?.current?.setState(CHARACTER_STATE.listening);
      const elapsedMs = defaultNow() - startedAtMs;
      if (elapsedMs > LIMITS.session.bargeInMsTarget) {
        // Budget breach, not a crash: BP3 gives the whole barge-in path this long,
        // and the client-side invalidation is meant to be a rounding error inside it.
        skewRef.current?.({
          clockName: "ink",
          audioSegmentId: "",
          syncEpochUs: epochUs,
          leadMs: elapsedMs,
          budgetMs: LIMITS.session.bargeInMsTarget,
          withinBudget: false,
        });
      }
    }

    /* --- wiring ------------------------------------------------------------ */

    const unsubscribeQueues = useTutorSessionStore.subscribe(
      (state: TutorSessionState) => state.strokeQueue.length + state.cueQueue.length,
      () => wake(),
    );
    const unsubscribeBargeIn = useTutorSessionStore.subscribe(
      (state: TutorSessionState) => state.lastBargeInEpochUs,
      (epochUs) => onBargeIn(epochUs),
    );
    const unsubscribePause = useTutorSessionStore.subscribe(
      (state: TutorSessionState) => state.visualReleasePaused,
      (paused) => {
        if (!paused) wake();
      },
    );
    const unsubscribeClock = clock.subscribe(() => wake());

    wake();

    return () => {
      disposed = true;
      resolveDisposed?.();
      unsubscribeQueues();
      unsubscribeBargeIn();
      unsubscribePause();
      unsubscribeClock();
      if (frameRef.current !== null) {
        window.cancelAnimationFrame(frameRef.current);
        frameRef.current = null;
      }
      inFlightRef.current.clear();
      parser?.terminate();
    };
  }, [canvasApplierRef, characterControllerRef, clock, enabled]);

  return null;
}

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W1-T12): the two feeds this manager cannot open itself   */
/* -------------------------------------------------------------------------- */
/*
 * 1. THE ENVELOPE FEED — W1-T20's DataChannel router. On each envelope:
 *
 *      AUDIO_SYNC_TAG  -> audioSegmentClock.register(envelope)
 *      STROKE_BATCH    -> useTutorSessionStore.getState().enqueueStrokeBatch(envelope)
 *      CHARACTER_CUE   -> useTutorSessionStore.getState().enqueueCharacterCue(envelope)
 *      BARGE_IN        -> useTutorSessionStore.getState().registerBargeIn(envelope.syncEpochUs)
 *
 *    Note what is NOT here: nothing in that list draws anything. Every visual goes
 *    into a queue and waits for the audio, which is the entire join rule.
 *
 * 2. THE PLAYHEAD FEED — whatever actually makes sound. Today that is the remote
 *    LiveKit audio element; when the worker gains per-segment playback reporting it
 *    becomes that instead. Either way exactly one call matters:
 *
 *      audioSegmentClock.markPlaying(audioSegmentId)
 *
 *    Call it when the segment is AUDIBLE — not when its tag arrived, not when the
 *    track subscribed, not when `play()` resolved. Calling it early is how ink gets
 *    ahead of the voice, and that is the one failure a viewer reads as broken.
 *    `audioSegmentClock.reset()` on disconnect or session end.
 */
