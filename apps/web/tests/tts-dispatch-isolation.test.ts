import { beforeEach, expect, it, vi } from "vitest";
import { LIMITS } from "@tutor/contracts";
const fake = vi.hoisted(() => ({
  create: vi.fn(),
  remove: vi.fn(),
  list: vi.fn(),
}));
vi.mock("@/lib/config", () => ({
  serverEnv: {
    livekitUrl: "ws://localhost",
    LIVEKIT_AGENT_NAME: "tutor-this",
    LIVEKIT_API_KEY: "test",
    LIVEKIT_API_SECRET: "test",
  },
}));
vi.mock("livekit-server-sdk", () => ({
  AgentDispatchClient: class {
    createDispatch = fake.create;
    listDispatch = fake.list;
    deleteDispatch = fake.remove;
  },
  RoomServiceClient: class {
    createRoom = vi.fn();
    listParticipants = vi.fn(async () => []);
  },
}));
vi.mock("@/lib/db/client", () => ({
  query: vi.fn(async () => [{ session_id: "test" }]),
  withTransaction: async (fn: (db: unknown) => unknown) =>
    fn({
      query: async () => ({ rows: [{ lease_generation: 1, attempts: 0, last_created_at: null }] }),
    }),
}));
import { ensureTutorDispatch } from "@/lib/livekit/durableDispatch";
beforeEach(() => vi.clearAllMocks());
it("does not reuse or delete another worker's running dispatch", async () => {
  fake.list.mockResolvedValue([
    { id: "other", agentName: "tutor-other", state: { jobs: [{ state: { status: 1 } }] } },
  ]);
  await ensureTutorDispatch({
    contractVersion: LIMITS.session.launchContractVersion,
    tenantId: "test",
    sessionId: "test",
    studentId: "test",
    launch: {} as never,
  });
  expect(fake.create).toHaveBeenCalledWith(expect.any(String), "tutor-this", expect.any(Object));
  expect(fake.remove).not.toHaveBeenCalled();
});
