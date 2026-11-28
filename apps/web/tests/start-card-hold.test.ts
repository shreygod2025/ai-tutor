/**
 * TCY 12 Nov, point 25: "Lesson title appears before the Ready pop-up closes".
 *
 * The worker writes the lesson's title as the greeting starts (`LiveLesson.write_title`), on
 * a silent segment the release gate lets through the moment it arrives, while the start card
 * stays up until the tutor is heard (`voiceStarted`, on LiveKit's active speakers). So the
 * title was written behind the card. Now the board's release is held while the card covers
 * it, and given back when the card goes: nothing is dropped, and the pen starts with hello.
 */
import { afterEach, describe, expect, it } from "vitest";
import type { AudioSyncTagEnvelope, StrokeBatchEnvelope } from "@tutor/contracts";

import { AudioSegmentClock, isSilentSegment, releaseVerdict } from "@/components/tutor/ThreeClockSyncManager";
import { holdBoardForStartCard, startCardShown } from "@/lib/ui/SessionShell";
import { useTutorSessionStore } from "@/store/useTutorSessionStore";

const SESSION_ID = "11111111-1111-4111-8111-111111111111";
const EPOCH = "1794426000000000";

/** What `EnvelopePublisher.publish_board` sends for the title: a silent tag, then its ink. */
const titleTag: AudioSyncTagEnvelope = {
  kind: "AUDIO_SYNC_TAG", topic: "tutor.audio.sync.v1", sessionId: SESSION_ID,
  audioSegmentId: "title-segment", syncEpochUs: EPOCH, durationUs: "0",
};
const titleInk: StrokeBatchEnvelope = {
  kind: "STROKE_BATCH", topic: "tutor.canvas.v1", sessionId: SESSION_ID, batchId: "boardtitle01",
  syncEpochUs: EPOCH, audioSegmentId: "title-segment", sequence: 0,
  commands: [{ op: "text", x: 64, y: 40, text: "Describe Image", fontSize: 40, revealMs: 900 } as StrokeBatchEnvelope["commands"][number]],
};

const before = { micGranted: false, starting: false, voiceUnavailable: false, lessonFailed: false };

afterEach(() => useTutorSessionStore.getState().resetSession());

describe("the start card covers the lesson until the tutor is heard", () => {
  it("is up before Start, and after Start until the first word, and gone once it is heard", () => {
    expect(startCardShown(before)).toBe(true);
    expect(startCardShown({ ...before, micGranted: true, starting: true })).toBe(true);
    expect(startCardShown({ ...before, micGranted: true, starting: false })).toBe(false);
  });

  it("comes back to say the lesson cannot go on", () => {
    expect(startCardShown({ ...before, micGranted: true, voiceUnavailable: true })).toBe(true);
    expect(startCardShown({ ...before, micGranted: true, lessonFailed: true })).toBe(true);
  });
});

describe("the board writes nothing while the start card covers it", () => {
  it("holds the title the worker sends with the greeting until the card has gone, then lets it go", () => {
    // The title rides a silent segment: on its own the gate would draw it on arrival.
    const clock = new AudioSegmentClock();
    clock.register(titleTag);
    expect(isSilentSegment(titleTag)).toBe(true);
    clock.markPlaying(titleTag.audioSegmentId, 0);
    expect(releaseVerdict({ audioSegmentId: titleInk.audioSegmentId, syncEpochUs: titleInk.syncEpochUs, lastBargeInEpochUs: null, clock, nowMs: 0 })).toBe("runnable");

    // Start was pressed; the card says the tutor is joining while the greeting starts.
    const store = useTutorSessionStore.getState();
    holdBoardForStartCard(startCardShown({ ...before, micGranted: true, starting: true }), false);
    store.enqueueStrokeBatch(titleInk);
    expect(useTutorSessionStore.getState().visualReleasePaused).toBe(true);
    expect(useTutorSessionStore.getState().strokeQueue.map((item) => item.envelope.batchId)).toEqual(["boardtitle01"]);

    // The tutor is heard and the card goes: the release is given back, the title still queued.
    holdBoardForStartCard(startCardShown({ ...before, micGranted: true, starting: false }), false);
    expect(useTutorSessionStore.getState().visualReleasePaused).toBe(false);
    expect(useTutorSessionStore.getState().strokeQueue.map((item) => item.envelope.batchId)).toEqual(["boardtitle01"]);
  });

  it("holds before Start too, and never gives back a release the learner paused", () => {
    holdBoardForStartCard(startCardShown(before), false);
    expect(useTutorSessionStore.getState().visualReleasePaused).toBe(true);
    holdBoardForStartCard(false, true);
    expect(useTutorSessionStore.getState().visualReleasePaused).toBe(true);
    holdBoardForStartCard(false, false);
    expect(useTutorSessionStore.getState().visualReleasePaused).toBe(false);
  });
});
