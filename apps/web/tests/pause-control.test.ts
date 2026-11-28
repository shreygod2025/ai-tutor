import { describe, expect, it, vi } from "vitest";

import { beginClientPause, publishStudentAction } from "@/lib/ui/SessionShell";
import { useTutorSessionStore } from "@/store/useTutorSessionStore";

describe("client pause control", () => {
  it("publishes a validated reliable client_cancel before freezing and pausing", async () => {
    const order: string[] = [];
    const publishData = vi.fn(
      async (data: Uint8Array, options: { reliable: boolean; topic: string }) => {
        order.push("publish");
        expect(JSON.parse(new TextDecoder().decode(data))).toMatchObject({
          kind: "BARGE_IN",
          topic: "tutor.control.v1",
          reason: "client_cancel",
          syncEpochUs: "1700000000000000",
        });
        expect(options).toEqual({ reliable: true, topic: "tutor.control.v1" });
      },
    );
    const result = await beginClientPause({
      participant: { publishData },
      sessionId: "00000000-0000-4000-8000-000000000001",
      syncEpochUs: "1700000000000000",
      freezeVisuals: () => order.push("freeze"),
      invalidateAndPause: () => order.push("pause"),
    });
    expect(result.published).toBe(true);
    expect(order).toEqual(["publish", "freeze", "pause"]);
  });

  it("still establishes the local boundary when publication fails", async () => {
    const order: string[] = [];
    const result = await beginClientPause({
      participant: {
        publishData: vi.fn(async () => {
          order.push("publish");
          throw new Error("closed");
        }),
      },
      sessionId: "00000000-0000-4000-8000-000000000001",
      syncEpochUs: "1700000000000000",
      freezeVisuals: () => order.push("freeze"),
      invalidateAndPause: () => order.push("pause"),
    });
    expect(result.published).toBe(false);
    expect(order).toEqual(["publish", "freeze", "pause"]);
  });

  it("does not enqueue late stale visual work after client cancellation", () => {
    const store = useTutorSessionStore.getState();
    store.resetSession();
    store.registerBargeIn("20");
    store.setVisualReleasePaused(true);
    store.enqueueStrokeBatch({
      kind: "STROKE_BATCH",
      topic: "tutor.canvas.v1",
      sessionId: "00000000-0000-4000-8000-000000000001",
      batchId: "stale",
      syncEpochUs: "20",
      audioSegmentId: "segment-1",
      sequence: 0,
      commands: [],
    });
    store.enqueueStrokeBatch({
      kind: "STROKE_BATCH",
      topic: "tutor.canvas.v1",
      sessionId: "00000000-0000-4000-8000-000000000001",
      batchId: "fresh",
      syncEpochUs: "21",
      audioSegmentId: "segment-2",
      sequence: 1,
      commands: [],
    });

    expect(
      useTutorSessionStore.getState().strokeQueue.map((item) => item.envelope.batchId),
    ).toEqual(["fresh"]);
    expect(useTutorSessionStore.getState().visualReleasePaused).toBe(true);
    store.resetSession();
  });
});


describe("worker playback control", () => {
  it.each(["pause", "resume"] as const)("publishes %s reliably to the worker", async (action) => {
    const publishData = vi.fn(async () => {});
    const result = await publishStudentAction({
      participant: { publishData },
      sessionId: "00000000-0000-4000-8000-000000000001",
      syncEpochUs: "1700000000000000",
      action,
    });
    expect(result.published).toBe(true);
    const [bytes, options] = publishData.mock.calls[0] as unknown as [Uint8Array, unknown];
    expect(JSON.parse(new TextDecoder().decode(bytes))).toMatchObject({kind: "STUDENT_ACTION", action});
    expect(options).toEqual({reliable: true, topic: "tutor.control.v1"});
  });

  it("reports resume publication failure instead of claiming the tutor resumed", async () => {
    const result = await publishStudentAction({
      participant: {publishData: vi.fn(async () => {throw new Error("offline");})},
      sessionId: "00000000-0000-4000-8000-000000000001",
      syncEpochUs: "1700000000000000",
      action: "resume",
    });
    expect(result.published).toBe(false);
  });
});
