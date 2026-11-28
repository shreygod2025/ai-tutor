/**
 * The avatar's halo follows the tutor's voice (`lib/ui/useVoiceLevel.ts`).
 *
 * Real audio is not tested here. What is: the two pure functions the level is
 * made of, and the meter's behaviour against a fake browser — that it is inert
 * without a track, that it never reaches the speakers, that it tells the controller
 * whether it hears the voice, and that it cleans up. And the page's one voice context
 * (`VoiceAudio`), which the Join tap starts.
 */
import { LIMITS } from "@tutor/contracts";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  VOICE_ATTACK,
  VOICE_LEVEL_PROPERTY,
  VOICE_RELEASE,
  createVoiceEdgeDetector,
  rms,
  smooth,
  startVoiceLevel,
  voiceLevelFromRms,
  VoiceAudio,
  type MouthSink,
  type VoiceAudioContext,
  type VoiceEdge,
  type VoiceLevelEnvironment,
} from "@/lib/ui/useVoiceLevel";
import { REST_SHAPE } from "@/lib/ui/lipSync";

const BYTE_SILENCE = (255 + 1) / 2;
const TRACK = { kind: "audio" } as unknown as MediaStreamTrack;

function fakeTarget() {
  const properties = new Map<string, string>();
  return {
    properties,
    style: {
      setProperty: vi.fn((name: string, value: string) => void properties.set(name, value)),
      removeProperty: vi.fn((name: string) => properties.delete(name)),
    },
  };
}

function fakeEnvironment(options: { reducedMotion?: boolean; state?: string; loudness?: () => number } = {}) {
  const frames: Array<() => void> = [];
  const source = { connect: vi.fn(), disconnect: vi.fn() };
  const analyser = {
    fftSize: 0,
    frequencyBinCount: 256,
    smoothingTimeConstant: 1,
    getFloatTimeDomainData: vi.fn((samples: Float32Array) => samples.fill(options.loudness?.() ?? 0)),
    // A mid-band voice: a spectrum the mouth can be shaped from.
    getByteFrequencyData: vi.fn((bins: Uint8Array) => bins.fill(0).fill(200, 4, 40)),
    disconnect: vi.fn(),
  };
  const context = {
    state: options.state ?? "running",
    sampleRate: 48_000,
    destination: { label: "speakers" },
    createMediaStreamSource: vi.fn(() => source),
    createAnalyser: vi.fn(() => analyser),
    resume: vi.fn(async () => {}),
    close: vi.fn(async () => {}),
  };
  const stopListening = vi.fn();
  let gesture: (() => void) | null = null;
  const environment: VoiceLevelEnvironment = {
    audioContext: vi.fn(() => context),
    createStream: vi.fn(() => ({}) as MediaStream),
    requestFrame: vi.fn((callback: () => void) => frames.push(callback)),
    cancelFrame: vi.fn(),
    now: () => 0,
    prefersReducedMotion: () => options.reducedMotion ?? false,
    onUserGesture: vi.fn((resume: () => void) => {
      gesture = resume;
      return stopListening;
    }),
  };
  return {
    environment,
    context,
    source,
    analyser,
    stopListening,
    gesture: () => gesture?.(),
    /** Run the frame that was last requested. */
    step: () => frames.pop()?.(),
  };
}

describe("rms", () => {
  it("is zero for no samples and for silence", () => {
    expect(rms(new Float32Array(0))).toBe(0);
    expect(rms(new Float32Array(8))).toBe(0);
    expect(rms(new Uint8Array(8).fill(BYTE_SILENCE))).toBe(0);
  });

  it("is the amplitude of a constant signal, either sign", () => {
    expect(rms(new Float32Array([0.5, -0.5, 0.5, -0.5]))).toBeCloseTo(0.5, 6);
  });

  it("is the root of the mean of the squares", () => {
    expect(rms(new Float32Array([1, 0, 0, 0]))).toBeCloseTo(0.5, 6);
  });

  it("reads byte samples around their midpoint", () => {
    expect(rms(new Uint8Array([BYTE_SILENCE + 64, BYTE_SILENCE - 64]))).toBeCloseTo(0.5, 6);
    expect(rms(new Uint8Array([0, 0]))).toBeCloseTo(1, 6);
  });

  it("never leaves 0..1", () => {
    expect(rms(new Float32Array([4, -4]))).toBe(1);
    expect(rms(new Float32Array([Number.NaN]))).toBe(0);
  });
});

