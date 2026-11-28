"use client";

/**
 * The avatar's halo and mouth follow the tutor's real voice.
 *
 * The tutor's remote audio track is tapped with Web Audio — a
 * `MediaStreamAudioSourceNode` into an `AnalyserNode` — and the loudness of each
 * frame is written to the `--voice-level` custom property (0..1) on the avatar
 * element. `globals.css` turns that number into the glow. The same frame's
 * spectrum picks a mouth shape (`lib/ui/lipSync.ts`), handed to the character
 * controller, which draws it (`CharacterStage`).
 *
 * NOTHING IS PLAYED HERE. The analyser is a dead end: it is never connected to
 * the context's destination, so the `<audio>` element stays the only thing the
 * learner hears.
 *
 * ONE CONTEXT, UNLOCKED BY THE JOIN TAP. Every track is metered in the page's one
 * `AudioContext` (`voiceAudio`). The Join tap creates and resumes it inside the gesture,
 * the one moment every browser lets an audio context start; the voice track arrives
 * seconds later, after the microphone and the room. A context made then, outside any
 * gesture, starts suspended on Safari, on iOS and in embedded web views, and stays so
 * until the learner next taps. The shell resumes it again once the microphone is live
 * and whenever the voice starts playing, and the meter on every user gesture, so a
 * context the browser suspends later (a call on a phone, a lost audio focus) comes back.
 *
 * WHEN THE METER CANNOT HEAR. The meter tells the controller whether it hears the voice
 * (`setVoiceMeter`): its context is running and it has heard sound in it. Until it does,
 * and whenever the context stops running, the controller reads the mouth from the words
 * as each becomes audible (`CharacterController.speakWords`), so the mouth moves with the
 * voice on a browser that cannot measure it.
 *
 * NO REACT RENDER PER FRAME. The level goes straight to the element's style from
 * a `requestAnimationFrame` loop; React sees the track change and nothing else.
 *
 * REDUCED MOTION. With `prefers-reduced-motion: reduce` the halo is not written; the
 * stylesheet shows a steady soft glow instead. The mouth still follows the voice: it is
 * speech, not decoration, and a change of mouth cell is no movement across the screen.
 * Windows reports reduced motion whenever its animation effects are off.
 *
 * THE LEDGER. The meter is the one place the browser hears the voice, so it writes the
 * voice's half of the ink-against-voice ledger (`scripts/ink-sync-measure.py`):
 * `character.boot` once when it starts, `voice.onset` / `voice.offset` at the edges of
 * each stretch of voice, with `t` on `ledgerNow()`, `mouth.meter {live}` when whether it
 * hears the voice changes, and `mouth.blocked {reason: "context"}` while the AudioContext
 * is not running, the one state in which sound can play and the meter cannot hear it
 * (`"noWebAudio"` or `"analyser"` when it cannot meter at all). A stretch ends after
 * `LIMITS.character.returnToRestMs` of silence, the silence that returns the mouth to
 * rest: shorter than the voice's `sentenceGapMs`, so every sentence starts a stretch of
 * its own. Logging only.
 */
import { LIMITS } from "@tutor/contracts";
import { useEffect, type RefObject } from "react";

import {
  bandShares,
  createMouthSequencer,
  shapeForFrame,
  type MouthShape,
} from "@/lib/ui/lipSync";
import { ledgerNow, tutorLog } from "@/lib/ui/log";

/** The custom property `globals.css` reads on `.lesson-avatar`. */
export const VOICE_LEVEL_PROPERTY = "--voice-level";

/** Share of the gap closed per frame while the voice is rising: a quick swell. */
export const VOICE_ATTACK = 0.45;
/** Share of the gap closed per frame while the voice is falling: a gentle relax. */
export const VOICE_RELEASE = 0.07;

