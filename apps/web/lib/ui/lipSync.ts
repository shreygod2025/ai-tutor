/**
 * The tutor's mouth, chosen from the voice.
 *
 * The session voice (Rumik) returns audio without word or phoneme timings, so there is
 * no viseme track to play; `CHARACTER_CUE` carries no `visemes`. The mouth is driven
 * instead from the audio the learner actually hears: each frame of the tutor's track
 * is reduced to a few features (loudness, how much of the energy is low, mid or high),
 * a mouth shape is picked from them, and a small sequencer applies the timing rules in
 * `LIMITS.character` so the result reads as speech rather than flicker.
 *
 * This file is pure: no DOM, no Web Audio. `useVoiceLevel.ts` feeds it from the
 * analyser it already taps the track with, and `CharacterStage` draws the result.
 *
 * It cannot lead the voice. Every shape comes from sound that has already reached the
 * speaker, which keeps the three-clock rule by construction; it trails by one frame.
 *
 * Where the browser cannot measure the voice (no Web Audio, an audio context the browser
 * keeps suspended, an analyser that hears nothing), the mouth is read from the words
 * instead: each caption adds the words that have just become audible, and each word is
 * shaped from its letters (`shapesForWord`) and played as a short timed track.
 */
import { LIMITS } from "@tutor/contracts";

import sheet from "@/lib/character/mouthSheet.json";

/** The mouth cells on the sheet, in strip order. Ids are the sheet's own. */
export const MOUTH_SHAPES = sheet.shapes as readonly MouthShape[];
export type MouthShape =
  | "AEI"
  | "BMP"
  | "CDNSTXYZ"
  | "CHJSH"
  | "EE"
  | "FV"
  | "GK"
  | "L"
  | "O"
  | "TH"
  | "U"
  | "WQ";

/** Lips closed: silence, and /m/ /b/ /p/. */
export const REST_SHAPE: MouthShape = sheet.rest as MouthShape;

/**
 * Viseme ids a `CHARACTER_CUE` or a profile's `visemeMap` may name, to the sheet's
 * shapes. The fifteen ids of the artwork brief (`docs/reference/character-artwork.md`)
 * are here, the sheet's own twelve, and the spellings common viseme sources use.
 */
const VISEME_ALIASES: Readonly<Record<string, MouthShape>> = Object.freeze({
  rest: "BMP",
  sil: "BMP",
  silence: "BMP",
  X: "BMP",
  A: "AEI",
  E: "AEI",
  AEI: "AEI",
  I: "EE",
  EE: "EE",
  O: "O",
  U: "U",
  MBP: "BMP",
  BMP: "BMP",
  FV: "FV",
  L: "L",
  WQ: "WQ",
  R: "WQ",
  TDN: "CDNSTXYZ",
  SZ: "CDNSTXYZ",
  CDNSTXYZ: "CDNSTXYZ",
  CH: "CHJSH",
  CHJSH: "CHJSH",
  TH: "TH",
  GK: "GK",
});

/** The sheet shape for a viseme id, through the profile's map first; null if unknown. */
export function mouthShapeForViseme(
  visemeId: string | undefined,
  visemeMap: Readonly<Record<string, string>> | null = null,
): MouthShape | null {
  if (visemeId === undefined) {
    return null;
  }
  const mapped = visemeMap?.[visemeId] ?? visemeId;
  return VISEME_ALIASES[mapped] ?? VISEME_ALIASES[mapped.toUpperCase()] ?? null;
}

/* -------------------------------------------------------------------------- */
/* Features -> shape                                                          */
/* -------------------------------------------------------------------------- */

/** One frame of the voice, reduced to what a mouth can show. */
export interface VoiceFrame {
  /** Loudness as the halo sees it, 0..1 (`voiceLevelFromRms`). Zero is silence. */
  readonly level: number;
  /** Share of the spectral energy below `LOW_HZ`: a round, dark vowel. 0..1. */
  readonly low: number;
  /** Share between `LOW_HZ` and `HIGH_HZ`: an open or spread vowel. 0..1. */
  readonly mid: number;
  /** Share above `HIGH_HZ`: teeth and breath, the fricatives. 0..1. */
  readonly high: number;
}

/** Band edges in hertz. Below the first is the dark vowel body, above the second is hiss. */
export const LOW_HZ = 450;
export const HIGH_HZ = 2500;
/** Bins above this carry little speech and would only dilute the high share. */
export const CEILING_HZ = 8000;