describe("smooth", () => {
  it("rises by the attack share and falls by the release share", () => {
    expect(smooth(0, 1, 0.5, 0.1)).toBeCloseTo(0.5, 6);
    expect(smooth(1, 0, 0.5, 0.1)).toBeCloseTo(0.9, 6);
  });

  it("holds when already on target", () => {
    expect(smooth(0.3, 0.3, 0.5, 0.1)).toBeCloseTo(0.3, 6);
  });

  it("swells faster than it relaxes with the shipped rates", () => {
    const rise = smooth(0, 1, VOICE_ATTACK, VOICE_RELEASE);
    const fall = 1 - smooth(1, 0, VOICE_ATTACK, VOICE_RELEASE);
    expect(rise).toBeGreaterThan(fall);
  });

  it("decays to rest once the voice stops", () => {
    let level = 1;
    for (let frame = 0; frame < 90; frame += 1) {
      level = smooth(level, 0, VOICE_ATTACK, VOICE_RELEASE);
    }
    expect(level).toBeLessThan(0.01);
  });

  it("never leaves 0..1, whatever it is given", () => {
    expect(smooth(0.5, 9, 1, 1)).toBe(1);
    expect(smooth(0.5, -9, 1, 1)).toBe(0);
    expect(smooth(0.2, 1, 7, 0)).toBe(1);
  });
});

describe("voiceLevelFromRms", () => {
  it("treats room tone as silence and a full voice as one", () => {
    expect(voiceLevelFromRms(0)).toBe(0);
    expect(voiceLevelFromRms(0.005)).toBe(0);
    expect(voiceLevelFromRms(0.9)).toBe(1);
  });

  it("rises with loudness", () => {
    expect(voiceLevelFromRms(0.1)).toBeGreaterThan(voiceLevelFromRms(0.05));
  });
});

