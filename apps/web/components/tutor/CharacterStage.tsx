"use client";

/**
 * The character: the tutor as drawn, head and shoulders, a glow that says what the tutor
 * is doing, and a mouth that moves with her voice.
 *
 * EXACTLY THREE STATES. `LIMITS.enums.characterState` is `idle | listening |
 * speaking` and this component adds no fourth one — no `thinking`, no `waiting`.
 * BP9 §3.2 is explicit that session chrome follows `TURN_STATE` while the
 * character follows `CHARACTER_CUE`, so `thinking` is exposed as a data attribute
 * for the CSS ring and the character itself stays in one of its three states. The
 * state members are property lookups on `CHARACTER_STATE`, never quoted strings,
 * so a member renamed in `packages/contracts/limits.json` becomes a compile error.
 *
 * THE MOUTH IS A SPRITE. The face (`teacher-avatar.png`) is the rest frame of the
 * viseme sheet TCY drew; `teacher-mouths.png` is a strip of the twelve mouth cells
 * cut from the same frames at the same scale, and `lib/character/mouthSheet.json`
 * says where on the face the strip sits. Both files come from
 * `scripts/build-character-sprites.mjs`. Showing a shape is moving the strip's
 * background position; a change cross-fades the previous cell out over
 * `LIMITS.character.transitionMinMs`. Only the built-in artwork has a sheet: a
 * tenant portrait from the asset store gets the ring and no mouth.
 *
 * THREE MOUTH SOURCES, ONE PRIORITY. `applyVisemes` plays a timed track from a
 * released `CHARACTER_CUE`, when one ever carries visemes. `setMouth` takes the
 * shape the voice meter (`lib/ui/useVoiceLevel.ts`) heard in the audio this frame,
 * which is what moves the mouth wherever the browser can measure the voice, since the
 * session voice reports no timings. Where it cannot (no Web Audio, an audio context
 * the browser keeps suspended, an analyser that hears nothing), the meter says so
 * (`setVoiceMeter(false)`) and `speakWords` moves the mouth from each tutor caption's
 * new words, which the worker releases as they become audible. A cue's track wins over
 * the meter and the words; all three are ignored unless the character is `speaking`,
 * so the mouth never moves on a cue the three-clock gate has not released. When the
 * mouth is held shut over a shape, the reason is logged once per stretch
 * (`mouth.blocked`, `mouthBlockReason`), and a change of source is logged as
 * `mouth.source`, so a still mouth over a speaking voice is never a mystery.
 *
 * THE MOUTH NEVER LEADS THE VOICE. This component owns no clock of its own. Its
 * state changes only when `ThreeClockSyncManager` (`LIMITS.paths.threeClockSyncManager`)
 * calls `setState`, once the cue's audio segment has actually started playing and
 * its epoch has survived the last barge-in; the meter's shapes come from sound
 * already at the speaker, and the words from the worker's playout of the voice.
 */
import { LIMITS, type CharacterState, type TurnState, type Viseme } from "@tutor/contracts";
import React from "react";
import { useEffect, useRef, type CSSProperties, type RefObject } from "react";

import type { CharacterController } from "@/components/tutor/ThreeClockSyncManager";
import sheet from "@/lib/character/mouthSheet.json";
import {
  REST_SHAPE,
  mouthKeyframes,
  shapeAt,
  wordKeyframes,
  type MouthShape,
} from "@/lib/ui/lipSync";
import { tutorLog } from "@/lib/ui/log";
import {
  CHARACTER_STATE,
  TURN_STATE,
  selectCharacterProfile,
  selectCharacterState,
  selectTurnState,
  useTutorSessionStore,
  type CharacterProfile,
} from "@/store/useTutorSessionStore";

export interface CharacterStageProps {
  /**
   * Populated with this stage's controller on mount and cleared on unmount. Pass
   * the same ref to `ThreeClockSyncManager.characterControllerRef` — that manager
   * is the only thing permitted to drive the character's state.
   */
  controllerRef: RefObject<CharacterController | null>;
  className?: string;
}

/** The mouth strip, beside the face in `public/`. */
export const MOUTH_STRIP_URL = "/teacher-mouths.png";

/** BP9 §9.1: the character is an image with a spoken-word label, not decoration. */
const STATE_LABEL: Readonly<Record<CharacterState, string>> = Object.freeze({
  [CHARACTER_STATE.idle]: "Tutor is idle",
  [CHARACTER_STATE.listening]: "Tutor is listening",
  [CHARACTER_STATE.speaking]: "Tutor is speaking",
});

