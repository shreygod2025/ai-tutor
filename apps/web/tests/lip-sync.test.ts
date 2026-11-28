/**
 * The mouth chosen from the voice (`lib/ui/lipSync.ts`), and the meter feeding it.
 *
 * Real audio is not tested here. What is: that the band shares and the shape rule
 * behave as described, that the sequencer applies `LIMITS.character` (minimum hold,
 * relief after the maximum, the return to rest after silence), that a timed track
 * is clamped the same way, and that `startVoiceLevel` hands the controller a shape
 * from the spectrum, only when it has one. And the mouth read from the words where the
 * voice cannot be measured: each word's shapes, their timing, and the words a caption adds.
 */
import { describe, expect, it, vi } from "vitest";

import { LIMITS } from "@tutor/contracts";

import {
  HIGH_HZ,
  LOW_HZ,
  MOUTH_SHAPES,
  REST_SHAPE,
  bandShares,
  createMouthSequencer,
  mouthKeyframes,
  mouthShapeForViseme,
  newCaptionWords,
  shapeAt,
  shapeForFrame,
  shapesForWord,
  wordKeyframes,
  type MouthShape,
} from "@/lib/ui/lipSync";
import { startVoiceLevel, type VoiceLevelEnvironment } from "@/lib/ui/useVoiceLevel";

const TRACK = { kind: "audio" } as unknown as MediaStreamTrack;
const SAMPLE_RATE = 48_000;
const FFT = 512;
const BIN_HZ = SAMPLE_RATE / FFT;

/** A byte spectrum with energy in one band only. */
function spectrumIn(band: "low" | "mid" | "high"): Uint8Array {
  const bins = new Uint8Array(FFT / 2);
  for (let bin = 1; bin < bins.length; bin += 1) {
    const hz = bin * BIN_HZ;
    const inBand =
      band === "low" ? hz < LOW_HZ : band === "mid" ? hz >= LOW_HZ && hz < HIGH_HZ : hz >= HIGH_HZ && hz < 8000;
    bins[bin] = inBand ? 200 : 0;
  }
  return bins;
}

describe("bandShares", () => {
  it("is all zero for silence", () => {
    expect(bandShares(new Uint8Array(FFT / 2), BIN_HZ)).toEqual({ low: 0, mid: 0, high: 0 });
  });

  it("puts energy in the band its frequency belongs to, and the shares sum to one", () => {
    for (const band of ["low", "mid", "high"] as const) {
      const shares = bandShares(spectrumIn(band), BIN_HZ);
      expect(shares[band]).toBeCloseTo(1, 5);
      expect(shares.low + shares.mid + shares.high).toBeCloseTo(1, 5);
    }
  });
});

describe("shapeForFrame", () => {
  it("asks for nothing in silence", () => {
    expect(shapeForFrame({ level: 0, low: 0, mid: 0, high: 0 })).toBeNull();
  });

  it("opens wide when loud and spread, rounds when loud and dark", () => {
    expect(shapeForFrame({ level: 0.9, low: 0.2, mid: 0.7, high: 0.1 })).toBe("AEI");
    expect(shapeForFrame({ level: 0.9, low: 0.7, mid: 0.2, high: 0.1 })).toBe("O");
  });

  it("shows teeth on hiss, lip under teeth when the hiss is quiet", () => {
    expect(shapeForFrame({ level: 0.8, low: 0.1, mid: 0.2, high: 0.7 })).toBe("CDNSTXYZ");
    expect(shapeForFrame({ level: 0.1, low: 0.1, mid: 0.2, high: 0.7 })).toBe("FV");
  });

  it("closes toward a small round mouth as a dark voice gets quiet", () => {
    expect(shapeForFrame({ level: 0.4, low: 0.6, mid: 0.3, high: 0.1 })).toBe("WQ");
    expect(shapeForFrame({ level: 0.1, low: 0.6, mid: 0.3, high: 0.1 })).toBe("U");
  });

  it("only ever answers with a cell on the sheet", () => {
    for (let level = 0.05; level <= 1; level += 0.1) {
      for (let low = 0; low <= 1; low += 0.2) {
        for (let high = 0; low + high <= 1; high += 0.2) {
          const shape = shapeForFrame({ level, low, mid: 1 - low - high, high });
          expect(shape === null || MOUTH_SHAPES.includes(shape)).toBe(true);
        }
      }
    }
  });
});