describe("startVoiceLevel", () => {
  it("is inert when there is no track", () => {
    const { environment } = fakeEnvironment();
    const target = fakeTarget();
    const stop = startVoiceLevel(null, target, environment);
    expect(environment.audioContext).not.toHaveBeenCalled();
    expect(environment.requestFrame).not.toHaveBeenCalled();
    expect(environment.onUserGesture).not.toHaveBeenCalled();
    expect(() => stop()).not.toThrow();
    expect(target.style.setProperty).not.toHaveBeenCalled();
    expect(target.style.removeProperty).not.toHaveBeenCalled();
  });

  it("is inert with no element and with no browser", () => {
    const { environment } = fakeEnvironment();
    startVoiceLevel(TRACK, null, environment)();
    expect(environment.audioContext).not.toHaveBeenCalled();
    // `environment: "node"`: there is no `window`, so the default is no browser.
    const target = fakeTarget();
    startVoiceLevel(TRACK, target)();
    expect(target.style.setProperty).not.toHaveBeenCalled();
  });

  it("measures nothing under reduced motion when there is no mouth to drive", () => {
    const { environment } = fakeEnvironment({ reducedMotion: true });
    const target = fakeTarget();
    startVoiceLevel(TRACK, target, environment)();
    expect(environment.audioContext).not.toHaveBeenCalled();
    expect(target.style.setProperty).not.toHaveBeenCalled();
  });

  it("under reduced motion keeps the halo still and the mouth moving with the voice", () => {
    // Windows reports reduced motion whenever its animation effects are off: the mouth
    // used to stay shut for every such learner.
    const fake = fakeEnvironment({ reducedMotion: true, loudness: () => 0.2 });
    const target = fakeTarget();
    const shapes: string[] = [];
    const sink: MouthSink = { setMouth: (shape) => void shapes.push(shape), setVoiceMeter: vi.fn() };
    const stop = startVoiceLevel(TRACK, target, fake.environment, () => sink);
    fake.step();
    fake.step();
    fake.step();
    expect(shapes.some((shape) => shape !== REST_SHAPE)).toBe(true);
    expect(sink.setVoiceMeter).toHaveBeenLastCalledWith(true);
    expect(target.style.setProperty).not.toHaveBeenCalled();
    stop();
    expect(target.style.removeProperty).not.toHaveBeenCalled();
  });

  it("taps the track into the analyser and never into the speakers", () => {
    const { environment, context, source, analyser } = fakeEnvironment();
    startVoiceLevel(TRACK, fakeTarget(), environment);
    expect(environment.createStream).toHaveBeenCalledWith(TRACK);
    expect(source.connect).toHaveBeenCalledTimes(1);
    expect(source.connect).toHaveBeenCalledWith(analyser);
    expect(source.connect).not.toHaveBeenCalledWith(context.destination);
  });

  it("swells with the voice, relaxes to zero after it, and writes the property", () => {
    let loudness = 0.2;
    const fake = fakeEnvironment({ loudness: () => loudness });
    const target = fakeTarget();
    startVoiceLevel(TRACK, target, fake.environment);

    fake.step();
    const first = Number(target.properties.get(VOICE_LEVEL_PROPERTY));
    fake.step();
    const second = Number(target.properties.get(VOICE_LEVEL_PROPERTY));
    expect(first).toBeGreaterThan(0);
    expect(second).toBeGreaterThan(first);
    expect(second).toBeLessThanOrEqual(1);

    loudness = 0;
    fake.step();
    expect(Number(target.properties.get(VOICE_LEVEL_PROPERTY))).toBeLessThan(second);
    for (let frame = 0; frame < 120; frame += 1) {
      fake.step();
    }
    expect(target.properties.get(VOICE_LEVEL_PROPERTY)).toBe("0");
  });

  it("does not write again while the level is unchanged", () => {
    const fake = fakeEnvironment();
    const target = fakeTarget();
    startVoiceLevel(TRACK, target, fake.environment);
    fake.step();
    fake.step();
    fake.step();
    expect(target.style.setProperty).toHaveBeenCalledTimes(1);
  });

  it("resumes a context that is not running, at once and on a user gesture", () => {
    // `interrupted` is iOS Safari's state for a context its audio session took away.
    for (const state of ["suspended", "interrupted"]) {
      const fake = fakeEnvironment({ state });
      startVoiceLevel(TRACK, fakeTarget(), fake.environment);
      expect(fake.context.resume).toHaveBeenCalledTimes(1);
      fake.gesture();
      expect(fake.context.resume).toHaveBeenCalledTimes(2);
    }
  });

  it("leaves a running context alone", () => {
    const fake = fakeEnvironment();
    startVoiceLevel(TRACK, fakeTarget(), fake.environment);
    fake.gesture();
    expect(fake.context.resume).not.toHaveBeenCalled();
  });

  it("cleans up: no more frames, no listeners, nodes disconnected, property removed, the page's context left open", () => {
    const fake = fakeEnvironment({ loudness: () => 0.2 });
    const target = fakeTarget();
    const sink: MouthSink = { setMouth: vi.fn(), setVoiceMeter: vi.fn() };
    const stop = startVoiceLevel(TRACK, target, fake.environment, () => sink);
    fake.step();
    expect(sink.setVoiceMeter).toHaveBeenLastCalledWith(true);
    stop();
    stop();
    expect(fake.environment.cancelFrame).toHaveBeenCalledTimes(1);
    expect(fake.stopListening).toHaveBeenCalledTimes(1);
    expect(fake.source.disconnect).toHaveBeenCalledTimes(1);
    expect(fake.analyser.disconnect).toHaveBeenCalledTimes(1);
    // The next track is metered in the same context, which the Join tap started.
    expect(fake.context.close).not.toHaveBeenCalled();
    // A meter that is gone hears nothing: the words move the mouth until another does.
    expect(sink.setVoiceMeter).toHaveBeenLastCalledWith(false);
    expect(target.properties.has(VOICE_LEVEL_PROPERTY)).toBe(false);

    const writes = target.style.setProperty.mock.calls.length;
    fake.step();
    expect(target.style.setProperty).toHaveBeenCalledTimes(writes);
  });

  it("stays inert when Web Audio is missing or throws, and says so", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const missing = fakeEnvironment();
    missing.environment.audioContext = vi.fn(() => null);
    startVoiceLevel(TRACK, fakeTarget(), missing.environment)();
    expect(missing.environment.requestFrame).not.toHaveBeenCalled();

    const broken = fakeEnvironment();
    broken.context.createMediaStreamSource.mockImplementation(() => {
      throw new Error("no source");
    });
    startVoiceLevel(TRACK, fakeTarget(), broken.environment)();
    expect(broken.environment.requestFrame).not.toHaveBeenCalled();
    expect(broken.context.close).not.toHaveBeenCalled();
    const blocked = warn.mock.calls.filter((call) => call[1] === "mouth.blocked").map((call) => call[2]);
    expect(blocked).toEqual([{ reason: "noWebAudio" }, { reason: "analyser", message: "no source" }]);
    warn.mockRestore();
  });
});

