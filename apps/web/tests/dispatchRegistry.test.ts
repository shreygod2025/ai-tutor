import { afterEach, describe, expect, it } from "vitest";
import { LIMITS } from "@tutor/contracts";

import {
  clearDispatchRegistry,
  lookupDispatch,
  noteRedispatch,
  redispatchVerdict,
  rememberDispatch,
} from "@/lib/livekit/dispatchRegistry";

const SESSION = "11111111-1111-4111-8111-111111111111";
const handoff = {
  contractVersion: LIMITS.session.launchContractVersion,
  sessionId: SESSION,
  tenantId: "tcy-local",
  studentId: "student-1",
  launch: {} as never,
};

afterEach(() => clearDispatchRegistry());

describe("tutor re-dispatch registry", () => {
  it("remembers a session's room and handoff until the room token expires", () => {
    rememberDispatch(SESSION, { roomName: "room-1", handoff }, 1_000);
    expect(lookupDispatch(SESSION)?.roomName).toBe("room-1");
    expect(redispatchVerdict(lookupDispatch(SESSION), 1_000 + LIMITS.session.tutorRedispatchMinIntervalSeconds * 1000)).toBe("ok");
    const afterTtl = 1_000 + LIMITS.livekit.tokenTtlSeconds * 1000 + 1;
    expect(redispatchVerdict(lookupDispatch(SESSION), afterTtl)).toBe("expired");
  });

  it("refuses unknown sessions, calls that come too soon, and exhausted attempts", () => {
    expect(redispatchVerdict(undefined)).toBe("unknown_session");
    rememberDispatch(SESSION, { roomName: "room-1", handoff }, 0);
    const entry = lookupDispatch(SESSION)!;
    expect(redispatchVerdict(entry, 1_000)).toBe("too_soon");
    const gap = LIMITS.session.tutorRedispatchMinIntervalSeconds * 1000;
    let now = gap;
    for (let attempt = 0; attempt < LIMITS.session.tutorRedispatchMaxAttempts; attempt += 1) {
      expect(redispatchVerdict(entry, now)).toBe("ok");
      noteRedispatch(entry, now);
      now += gap;
    }
    expect(redispatchVerdict(entry, now)).toBe("exhausted");
  });
});
