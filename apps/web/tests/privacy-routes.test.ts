import { randomUUID } from "node:crypto";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  claims: { role: "admin", org: "signed-tenant", sub: "admin-1" },
  verify: vi.fn(),
  eraseSession: vi.fn(),
  eraseStudent: vi.fn(),
}));
vi.mock("@/lib/auth/verifyPlatformJwt", () => {
  class AuthError extends Error {
    constructor(readonly code: string) {
      super(code);
    }
  }
  return { verifyPlatformJwt: mocks.verify, AuthError };
});
vi.mock("@/lib/privacy/erase", () => ({
  eraseSession: mocks.eraseSession,
  eraseStudent: mocks.eraseStudent,
}));

import { DELETE as eraseSessionRoute } from "@/app/api/privacy/session/[sessionId]/route";
import { DELETE as eraseStudentRoute } from "@/app/api/privacy/student/[studentId]/route";
import { AuthError } from "@/lib/auth/verifyPlatformJwt";
import { bodyDigest } from "@/lib/auth/jtiReplayStore";
import { buildAssetKey, mintAssetId, sessionAssetPrefix } from "@/lib/storage/assetKey";
import { getStorage, resetStorageForTests } from "@/lib/storage/storage";

const SESSION = randomUUID();
const request = (token: string | null) =>
  new Request("https://tutor.test", {
    method: "DELETE",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
const session = (id: string = SESSION, token: string | null = "token") =>
  eraseSessionRoute(request(token), { params: Promise.resolve({ sessionId: id }) });

beforeEach(() => {
  mocks.claims.role = "admin";
  mocks.verify.mockReset().mockImplementation(async () => mocks.claims);
  mocks.eraseSession.mockReset().mockResolvedValue("erased");
  mocks.eraseStudent.mockReset().mockResolvedValue({ erased: 3, inProgress: 0 });
});

it("erases a session for an administrator, inside the token's own tenant", async () => {
  const response = await session();
  expect(response.status).toBe(200);
  expect(await response.json()).toEqual({ erased: 1 });
  expect(mocks.eraseSession).toHaveBeenCalledWith("signed-tenant", SESSION);
});

it("uses the token once, for this session only", async () => {
  await session();
  expect(mocks.verify.mock.calls[0][1]).toEqual({
    bodyDigest: bodyDigest(`erase-session:${SESSION}`),
    claimReplay: true,
  });
  mocks.verify.mockRejectedValueOnce(new (AuthError as any)("JTI_REPLAY"));
  expect((await session()).status).toBe(401);
  mocks.verify.mockRejectedValueOnce(new (AuthError as any)("DUPLICATE_INIT"));
  expect((await session()).status).toBe(409);
  mocks.verify.mockRejectedValueOnce(new (AuthError as any)("REPLAY_STORE_UNAVAILABLE"));
  expect((await session()).status).toBe(503);
});

it("refuses a caller with no token, a student, and a malformed session id", async () => {
  expect((await session(SESSION, null)).status).toBe(401);
  mocks.claims.role = "student";
  expect((await session()).status).toBe(403);
  mocks.claims.role = "admin";
  expect((await session("not-a-uuid")).status).toBe(400);
  expect(mocks.eraseSession).not.toHaveBeenCalled();
});

it("says when the session is not this tenant's, and when its lesson is still running", async () => {
  mocks.eraseSession.mockResolvedValueOnce("unknown");
  expect((await session()).status).toBe(404);
  mocks.eraseSession.mockResolvedValueOnce("in_progress");
  const running = await session();
  expect(running.status).toBe(409);
  expect((await running.json()).code).toBe("session_in_progress");
});

it("erases every session of one learner and reports what was left running", async () => {
  mocks.eraseStudent.mockResolvedValueOnce({ erased: 2, inProgress: 1 });
  const response = await eraseStudentRoute(request("token"), {
    params: Promise.resolve({ studentId: "stu-7" }),
  });
  expect(await response.json()).toEqual({ erased: 2, inProgress: 1 });
  expect(mocks.eraseStudent).toHaveBeenCalledWith("signed-tenant", "stu-7");
  expect(mocks.verify.mock.calls[0][1].bodyDigest).toBe(bodyDigest("erase-student:stu-7"));
});

it("deletes one session's uploads from storage and nobody else's", async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "tutor-erase-"));
  vi.stubEnv("STORAGE_DRIVER", "fs");
  vi.stubEnv("UPLOAD_FS_ROOT", root);
  resetStorageForTests();
  try {
    const storage = getStorage();
    const mine = { tenantId: "tenant-a", sessionId: randomUUID() };
    const other = { tenantId: "tenant-a", sessionId: randomUUID() };
    const keys = [mine, mine, other].map((owner) => buildAssetKey({ ...owner, assetId: mintAssetId() }));
    for (const key of keys) await storage.put(key, Uint8Array.from([1, 2, 3]), "image/png");

    // Each upload is its bytes and its metadata.
    expect(await storage.deletePrefix(sessionAssetPrefix(mine))).toBe(4);
    expect(await storage.get(keys[0])).toBeNull();
    expect(await storage.get(keys[1])).toBeNull();
    expect(await storage.get(keys[2])).not.toBeNull();
    expect(await storage.deletePrefix(sessionAssetPrefix(mine))).toBe(0);
  } finally {
    vi.unstubAllEnvs();
    resetStorageForTests();
    await fs.rm(root, { recursive: true, force: true });
  }
});