describe("whether the meter hears the voice", () => {
  function told(sink: MouthSink): boolean[] {
    return (sink.setVoiceMeter as ReturnType<typeof vi.fn>).mock.calls.map((call) => call[0] as boolean);
  }

  it("is no until sound reaches a running context, then yes", () => {
    let loudness = 0;
    const fake = fakeEnvironment({ loudness: () => loudness });
    const sink: MouthSink = { setMouth: vi.fn(), setVoiceMeter: vi.fn() };
    startVoiceLevel(TRACK, fakeTarget(), fake.environment, () => sink);
    fake.step();
    fake.step();
    expect(told(sink)).toEqual([false]);
    loudness = 0.2;
    fake.step();
    fake.step();
    expect(told(sink)).toEqual([false, true]);
  });

  it("is never yes while the context is not running, whatever the analyser returns", () => {
    // Safari and iOS keep a context made outside a tap suspended: the meter hears nothing.
    const fake = fakeEnvironment({ state: "suspended", loudness: () => 0.2 });
    const sink: MouthSink = { setMouth: vi.fn(), setVoiceMeter: vi.fn() };
    startVoiceLevel(TRACK, fakeTarget(), fake.environment, () => sink);
    for (let frame = 0; frame < 5; frame += 1) fake.step();
    expect(told(sink)).toEqual([false]);
    expect(sink.setMouth).toHaveBeenCalledTimes(1);
    expect(sink.setMouth).toHaveBeenCalledWith(REST_SHAPE);
  });

  it("goes back to no when the context stops running, and to yes when it runs again", () => {
    const fake = fakeEnvironment({ loudness: () => 0.2 });
    const sink: MouthSink = { setMouth: vi.fn(), setVoiceMeter: vi.fn() };
    startVoiceLevel(TRACK, fakeTarget(), fake.environment, () => sink);
    fake.step();
    fake.context.state = "interrupted";
    fake.step();
    fake.context.state = "running";
    fake.step();
    expect(told(sink)).toEqual([true, false, true]);
  });

  it("is no when the analyser gives no spectrum to shape the mouth from", () => {
    const fake = fakeEnvironment({ loudness: () => 0.2 });
    delete (fake.analyser as { getByteFrequencyData?: unknown }).getByteFrequencyData;
    const sink: MouthSink = { setMouth: vi.fn(), setVoiceMeter: vi.fn() };
    startVoiceLevel(TRACK, fakeTarget(), fake.environment, () => sink);
    fake.step();
    fake.step();
    expect(told(sink)).toEqual([false]);
    expect(sink.setMouth).not.toHaveBeenCalled();
  });

  it("tells a controller that mounts again", () => {
    const fake = fakeEnvironment({ loudness: () => 0.2 });
    const first: MouthSink = { setMouth: vi.fn(), setVoiceMeter: vi.fn() };
    const second: MouthSink = { setMouth: vi.fn(), setVoiceMeter: vi.fn() };
    let sink = first;
    startVoiceLevel(TRACK, fakeTarget(), fake.environment, () => sink);
    fake.step();
    sink = second;
    fake.step();
    expect(told(first)).toEqual([true]);
    expect(told(second)).toEqual([true]);
  });
});

