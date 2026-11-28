import { LIMITS } from "@tutor/contracts";
import { describe, expect, it } from "vitest";
import {
  AudioSegmentClock,
  isSilentSegment,
  orderStrokeBatches,
  releaseVerdict,
} from "@/components/tutor/ThreeClockSyncManager";
import type { AudioSyncTagEnvelope } from "@tutor/contracts";

const SEG = "seg_1";
const ORIGIN = "1723370000000000";

function tag(): AudioSyncTagEnvelope {
  return {
    kind: "AUDIO_SYNC_TAG",
    topic: "tutor.audio.sync.v1",
    sessionId: "11111111-1111-4111-8111-111111111111",
    audioSegmentId: SEG,
    syncEpochUs: ORIGIN,
    durationUs: "4000000",
  };
}

function verdict(over: Partial<Parameters<typeof releaseVerdict>[0]>, clock: AudioSegmentClock) {
  return releaseVerdict({
    audioSegmentId: SEG,
    syncEpochUs: ORIGIN,
    lastBargeInEpochUs: null,
    clock,
    nowMs: 0,
    ...over,
  });
}

describe("BP0 3.4 join rule", () => {
  it("does not run an event whose segment is unknown", () => {
    expect(verdict({}, new AudioSegmentClock())).toBe("segment_not_started");
  });

  it("does not run an event whose segment has been announced but not started", () => {
    const clock = new AudioSegmentClock();
    clock.register(tag());
    expect(clock.hasStarted(SEG)).toBe(false);
    expect(verdict({}, clock)).toBe("segment_not_started");
  });

  it("runs once the segment is audible", () => {
    const clock = new AudioSegmentClock();
    clock.register(tag());
    clock.markPlaying(SEG, 0);
    expect(verdict({}, clock)).toBe("runnable");
  });

  it("still refuses a started segment when the epoch is at or before the barge-in", () => {
    const clock = new AudioSegmentClock();
    clock.register(tag());
    clock.markPlaying(SEG, 0);
    expect(verdict({ lastBargeInEpochUs: ORIGIN }, clock)).toBe("stale_after_barge_in");
    const later = String(BigInt(ORIGIN) + BigInt(1));
    expect(verdict({ syncEpochUs: later, lastBargeInEpochUs: ORIGIN }, clock)).toBe("runnable");
  });

  it("holds mid-segment ink until the playhead reaches it, minus skewEarlyMs", () => {
    const clock = new AudioSegmentClock();
    clock.register(tag());
    clock.markPlaying(SEG, 0);
    // 1000 ms into the segment; skewEarlyMs is 40, so at t=0 it is not runnable.
    const epoch = String(BigInt(ORIGIN) + BigInt(1000 * 1000));
    expect(verdict({ syncEpochUs: epoch, nowMs: 0 }, clock)).toBe("waiting_for_playhead");
    expect(verdict({ syncEpochUs: epoch, nowMs: 959 }, clock)).toBe("waiting_for_playhead");
    expect(verdict({ syncEpochUs: epoch, nowMs: 1000 - LIMITS.canvas.skewEarlyMs }, clock)).toBe("runnable");
  });

  it("never un-starts a segment on a re-sent tag or a second markPlaying", () => {
    const clock = new AudioSegmentClock();
    clock.register(tag());
    clock.markPlaying(SEG, 100);
    clock.register(tag());
    clock.markPlaying(SEG, 500);
    expect(clock.get(SEG)?.playheadStartedAtMs).toBe(100);
  });
});

describe("silent segments (docs/reference/board.md release rule)", () => {
  it("a zero-duration tag is audible on registration and releases at once", () => {
    const clock = new AudioSegmentClock();
    const silent: AudioSyncTagEnvelope = { ...tag(), durationUs: "0" };
    expect(isSilentSegment(silent)).toBe(true);
    expect(isSilentSegment(tag())).toBe(false);

    clock.register(silent);
    expect(verdict({}, clock)).toBe("segment_not_started");
    clock.markPlaying(SEG, 0);
    expect(verdict({}, clock)).toBe("runnable");
  });

  it("a board released before a later barge-in is not made stale by it", () => {
    const clock = new AudioSegmentClock();
    clock.register({ ...tag(), durationUs: "0" });
    clock.markPlaying(SEG, 0);
    // The barge-in epoch is EARLIER than the board's own epoch: still runnable.
    expect(verdict({ lastBargeInEpochUs: String(BigInt(ORIGIN) - BigInt(1)) }, clock)).toBe(
      "runnable",
    );
    // A barge-in AFTER the board only affects ink still queued; released ink is committed.
    expect(verdict({ lastBargeInEpochUs: String(BigInt(ORIGIN) + BigInt(1)) }, clock)).toBe(
      "stale_after_barge_in",
    );
  });
});

describe("stroke sequence order", () => {
  it("orders released batches by sequence before parser application", () => {
    const queued = [2, 0, 1].map((sequence) => ({
      enqueuedAtMs: sequence,
      envelope: {
        kind: "STROKE_BATCH" as const,
        topic: "tutor.canvas.v1" as const,
        sessionId: "00000000-0000-4000-8000-000000000001",
        batchId: `batch-${sequence}`,
        syncEpochUs: String(sequence + 1),
        audioSegmentId: "segment-1",
        sequence,
        commands: [],
      },
    }));

    expect(orderStrokeBatches(queued).map((item) => item.envelope.sequence)).toEqual([0, 1, 2]);
  });
});
