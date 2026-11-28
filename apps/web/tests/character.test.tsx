/**
 * W2-T15 acceptance — the character slice and viseme gating.
 *
 * The literal Done clause is "a cue whose segment has not started does not apply",
 * and `clock.test.ts` already proves the VERDICT half of that for the shared
 * `releaseVerdict`. What was not covered is the CUE path: that a CHARACTER_CUE
 * actually goes through the same conjunction, and that a gated cue reaches neither
 * the store's character state nor the controller's mouth.
 *
 * So `drainAndApply` below is a transcription of `ThreeClockSyncManager`'s own
 * release pass — the same `characterCueVerdict` in the same `drainCueQueue({where})`,
 * followed by the same `applyCharacterCue`. It is not a re-implementation of the
 * rule; both call sites are the exported functions. `environment: "node"` means the
 * component's effect cannot run here (there is no rAF and no DOM), which is exactly
 * why the two halves were split out as named exports in the first place.
 */
import React, { createRef } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it } from "vitest";

import { LIMITS, type CharacterCueEnvelope, type CharacterState, type Viseme } from "@tutor/contracts";

import {
  CharacterStage,
  MOUTH_STRIP_URL,
  characterHasMouth,
  characterStageAttributes,
  mouthCellPosition,
} from "@/components/tutor/CharacterStage";
import { MOUTH_SHAPES, REST_SHAPE, type MouthShape } from "@/lib/ui/lipSync";
import {
  applyCharacterCue,
  AudioSegmentClock,
  characterCueVerdict,
  type CharacterController,
} from "@/components/tutor/ThreeClockSyncManager";
import {
  CHARACTER_STATE,
  DEFAULT_CHARACTER_PROFILE,
  TURN_STATE,
  characterArtworkUrl,
  resolveCharacterProfile,
  useTutorSessionStore,
} from "@/store/useTutorSessionStore";

const SESSION_ID = "11111111-1111-4111-8111-111111111111";
const SEG = "seg_1";
const ORIGIN = "1723370000000000";

/** One viseme's span in the fixture cue. A mouth shape, unrelated to any shared limit. */
const VISEME_US = BigInt(120_000);

function tag(durationUs = "4000000") {
  return {
    kind: "AUDIO_SYNC_TAG",
    topic: "tutor.audio.sync.v1",
    sessionId: SESSION_ID,
    audioSegmentId: SEG,
    syncEpochUs: ORIGIN,
    durationUs,
  } as const;
}

function cue(over: Partial<CharacterCueEnvelope> = {}): CharacterCueEnvelope {
  return {
    kind: "CHARACTER_CUE",
    topic: "tutor.character.v1",
    sessionId: SESSION_ID,
    audioSegmentId: SEG,
    syncEpochUs: ORIGIN,
    state: CHARACTER_STATE.speaking,
    visemes: [
      { visemeId: "A", startUs: ORIGIN, endUs: String(BigInt(ORIGIN) + VISEME_US) },
      {
        visemeId: "MBP",
        startUs: String(BigInt(ORIGIN) + VISEME_US),
        endUs: String(BigInt(ORIGIN) + VISEME_US + VISEME_US),
      },
    ],
    ...over,
  };
}

/** Records what the mouth was actually told to do. */
function recordingController() {
  const states: CharacterState[] = [];
  const visemeRuns: (readonly Viseme[])[] = [];
  const controller: CharacterController = {
    setState(state) {
      states.push(state);
    },
    applyVisemes(visemes) {
      visemeRuns.push(visemes);
    },
    setMouth() {},
    setVoiceMeter() {},
    speakWords() {},
  };
  return { controller, states, visemeRuns };
}

/**
 * One release pass over the cue queue, byte for byte what `ThreeClockSyncManager`'s
 * `pass()` does for cues. Returns how many cues were released.
 */
function drainAndApply(clock: AudioSegmentClock, controller: CharacterController, nowMs = 0): number {
  const state = useTutorSessionStore.getState();
  const released = state.drainCueQueue({
    where: (item) =>
      characterCueVerdict(item.envelope, {
        clock,
        lastBargeInEpochUs: state.lastBargeInEpochUs,
        nowMs,
      }) === "runnable",
  });
  for (const item of released) {
    applyCharacterCue(item.envelope, controller);
  }
  return released.length;
}

beforeEach(() => {
  useTutorSessionStore.getState().resetSession();
});

