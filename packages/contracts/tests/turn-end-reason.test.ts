import { describe, expect, it } from "vitest";

import { DataChannelEnvelopeSchema } from "../src/envelopes";
import { LIMITS } from "../src/limits";
import studentActionSchema from "../schemas/student_action.json";
import turnStateSchema from "../schemas/turn_state.json";

const base = {
  kind: "TURN_STATE",
  topic: "tutor.control.v1",
  sessionId: "4ca1560a-dbec-4084-9957-0c790d49bbb9",
  syncEpochUs: "1791476959216000",
};

describe("TURN_STATE ended carries why", () => {
  it("accepts every end reason the contract lists, and none other", () => {
    for (const reason of LIMITS.enums.endReason) {
      const parsed = DataChannelEnvelopeSchema.safeParse({ ...base, state: "ended", reason });
      expect(parsed.success).toBe(true);
      if (parsed.success && parsed.data.kind === "TURN_STATE") expect(parsed.data.reason).toBe(reason);
    }
    expect(DataChannelEnvelopeSchema.safeParse({ ...base, state: "ended", reason: "sunspots" }).success).toBe(false);
  });

  it("still accepts a turn state with no reason, as every state before the end", () => {
    const parsed = DataChannelEnvelopeSchema.safeParse({ ...base, state: "speaking" });
    expect(parsed.success).toBe(true);
  });
});

describe("TURN_STATE ended says whether the lesson can go on", () => {
  it("carries resumable beside the reason, a boolean and nothing else", () => {
    const parsed = DataChannelEnvelopeSchema.safeParse({ ...base, state: "ended", reason: "disconnected", resumable: true });
    expect(parsed.success).toBe(true);
    if (parsed.success && parsed.data.kind === "TURN_STATE") expect(parsed.data.resumable).toBe(true);
    expect(DataChannelEnvelopeSchema.safeParse({ ...base, state: "ended", reason: "error", resumable: "yes" }).success).toBe(false);
  });

  it("can be reopened only from reasons the end-reason list holds", () => {
    for (const reason of LIMITS.enums.resumableEndReason) expect(LIMITS.enums.endReason).toContain(reason);
  });
});

describe("TURN_STATE listening says whether it is the learner's turn", () => {
  it("carries learnerTurn, a boolean and nothing else, and is valid without it", () => {
    for (const learnerTurn of [true, false]) {
      const parsed = DataChannelEnvelopeSchema.safeParse({ ...base, state: "listening", learnerTurn });
      expect(parsed.success).toBe(true);
      if (parsed.success && parsed.data.kind === "TURN_STATE") expect(parsed.data.learnerTurn).toBe(learnerTurn);
    }
    expect(DataChannelEnvelopeSchema.safeParse({ ...base, state: "listening", learnerTurn: "yes" }).success).toBe(false);
    const plain = DataChannelEnvelopeSchema.safeParse({ ...base, state: "listening" });
    expect(plain.success).toBe(true);
    if (plain.success && plain.data.kind === "TURN_STATE") expect(plain.data.learnerTurn).toBeUndefined();
  });
});

describe("the JSON Schemas list what LIMITS lists", () => {
  it("TURN_STATE: every state and end reason, resumable and learnerTurn", () => {
    expect(turnStateSchema.properties.state.enum).toEqual([...LIMITS.enums.turnState]);
    expect(turnStateSchema.properties.reason.enum).toEqual([...LIMITS.enums.endReason]);
    expect(turnStateSchema.properties.resumable).toEqual({ type: "boolean" });
    expect(turnStateSchema.properties.learnerTurn).toEqual({ type: "boolean" });
  });

  it("STUDENT_ACTION: every action, leave included", () => {
    expect(studentActionSchema.properties.action.enum).toEqual([...LIMITS.enums.studentActionKind]);
    expect(LIMITS.enums.studentActionKind).toContain("leave");
  });
});