/** RMS below this is room tone, not speech, and reads as silence. */
const RMS_FLOOR = 0.012;
/** RMS at or above this is a full-strength voice. */
const RMS_CEILING = 0.22;
/** A level this small is written as zero, so the halo comes fully to rest. */
const LEVEL_EPSILON = 0.004;
/** Samples per reading: about a hundredth of a second at 48 kHz. */
const ANALYSER_FFT_SIZE = 512;

const BYTE_MAX = 255;
/** Unsigned byte samples are centred on the middle of their range. */
const BYTE_MIDPOINT = (BYTE_MAX + 1) / 2;

const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";
const RESUME_GESTURES = ["pointerdown", "keydown", "touchend"] as const;

/** The context state in which the analyser hears the track. */
const RUNNING = "running";
/** A context in this state never runs again; a new one is made. */
const CLOSED = "closed";

function clamp01(value: number): number {
  if (!Number.isFinite(value) || value <= 0) {
    return 0;
  }
  return value >= 1 ? 1 : value;
}

/**
 * Root mean square of one frame of time-domain samples, as 0..1.
 *
 * `Float32Array` samples are already -1..1. `Uint8Array` samples are the
 * analyser's byte form, 0..255 centred on the midpoint.
 */
export function rms(samples: Uint8Array | Float32Array): number {
  const count = samples.length;
  if (count === 0) {
    return 0;
  }
  const bytes = samples instanceof Uint8Array;
  let sum = 0;
  for (let index = 0; index < count; index += 1) {
    const raw = samples[index] ?? 0;
    const value = bytes ? (raw - BYTE_MIDPOINT) / BYTE_MIDPOINT : raw;
    sum += value * value;
  }
  return clamp01(Math.sqrt(sum / count));
}

/**
 * One smoothing step. `attack` is the share of the gap closed when the target is
 * above the previous value, `release` when it is below; both are 0..1.
 */
export function smooth(previous: number, target: number, attack: number, release: number): number {
  const rate = clamp01(target > previous ? attack : release);
  return clamp01(previous + (target - previous) * rate);
}

/**
 * Loudness as the halo shows it: silence below the floor, full at the ceiling,
 * and a square-root curve between so a quiet voice still visibly moves it.
 */
export function voiceLevelFromRms(value: number): number {
  const span = clamp01((value - RMS_FLOOR) / (RMS_CEILING - RMS_FLOOR));
  return Math.sqrt(span);
}

/** The slice of `AnalyserNode` the meter uses. The spectrum is only needed for the mouth. */
export interface VoiceAnalyser {
  fftSize: number;
  smoothingTimeConstant: number;
  getFloatTimeDomainData(samples: Float32Array<ArrayBuffer>): void;
  readonly frequencyBinCount?: number;
  getByteFrequencyData?(spectrum: Uint8Array<ArrayBuffer>): void;
  disconnect?(): void;
}

/** Where the mouth shape goes: the character controller. */
export interface MouthSink {
  setMouth(shape: MouthShape): void;
  /**
   * Whether the meter hears the voice: its context is running and it has heard sound
   * in it. While it does not, the controller reads the mouth from the words.
   */
  setVoiceMeter?(live: boolean): void;
}

/** One edge of the voice: `t` is the meter's clock (`VoiceLevelEnvironment.now`). */
export interface VoiceEdge {
  readonly kind: "onset" | "offset";
  readonly t: number;
}

/**
 * Finds the edges of the voice in the meter's per-frame loudness. A stretch of voice
 * begins on the first frame above zero after at least `silenceMs` of silence (or at the
 * start), and ends once the meter has been at zero for `silenceMs`; the offset carries
 * the time the voice actually fell, not the time the silence was confirmed. Gaps shorter
 * than `silenceMs` are the pauses between words and raise no edge.
 */