describe("W2-T15 acceptance: a cue whose segment has not started does not apply", () => {
  it("holds an announced-but-silent segment's cue in the queue and leaves the mouth alone", () => {
    const clock = new AudioSegmentClock();
    clock.register(tag());
    const { controller, states, visemeRuns } = recordingController();

    useTutorSessionStore.getState().enqueueCharacterCue(cue());

    expect(characterCueVerdict(cue(), { clock, lastBargeInEpochUs: null, nowMs: 0 })).toBe(
      "segment_not_started",
    );
    expect(drainAndApply(clock, controller)).toBe(0);
    // Still queued — a gated cue waits, it is not dropped.
    expect(useTutorSessionStore.getState().cueQueue).toHaveLength(1);
    // And nothing moved: not the store's state, not the controller.
    expect(useTutorSessionStore.getState().characterState).toBe(CHARACTER_STATE.idle);
    expect(states).toEqual([]);
    expect(visemeRuns).toEqual([]);
  });

  it("releases the same cue once the segment is audible", () => {
    const clock = new AudioSegmentClock();
    clock.register(tag());
    const { controller, states, visemeRuns } = recordingController();
    useTutorSessionStore.getState().enqueueCharacterCue(cue());

    expect(drainAndApply(clock, controller)).toBe(0);
    clock.markPlaying(SEG, 0);
    expect(drainAndApply(clock, controller)).toBe(1);

    expect(useTutorSessionStore.getState().cueQueue).toHaveLength(0);
    expect(useTutorSessionStore.getState().characterState).toBe(CHARACTER_STATE.speaking);
    expect(states).toEqual([CHARACTER_STATE.speaking]);
    expect(visemeRuns).toHaveLength(1);
    expect(visemeRuns[0]).toHaveLength(2);
  });

  it("uses the ink's gate, not a gate of its own — same verdict for the same segment", () => {
    const clock = new AudioSegmentClock();
    clock.register(tag());
    const context = { clock, lastBargeInEpochUs: null, nowMs: 0 };
    // Mid-segment epoch: the fine-grained playhead test, inherited unchanged.
    const midSegment = String(BigInt(ORIGIN) + BigInt(1000 * 1000));
    clock.markPlaying(SEG, 0);
    expect(characterCueVerdict({ audioSegmentId: SEG, syncEpochUs: midSegment }, context)).toBe(
      "waiting_for_playhead",
    );
    expect(
      characterCueVerdict({ audioSegmentId: SEG, syncEpochUs: midSegment }, { ...context, nowMs: 1000 - LIMITS.canvas.skewEarlyMs }),
    ).toBe("runnable");
  });

  it("refuses a cue at or before the last barge-in even on an audible segment", () => {
    const clock = new AudioSegmentClock();
    clock.register(tag());
    clock.markPlaying(SEG, 0);
    const { controller, states } = recordingController();

    // A cue that arrives AFTER the barge-in was recorded, carrying a stale epoch:
    // the queue drop cannot catch it, so the gate has to.
    useTutorSessionStore.getState().registerBargeIn(ORIGIN);
    useTutorSessionStore.getState().enqueueCharacterCue(cue());

    expect(
      characterCueVerdict(cue(), { clock, lastBargeInEpochUs: ORIGIN, nowMs: 0 }),
    ).toBe("stale_after_barge_in");
    expect(drainAndApply(clock, controller)).toBe(0);
    expect(states).toEqual([]);
  });

  it("drops a queued cue outright when the barge-in lands while it waits", () => {
    const clock = new AudioSegmentClock();
    clock.register(tag());
    useTutorSessionStore.getState().enqueueCharacterCue(cue());
    expect(useTutorSessionStore.getState().cueQueue).toHaveLength(1);

    const dropped = useTutorSessionStore.getState().registerBargeIn(ORIGIN);
    expect(dropped.cues).toBe(1);
    expect(useTutorSessionStore.getState().cueQueue).toHaveLength(0);
  });
});