describe("createMouthSequencer", () => {
  const { minVisemeMs, maxVisemeMs, returnToRestMs } = LIMITS.character;

  it("confirms a shape over two frames and then holds it for the minimum", () => {
    const sequencer = createMouthSequencer();
    expect(sequencer.next("AEI", 0)).toBe(REST_SHAPE);
    expect(sequencer.next("AEI", 16)).toBe("AEI");
    // A new shape asked for at once is held off until the minimum hold has passed.
    expect(sequencer.next("O", 32)).toBe("AEI");
    expect(sequencer.next("O", 48)).toBe("AEI");
    expect(sequencer.next("O", 16 + minVisemeMs)).toBe("O");
  });

  it("ignores one odd frame", () => {
    const sequencer = createMouthSequencer();
    sequencer.next("AEI", 0);
    sequencer.next("AEI", 16);
    const settled = 16 + minVisemeMs + 16;
    expect(sequencer.next("CDNSTXYZ", settled)).toBe("AEI");
    expect(sequencer.next("AEI", settled + 16)).toBe("AEI");
  });

  it("relieves a shape held past the maximum while the voice goes on", () => {
    const sequencer = createMouthSequencer();
    sequencer.next("AEI", 0);
    sequencer.next("AEI", 16);
    expect(sequencer.next("AEI", 16 + maxVisemeMs - 1)).toBe("AEI");
    const relieved = sequencer.next("AEI", 16 + maxVisemeMs);
    expect(relieved).not.toBe("AEI");
    expect(MOUTH_SHAPES).toContain(relieved);
  });

  it("returns to rest only after the silence has lasted", () => {
    const sequencer = createMouthSequencer();
    sequencer.next("O", 0);
    sequencer.next("O", 16);
    expect(sequencer.next(null, 100)).toBe("O");
    expect(sequencer.next(null, 100 + returnToRestMs - 1)).toBe("O");
    expect(sequencer.next(null, 100 + returnToRestMs)).toBe(REST_SHAPE);
  });

  it("a word gap shorter than the rest delay keeps the lips where they were", () => {
    const sequencer = createMouthSequencer();
    sequencer.next("EE", 0);
    sequencer.next("EE", 16);
    sequencer.next(null, 100);
    expect(sequencer.next("EE", 100 + returnToRestMs / 2)).toBe("EE");
  });

  it("rests on reset", () => {
    const sequencer = createMouthSequencer();
    sequencer.next("O", 0);
    sequencer.next("O", 16);
    sequencer.reset();
    expect(sequencer.next(null, 32)).toBe(REST_SHAPE);
  });
});

describe("mouthShapeForViseme", () => {
  it("knows the brief's fifteen ids, the sheet's twelve, and the profile's own map first", () => {
    expect(mouthShapeForViseme("rest")).toBe("BMP");
    expect(mouthShapeForViseme("MBP")).toBe("BMP");
    expect(mouthShapeForViseme("A")).toBe("AEI");
    expect(mouthShapeForViseme("TDN")).toBe("CDNSTXYZ");
    expect(mouthShapeForViseme("SZ")).toBe("CDNSTXYZ");
    expect(mouthShapeForViseme("R")).toBe("WQ");
    for (const shape of MOUTH_SHAPES) expect(mouthShapeForViseme(shape)).toBe(shape);
    expect(mouthShapeForViseme("ah", { ah: "A" })).toBe("AEI");
    expect(mouthShapeForViseme("nonsense")).toBeNull();
    expect(mouthShapeForViseme(undefined)).toBeNull();
  });
});

