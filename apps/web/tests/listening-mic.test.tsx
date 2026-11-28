/**
 * TCY 12 Nov, point 16: "Unclear when the microphone is listening or the student should
 * answer." The mic says whose turn it is: plain while the tutor has the floor, a soft glow
 * while it listens, and "Your turn" with a slow pulse when the tutor has handed the floor
 * over (`TURN_STATE.learnerTurn`).
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";
import { LIMITS, type TurnState } from "@tutor/contracts";

import { ListeningMic, MIC_CUE_LABEL, micCue, type MicCueInput } from "@/components/tutor/ListeningMic";
import { TURN_STATE, useTutorSessionStore } from "@/store/useTutorSessionStore";

const live: MicCueInput = {
  joined: true, tutorHere: true, paused: false, mediaHolding: false, micMuted: false,
  turnState: TURN_STATE.listening, learnerTurn: false,
};

afterEach(() => useTutorSessionStore.getState().resetSession());

describe("whose turn the mic shows", () => {
  it("says it is the learner's turn only when the tutor listens and has handed them the floor", () => {
    expect(micCue({ ...live, learnerTurn: true })).toBe("your_turn");
    expect(micCue(live)).toBe("listening");
    // Only `listening` carries the learner's turn; any other state is the tutor's.
    for (const state of LIMITS.enums.turnState as readonly TurnState[]) {
      if (state === TURN_STATE.listening) continue;
      expect(micCue({ ...live, turnState: state, learnerTurn: true })).not.toBe("your_turn");
    }
  });

  it("is plain while the tutor speaks, thinks, writes or judges, and glows while the learner cuts in", () => {
    for (const state of [TURN_STATE.speaking, TURN_STATE.thinking, TURN_STATE.drawing, TURN_STATE.judging]) {
      expect(micCue({ ...live, turnState: state })).toBe("tutor");
    }
    expect(micCue({ ...live, turnState: TURN_STATE.interrupted })).toBe("listening");
  });

  it("says to unmute when the learner's turn comes with the mic muted", () => {
    expect(micCue({ ...live, micMuted: true, learnerTurn: true })).toBe("muted_turn");
    expect(micCue({ ...live, micMuted: true })).toBe("muted");
    expect(micCue({ ...live, micMuted: true, turnState: TURN_STATE.speaking })).toBe("muted");
  });

  it("shows nothing before the room is joined, without the tutor, while paused, under a clip, or at the end", () => {
    const yours = { ...live, learnerTurn: true };
    expect(micCue({ ...yours, joined: false })).toBe("off");
    expect(micCue({ ...yours, tutorHere: false })).toBe("off");
    expect(micCue({ ...yours, paused: true })).toBe("off");
    expect(micCue({ ...yours, mediaHolding: true })).toBe("off");
    expect(micCue({ ...yours, turnState: TURN_STATE.ended })).toBe("off");
  });
});

describe("the store keeps the learner's turn with the turn state", () => {
  it("sets it from listening, keeps it through a listening that does not say, and ends it on any other state", () => {
    const store = useTutorSessionStore.getState();
    expect(useTutorSessionStore.getState().learnerTurn).toBe(false);
    store.setTurnState(TURN_STATE.listening, true);
    expect(useTutorSessionStore.getState().learnerTurn).toBe(true);
    // The agent's own `listening` arrives too; it does not take the turn back.
    store.setTurnState(TURN_STATE.listening);
    expect(useTutorSessionStore.getState().learnerTurn).toBe(true);
    store.setTurnState(TURN_STATE.thinking, true);
    expect(useTutorSessionStore.getState().learnerTurn).toBe(false);
    store.setTurnState(TURN_STATE.listening);
    expect(useTutorSessionStore.getState().learnerTurn).toBe(false);
    store.setTurnState(TURN_STATE.listening, true);
    store.setTurnState(TURN_STATE.listening, false);
    expect(useTutorSessionStore.getState().learnerTurn).toBe(false);
  });
});

describe("the mic on screen", () => {
  const render = (cue: Parameters<typeof ListeningMic>[0]["cue"], micMuted = false) =>
    renderToStaticMarkup(<ListeningMic cue={cue} micMuted={micMuted} disabled={false} onToggle={() => {}} />);

  it("puts Your turn under the mic in a polite status region the mic points to", () => {
    const html = render("your_turn");
    expect(html).toContain('data-turn-cue="your_turn"');
    expect(html).toContain(">Your turn<");
    expect(html).toContain('role="status"');
    const described = /aria-describedby="([^"]+)"/.exec(html)?.[1];
    expect(described).toBeTruthy();
    expect(html).toContain(`id="${described}"`);
    expect(html).toContain('aria-label="Mute microphone"');
  });

  it("says nothing under the mic while the tutor has the floor", () => {
    const html = render("tutor");
    expect(html).toContain('data-shown="false"');
    expect(html).not.toContain("Your turn");
    expect(html).not.toContain("Listening");
  });

  it("names every cue in words, and keeps the unmute control on a muted turn", () => {
    expect(render("listening")).toContain(">Listening<");
    const muted = render("muted_turn", true);
    expect(muted).toContain(">Unmute to answer<");
    expect(muted).toContain('aria-label="Unmute microphone"');
    expect(muted).toContain('data-muted="true"');
    for (const cue of ["listening", "your_turn", "muted", "muted_turn"] as const) expect(MIC_CUE_LABEL[cue]).not.toBe("");
  });
});