/** Shares of energy that make a shape. Chosen by ear against the sheet, not measured. */
const HISS_SHARE = 0.5;
const SOFT_HISS_SHARE = 0.36;
const ROUND_SHARE = 0.42;
const OPEN_LEVEL = 0.55;
const HALF_OPEN_LEVEL = 0.3;
const QUIET_HISS_LEVEL = 0.35;

/**
 * Band shares from an analyser's byte spectrum. `binHz` is the width of one bin,
 * `sampleRate / fftSize`. Bins above `CEILING_HZ` are ignored.
 */
export function bandShares(
  spectrum: Uint8Array,
  binHz: number,
): Pick<VoiceFrame, "low" | "mid" | "high"> {
  let low = 0;
  let mid = 0;
  let high = 0;
  const last = Math.min(spectrum.length, Math.ceil(CEILING_HZ / binHz));
  for (let bin = 1; bin < last; bin += 1) {
    const magnitude = spectrum[bin] ?? 0;
    const energy = magnitude * magnitude;
    const hz = bin * binHz;
    if (hz < LOW_HZ) {
      low += energy;
    } else if (hz < HIGH_HZ) {
      mid += energy;
    } else {
      high += energy;
    }
  }
  const total = low + mid + high;
  if (total <= 0) {
    return { low: 0, mid: 0, high: 0 };
  }
  return { low: low / total, mid: mid / total, high: high / total };
}

/**
 * The shape a frame of voice asks for, or null for silence.
 *
 * Loudness opens the mouth; low-frequency weight rounds it; high-frequency weight
 * shows teeth. Eleven of the twelve cells are reachable from sound. `TH` is not:
 * the tongue between the teeth has no sound signature of its own, so it is used only
 * by a timed viseme track.
 */
export function shapeForFrame(frame: VoiceFrame): MouthShape | null {
  if (frame.level <= 0) {
    return null;
  }
  if (frame.high >= HISS_SHARE) {
    return frame.level < QUIET_HISS_LEVEL ? "FV" : "CDNSTXYZ";
  }
  const round = frame.low >= ROUND_SHARE;
  if (frame.level >= OPEN_LEVEL) {
    return round ? "O" : "AEI";
  }
  if (frame.level >= HALF_OPEN_LEVEL) {
    if (frame.high >= SOFT_HISS_SHARE) {
      return "CHJSH";
    }
    return round ? "WQ" : "EE";
  }
  if (round) {
    return "U";
  }
  return frame.high >= SOFT_HISS_SHARE ? "L" : "GK";
}

/* -------------------------------------------------------------------------- */
/* Timing                                                                     */
/* -------------------------------------------------------------------------- */

/**
 * A shape held past `LIMITS.character.maxVisemeMs` while the voice goes on moves to
 * this one, so a long vowel does not freeze the face. Each pair reads as the same
 * sound with the jaw a little more or less open.
 */
const RELIEF: Readonly<Record<MouthShape, MouthShape>> = Object.freeze({
  AEI: "EE",
  EE: "AEI",
  O: "WQ",
  WQ: "O",
  U: "WQ",
  GK: "EE",
  L: "GK",
  CDNSTXYZ: "CHJSH",
  CHJSH: "CDNSTXYZ",
  FV: "CDNSTXYZ",
  TH: "L",
  BMP: "BMP",
});

/** A new shape must be asked for on this many consecutive frames before it shows. */
const CONFIRM_FRAMES = 2;

export interface MouthSequencer {
  /**
   * Feed one frame. `candidate` is `shapeForFrame`'s answer, `nowMs` any monotonic
   * clock. Returns the shape to show now; the same object identity means no change.
   */
  next(candidate: MouthShape | null, nowMs: number): MouthShape;
  /** Forget everything and rest, e.g. on a barge-in. */
  reset(): void;
}

/**
 * Applies `LIMITS.character` to a stream of candidates:
 *   - a shape shows for at least `minVisemeMs` before another may replace it;
 *   - a shape shown for `maxVisemeMs` while the voice continues yields to its relief;
 *   - silence returns the mouth to rest after `returnToRestMs`, not at once, so the
 *     gaps between words do not flap the lips;
 *   - a candidate is confirmed over `CONFIRM_FRAMES` frames, so one odd frame of
 *     spectrum does not flash a shape.
 */