export function createVoiceEdgeDetector(silenceMs: number = LIMITS.character.returnToRestMs): {
  next(level: number, nowMs: number): VoiceEdge | null;
} {
  let voiced = false;
  let lastVoicedAtMs: number | null = null;
  return {
    next(level, nowMs) {
      if (level > 0) {
        lastVoicedAtMs = nowMs;
        if (voiced) {
          return null;
        }
        voiced = true;
        return { kind: "onset", t: nowMs };
      }
      if (voiced && lastVoicedAtMs !== null && nowMs - lastVoicedAtMs >= silenceMs) {
        voiced = false;
        return { kind: "offset", t: lastVoicedAtMs };
      }
      return null;
    },
  };
}

/** The slice of `AudioContext` the meter uses. */
export interface VoiceAudioContext {
  readonly state: string;
  /** Needed to turn spectrum bins into hertz; without it the mouth is read from the words. */
  readonly sampleRate?: number;
  createMediaStreamSource(stream: MediaStream): { connect(node: never): unknown; disconnect(): void };
  createAnalyser(): VoiceAnalyser;
  resume(): Promise<void>;
  close(): Promise<void>;
}

/**
 * The page's one audio context for hearing the tutor's voice, made on first use.
 *
 * `resume` inside the Join tap is the unlock: a context made and resumed in a user
 * gesture runs on every browser. Outside a gesture it is a retry the browser may refuse.
 * The meter never closes the context; the session does when it ends (`close`).
 */
export class VoiceAudio {
  private current: VoiceAudioContext | null = null;

  constructor(private readonly create: () => VoiceAudioContext | null) {}

  /** The context, made now if there is none (or the last was closed). Null without Web Audio. */
  context(): VoiceAudioContext | null {
    if (this.current === null || this.current.state === CLOSED) {
      try {
        this.current = this.create();
      } catch {
        this.current = null;
      }
    }
    return this.current;
  }

  /** Ask the context to run; a no-op when it already does. Makes it if there is none. */
  resume(): void {
    const context = this.context();
    if (context !== null && context.state !== RUNNING && context.state !== CLOSED) {
      void context.resume().catch(() => {});
    }
  }

  /** The session is over: the context is let go, and the next session makes its own. */
  close(): void {
    const context = this.current;
    this.current = null;
    if (context !== null && context.state !== CLOSED) {
      void context.close().catch(() => {});
    }
  }
}