/**
 * What the element says about the tutor, as the CSS ring reads it: the state class
 * (`.character--speaking` turns the ring blue) and the turn-state attribute
 * (`thinking` / `judging` turn it gold). Pure, so the mapping is testable without
 * a DOM — a server render always shows the store's initial state.
 */
export function characterStageAttributes(
  characterState: CharacterState,
  turnState: TurnState,
  className?: string,
): {
  readonly className: string;
  readonly "data-character-state": CharacterState;
  readonly "data-turn-state": TurnState;
  readonly "aria-label": string;
} {
  return {
    className: `character character--${characterState}${className ? ` ${className}` : ""}`,
    "data-character-state": characterState,
    "data-turn-state": turnState,
    "aria-label": STATE_LABEL[characterState],
  };
}

/**
 * The strip's background position for a shape. The strip is `cells` wide and the
 * layer one cell wide, so percentage positioning steps one cell per `1 / (cells - 1)`.
 */
export function mouthCellPosition(shape: MouthShape): string {
  const cells = sheet.shapes.length;
  const index = Math.max(0, sheet.shapes.indexOf(shape));
  const share = cells > 1 ? index / (cells - 1) : 0;
  return `${(share * 100).toFixed(4)}% 0%`;
}

/**
 * The figure keeps the sheet's own aspect ratio, so the mouth fractions land on her lips.
 * A tenant portrait has no sheet and keeps whatever shape its image has.
 */
export function figureStyle(hasMouth: boolean): CSSProperties {
  if (!hasMouth) {
    return {};
  }
  return { "--figure-ratio": `${sheet.frame.width} / ${sheet.frame.height}` } as CSSProperties;
}

/** Where the mouth layer sits on the face and how the strip is sized into it. */
export function mouthLayerStyle(shape: MouthShape): CSSProperties {
  return {
    left: `${(sheet.mouth.left * 100).toFixed(2)}%`,
    top: `${(sheet.mouth.top * 100).toFixed(2)}%`,
    width: `${(sheet.mouth.width * 100).toFixed(2)}%`,
    height: `${(sheet.mouth.height * 100).toFixed(2)}%`,
    backgroundImage: `url(${MOUTH_STRIP_URL})`,
    backgroundSize: `${sheet.shapes.length * 100}% 100%`,
    backgroundPosition: mouthCellPosition(shape),
  };
}

/**
 * Whether a profile's artwork has the mouth strip: only the built-in face does. The
 * strip was cut from that face's own sheet; over a tenant portrait from the asset
 * store it would sit on the wrong pixels.
 */
export function characterHasMouth(profile: Pick<CharacterProfile, "artworkAssetId">): boolean {
  return profile.artworkAssetId === null;
}

/** Why the meter's shape is not drawn, as `mouth.blocked` names it. */
export type MouthBlockReason = "noSheet" | "ended" | "notSpeaking";

/**
 * The whole of the mouth's gate, pure so it is testable without a DOM: the artwork has
 * no mouth strip, the lesson has ended, or the character is not `speaking` (no released
 * speaking cue since the last barge-in or rest cue). Null when the mouth may move.
 */
export function mouthBlockReason(input: {
  readonly hasMouth: boolean;
  readonly characterState: CharacterState;
  readonly turnState: TurnState;
}): MouthBlockReason | null {
  if (!input.hasMouth) {
    return "noSheet";
  }
  if (input.turnState === TURN_STATE.ended) {
    return "ended";
  }
  if (input.characterState !== CHARACTER_STATE.speaking) {
    return "notSpeaking";
  }
  return null;
}

/** Where a timed track came from: a released cue's visemes, or the words being heard. */
type TrackSource = "cue" | "words";

/** A timed track in flight: its keyframes, when it started on the frame clock, and its source. */
interface MouthTrack {
  readonly frames: ReturnType<typeof mouthKeyframes>;
  readonly startedAtMs: number;
  readonly source: TrackSource;
}

/** What moved the mouth last, as `mouth.source` names it. */
export type MouthSource = "voice" | "words";

/** What a controller draws on and plays its tracks by: the stage's DOM, or a test's fakes. */
export interface CharacterStageEnvironment {
  /** Show a shape on the face. Called only when the shape changes. */
  draw(shape: MouthShape): void;
  /** The frame clock timed tracks play on; null where nothing animates (a server render). */
  readonly frames: { request(callback: () => void): number; cancel(handle: number): void } | null;
  /** A monotonic clock in milliseconds. */
  now(): number;
}

/**
 * The character's controller: the one surface `ThreeClockSyncManager`, the voice meter
 * and the captions move the character through. Pure of the DOM, so its rules are
 * testable without one.
 *
 * Three mouth sources, one priority: a released cue's timed track (`applyVisemes`), then
 * the meter's shape (`setMouth`) while the meter hears the voice, then the words as each
 * becomes audible (`speakWords`) while it does not. All are ignored unless the character
 * is `speaking`.
 */
