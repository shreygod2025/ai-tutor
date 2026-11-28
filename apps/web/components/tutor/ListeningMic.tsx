"use client";

/**
 * The learner's microphone, and whose turn it is (TCY 12 Nov, point 16: "Unclear when the
 * microphone is listening or the student should answer").
 *
 * The microphone is open all lesson, so the learner can interrupt; what changes is who has
 * the floor. While the tutor speaks or thinks the mic is plain. While the tutor listens it
 * glows softly. When the tutor has handed the floor over (`TURN_STATE.learnerTurn`: a
 * question of its own open for their answer, or a task listening for their attempt) it
 * fills and pulses slowly, and "Your turn" shows under it. A muted mic on their turn says
 * to unmute. Reduced motion keeps the glow and drops the pulse (`globals.css`).
 *
 * Every state is a property lookup on `TURN_STATE`, so a member renamed in limits.json is a
 * compile error here, not a cue that silently stops showing.
 */
import React, { useId } from "react";
import type { TurnState } from "@tutor/contracts";
import { Mic, MicOff } from "lucide-react";

import { TURN_STATE } from "@/store/useTutorSessionStore";

/** What the mic shows. `off`: nothing to say (not joined, paused, a clip holding the mic). */
export type MicCue = "off" | "tutor" | "listening" | "your_turn" | "muted" | "muted_turn";

export interface MicCueInput {
  /** The room is joined and the microphone granted. */
  readonly joined: boolean;
  /** The tutor is in the room. */
  readonly tutorHere: boolean;
  /** The learner paused the tutor. */
  readonly paused: boolean;
  /** A lesson clip is playing and holds the microphone. */
  readonly mediaHolding: boolean;
  readonly micMuted: boolean;
  readonly turnState: TurnState;
  readonly learnerTurn: boolean;
}

export function micCue(input: MicCueInput): MicCue {
  if (!input.joined || !input.tutorHere || input.paused || input.mediaHolding || input.turnState === TURN_STATE.ended) {
    return "off";
  }
  const yours = input.turnState === TURN_STATE.listening && input.learnerTurn;
  if (input.micMuted) return yours ? "muted_turn" : "muted";
  if (yours) return "your_turn";
  // The learner speaking over the tutor (`interrupted`) is the tutor listening too.
  return input.turnState === TURN_STATE.listening || input.turnState === TURN_STATE.interrupted ? "listening" : "tutor";
}

/** The words under the mic. Empty while the tutor has the floor: the mic is plain then. */
export const MIC_CUE_LABEL: Readonly<Record<MicCue, string>> = Object.freeze({
  off: "",
  tutor: "",
  listening: "Listening",
  your_turn: "Your turn",
  muted: "Muted",
  muted_turn: "Unmute to answer",
});

export function ListeningMic({ cue, micMuted, disabled, onToggle }: {
  cue: MicCue;
  micMuted: boolean;
  disabled: boolean;
  onToggle: () => void;
}) {
  const labelId = useId();
  const label = MIC_CUE_LABEL[cue];
  return (
    <div className="lesson-dock__right lesson-turn" data-turn-cue={cue}>
      <button
        type="button"
        className="lesson-icon lesson-mic"
        data-muted={micMuted}
        data-turn-cue={cue}
        aria-label={micMuted ? "Unmute microphone" : "Mute microphone"}
        aria-describedby={labelId}
        disabled={disabled}
        onClick={onToggle}
      >
        {micMuted ? <MicOff /> : <Mic />}
      </button>
      {/* One polite live region: a screen reader hears "Your turn" once, when it begins. */}
      <span id={labelId} className="lesson-turn__cue" role="status" data-shown={label !== ""}>{label}</span>
    </div>
  );
}