function browserAudioContext(): VoiceAudioContext | null {
  if (typeof window === "undefined") {
    return null;
  }
  const Context =
    window.AudioContext ??
    (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  return Context === undefined ? null : (new Context() as unknown as VoiceAudioContext);
}

/** The page's voice context. `SessionShell` resumes it in the Join tap and closes it at the end. */
export const voiceAudio = new VoiceAudio(browserAudioContext);

/** Everything the meter takes from the browser, so a test can hand it fakes. */
export interface VoiceLevelEnvironment {
  /** The page's voice context (`voiceAudio`), or null without Web Audio. The meter never closes it. */
  audioContext(): VoiceAudioContext | null;
  createStream(track: MediaStreamTrack): MediaStream;
  requestFrame(callback: () => void): number;
  cancelFrame(handle: number): void;
  /** A monotonic clock in milliseconds, for the mouth's hold times and the voice's edges. */
  now(): number;
  prefersReducedMotion(): boolean;
  /** Calls `resume` on each user gesture until the returned function is called. */
  onUserGesture(resume: () => void): () => void;
}

/** What the meter writes to: an element's inline style. */
export interface VoiceLevelTarget {
  readonly style: {
    setProperty(name: string, value: string): void;
    removeProperty(name: string): unknown;
  };
}

function browserEnvironment(): VoiceLevelEnvironment | null {
  if (typeof window === "undefined" || typeof window.requestAnimationFrame !== "function") {
    return null;
  }
  return {
    audioContext: () => voiceAudio.context(),
    createStream: (track) => new MediaStream([track]),
    requestFrame: (callback) => window.requestAnimationFrame(callback),
    cancelFrame: (handle) => window.cancelAnimationFrame(handle),
    now: () => performance.now(),
    prefersReducedMotion: () =>
      typeof window.matchMedia === "function" && window.matchMedia(REDUCED_MOTION_QUERY).matches,
    onUserGesture(resume) {
      for (const gesture of RESUME_GESTURES) {
        window.addEventListener(gesture, resume, { passive: true });
      }
      return () => {
        for (const gesture of RESUME_GESTURES) {
          window.removeEventListener(gesture, resume);
        }
      };
    },
  };
}

const NOTHING_TO_STOP = (): void => {};

/**
 * Start metering `track` onto `target`, and the mouth onto `mouth` when given.
 * Returns the function that stops it.
 *
 * Inert — no audio context, no frame loop, nothing written — when there is no track,
 * no target, or no browser, and when the learner asked for reduced motion and there is
 * no mouth to drive. Without Web Audio, or when the analyser cannot be made, nothing is
 * metered and the controller keeps reading the mouth from the words. The mouth is read
 * through `mouth()` on every frame so the controller can mount after the track arrives.
 */
export function startVoiceLevel(
  track: MediaStreamTrack | null,
  target: VoiceLevelTarget | null,
  environment: VoiceLevelEnvironment | null = browserEnvironment(),
  mouth: (() => MouthSink | null) | null = null,
): () => void {
  if (track === null || target === null || environment === null) {
    return NOTHING_TO_STOP;
  }
  const reducedMotion = environment.prefersReducedMotion();
  if (reducedMotion && mouth === null) {
    // No halo to write and no mouth to drive: the learner's choice leaves nothing to do.
    tutorLog.info("character.boot", { reducedMotion: true, contextState: null });
    return NOTHING_TO_STOP;
  }

  let context: VoiceAudioContext | null = null;
  let source: { disconnect(): void } | null = null;
  let analyser: VoiceAnalyser;
  try {
    context = environment.audioContext();
    if (context === null) {
      tutorLog.warn("mouth.blocked", { reason: "noWebAudio" });
      return NOTHING_TO_STOP;
    }
    analyser = context.createAnalyser();
    analyser.fftSize = ANALYSER_FFT_SIZE;
    // The smoothing that matters is `smooth` below; the analyser's own applies
    // to frequency data only and is switched off so nothing is smoothed twice.
    analyser.smoothingTimeConstant = 0;
    const node = context.createMediaStreamSource(environment.createStream(track));
    // Source -> analyser and no further. Never to `destination`.
    node.connect(analyser as never);
    source = node;
  } catch (error) {
    // The context is the page's, not this track's: it stays open for the next track.
    tutorLog.warn("mouth.blocked", {
      reason: "analyser",
      message: error instanceof Error ? error.message : String(error),
    });
    return NOTHING_TO_STOP;
  }

  const audio = context;
  const samples = new Float32Array(analyser.fftSize);
  // The spectrum is read only when the analyser and the context can give one in hertz.
  const spectrum =
    mouth !== null &&
    typeof analyser.getByteFrequencyData === "function" &&
    typeof audio.sampleRate === "number" &&
    audio.sampleRate > 0
      ? new Uint8Array(analyser.frequencyBinCount ?? analyser.fftSize / 2)
      : null;
  const binHz = spectrum === null ? 0 : (audio.sampleRate as number) / analyser.fftSize;
  const sequencer = createMouthSequencer();
  const edges = createVoiceEdgeDetector();
  let shownShape: MouthShape | null = null;
  let level = 0;
  let written = "";
  let frame = 0;
  let stopped = false;
  /** Logged once per stretch of a context that is not running, not once per frame. */
  let contextBlockedLogged = false;
  /** Sound has reached the analyser while the context ran: this browser can meter the voice. */
  let heard = false;
  /** What the controller was last told, and which controller: a remount is told again. */
  let toldSink: MouthSink | null = null;
  let toldLive: boolean | null = null;
  let loggedLive: boolean | null = null;

  tutorLog.info("character.boot", {
    reducedMotion,
    contextState: audio.state,
    voiceSilenceMs: LIMITS.character.returnToRestMs,
  });

  const resume = (): void => {
    if (!stopped && audio.state !== RUNNING && audio.state !== CLOSED) {
      void audio.resume().catch(() => {});
    }
  };
  resume();
  const stopListening = environment.onUserGesture(resume);

  const tell = (sink: MouthSink, live: boolean): void => {
    if (sink === toldSink && live === toldLive) {
      return;
    }
    toldSink = sink;
    toldLive = live;
    sink.setVoiceMeter?.(live);
    if (live !== loggedLive) {
      loggedLive = live;
      tutorLog.info("mouth.meter", { live, contextState: audio.state });
    }
  };

  const tick = (): void => {
    if (stopped) {
      return;
    }
    const running = audio.state === RUNNING;
    if (!running) {
      // The analyser reads silence from a context that is not running, whatever the
      // speaker is doing: voice edges logged meanwhile are not the voice's.
      if (!contextBlockedLogged) {
        contextBlockedLogged = true;
        tutorLog.warn("mouth.blocked", { reason: "context", contextState: audio.state });
      }
    } else {
      contextBlockedLogged = false;
    }
    analyser.getFloatTimeDomainData(samples);
    const loudness = running ? voiceLevelFromRms(rms(samples)) : 0;
    if (loudness > 0) {
      heard = true;
    }
    const nowMs = environment.now();
    const edge = edges.next(loudness, nowMs);
    if (edge !== null) {
      // An offset is in the past (the voice fell `silenceMs` ago): moved onto the ledger's clock.
      tutorLog.info(`voice.${edge.kind}`, { t: ledgerNow() - Math.round(nowMs - edge.t) });
    }
    if (!reducedMotion) {
      level = smooth(level, loudness, VOICE_ATTACK, VOICE_RELEASE);
      const next = level < LEVEL_EPSILON ? "0" : level.toFixed(3);
      if (next !== written) {
        written = next;
        target.style.setProperty(VOICE_LEVEL_PROPERTY, next);
      }
    }
    const sink = mouth?.() ?? null;
    if (sink !== null) {
      // Told before the shape, so a controller reading the words hands the mouth back first.
      tell(sink, spectrum !== null && running && heard);
      if (spectrum !== null) {
        analyser.getByteFrequencyData?.(spectrum);
        // The unsmoothed loudness: the mouth moves with the sound, not the halo's relax.
        const shape = sequencer.next(
          shapeForFrame({ level: loudness, ...bandShares(spectrum, binHz) }),
          environment.now(),
        );
        if (shape !== shownShape) {
          shownShape = shape;
          sink.setMouth(shape);
        }
      }
    }
    frame = environment.requestFrame(tick);
  };
  frame = environment.requestFrame(tick);

  return () => {
    if (stopped) {
      return;
    }
    stopped = true;
    environment.cancelFrame(frame);
    stopListening();
    // This meter no longer hears anything: until another does, the mouth reads the words.
    toldSink?.setVoiceMeter?.(false);
    try {
      source?.disconnect();
      analyser.disconnect?.();
    } catch {
      // Already disconnected with the context.
    }
    if (!reducedMotion) {
      target.style.removeProperty(VOICE_LEVEL_PROPERTY);
    }
  };
}

/**
 * Drive `--voice-level` on `targetRef`'s element, and the mouth on `mouthRef`'s
 * controller, from the tutor's audio track. Pass `null` while there is no track;
 * the property is then absent and the stylesheet's default of zero applies.
 */
export function useVoiceLevel(
  track: MediaStreamTrack | null,
  targetRef: RefObject<HTMLElement | null>,
  mouthRef: RefObject<MouthSink | null> | null = null,
): void {
  useEffect(
    () =>
      startVoiceLevel(
        track,
        targetRef.current,
        browserEnvironment(),
        mouthRef === null ? null : () => mouthRef.current,
      ),
    [track, targetRef, mouthRef],
  );
}