export function createMouthSequencer(
  timings: Pick<typeof LIMITS.character, "minVisemeMs" | "maxVisemeMs" | "returnToRestMs"> = LIMITS.character,
): MouthSequencer {
  let shown: MouthShape = REST_SHAPE;
  let shownSinceMs = Number.NEGATIVE_INFINITY;
  let silentSinceMs: number | null = null;
  let pending: MouthShape | null = null;
  let pendingFrames = 0;

  function show(shape: MouthShape, nowMs: number): MouthShape {
    if (shape !== shown) {
      shown = shape;
      shownSinceMs = nowMs;
    }
    pending = null;
    pendingFrames = 0;
    return shown;
  }

  return {
    next(candidate, nowMs) {
      if (candidate === null) {
        pending = null;
        pendingFrames = 0;
        silentSinceMs ??= nowMs;
        if (shown !== REST_SHAPE && nowMs - silentSinceMs >= timings.returnToRestMs) {
          return show(REST_SHAPE, nowMs);
        }
        return shown;
      }
      silentSinceMs = null;
      const heldMs = nowMs - shownSinceMs;
      if (candidate === shown) {
        pending = null;
        pendingFrames = 0;
        if (heldMs >= timings.maxVisemeMs) {
          return show(RELIEF[shown], nowMs);
        }
        return shown;
      }
      if (candidate === pending) {
        pendingFrames += 1;
      } else {
        pending = candidate;
        pendingFrames = 1;
      }
      if (pendingFrames >= CONFIRM_FRAMES && heldMs >= timings.minVisemeMs) {
        return show(candidate, nowMs);
      }
      return shown;
    },
    reset() {
      shown = REST_SHAPE;
      shownSinceMs = Number.NEGATIVE_INFINITY;
      silentSinceMs = null;
      pending = null;
      pendingFrames = 0;
    },
  };
}

/* -------------------------------------------------------------------------- */
/* A timed viseme track, should a cue ever carry one                          */
/* -------------------------------------------------------------------------- */

/** One step of a timed track: show `shape` from `atMs` after the track starts. */
export interface MouthKeyframe {
  readonly atMs: number;
  readonly shape: MouthShape;
}

/**
 * The keyframes of a `CHARACTER_CUE` viseme track, relative to its first viseme.
 *
 * Each viseme's hold is clamped to `maxVisemeMs`; a longer one rests after that
 * (the brief's "clamp, never exceed"). Visemes shorter than `minVisemeMs` are
 * dropped: they would read as a twitch. Unknown ids rest. The track ends at rest.
 */
export function mouthKeyframes(
  visemes: readonly { visemeId?: string; startUs: string; endUs: string }[],
  visemeMap: Readonly<Record<string, string>> | null = null,
  timings: Pick<typeof LIMITS.character, "minVisemeMs" | "maxVisemeMs"> = LIMITS.character,
): MouthKeyframe[] {
  const first = visemes[0];
  if (first === undefined) {
    return [];
  }
  const origin = BigInt(first.startUs);
  const toMs = (us: string): number => Number((BigInt(us) - origin) / BigInt(1000));
  const frames: MouthKeyframe[] = [];
  let endMs = 0;
  for (const viseme of visemes) {
    const startMs = toMs(viseme.startUs);
    const holdMs = toMs(viseme.endUs) - startMs;
    if (holdMs < timings.minVisemeMs) {
      continue;
    }
    const shape = mouthShapeForViseme(viseme.visemeId, visemeMap) ?? REST_SHAPE;
    frames.push({ atMs: startMs, shape });
    const shownMs = Math.min(holdMs, timings.maxVisemeMs);
    if (shownMs < holdMs) {
      frames.push({ atMs: startMs + shownMs, shape: REST_SHAPE });
    }
    endMs = Math.max(endMs, startMs + holdMs);
  }
  if (frames.length > 0 && frames[frames.length - 1]?.shape !== REST_SHAPE) {
    frames.push({ atMs: endMs, shape: REST_SHAPE });
  }
  return frames;
}

/** The shape a track shows at `elapsedMs`, or null once it has finished. */
export function shapeAt(frames: readonly MouthKeyframe[], elapsedMs: number): MouthShape | null {
  const last = frames[frames.length - 1];
  if (last === undefined || elapsedMs >= last.atMs) {
    return null;
  }
  let shape: MouthShape = REST_SHAPE;
  for (const frame of frames) {
    if (frame.atMs > elapsedMs) {
      break;
    }
    shape = frame.shape;
  }
  return shape;
}

/* -------------------------------------------------------------------------- */
/* The mouth read from the words, when the voice cannot be measured            */
/* -------------------------------------------------------------------------- */

/**
 * Letter groups to the shape a mouth makes saying them, two-letter groups first. Spelling
 * is not speech, so this is the look of a word, not its phonemes: the mouth opens on
 * vowels, closes on m, b and p, shows teeth on s, t and f, and rounds on o, u and w. An
 * `h` makes no shape of its own.
 */