describe("a timed viseme track", () => {
  const { minVisemeMs, maxVisemeMs } = LIMITS.character;
  const origin = BigInt("1723370000000000");
  const us = (ms: number) => String(origin + BigInt(ms) * BigInt(1000));

  it("is keyframes relative to its first viseme, ending at rest", () => {
    const frames = mouthKeyframes([
      { visemeId: "A", startUs: us(0), endUs: us(110) },
      { visemeId: "MBP", startUs: us(110), endUs: us(230) },
    ]);
    expect(frames).toEqual([
      { atMs: 0, shape: "AEI" },
      { atMs: 110, shape: "BMP" },
    ]);
    expect(shapeAt(frames, 0)).toBe("AEI");
    expect(shapeAt(frames, 109)).toBe("AEI");
    expect(shapeAt(frames, 110)).toBeNull();
  });

  it("clamps a long viseme to the maximum and drops one shorter than the minimum", () => {
    const frames = mouthKeyframes([
      { visemeId: "O", startUs: us(0), endUs: us(maxVisemeMs * 3) },
      { visemeId: "A", startUs: us(maxVisemeMs * 3), endUs: us(maxVisemeMs * 3 + minVisemeMs - 1) },
      { visemeId: "EE", startUs: us(maxVisemeMs * 3 + minVisemeMs), endUs: us(maxVisemeMs * 4) },
    ]);
    expect(frames.map((frame) => frame.shape)).toEqual(["O", "BMP", "EE", "BMP"]);
    expect(shapeAt(frames, maxVisemeMs - 1)).toBe("O");
    expect(shapeAt(frames, maxVisemeMs)).toBe(REST_SHAPE);
    expect(shapeAt(frames, maxVisemeMs * 4)).toBeNull();
  });

  it("is empty for no visemes", () => {
    expect(mouthKeyframes([])).toEqual([]);
    expect(shapeAt([], 0)).toBeNull();
  });
});

describe("the mouth read from the words", () => {
  const { wordVisemeMs, minVisemeMs, maxVisemeMs } = LIMITS.character;

  it("holds each letter group's shape long enough to read, never long enough to freeze", () => {
    expect(wordVisemeMs).toBeGreaterThanOrEqual(minVisemeMs);
    expect(wordVisemeMs).toBeLessThan(maxVisemeMs);
  });

  it("opens on vowels, closes on m b p, shows teeth on s and t, rounds on o, u and w", () => {
    expect(shapesForWord("map")).toEqual(["BMP", "AEI", "BMP"]);
    expect(shapesForWord("Stop!")).toEqual(["CDNSTXYZ", "O", "BMP"]);
    expect(shapesForWord("who")).toEqual(["WQ", "O"]);
    expect(shapesForWord("food")).toEqual(["FV", "U", "CDNSTXYZ"]);
    expect(shapesForWord("the")).toEqual(["TH", "AEI"]);
    expect(shapesForWord("shape")).toEqual(["CHJSH", "AEI", "BMP", "AEI"]);
    expect(shapesForWord("look")).toEqual(["L", "U", "GK"]);
  });

  it("reads y as a consonant at the start of a word and a vowel after it", () => {
    expect(shapesForWord("yes")).toEqual(["CDNSTXYZ", "AEI", "CDNSTXYZ"]);
    expect(shapesForWord("my")).toEqual(["BMP", "EE"]);
  });

  it("never repeats a shape back to back, and an h makes none", () => {
    expect(shapesForWord("mmm")).toEqual(["BMP"]);
    expect(shapesForWord("hat")).toEqual(["AEI", "CDNSTXYZ"]);
  });

  it("shapes a number as it is said, and punctuation as nothing", () => {
    expect(shapesForWord("30")).toEqual([...shapesForWord("three"), ...shapesForWord("zero")]);
    expect(shapesForWord("—")).toEqual([]);
    expect(shapesForWord("...")).toEqual([]);
  });

  it("still moves for a word in another script", () => {
    const shapes = shapesForWord("नमस्ते");
    expect(shapes.length).toBeGreaterThan(1);
    expect(shapes).toContain("AEI");
  });

  it("only ever answers with cells on the sheet", () => {
    const words = "The quick brown fox jumps over the lazy dog, then thinks: why? 1984 नमस्ते é".split(" ");
    for (const word of words) for (const shape of shapesForWord(word)) expect(MOUTH_SHAPES).toContain(shape);
  });

  it("plays the words' shapes in turn, each for the hold, and ends at rest", () => {
    const frames = wordKeyframes(["map", "is"]);
    expect(frames).toEqual([
      { atMs: 0, shape: "BMP" },
      { atMs: wordVisemeMs, shape: "AEI" },
      { atMs: wordVisemeMs * 2, shape: "BMP" },
      { atMs: wordVisemeMs * 3, shape: "AEI" },
      { atMs: wordVisemeMs * 4, shape: "CDNSTXYZ" },
      { atMs: wordVisemeMs * 5, shape: REST_SHAPE },
    ]);
    expect(shapeAt(frames, wordVisemeMs * 3 + 1)).toBe("AEI");
    expect(shapeAt(frames, wordVisemeMs * 5)).toBeNull();
    expect(wordKeyframes(["—", "..."])).toEqual([]);
  });

  it("takes from a caption only the words it adds to the one before", () => {
    expect(newCaptionWords("", "Hello there")).toEqual(["Hello", "there"]);
    expect(newCaptionWords("Hello there", "Hello there, Asha.")).toEqual(["there,", "Asha."]);
    expect(newCaptionWords("Hello there,", "Hello there, Asha.")).toEqual(["Asha."]);
    expect(newCaptionWords("Hello there, Asha.", "Hello there, Asha.")).toEqual([]);
    // A word the last caption held only part of is said again, whole.
    expect(newCaptionWords("The teach", "The teacher is")).toEqual(["teacher", "is"]);
  });
});