export function createCharacterController(
  options: { readonly hasMouth: boolean; readonly visemeMap: Readonly<Record<string, string>> | null },
  environment: CharacterStageEnvironment,
): CharacterController & { dispose(): void } {
  const { hasMouth, visemeMap } = options;
  let shown: MouthShape = REST_SHAPE;
  let track: MouthTrack | null = null;
  let frame: number | null = null;
  /** The meter hears the voice: its shapes move the mouth and the words do not. */
  let meterLive = false;
  /** `mouth.blocked` is written once per stretch of blocked voice, not per frame. */
  let blockedLogged: MouthBlockReason | null = null;
  /** `mouth.source` is written when the mouth's source changes, not per word. */
  let source: MouthSource | null = null;

  function show(next: MouthShape): void {
    if (next === shown) {
      return;
    }
    shown = next;
    environment.draw(next);
  }

  function stopTrack(): void {
    track = null;
    if (frame !== null) {
      environment.frames?.cancel(frame);
      frame = null;
    }
  }

  function tickTrack(): void {
    frame = null;
    if (track === null) {
      return;
    }
    const shape = shapeAt(track.frames, environment.now() - track.startedAtMs);
    if (shape === null) {
      stopTrack();
      show(REST_SHAPE);
      return;
    }
    show(shape);
    frame = environment.frames?.request(tickTrack) ?? null;
  }

  function startTrack(frames: MouthTrack["frames"], from: TrackSource): void {
    stopTrack();
    track = { frames, startedAtMs: environment.now(), source: from };
    tickTrack();
  }

  /** The gate, with why it holds the mouth shut logged once per stretch (`mouth.blocked`). */
  function blocked(shape: MouthShape): boolean {
    const { characterState, turnState } = useTutorSessionStore.getState();
    const reason = mouthBlockReason({ hasMouth, characterState, turnState });
    if (reason === null) {
      blockedLogged = null;
      return false;
    }
    if (shape !== REST_SHAPE && blockedLogged !== reason) {
      blockedLogged = reason;
      const fields = { reason, shape, characterState, turnState };
      if (reason === "noSheet") tutorLog.info("mouth.blocked", fields);
      else tutorLog.warn("mouth.blocked", fields);
    }
    if (hasMouth) {
      show(REST_SHAPE);
    }
    return true;
  }

  function movedBy(next: MouthSource): void {
    if (source !== next) {
      source = next;
      tutorLog.info("mouth.source", { source: next });
    }
  }

  return {
    /**
     * The store is the one signal the ring follows: `applyCharacterCue` writes it
     * before calling here, and a barge-in writes `listening` through the same
     * path. Writing it again is a no-op; writing it from a caller that did not
     * is what keeps the class and the controller on one state. Leaving
     * `speaking` closes the mouth and drops any track.
     */
    setState(next: CharacterState): void {
      const store = useTutorSessionStore.getState();
      if (store.characterState !== next) {
        store.setCharacterState(next);
      }
      if (next !== CHARACTER_STATE.speaking) {
        stopTrack();
        show(REST_SHAPE);
      }
    },
    /**
     * A released cue's timed track. It starts now: the manager releases a cue
     * once its segment's playhead has started, inside the skew allowance, so
     * "now" is the track's first viseme to within that allowance.
     */
    applyVisemes(visemes: readonly Viseme[]): void {
      if (!hasMouth || environment.frames === null) {
        return;
      }
      const frames = mouthKeyframes(visemes, visemeMap);
      if (frames.length === 0) {
        return;
      }
      startTrack(frames, "cue");
    },
    /** The meter's shape: shown while speaking and no track is playing. */
    setMouth(shape: MouthShape): void {
      if (track !== null || blocked(shape)) {
        return;
      }
      if (shape !== REST_SHAPE) {
        movedBy("voice");
      }
      show(shape);
    },
    /** A meter that starts hearing the voice takes the mouth from the words at once. */
    setVoiceMeter(live: boolean): void {
      meterLive = live;
      if (live && track?.source === "words") {
        stopTrack();
        show(REST_SHAPE);
      }
    },
    /**
     * Words just heard, while the meter cannot hear the voice: each word's shapes in
     * turn (`wordKeyframes`), from now. The next words replace what is left of these,
     * since they are audible now; the mouth rests when the words run out before them.
     */
    speakWords(words: readonly string[]): void {
      if (!hasMouth || environment.frames === null || meterLive || track?.source === "cue") {
        return;
      }
      const frames = wordKeyframes(words);
      const first = frames[0];
      if (first === undefined || blocked(first.shape)) {
        return;
      }
      movedBy("words");
      startTrack(frames, "words");
    },
    dispose(): void {
      stopTrack();
    },
  };
}

