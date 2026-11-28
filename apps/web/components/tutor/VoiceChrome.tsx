"use client";

/**
 * W1-T22 — the chrome strip: mic, state, end session.
 *
 * BP9's Week 1 bar is "basic layout; mic button; audio plays; placeholder board",
 * and BP9 §2.2 gives this zone the bottom 15% of a phone screen. It is chrome, not
 * a control panel: one primary action, one destructive action, and a line of text
 * that says what the tutor is doing.
 *
 * THE TWO FSMs ARE NOT THE SAME FSM. BP9 §3.2 is explicit — the character has
 * exactly `LIMITS.enums.characterState` (`idle | listening | speaking`), while the
 * session has `LIMITS.enums.turnState`, which additionally carries `thinking`,
 * `drawing`, `judging`, `interrupted` and `ended`. Those extra members are rendered
 * HERE, as chrome. They must never become a fourth mouth state; that is the
 * mistake this split exists to prevent.
 *
 * NO PRAISE IS RENDERED, EVER. `praiseAllowed` is computed in the worker
 * (`tutor_agent.praise`) and carried on JUDGEMENT. This component shows a neutral
 * label for what happened and no congratulation at all, so there is no client-side
 * path by which a wrong answer can be praised.
 *
 * Every state name below is a property lookup on `TURN_STATE`, so a member renamed
 * in `packages/contracts/limits.json` is a compile error rather than a label that
 * silently stops matching.
 */
import { LIMITS, type JudgementAction, type TurnState } from "@tutor/contracts";
import {
  CONNECTION_STATUS,
  TURN_STATE,
  type ConnectionStatus,
} from "@/store/useTutorSessionStore";

/** What the strip says the tutor is doing. BP9 §3.2's chrome column. */
const TURN_HINT: Readonly<Record<TurnState, string>> = Object.freeze({
  [TURN_STATE.listening]: "Listening…",
  [TURN_STATE.thinking]: "Thinking…",
  [TURN_STATE.speaking]: "Tutor is speaking — you can interrupt naturally",
  [TURN_STATE.drawing]: "Writing on the board — you can interrupt naturally",
  [TURN_STATE.interrupted]: "Go ahead",
  [TURN_STATE.judging]: "Checking your answer…",
  [TURN_STATE.ended]: "Session ended",
});

/** BP9 §8.1. Reconnect is the SDK's job; saying so is ours. */
const CONNECTION_HINT: Readonly<Record<ConnectionStatus, string | null>> = Object.freeze({
  [CONNECTION_STATUS.idle]: null,
  [CONNECTION_STATUS.initializing]: "Preparing your session…",
  [CONNECTION_STATUS.connecting]: "Connecting…",
  [CONNECTION_STATUS.connected]: null,
  [CONNECTION_STATUS.reconnecting]: "Reconnecting…",
  [CONNECTION_STATUS.disconnected]: "Disconnected",
  [CONNECTION_STATUS.failed]: "Connection lost. Your notes are saved.",
});

/**
 * Neutral labels for the last JUDGEMENT. Read them aloud and none of them is a
 * congratulation: `accept` says the answer was accepted, not that it was brilliant.
 */
const [ACCEPT, HINT, RETRY, CORRECT] = LIMITS.enums.judgementAction;

const JUDGEMENT_LABEL: Readonly<Record<JudgementAction, string>> = Object.freeze({
  [ACCEPT]: "Answer accepted",
  [HINT]: "Hint coming",
  [RETRY]: "Try that again",
  [CORRECT]: "Correction coming",
});

export interface VoiceChromeProps {
  connection: ConnectionStatus;
  turnState: TurnState;
  /** Has the student granted the mic and joined? Until then there is one button. */
  micGranted: boolean;
  micMuted: boolean;
  /** A join or a device call is in flight. */
  busy: boolean;
  lastJudgement: JudgementAction | null;
  error: string | null;
  onEnableMic: () => void;
  onToggleMute: () => void;
  onEndSession: () => void;
}

export function VoiceChrome({
  connection,
  turnState,
  micGranted,
  micMuted,
  busy,
  lastJudgement,
  error,
  onEnableMic,
  onToggleMute,
  onEndSession,
}: VoiceChromeProps) {
  const ended = turnState === TURN_STATE.ended;
  const status = CONNECTION_HINT[connection] ?? TURN_HINT[turnState];

  return (
    <footer className="chrome">
      {/*
       * One live region for the whole strip (BP9 §9.2): a screen reader hears the
       * tutor's state change once, politely, instead of once per element.
       */}
      <p className="chrome__status" aria-live="polite">
        <span className={`chrome__dot chrome__dot--${turnState}`} aria-hidden="true" />
        {status}
        {lastJudgement !== null && !ended ? (
          <span className="chrome__judgement"> · {JUDGEMENT_LABEL[lastJudgement]}</span>
        ) : null}
      </p>

      {error !== null ? (
        <p className="chrome__error" role="alert">
          {error}
        </p>
      ) : null}

      <div className="chrome__actions">
        {!micGranted ? (
          /*
           * BP9 §1.2: one button, no settings menu, and no camera request — this
           * product publishes no media track but audio. It is also the user gesture
           * iOS Safari requires before `getUserMedia` and before audio will play
           * at all (BP9 §7.1), which is why joining hangs off it.
           */
          <button
            type="button"
            className="chrome__mic chrome__mic--grant"
            onClick={onEnableMic}
            disabled={busy}
            aria-label="Allow microphone and start the session"
          >
            <span className="chrome__icon" aria-hidden="true">
              🎤
            </span>
            {busy ? "Starting…" : "Allow microphone"}
          </button>
        ) : (
          <button
            type="button"
            className={`chrome__mic${micMuted ? " chrome__mic--muted" : ""}`}
            onClick={onToggleMute}
            disabled={ended || busy}
            aria-pressed={!micMuted}
            aria-label={
              micMuted
                ? "Unmute your microphone"
                : "Mute your microphone"
            }
          >
            <span className="chrome__icon" aria-hidden="true">
              {micMuted ? "🔇" : "🎤"}
            </span>
            {micMuted ? "Unmute" : "Mic on · Mute"}
          </button>
        )}

        <button
          type="button"
          className="chrome__end"
          onClick={onEndSession}
          disabled={ended || !micGranted}
          aria-label="End the session"
        >
          <span className="chrome__icon" aria-hidden="true">
            ✕
          </span>
          End
        </button>
      </div>
    </footer>
  );
}

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W1-T22): what joins this strip later                     */
/* -------------------------------------------------------------------------- */
/*
 * Week 2 adds the upload button (BP9 §5) beside the mic — photo, screenshot, short
 * PDF or text, and nothing past that boundary: no handwritten-question OCR, no
 * interpretation of student ink, no maths extraction. Week 5 adds the notes
 * download (BP9 §6) and the reconnect overlay (BP9 §8).
 *
 * Two rules bind whatever lands here. The strip renders `LIMITS.enums.turnState`
 * and never invents a member — a new session state is a contract change in
 * `packages/contracts`, not a new string in this file. And no control here may
 * congratulate: judgement copy is the worker's (`tutor_agent.praise`), gated on
 * `praiseAllowed`, and `.agents/hooks/verify-praise-gate.py` exists because that is
 * the rule most easily broken by a well-meaning UI.
 */