describe("startVoiceLevel feeds the mouth", () => {
  function fakeEnvironment(options: { spectrum?: () => Uint8Array; withSpectrum?: boolean; sampleRate?: number }) {
    const frames: Array<() => void> = [];
    let nowMs = 0;
    const analyser = {
      fftSize: 0,
      frequencyBinCount: FFT / 2,
      smoothingTimeConstant: 1,
      getFloatTimeDomainData: vi.fn((samples: Float32Array) => samples.fill(0.2)),
      ...(options.withSpectrum === false
        ? {}
        : {
            getByteFrequencyData: vi.fn((bins: Uint8Array) => bins.set(options.spectrum?.() ?? spectrumIn("mid"))),
          }),
    };
    const context = {
      state: "running",
      sampleRate: options.sampleRate ?? SAMPLE_RATE,
      createMediaStreamSource: vi.fn(() => ({ connect: vi.fn(), disconnect: vi.fn() })),
      createAnalyser: vi.fn(() => analyser),
      resume: vi.fn(async () => {}),
      close: vi.fn(async () => {}),
    };
    const environment: VoiceLevelEnvironment = {
      audioContext: () => context,
      createStream: () => ({}) as MediaStream,
      requestFrame: (callback) => frames.push(callback),
      cancelFrame: () => {},
      now: () => nowMs,
      prefersReducedMotion: () => false,
      onUserGesture: () => () => {},
    };
    const target = { style: { setProperty: () => {}, removeProperty: () => {} } };
    return {
      environment,
      target,
      step(ms = 16) {
        nowMs += ms;
        frames.pop()?.();
      },
    };
  }

  it("hands the controller rest first, then a shape from the spectrum once it is confirmed", () => {
    const fake = fakeEnvironment({});
    const shapes: MouthShape[] = [];
    const sink = { setMouth: (shape: MouthShape) => void shapes.push(shape) };
    startVoiceLevel(TRACK, fake.target, fake.environment, () => sink);
    fake.step();
    expect(shapes).toEqual([REST_SHAPE]);
    fake.step();
    fake.step();
    expect(shapes.length).toBe(2);
    expect(shapes[1]).not.toBe(REST_SHAPE);
    expect(MOUTH_SHAPES).toContain(shapes[1]);
  });

  it("leaves the mouth alone when the analyser has no spectrum or the context no sample rate", () => {
    for (const fake of [fakeEnvironment({ withSpectrum: false }), fakeEnvironment({ sampleRate: 0 })]) {
      const setMouth = vi.fn();
      startVoiceLevel(TRACK, fake.target, fake.environment, () => ({ setMouth }));
      fake.step();
      fake.step();
      fake.step();
      expect(setMouth).not.toHaveBeenCalled();
    }
  });

  it("waits for a controller to mount rather than failing without one", () => {
    const fake = fakeEnvironment({});
    let sink: { setMouth: (shape: MouthShape) => void } | null = null;
    const setMouth = vi.fn();
    startVoiceLevel(TRACK, fake.target, fake.environment, () => sink);
    fake.step();
    fake.step();
    expect(setMouth).not.toHaveBeenCalled();
    sink = { setMouth };
    fake.step();
    fake.step();
    expect(setMouth).toHaveBeenCalled();
  });
});