export function CharacterStage({ controllerRef, className }: CharacterStageProps) {
  /** Rendered state drives the CSS class and the ARIA label. Nothing else. */
  const characterState = useTutorSessionStore(selectCharacterState);
  /**
   * BP9 §3.2: `thinking` is chrome, not a character state. It is exposed as a data
   * attribute so CSS can colour the ring gold while the character itself stays in
   * one of its three states.
   */
  const turnState = useTutorSessionStore(selectTurnState);
  /** W2-T15: the per-tenant profile (BP11 §4.2). */
  const profile = useTutorSessionStore(selectCharacterProfile);
  const hasMouth = characterHasMouth(profile);

  const mouthRef = useRef<HTMLDivElement | null>(null);
  const fadeRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    let drawn: MouthShape = REST_SHAPE;
    const canAnimate = typeof window !== "undefined" && typeof window.requestAnimationFrame === "function";
    const controller = createCharacterController(
      { hasMouth, visemeMap: profile.visemeMap },
      {
        /** Move the strip, with the previous cell fading out over the transition floor. */
        draw(next: MouthShape): void {
          const mouth = mouthRef.current;
          const fade = fadeRef.current;
          if (mouth !== null && fade !== null) {
            fade.style.transition = "none";
            fade.style.backgroundPosition = mouthCellPosition(drawn);
            fade.style.opacity = "1";
            // Commit the opaque previous cell before the fade starts, or it never shows.
            void fade.offsetWidth;
            fade.style.transition = `opacity ${LIMITS.character.transitionMinMs}ms linear`;
            fade.style.opacity = "0";
            mouth.style.backgroundPosition = mouthCellPosition(next);
            mouth.dataset.shape = next;
          }
          drawn = next;
        },
        frames: canAnimate
          ? {
              request: (callback) => window.requestAnimationFrame(callback),
              cancel: (handle) => window.cancelAnimationFrame(handle),
            }
          : null,
        now: () => performance.now(),
      },
    );
    controllerRef.current = controller;
    return () => {
      controller.dispose();
      if (controllerRef.current === controller) {
        controllerRef.current = null;
      }
    };
  }, [controllerRef, hasMouth, profile.visemeMap]);

  return (
    <div
      {...characterStageAttributes(characterState, turnState, className)}
      data-character-profile={profile.id}
      role="img"
      style={figureStyle(hasMouth)}
    >
      {/*
       * W2-T15: the portrait comes from the resolved profile, never from a
       * literal. `artworkUrl` is always a same-origin path — the built-in
       * face in `public/`, or the server-side asset route — so no bucket
       * URL ever reaches the browser (`docs/operations/security.md`, "Never a public URL").
       *
       * The figure is the whole frame TCY drew, head and shoulders, shown well
       * below its natural size so it stays sharp; nothing is cropped or clipped
       * (user decision, 8 Oct 2026: no circle, just the lips moving). The glow
       * that says what she is doing is CSS on the avatar container.
       */}
      <img
        className="character__portrait"
        src={profile.artworkUrl}
        alt=""
        decoding="async"
        draggable={false}
      />
      {hasMouth ? (
        <>
          {/* The previous cell, shown opaque for one frame and faded out on each change. */}
          <div
            ref={fadeRef}
            className="character__mouth character__mouth--fade"
            style={mouthLayerStyle(REST_SHAPE)}
            aria-hidden="true"
          />
          <div
            ref={mouthRef}
            className="character__mouth"
            style={mouthLayerStyle(REST_SHAPE)}
            data-shape={REST_SHAPE}
            aria-hidden="true"
          />
        </>
      ) : null}
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT: a viseme source                                         */
/* -------------------------------------------------------------------------- */
/*
 * The mouth is driven from the audio because the session voice gives no timings.
 * A voice that does — word or phoneme timestamps with its audio — should fill
 * `CHARACTER_CUE.visemes` in the worker (`publish.py`); nothing here changes, the
 * track simply takes precedence through `applyVisemes`. Three things stay fixed:
 *   - the three states stay `LIMITS.enums.characterState`. A source shipping a
 *     `thinking` pose does not earn a fourth state; BP9 §3.2 renders that as chrome.
 *   - `CharacterController` stays the entire surface, clamped by `LIMITS.character`.
 *   - NO MEDIA TRACK, in either direction. ADR-013: the character is 2D and cue
 *     driven. A runtime that wants a camera or a published track is the wrong
 *     runtime, not a reason to reopen the decision.
 */