describe("the page's voice context", () => {
  function fakeContext(state = "suspended") {
    const context = {
      state,
      createMediaStreamSource: vi.fn(),
      createAnalyser: vi.fn(),
      resume: vi.fn(async () => {
        context.state = "running";
      }),
      close: vi.fn(async () => {
        context.state = "closed";
      }),
    };
    return context;
  }

  it("is made and started by the first resume, which the Join tap makes inside the gesture", () => {
    const made = fakeContext();
    const create = vi.fn(() => made as unknown as VoiceAudioContext);
    const audio = new VoiceAudio(create);
    audio.resume();
    expect(create).toHaveBeenCalledTimes(1);
    expect(made.resume).toHaveBeenCalledTimes(1);
    // The track arrives later and is metered in that same, already started, context.
    expect(audio.context()).toBe(made);
    expect(create).toHaveBeenCalledTimes(1);
  });

  it("leaves a running context alone and asks a suspended or interrupted one to run", () => {
    for (const [state, resumes] of [["running", 0], ["suspended", 1], ["interrupted", 1]] as const) {
      const context = fakeContext(state);
      const audio = new VoiceAudio(() => context as unknown as VoiceAudioContext);
      audio.resume();
      expect(context.resume).toHaveBeenCalledTimes(resumes);
    }
  });

  it("is closed with the session, and the next session makes its own", () => {
    const contexts = [fakeContext(), fakeContext()];
    let index = 0;
    const audio = new VoiceAudio(() => contexts[index++] as unknown as VoiceAudioContext);
    expect(audio.context()).toBe(contexts[0]);
    audio.close();
    expect(contexts[0].close).toHaveBeenCalledTimes(1);
    expect(audio.context()).toBe(contexts[1]);
  });

  it("is null without Web Audio, or when the browser refuses to make one", () => {
    expect(new VoiceAudio(() => null).context()).toBeNull();
    const refusing = new VoiceAudio(() => {
      throw new Error("NotAllowedError");
    });
    expect(refusing.context()).toBeNull();
    expect(() => refusing.resume()).not.toThrow();
  });
});

