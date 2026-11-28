/**
 * End-to-end proof that a board drawn by the Python worker lands on the browser's
 * SVG board: the fixture is the exact wire output of `EnvelopePublisher.publish_board`
 * (regenerate with the snippet in the commit that added it), pushed through the
 * real Zod schema, the release rule, the per-op validator and the applier.
 */
import { describe, expect, it } from "vitest";
import { DataChannelEnvelopeSchema, LIMITS } from "@tutor/contracts";

import envelopes from "./fixtures/board-envelopes.json";
import { validateTutorDrawCommand, type NormalizedTutorCommand } from "@/lib/canvas/CanvasPort";
import { NativeSvgCanvasApplier, NativeSvgStore } from "@/lib/canvas/NativeSvgAdapter";
import {
  AudioSegmentClock,
  isSilentSegment,
  releaseVerdict,
} from "@/components/tutor/ThreeClockSyncManager";
import { manualFrames } from "./support/frames";

function drain(applier: NativeSvgCanvasApplier): void {
  // The applier is frame-budgeted; keep flushing until nothing is pending.
  for (let i = 0; i < 100 && applier.stats().pending > 0; i += 1) applier.flushFrame();
}

describe("worker board -> browser board", () => {
  it("every envelope the worker emits parses under the browser schema", () => {
    for (const { body } of envelopes) {
      const parsed = DataChannelEnvelopeSchema.safeParse(body);
      expect(parsed.success, JSON.stringify(parsed.success ? null : parsed.error.issues[0])).toBe(true);
    }
  });

  it("a board releases immediately, every command validates, and all shapes land", () => {
    const clock = new AudioSegmentClock();
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manualFrames);
    const [tag, batch] = envelopes.map(({ body }) => DataChannelEnvelopeSchema.parse(body));
    if (tag.kind !== "AUDIO_SYNC_TAG" || batch.kind !== "STROKE_BATCH") throw new Error("fixture order");

    clock.register(tag);
    expect(isSilentSegment(tag)).toBe(true);
    clock.markPlaying(tag.audioSegmentId, 0);
    expect(
      releaseVerdict({ audioSegmentId: batch.audioSegmentId, syncEpochUs: batch.syncEpochUs, lastBargeInEpochUs: null, clock, nowMs: 0 }),
    ).toBe("runnable");

    const rejected = batch.commands.map(validateTutorDrawCommand).filter((r) => !r.ok);
    expect(rejected).toEqual([]);
    expect(batch.commands.length).toBeLessThanOrEqual(LIMITS.canvas.maxCommandsPerBatch);

    const normalized: NormalizedTutorCommand[] = batch.commands.map((command, index) => ({
      command,
      meta: { batchId: batch.batchId, commandIndex: index, syncEpochUs: batch.syncEpochUs, audioSegmentId: batch.audioSegmentId },
    }));
    applier.applyCommands(normalized);
    drain(applier);
    expect(applier.stats().rejected).toEqual([]);
    expect(store.size()).toBe(batch.commands.length);
    expect(store.size()).toBe(41);
  });

  it("the next board erases the previous one before drawing", () => {
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manualFrames);
    const parsed = envelopes.map(({ body }) => DataChannelEnvelopeSchema.parse(body));
    for (const envelope of parsed) {
      if (envelope.kind !== "STROKE_BATCH") continue;
      applier.applyCommands(
        envelope.commands.map((command, index) => ({
          command,
          meta: { batchId: envelope.batchId, commandIndex: index, syncEpochUs: envelope.syncEpochUs, audioSegmentId: envelope.audioSegmentId },
        })),
      );
      drain(applier);
    }
    const second = parsed[3];
    if (second.kind !== "STROKE_BATCH") throw new Error("fixture order");
    expect(second.commands[0].op).toBe("erase");
    // 41 shapes from board one are gone; only board two's 19 drawable commands remain.
    expect(store.size()).toBe(second.commands.length - 1);
    expect(applier.stats().rejected).toEqual([]);
  });
});
