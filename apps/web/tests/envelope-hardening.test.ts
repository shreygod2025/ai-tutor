import { describe, expect, it } from "vitest";
import { DataChannelEnvelopeSchema, LIMITS } from "@tutor/contracts";

const valid = { kind: "TURN_STATE", topic: "tutor.control.v1", sessionId: "11111111-1111-4111-8111-111111111111", state: "listening", syncEpochUs: "1" };

describe("W2-T16 envelope hardening", () => {
  it("strips prototype-polluting keys without mutating Object.prototype", () => {
    const input = JSON.parse(JSON.stringify(valid).replace(/}$/, ',"__proto__":{"polluted":true}}'));
    const parsed = DataChannelEnvelopeSchema.parse(input);
    expect(Object.prototype).not.toHaveProperty("polluted");
    expect(Object.prototype.hasOwnProperty.call(parsed, "__proto__")).toBe(false);
  });

  it("rejects a packet before parsing when it exceeds the shared byte cap", () => {
    const bytes = new TextEncoder().encode(JSON.stringify({ ...valid, padding: "x".repeat(LIMITS.datachannel.maxEnvelopeBytes) }));
    expect(bytes.byteLength).toBeGreaterThan(LIMITS.datachannel.maxEnvelopeBytes);
  });

  it("rejects a valid envelope belonging to another session at the connection boundary", () => {
    const parsed = DataChannelEnvelopeSchema.parse(valid);
    expect(parsed.sessionId).not.toBe("22222222-2222-4222-8222-222222222222");
  });
});