describe("voice edges", () => {
  const SILENCE = LIMITS.character.returnToRestMs;
  const GAP = LIMITS.session.providers.speechOut.sentenceGapMs;
  /** About one animation frame. */
  const FRAME = 16;

  /** Run the detector over `spans` of voice ([start, end) in ms) and return its edges. */
  function edgesOf(spans: readonly [number, number][], untilMs: number): VoiceEdge[] {
    const detector = createVoiceEdgeDetector();
    const found: VoiceEdge[] = [];
    for (let t = 0; t <= untilMs; t += FRAME) {
      const voiced = spans.some(([start, end]) => t >= start && t < end);
      const edge = detector.next(voiced ? 0.5 : 0, t);
      if (edge !== null) found.push(edge);
    }
    return found;
  }

  it("ends a stretch on less silence than the gap after each sentence", () => {
    expect(SILENCE).toBeLessThan(GAP);
  });

  it("starts a stretch for each sentence, and none for a pause between words", () => {
    const sentence = SILENCE * 4;
    const pause = SILENCE / 2;
    const first: [number, number][] = [[0, sentence], [sentence + pause, sentence * 2]];
    const second: [number, number] = [sentence * 2 + GAP, sentence * 3 + GAP];
    const edges = edgesOf([...first, second], sentence * 4 + GAP);
    expect(edges.map((edge) => edge.kind)).toEqual(["onset", "offset", "onset", "offset"]);
    expect(edges[0].t).toBe(0);
    // An offset carries when the voice fell, not when the silence was confirmed.
    expect(edges[1].t).toBeLessThan(sentence * 2);
    expect(edges[1].t).toBeGreaterThanOrEqual(sentence * 2 - FRAME);
    expect(edges[2].t).toBeGreaterThanOrEqual(second[0]);
    expect(edges[2].t).toBeLessThan(second[0] + FRAME);
  });

  describe("in the ledger", () => {
    afterEach(() => vi.restoreAllMocks());

    function logged(spy: ReturnType<typeof vi.spyOn>, event: string): unknown[] {
      return spy.mock.calls
        .filter((call: unknown[]) => call[0] === "[tutor]" && call[1] === event)
        .map((call: unknown[]) => call[2]);
    }

    it("logs voice.onset and voice.offset on the ledger's wall clock", () => {
      const wall = 1_760_000_000_000;
      let clock = 0;
      let loudness = 0;
      vi.spyOn(Date, "now").mockImplementation(() => wall + clock);
      const info = vi.spyOn(console, "info").mockImplementation(() => {});
      const fake = fakeEnvironment({ loudness: () => loudness });
      fake.environment.now = () => clock;
      startVoiceLevel(TRACK, fakeTarget(), fake.environment);
      expect(logged(info, "character.boot")).toEqual([
        { reducedMotion: false, contextState: "running", voiceSilenceMs: SILENCE },
      ]);

      const frame = (ms: number, level: number) => {
        clock = ms;
        loudness = level;
        fake.step();
      };
      frame(FRAME, 0.2);
      frame(FRAME * 2, 0.2);
      frame(FRAME * 3, 0);
      expect(logged(info, "voice.onset")).toEqual([{ t: wall + FRAME }]);
      frame(FRAME * 2 + SILENCE, 0);
      expect(logged(info, "voice.offset")).toEqual([{ t: wall + FRAME * 2 }]);
    });

    it("says why there are no edges: a context that is not running", () => {
      const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
      const info = vi.spyOn(console, "info").mockImplementation(() => {});
      const suspended = fakeEnvironment({ state: "suspended", loudness: () => 0.2 });
      startVoiceLevel(TRACK, fakeTarget(), suspended.environment);
      suspended.step();
      suspended.step();
      expect(logged(warn, "mouth.blocked")).toEqual([{ reason: "context", contextState: "suspended" }]);
      // Sound the analyser returns from a context that is not running is not the voice's.
      expect(logged(info, "voice.onset")).toEqual([]);
      // Logging only: the context is resumed once at the start, then on gestures.
      expect(suspended.context.resume).toHaveBeenCalledTimes(1);
    });

    it("says whether the meter hears the voice when that changes", () => {
      const info = vi.spyOn(console, "info").mockImplementation(() => {});
      let loudness = 0;
      const fake = fakeEnvironment({ loudness: () => loudness });
      startVoiceLevel(TRACK, fakeTarget(), fake.environment, () => ({ setMouth: () => {} }));
      fake.step();
      loudness = 0.2;
      fake.step();
      fake.step();
      expect(logged(info, "mouth.meter")).toEqual([
        { live: false, contextState: "running" },
        { live: true, contextState: "running" },
      ]);
    });
  });
});
