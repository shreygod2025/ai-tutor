/**
 * The mouth moves whenever the tutor's voice is audible (`createCharacterController`).
 *
 * The voice meter is the mouth's first source, and on whole classes of browsers it
 * hears nothing: a context the browser keeps suspended (Safari, iOS and embedded web
 * views, for a context made outside a tap), no Web Audio, an analyser that reads
 * silence. The words of each tutor caption, released by the worker as they become
 * audible, move the mouth there. These tests drive the real controller and the real
 * meter against fakes of the DOM and of Web Audio.
 */
import { LIMITS } from "@tutor/contracts";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createCharacterController } from "@/components/tutor/CharacterStage";
import { heardCaptionWords } from "@/lib/ui/SessionShell";
import { REST_SHAPE, shapesForWord, type MouthShape } from "@/lib/ui/lipSync";
import { startVoiceLevel, type VoiceLevelEnvironment } from "@/lib/ui/useVoiceLevel";
import { CHARACTER_STATE, TURN_STATE, useTutorSessionStore } from "@/store/useTutorSessionStore";

const HOLD = LIMITS.character.wordVisemeMs;
const TRACK = { kind: "audio" } as unknown as MediaStreamTrack;

/** A controller over a fake face and a fake frame clock; `advance` runs the frames due. */
function stage(options: { hasMouth?: boolean } = {}) {
  let nowMs = 0;
  let pending: { handle: number; callback: () => void } | null = null;
  let handles = 0;
  const drawn: MouthShape[] = [];
  const controller = createCharacterController(
    { hasMouth: options.hasMouth ?? true, visemeMap: null },
    {
      draw: (shape) => void drawn.push(shape),
      frames: {
        request(callback) {
          handles += 1;
          pending = { handle: handles, callback };
          return handles;
        },
        cancel(handle) {
          if (pending?.handle === handle) pending = null;
        },
      },
      now: () => nowMs,
    },
  );
  return {
    controller,
    drawn,
    /** Move the clock on by `ms`, one frame at a time. */
    advance(ms: number, frameMs = 10) {
      for (let elapsed = 0; elapsed < ms; elapsed += frameMs) {
        nowMs += frameMs;
        const due = pending;
        pending = null;
        due?.callback();
      }
    },
  };
}

function speaking(): void {
  useTutorSessionStore.getState().setCharacterState(CHARACTER_STATE.speaking);
  useTutorSessionStore.getState().setTurnState(TURN_STATE.speaking);
}

