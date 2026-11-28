import { beforeEach, describe, expect, it, vi } from "vitest";
const mocks = vi.hoisted(() => ({ access: vi.fn(), context: vi.fn(), get: vi.fn() }));
vi.mock("@/lib/auth/sessionAccess", () => ({ readSessionAccess: mocks.access }));
vi.mock("@/lib/db/sessionContext", () => ({ loadSessionContext: mocks.context }));
vi.mock("@/lib/storage/storage", () => ({ getStorage: () => ({ get: mocks.get }) }));
vi.mock("@/lib/config", () => ({ serverEnv: { WORKER_SHARED_SECRET: "test-worker-secret" } }));
import { GET as studentAsset } from "@/app/api/assets/[assetId]/route";
import { GET as workerAsset } from "@/app/api/session/[sessionId]/assets/[assetId]/route";

const sessionId = "6c233faf-ffdb-4903-a38a-e498f9182383";
const assetId = "6c233faf-ffdb-4903-a38a-e498f9182384";
const params = Promise.resolve({ sessionId, assetId });
beforeEach(() => { vi.clearAllMocks(); });

describe("private media routes", () => {
  it("rejects a missing session cookie without reading storage", async () => {
    mocks.access.mockResolvedValue(null);
    expect((await studentAsset(new Request("https://tutor.test"), { params })).status).toBe(401);
    expect(mocks.get).not.toHaveBeenCalled();
  });
  it("derives the student storage boundary from the cookie, ignoring supplied tenants", async () => {
    mocks.access.mockResolvedValue({ tenantId: "trusted", sessionId });
    mocks.get.mockResolvedValue({ bytes: Buffer.from("012345"), contentType: "audio/wav" });
    const response = await studentAsset(new Request("https://tutor.test?tenantId=other", { headers: { range: "bytes=1-3" } }), { params });
    expect(mocks.get).toHaveBeenCalledWith(`tenant:trusted/session:${sessionId}/asset:${assetId}`);
    expect(response.status).toBe(206);
    expect(await response.text()).toBe("123");
  });
  it("requires worker authentication and scopes uploads to a live session", async () => {
    const url = `https://tutor.test?tenantId=trusted`;
    expect((await workerAsset(new Request(url), { params })).status).toBe(401);
    expect(mocks.context).not.toHaveBeenCalled();
    mocks.context.mockResolvedValue({ launch: {} });
    mocks.get.mockResolvedValue(null);
    const request = () => new Request(url, { headers: { Authorization: "Bearer test-worker-secret" } });
    expect((await workerAsset(request(), { params })).status).toBe(404);
    expect(mocks.get).toHaveBeenLastCalledWith(`tenant:trusted/session:${sessionId}/asset:${assetId}`);
    mocks.get.mockResolvedValue({ bytes: Buffer.from("Student note"), contentType: "text/plain" });
    expect(await (await workerAsset(request(), { params })).text()).toBe("Student note");
    mocks.get.mockResolvedValue({ bytes: Buffer.from([1, 2]), contentType: "image/png" });
    expect((await workerAsset(request(), { params })).status).toBe(200);
    mocks.context.mockResolvedValue(null);
    expect((await workerAsset(request(), { params })).status).toBe(404);
  });
});
