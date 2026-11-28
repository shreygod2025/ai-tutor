import { describe, expect, it, vi } from "vitest";
import { LIMITS } from "@tutor/contracts";
import { loadSessionBootstrap, SessionBootstrapError } from "@/lib/ui/SessionShell";

const sessionId = "00000000-0000-4000-8000-000000000001";
const boot = {
  sessionId, roomName: "lesson-room", livekitUrl: "wss://example.test", livekitToken: "room-token", identity: "student", expiresAt: 1,
  syncEpochOriginUs: "1", tenantId: "tcy", lessonPlanId: "lesson", mode: "teach", characterProfileId: null,
  features: { bargeInMsTarget: LIMITS.session.bargeInMsTarget, canvasTopic: "tutor.canvas.v1", audioSyncTopic: "tutor.audio.sync.v1", characterTopic: "tutor.character.v1", controlTopic: "tutor.control.v1" },
};

describe("TCY browser session bootstrap", () => {
  it("uses same-origin credentials and validates a form-launched session", async () => {
    const fetcher = vi.fn(async () => Response.json(boot));
    const controller = new AbortController();
    await expect(loadSessionBootstrap(sessionId, null, controller.signal, fetcher)).resolves.toEqual(boot);
    expect(fetcher).toHaveBeenCalledWith(LIMITS.paths.sessionBootstrap.replace("{sessionId}", sessionId), {credentials: "same-origin", cache: "no-store", signal: controller.signal});
  });
  it("retains the legacy development payload without a network request", async () => {
    const fetcher = vi.fn();
    await expect(loadSessionBootstrap(sessionId, JSON.stringify(boot), new AbortController().signal, fetcher)).resolves.toEqual(boot);
    expect(fetcher).not.toHaveBeenCalled();
  });
  it.each([401, 404, 503])("reports an actionable bootstrap failure for HTTP %s", async (status) => {
    await expect(loadSessionBootstrap(sessionId, null, new AbortController().signal, async () => new Response(null, {status}))).rejects.toThrow(/home page|refresh/);
  });
  it.each([[401, false], [403, false], [404, false], [500, true], [503, true]])("says whether asking again can help after HTTP %s", async (status, retryable) => {
    const failure = await loadSessionBootstrap(sessionId, null, new AbortController().signal, async () => new Response(null, {status})).catch((reason: unknown) => reason);
    expect(failure).toBeInstanceOf(SessionBootstrapError);
    expect((failure as SessionBootstrapError).retryable).toBe(retryable);
  });
  it("rejects cross-session or malformed bootstrap data", async () => {
    await expect(loadSessionBootstrap(sessionId, null, new AbortController().signal, async () => Response.json({...boot, sessionId: "00000000-0000-4000-8000-000000000002"}))).rejects.toThrow("does not match");
    await expect(loadSessionBootstrap(sessionId, null, new AbortController().signal, async () => Response.json({}))).rejects.toThrow("does not match");
  });
  it("does not return a response after the caller unmounts and aborts", async () => {
    const controller = new AbortController();
    const request = loadSessionBootstrap(sessionId, null, controller.signal, async () => { controller.abort(); return Response.json(boot); });
    await expect(request).rejects.toMatchObject({name: "AbortError"});
  });
});