beforeEach(() => {
  useTutorSessionStore.getState().resetSession();
  vi.spyOn(console, "info").mockImplementation(() => {});
  vi.spyOn(console, "warn").mockImplementation(() => {});
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("the words move the mouth while the meter cannot hear the voice", () => {
  it("plays each word's shapes as it becomes audible, then rests", () => {
    speaking();
    const face = stage();
    face.controller.speakWords(["open"]);
    expect(face.drawn).toEqual(["O"]);
    face.advance(HOLD * 4);
    expect(face.drawn).toEqual([...shapesForWord("open"), REST_SHAPE]);
  });

  it("starts the next words at once, over what is left of the last", () => {
    speaking();
    const face = stage();
    face.controller.speakWords(["open"]);
    face.advance(HOLD);
    face.controller.speakWords(["up"]);
    expect(face.drawn).toEqual(["O", "BMP", "U"]);
  });

  it("hands the mouth to the meter the moment the meter hears the voice", () => {
    speaking();
    const face = stage();
    face.controller.speakWords(["open"]);
    face.controller.setVoiceMeter(true);
    expect(face.drawn).toEqual(["O", REST_SHAPE]);
    face.advance(HOLD * 4);
    expect(face.drawn).toEqual(["O", REST_SHAPE]);
    // The meter's shapes now, and the words no longer.
    face.controller.setMouth("EE");
    face.controller.speakWords(["open"]);
    expect(face.drawn).toEqual(["O", REST_SHAPE, "EE"]);
  });

  it("takes the mouth back when the meter stops hearing (a context the browser suspends)", () => {
    speaking();
    const face = stage();
    face.controller.setVoiceMeter(true);
    face.controller.speakWords(["open"]);
    expect(face.drawn).toEqual([]);
    face.controller.setVoiceMeter(false);
    face.controller.speakWords(["open"]);
    expect(face.drawn).toEqual(["O"]);
  });

  it("holds the mouth shut over words the character is not speaking, and says why once", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    useTutorSessionStore.getState().setCharacterState(CHARACTER_STATE.listening);
    const face = stage();
    face.controller.speakWords(["open"]);
    face.controller.speakWords(["up"]);
    face.advance(HOLD * 4);
    expect(face.drawn).toEqual([]);
    const blocked = warn.mock.calls.filter((call) => call[1] === "mouth.blocked");
    expect(blocked).toHaveLength(1);
    expect(blocked[0]?.[2]).toMatchObject({ reason: "notSpeaking", shape: "O" });
  });

  it("closes the mouth and drops the words when the character stops speaking", () => {
    speaking();
    const face = stage();
    face.controller.speakWords(["open"]);
    face.controller.setState(CHARACTER_STATE.listening);
    face.advance(HOLD * 4);
    expect(face.drawn).toEqual(["O", REST_SHAPE]);
  });

  it("lets a released cue's visemes win over the words", () => {
    speaking();
    const face = stage();
    const origin = BigInt("1723370000000000");
    const us = (ms: number) => String(origin + BigInt(ms) * BigInt(1000));
    face.controller.applyVisemes([{ visemeId: "EE", startUs: us(0), endUs: us(HOLD * 4) }]);
    face.controller.speakWords(["open"]);
    expect(face.drawn).toEqual(["EE"]);
  });

  it("draws nothing on artwork with no mouth sheet", () => {
    speaking();
    const face = stage({ hasMouth: false });
    face.controller.speakWords(["open"]);
    face.advance(HOLD * 4);
    expect(face.drawn).toEqual([]);
  });

  it("says when what moves the mouth changes, not per word", () => {
    const info = vi.spyOn(console, "info").mockImplementation(() => {});
    speaking();
    const face = stage();
    face.controller.speakWords(["open"]);
    face.controller.speakWords(["up"]);
    face.controller.setVoiceMeter(true);
    face.controller.setMouth("EE");
    face.controller.setMouth("O");
    const sources = info.mock.calls
      .filter((call) => call[1] === "mouth.source")
      .map((call) => call[2]);
    expect(sources).toEqual([{ source: "words" }, { source: "voice" }]);
  });
});

describe("the words each caption brings to the mouth", () => {
  const tutor = (utteranceId: string, text: string, final = false) =>
    ({ utteranceId, speaker: "tutor", text, final }) as const;

  it("are the words a tutor caption adds to the last one of its utterance", () => {
    const first = heardCaptionWords(null, tutor("u1", "Look at"));
    expect(first.words).toEqual(["Look", "at"]);
    const second = heardCaptionWords(first.seen, tutor("u1", "Look at the chart"));
    expect(second.words).toEqual(["the", "chart"]);
    // A new utterance starts from nothing.
    expect(heardCaptionWords(second.seen, tutor("u2", "Now")).words).toEqual(["Now"]);
  });

  it("are none for the learner's caption or a final caption, which leave the last one in place", () => {
    const seen = heardCaptionWords(null, tutor("u1", "Look at")).seen;
    const learner = heardCaptionWords(seen, {
      utteranceId: "s1",
      speaker: "student",
      text: "ok",
      final: true,
    });
    expect(learner).toEqual({ words: [], seen });
    const final = heardCaptionWords(seen, tutor("u1", "Look at the chart.", true));
    expect(final).toEqual({ words: [], seen });
  });
});

describe("the meter and the controller together", () => {
  /** A meter over a fake Web Audio whose analyser returns a loud mid-band voice. */
  function meter(options: { state: string; reducedMotion?: boolean }) {
    const frames: Array<() => void> = [];
    const context = {
      state: options.state,
      sampleRate: 48_000,
      createMediaStreamSource: () => ({ connect: () => {}, disconnect: () => {} }),
      createAnalyser: () => ({
        fftSize: 0,
        frequencyBinCount: 256,
        smoothingTimeConstant: 1,
        getFloatTimeDomainData: (samples: Float32Array) => samples.fill(0.2),
        getByteFrequencyData: (bins: Uint8Array) => bins.fill(0).fill(200, 4, 40),
      }),
      resume: vi.fn(async () => {}),
      close: async () => {},
    };
    let nowMs = 0;
    const environment: VoiceLevelEnvironment = {
      audioContext: () => context,
      createStream: () => ({}) as MediaStream,
      requestFrame: (callback) => frames.push(callback),
      cancelFrame: () => {},
      now: () => nowMs,
      prefersReducedMotion: () => options.reducedMotion ?? false,
      onUserGesture: () => () => {},
    };
    const target = { style: { setProperty: () => {}, removeProperty: () => {} } };
    return {
      context,
      start: (sink: () => ReturnType<typeof createCharacterController>) =>
        startVoiceLevel(TRACK, target, environment, sink),
      step(count = 1) {
        for (let index = 0; index < count; index += 1) {
          nowMs += 16;
          frames.pop()?.();
        }
      },
    };
  }

  it("a context the browser keeps suspended leaves the meter deaf, and the words move the mouth", () => {
    // What a learner on Safari or an iPhone saw: the voice played, the meter heard
    // nothing, and the mouth stayed shut until they next tapped the page.
    speaking();
    const face = stage();
    const audio = meter({ state: "suspended" });
    audio.start(() => face.controller);
    audio.step(10);
    expect(face.drawn).toEqual([]);
    face.controller.speakWords(["open"]);
    expect(face.drawn).toEqual(["O"]);
  });

  it("a running context moves the mouth from the voice, and the words are left alone", () => {
    speaking();
    const face = stage();
    const audio = meter({ state: "running" });
    audio.start(() => face.controller);
    audio.step(3);
    const fromVoice = [...face.drawn];
    expect(fromVoice.some((shape) => shape !== REST_SHAPE)).toBe(true);
    face.controller.speakWords(["open"]);
    expect(face.drawn).toEqual(fromVoice);
  });

  it("reduced motion still moves the mouth from the voice", () => {
    speaking();
    const face = stage();
    const audio = meter({ state: "running", reducedMotion: true });
    audio.start(() => face.controller);
    audio.step(3);
    expect(face.drawn.some((shape) => shape !== REST_SHAPE)).toBe(true);
  });

  it("a meter that stops hands the mouth back to the words", () => {
    speaking();
    const face = stage();
    const audio = meter({ state: "running" });
    const stop = audio.start(() => face.controller);
    audio.step(3);
    stop();
    const before = face.drawn.length;
    face.controller.speakWords(["up"]);
    expect(face.drawn.length).toBeGreaterThan(before);
  });
});
