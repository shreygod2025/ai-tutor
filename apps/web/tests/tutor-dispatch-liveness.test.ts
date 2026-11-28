/**
 * Whether a tutor is on its way is read from the room, never from LiveKit's dispatch
 * record: the job state inside a dispatch is a snapshot taken when the job was handed to
 * the worker and never changes afterwards (LiveKit server v1.12, `TODO update dispatch
 * state`). A tutor that died still reads "running" there; one that is still starting
 * read as dead four seconds after launch in production and was deleted mid-start.
 */
import { beforeEach, expect, it, vi } from "vitest";
import { LIMITS } from "@tutor/contracts";

const fake = vi.hoisted(() => ({
  create: vi.fn(),
  remove: vi.fn(),
  list: vi.fn(),
  participants: vi.fn(),
  claim: { lease_generation: 1, attempts: 0, last_created_at: null as Date | null },
  updates: [] as string[],
}));
vi.mock("@/lib/config", () => ({
  serverEnv: {
    livekitUrl: "ws://localhost",
    LIVEKIT_AGENT_NAME: "tutor",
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
    listParticipants = fake.participants;
  },
}));
vi.mock("@/lib/db/client", () => ({
  query: vi.fn(async (sql: string) => {
    fake.updates.push(sql);
    return [{ session_id: "test" }];
  }),
  withTransaction: async (fn: (db: unknown) => unknown) =>
    fn({ query: async () => ({ rows: [fake.claim] }) }),
}));
import { ensureTutorDispatch } from "@/lib/livekit/durableDispatch";

const handoff = {
  contractVersion: LIMITS.session.launchContractVersion,
  tenantId: "test",
  sessionId: "test",
  studentId: "test",
  launch: {} as never,
};
// What LiveKit reports for a dispatch whose job was handed to a worker, forever.
const runningSnapshot = {
  id: "d1",
  agentName: "tutor",
  state: { jobs: [{ state: { status: 1 } }] },
};
const secondsAgo = (s: number) => new Date(Date.now() - s * 1000);

beforeEach(() => {
  vi.clearAllMocks();
  fake.updates.length = 0;
  fake.claim = { lease_generation: 1, attempts: 0, last_created_at: null };
  fake.participants.mockResolvedValue([]);
  fake.list.mockResolvedValue([]);
});

it("leaves the tutor alone while it is in the room", async () => {
  fake.participants.mockResolvedValue([{ identity: "agent-AJ_1", kind: 4 }]);
  fake.list.mockResolvedValue([runningSnapshot]);
  fake.claim.last_created_at = secondsAgo(600);
  await ensureTutorDispatch(handoff);
  expect(fake.remove).not.toHaveBeenCalled();
  expect(fake.create).not.toHaveBeenCalled();
});

it("leaves a tutor that was asked for moments ago to finish starting, whatever the dispatch record says", async () => {
  // The production failure: a bootstrap four seconds after launch, the worker already on
  // the job, the dispatch deleted anyway and the lesson lost to the two jobs that followed.
  fake.list.mockResolvedValue([{ ...runningSnapshot, state: { jobs: [] } }]);
  fake.claim.last_created_at = secondsAgo(4);
  await ensureTutorDispatch(handoff);
  expect(fake.remove).not.toHaveBeenCalled();
  expect(fake.create).not.toHaveBeenCalled();
});

it("asks for the tutor again when none is in the room past the join timeout, even though its job still reads running", async () => {
  fake.list.mockResolvedValue([runningSnapshot]);
  fake.claim.last_created_at = secondsAgo(LIMITS.session.tutorJoinTimeoutSeconds + 1);
  await ensureTutorDispatch(handoff);
  expect(fake.remove).toHaveBeenCalledWith("d1", expect.any(String));
  expect(fake.create).toHaveBeenCalledWith(expect.any(String), "tutor", expect.any(Object));
  expect(fake.updates.some((sql) => sql.includes("attempts=attempts+1"))).toBe(true);
});

it("dispatches at once for a session that never had one", async () => {
  await ensureTutorDispatch(handoff);
  expect(fake.create).toHaveBeenCalledTimes(1);
  expect(fake.remove).not.toHaveBeenCalled();
});

it("ignores a learner in the room: only a tutor counts", async () => {
  fake.participants.mockResolvedValue([{ identity: "student_abc", kind: 0 }]);
  fake.claim.last_created_at = secondsAgo(LIMITS.session.tutorJoinTimeoutSeconds + 1);
  await ensureTutorDispatch(handoff);
  expect(fake.create).toHaveBeenCalledTimes(1);
});

it("gives up after the attempt cap", async () => {
  fake.claim.attempts = LIMITS.session.tutorRedispatchMaxAttempts;
  fake.claim.last_created_at = secondsAgo(LIMITS.session.tutorJoinTimeoutSeconds + 1);
  await expect(ensureTutorDispatch(handoff)).rejects.toMatchObject({ code: "livekit_unavailable" });
  expect(fake.create).not.toHaveBeenCalled();
});