describe("W2-T15: the character profile loads per tenant (BP11 §4.2)", () => {
  it("ships one portrait: the tenant default's photo, with no gender variant", () => {
    expect(DEFAULT_CHARACTER_PROFILE.artworkUrl).toBe("/teacher-avatar.png");
    useTutorSessionStore.getState().setCharacterProfileId(null);
    expect(useTutorSessionStore.getState().characterProfile).toBe(DEFAULT_CHARACTER_PROFILE);
  });

  it("resolves a missing characterProfileId to the tenant default", () => {
    expect(resolveCharacterProfile(null)).toBe(DEFAULT_CHARACTER_PROFILE);
    expect(resolveCharacterProfile("")).toBe(DEFAULT_CHARACTER_PROFILE);
    expect(DEFAULT_CHARACTER_PROFILE.artworkAssetId).toBeNull();
  });

  it("keeps the requested id when the profile is not in the catalogue yet", () => {
    const resolved = resolveCharacterProfile("tcy-lead-tutor");
    expect(resolved.id).toBe("tcy-lead-tutor");
    // Visible fallback, not a silent one: the artwork is still the placeholder.
    expect(resolved.artworkUrl).toBe(DEFAULT_CHARACTER_PROFILE.artworkUrl);
  });

  it("stores the id and the resolved profile in one action so they cannot drift", () => {
    useTutorSessionStore.getState().setCharacterProfileId("tcy-lead-tutor");
    const state = useTutorSessionStore.getState();
    expect(state.characterProfileId).toBe("tcy-lead-tutor");
    expect(state.characterProfile.id).toBe("tcy-lead-tutor");

    useTutorSessionStore.getState().resetSession();
    expect(useTutorSessionStore.getState().characterProfile).toBe(DEFAULT_CHARACTER_PROFILE);
  });

  it("reads stored artwork through the server-side asset route, never a bucket URL", () => {
    const url = characterArtworkUrl("asset with/space");
    expect(url.startsWith("/api/assets/")).toBe(true);
    expect(url).not.toContain("://");
    expect(url).toContain("%20");
  });

  it("renders the profile's artwork and names the profile on the element", () => {
    const controllerRef = createRef<CharacterController | null>();
    const markup = renderToStaticMarkup(<CharacterStage controllerRef={controllerRef} />);
    expect(markup).toContain(`src="${DEFAULT_CHARACTER_PROFILE.artworkUrl}"`);
    expect(markup).toContain(`data-character-profile="${DEFAULT_CHARACTER_PROFILE.id}"`);
  });
});

describe("the avatar ring reads the character's state from the element", () => {
  it("carries the speaking state as the class and data attribute the ring CSS keys on", () => {
    const attributes = characterStageAttributes(CHARACTER_STATE.speaking, TURN_STATE.speaking);
    expect(attributes.className).toBe(`character character--${CHARACTER_STATE.speaking}`);
    expect(attributes["data-character-state"]).toBe(CHARACTER_STATE.speaking);
    expect(attributes["aria-label"]).toBe("Tutor is speaking");
  });

  it("carries the turn state so thinking and judging can colour the ring gold", () => {
    for (const turn of [TURN_STATE.thinking, TURN_STATE.judging]) {
      const attributes = characterStageAttributes(CHARACTER_STATE.idle, turn);
      expect(attributes["data-turn-state"]).toBe(turn);
      // Thinking is chrome: the character itself stays in one of its three states.
      expect(attributes["data-character-state"]).toBe(CHARACTER_STATE.idle);
      expect(attributes.className).toBe(`character character--${CHARACTER_STATE.idle}`);
    }
  });

  it("renders those attributes on the element the CSS selects", () => {
    const markup = renderToStaticMarkup(<CharacterStage controllerRef={createRef<CharacterController | null>()} className="extra" />);
    const { className, ...rest } = characterStageAttributes(
      useTutorSessionStore.getInitialState().characterState,
      useTutorSessionStore.getInitialState().turnState,
      "extra",
    );
    expect(markup).toContain(`class="${className}"`);
    for (const [name, value] of Object.entries(rest)) expect(markup).toContain(`${name}="${value}"`);
  });

  it("draws the face and its mouth strip at rest, and no meter or badge", () => {
    const markup = renderToStaticMarkup(<CharacterStage controllerRef={createRef<CharacterController | null>()} />);
    expect(markup).not.toContain("<svg");
    expect(markup).not.toContain("character__voice");
    expect(markup).not.toContain("character__orbit");
    expect(markup.match(/<img /g)).toHaveLength(1);
    expect(markup).toContain('decoding="async"');
    // The mouth: one layer showing the rest cell of the strip, one fade layer behind it.
    expect(markup.match(/character__mouth/g)).toHaveLength(3);
    expect(markup).toContain(`data-shape="${REST_SHAPE}"`);
    expect(markup).toContain(`background-image:url(${MOUTH_STRIP_URL})`);
    expect(markup).toContain(`background-position:${mouthCellPosition(REST_SHAPE)}`);
  });

  it("gives a tenant portrait from the asset store no mouth: the sheet fits only the built-in face", () => {
    // A server render always shows the store's initial state, so the rule is tested
    // on the function the stage renders from.
    expect(characterHasMouth(DEFAULT_CHARACTER_PROFILE)).toBe(true);
    expect(characterHasMouth(resolveCharacterProfile("unknown-tenant-profile"))).toBe(true);
    expect(characterHasMouth({ artworkAssetId: "asset-1" })).toBe(false);
  });

  it("steps the strip one cell per shape, from the first cell to the last", () => {
    expect(mouthCellPosition(MOUTH_SHAPES[0] as MouthShape)).toBe("0.0000% 0%");
    expect(mouthCellPosition(MOUTH_SHAPES[MOUTH_SHAPES.length - 1] as MouthShape)).toBe("100.0000% 0%");
    const positions = new Set(MOUTH_SHAPES.map((shape) => mouthCellPosition(shape)));
    expect(positions.size).toBe(MOUTH_SHAPES.length);
  });
});
