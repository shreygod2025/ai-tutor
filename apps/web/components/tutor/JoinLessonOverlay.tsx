import React from "react";
import type { LessonStatus } from "@tutor/contracts";

import { shownFailureReason } from "@/lib/lessons/learnerStatus";

interface JoinLessonOverlayProps {
  busy: boolean;
  preparing?: boolean;
  ready?: boolean;
  /** The pinned lesson's preparation: "Start lesson" waits for `ready`; `failed` ends the wait and says so. */
  lessonStatus?: LessonStatus | null;
  /** Start was pressed and the tutor has not spoken yet: the wait happens here, on the card. */
  starting?: boolean;
  /** The start has run past the usual wait: the card says so and keeps waiting. */
  slow?: boolean;
  /** The tutor's voice failed for good and the lesson was ended: the card says so. */
  voiceUnavailable?: boolean;
  /** The lesson can be picked up again where it stopped: the card offers Try again. */
  onRejoin?: () => void;
  error: string | null;
  onStart: () => void;
}

export const VOICE_UNAVAILABLE_MESSAGE =
  "The voice service is not answering, so this lesson has been stopped. Please try again in a few minutes; nothing from this lesson is lost.";

export const LESSON_FAILED_TITLE = "This lesson could not be prepared";

export const LESSON_FAILED_MESSAGE = "Please go back and try again later.";

export function JoinLessonOverlay({
  busy,
  preparing = false,
  ready = true,
  lessonStatus = null,
  starting = false,
  slow = false,
  voiceUnavailable = false,
  onRejoin,
  error,
  onStart,
}: JoinLessonOverlayProps) {
  if (voiceUnavailable) {
    return (
      <section className="join-lesson-overlay" aria-labelledby="join-lesson-title" data-lesson-status={lessonStatus?.state ?? ""} data-starting="false" data-voice="unavailable">
        <div className="join-lesson-overlay__card">
          <span className="join-lesson-overlay__pulse join-lesson-overlay__pulse--off" aria-hidden="true" />
          <p className="join-lesson-overlay__eyebrow">Tutor unavailable</p>
          <h2 id="join-lesson-title">Your tutor&rsquo;s voice is unavailable right now</h2>
          <p>{VOICE_UNAVAILABLE_MESSAGE}</p>
          {onRejoin ? <button type="button" className="join-lesson-overlay__button" onClick={onRejoin}>Try again</button> : null}
          <a className="join-lesson-overlay__button" href="/">Back to lessons</a>
        </div>
      </section>
    );
  }
  if (lessonStatus?.state === "failed") {
    // The wait is over: no Start, no spinner, no "taking longer". The reason, when there is
    // one, is a sentence the server chose for the learner (`learnerLessonStatus`), and the
    // card shows nothing that is not one of those sentences (`shownFailureReason`).
    const reason = shownFailureReason(lessonStatus.error);
    return (
      <section className="join-lesson-overlay" aria-labelledby="join-lesson-title" data-lesson-status="failed" data-starting="false">
        <div className="join-lesson-overlay__card">
          <span className="join-lesson-overlay__pulse join-lesson-overlay__pulse--off" aria-hidden="true" />
          <p className="join-lesson-overlay__eyebrow">Lesson unavailable</p>
          <h2 id="join-lesson-title">{LESSON_FAILED_TITLE}</h2>
          <p role="alert">{reason ? `${reason} ${LESSON_FAILED_MESSAGE}` : LESSON_FAILED_MESSAGE}</p>
          <a className="join-lesson-overlay__button" href="/">Back to lessons</a>
        </div>
      </section>
    );
  }
  const compiling = lessonStatus?.state === "preparing";
  // A wait the page gave up on (the bootstrap refused the session for good) is over: the
  // error below says why, and the card stops saying it is preparing.
  const waiting = (preparing || compiling) && error === null;
  const eyebrow = starting
    ? compiling
      ? "Preparing your lesson"
      : "Your tutor is joining"
    : waiting
    ? compiling
      ? "Reading your file and planning the lesson"
      : "Opening your lesson"
    : ready && !compiling
      ? "Your lesson is prepared"
      : "Lesson unavailable";
  return (
    <section className="join-lesson-overlay" aria-labelledby="join-lesson-title" data-lesson-status={lessonStatus?.state ?? ""} data-starting={starting ? "true" : "false"}>
      <div className="join-lesson-overlay__card">
        <span className="join-lesson-overlay__pulse" aria-hidden="true" />
        <p className="join-lesson-overlay__eyebrow">{eyebrow}</p>
        <h2 id="join-lesson-title">{starting ? "Almost there" : "Ready to begin?"}</h2>
        <p>
          {starting
            ? compiling
              ? "Your tutor is reading the document and planning the lesson. This happens once for a new document and can take a minute. The lesson begins the moment you hear hello."
              : "Your tutor is getting ready. The lesson begins the moment you hear hello."
            : "Allow microphone access so you can speak with your tutor and interrupt naturally."}
        </p>
        {starting && slow ? (
          <p className="join-lesson-overlay__note" role="status">Taking a little longer than usual. Hang on, your tutor is still on the way.</p>
        ) : null}
        <button
          type="button"
          className="join-lesson-overlay__button"
          aria-label="Start lesson and allow microphone"
          disabled={busy || starting || waiting || compiling || !ready}
          onClick={onStart}
        >
          {starting ? "Starting your lesson…" : waiting ? "Preparing lesson…" : busy ? "Joining…" : "Start lesson"}
        </button>
        {error ? <p className="join-lesson-overlay__error" role="alert">{error}</p> : null}
      </div>
    </section>
  );
}
