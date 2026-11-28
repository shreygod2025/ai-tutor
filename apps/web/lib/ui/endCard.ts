import type { EndReason } from "@tutor/contracts";

/**
 * What the learner is shown when the lesson ends, by why it ended (`TURN_STATE ended`
 * with `reason` from `LIMITS.enums.endReason`, and `resumable`). A lesson that can go on
 * offers Rejoin, which reloads the session page: the web app reopens the session before
 * its deadline and the tutor carries on where it stopped.
 */
export interface EndCard {
  readonly title: string;
  readonly body: string;
  /** The lesson can go on from where it stopped: the card offers Rejoin. */
  readonly rejoin: boolean;
}

const OVER = "Your notes from this lesson are ready.";
const SO_FAR = "Your notes so far are ready to download.";
const CARRY_ON = "Rejoin to carry on from where you stopped.";

/** One entry per end reason: a reason added to the contract is a compile error here. */
const CARDS: Record<EndReason, (resumable: boolean) => EndCard> = {
  completed: () => ({
    title: "Lesson complete",
    body: `That’s everything for today. ${OVER}`,
    rejoin: false,
  }),
  student: () => ({ title: "Lesson ended", body: `You left the lesson. ${SO_FAR}`, rejoin: false }),
  timeout: () => ({
    title: "Time’s up",
    body: `This lesson’s time is over. ${OVER}`,
    rejoin: false,
  }),
  cost_cap: () => ({
    title: "Lesson stopped",
    body: `This lesson has gone as far as it can today. ${SO_FAR}`,
    rejoin: false,
  }),
  no_reply: () => ({
    title: "Lesson ended",
    body: `The lesson ended because we did not hear from you. ${SO_FAR}`,
    rejoin: false,
  }),
  error: (resumable) =>
    resumable
      ? {
          title: "Lesson paused",
          body: `Something went wrong on our side. ${CARRY_ON}`,
          rejoin: true,
        }
      : {
          title: "Lesson stopped",
          body: `Something went wrong on our side, so the lesson has stopped. ${SO_FAR}`,
          rejoin: false,
        },
  voice_unavailable: (resumable) => ({
    title: "Tutor unavailable",
    body: resumable
      ? `Your tutor’s voice is not answering right now. ${CARRY_ON}`
      : `Your tutor’s voice is not answering right now. ${SO_FAR}`,
    rejoin: resumable,
  }),
  disconnected: () => ({
    title: "Connection lost",
    body: `Your connection to the lesson dropped. ${CARRY_ON}`,
    rejoin: true,
  }),
};

/** The card for an ended lesson. A missing reason reads as a plain end, never as complete. */
export function endCard(reason: EndReason | undefined, resumable: boolean | undefined): EndCard {
  if (reason === undefined) return { title: "Lesson ended", body: SO_FAR, rejoin: false };
  return CARDS[reason](resumable === true);
}