const LETTER_GROUP_SHAPES: ReadonlyArray<readonly [string, MouthShape]> = [
  ["th", "TH"],
  ["ch", "CHJSH"],
  ["sh", "CHJSH"],
  ["ph", "FV"],
  ["wh", "WQ"],
  ["qu", "WQ"],
  ["oo", "U"],
  ["ee", "EE"],
  ["ea", "EE"],
  ["ou", "O"],
  ["ow", "O"],
  ["a", "AEI"],
  ["e", "AEI"],
  ["i", "AEI"],
  ["o", "O"],
  ["u", "U"],
  ["m", "BMP"],
  ["b", "BMP"],
  ["p", "BMP"],
  ["f", "FV"],
  ["v", "FV"],
  ["l", "L"],
  ["w", "WQ"],
  ["r", "WQ"],
  ["g", "GK"],
  ["k", "GK"],
  ["q", "GK"],
  ["j", "CHJSH"],
  ["c", "CDNSTXYZ"],
  ["d", "CDNSTXYZ"],
  ["n", "CDNSTXYZ"],
  ["s", "CDNSTXYZ"],
  ["t", "CDNSTXYZ"],
  ["x", "CDNSTXYZ"],
  ["z", "CDNSTXYZ"],
];

/** Digits are said as words, so they are shaped as the words. */
const DIGIT_WORDS: Readonly<Record<string, string>> = Object.freeze({
  "0": "zero",
  "1": "one",
  "2": "two",
  "3": "three",
  "4": "four",
  "5": "five",
  "6": "six",
  "7": "seven",
  "8": "eight",
  "9": "nine",
});

const LETTER = /\p{L}|\p{M}/u;

/**
 * The shapes a mouth makes saying `word`, in order, with no shape repeated back to back.
 * A `y` that starts the word is a consonant (`CDNSTXYZ`), any other is a vowel (`EE`).
 * A letter of another script opens and closes the mouth in turn, so a word in Devanagari
 * still moves it. Punctuation makes no shape.
 */
export function shapesForWord(word: string): MouthShape[] {
  const text = word
    .toLowerCase()
    .replace(/\d/g, (digit) => DIGIT_WORDS[digit] ?? "");
  const shapes: MouthShape[] = [];
  let index = 0;
  let other = 0;
  const push = (shape: MouthShape): void => {
    if (shapes[shapes.length - 1] !== shape) {
      shapes.push(shape);
    }
  };
  while (index < text.length) {
    const rest = text.slice(index);
    if (rest.startsWith("y")) {
      push(index === 0 ? "CDNSTXYZ" : "EE");
      index += 1;
      continue;
    }
    const group = LETTER_GROUP_SHAPES.find(([letters]) => rest.startsWith(letters));
    if (group !== undefined) {
      push(group[1]);
      index += group[0].length;
      continue;
    }
    const char = String.fromCodePoint(rest.codePointAt(0) ?? 0);
    if (char !== "h" && LETTER.test(char) && !/[a-z]/.test(char)) {
      push(other % 2 === 0 ? "AEI" : "CDNSTXYZ");
      other += 1;
    }
    index += char.length;
  }
  return shapes;
}

/**
 * A timed track for words the learner has just started to hear: each word's shapes in
 * turn, each held `holdMs` (`LIMITS.character.wordVisemeMs`), then rest. Empty when the
 * words make no shape.
 */
export function wordKeyframes(
  words: readonly string[],
  holdMs: number = LIMITS.character.wordVisemeMs,
): MouthKeyframe[] {
  const frames: MouthKeyframe[] = [];
  let atMs = 0;
  for (const word of words) {
    for (const shape of shapesForWord(word)) {
      frames.push({ atMs, shape });
      atMs += holdMs;
    }
  }
  if (frames.length > 0) {
    frames.push({ atMs, shape: REST_SHAPE });
  }
  return frames;
}

/**
 * The words a caption adds to the one before it in the same utterance: the words after
 * the ones the two share at the start. A caption grows by a word as each becomes audible
 * (the worker releases them with the voice's playout), so these are the words the learner
 * is hearing now.
 */
export function newCaptionWords(previous: string, next: string): string[] {
  const before = previous.split(/\s+/).filter((word) => word !== "");
  const after = next.split(/\s+/).filter((word) => word !== "");
  let shared = 0;
  while (shared < before.length && shared < after.length && before[shared] === after[shared]) {
    shared += 1;
  }
  return after.slice(shared);
}
