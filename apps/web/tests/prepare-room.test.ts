/**
 * LiveKit counts a tutor job as no one: a room the job waits in alone closes its empty
 * timeout after it was made, and the job is cancelled. On 12 Nov 2026 every preparation on
 * Claude Opus was cancelled five minutes in ("entrypoint did not exit in time"), because
 * the prepare room was made with the session room's `emptyTimeoutSeconds`. A room a
 * preparation runs in (a prepare job's, and a session's while its lesson is prepared)
 * waits `prepareRoomEmptyTimeoutSeconds`, as long as a preparation can take.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { LIMITS } from "@tutor/contracts";

const fake = vi.hoisted(() => ({
  rooms: [] as { name: string; numParticipants: number }[],
  created: [] as Record<string, unknown>[],
  deleted: [] as string[],
  dispatched: [] as { room: string; metadata: string }[],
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
  RoomServiceClient: class {
    listRooms = async (names: string[]) => fake.rooms.filter((room) => names.includes(room.name));
    deleteRoom = async (name: string) => {
      fake.deleted.push(name);
      fake.rooms = fake.rooms.filter((room) => room.name !== name);
    };
    createRoom = async (options: Record<string, unknown>) => {
      fake.created.push(options);
      return options;
    };
    listParticipants = async () => [];
  },
  AgentDispatchClient: class {
    createDispatch = async (room: string, _agent: string, options: { metadata: string }) => {
      fake.dispatched.push({ room, metadata: options.metadata });
    };
    listDispatch = async () => [];
    deleteDispatch = async () => undefined;
  },
}));
vi.mock("@/lib/db/client", () => ({
  query: vi.fn(async () => [{ session_id: "s" }]),
  withTransaction: async (fn: (db: unknown) => unknown) =>
    fn({ query: async () => ({ rows: [{ lease_generation: 1, attempts: 0, last_created_at: null }] }) }),
}));

const { dispatchPrepare, prepareRoomName } = await import("@/lib/lessons/dispatchPrepare");
const { sessionRoomOptions } = await import("@/lib/livekit/sessionRoom");
const { ensureTutorDispatch } = await import("@/lib/livekit/durableDispatch");

const JOB = { tenantId: "bench", lessonId: "upload-0123", version: "c".repeat(64) };

beforeEach(() => {
  fake.rooms = [];
  fake.created.length = 0;
  fake.deleted.length = 0;
  fake.dispatched.length = 0;
});

describe("the timeout of a room a preparation runs in", () => {
  it("outlasts the longest preparation the timeouts allow", () => {
    // A picture is described, then the compile's stages run one after another, each call
    // to its full timeout at worst.
    const compile = Object.values(LIMITS.lesson.compile.timeoutSeconds).reduce((a, b) => a + b, 0);
    const longest = LIMITS.lesson.prepare.describeTimeoutSeconds + compile;
    expect(LIMITS.livekit.prepareRoomEmptyTimeoutSeconds).toBeGreaterThanOrEqual(longest);
    // And it is not the session room's wait for a learner, which killed the compile.
    expect(LIMITS.livekit.prepareRoomEmptyTimeoutSeconds).toBeGreaterThan(LIMITS.livekit.emptyTimeoutSeconds);
  });

  it("is the prepare job's room's empty timeout", async () => {
    expect(await dispatchPrepare(JOB)).toBe(true);
    expect(fake.created).toEqual([
      {
        name: prepareRoomName(JOB.version),
        emptyTimeout: LIMITS.livekit.prepareRoomEmptyTimeoutSeconds,
        maxParticipants: 1,
      },
    ]);
    expect(fake.dispatched).toHaveLength(1);
    expect(JSON.parse(fake.dispatched[0].metadata)).toEqual({ kind: LIMITS.lesson.prepare.jobKind, ...JOB });
  });

  it("counts from each job's own dispatch: an earlier job's empty room is made again", async () => {
    fake.rooms = [{ name: prepareRoomName(JOB.version), numParticipants: 0 }];
    expect(await dispatchPrepare(JOB)).toBe(true);
    expect(fake.deleted).toEqual([prepareRoomName(JOB.version)]);
    expect(fake.created).toHaveLength(1);
    expect(fake.dispatched).toHaveLength(1);
  });

  it("leaves a room with a job in it to that job", async () => {
    fake.rooms = [{ name: prepareRoomName(JOB.version), numParticipants: 1 }];
    expect(await dispatchPrepare(JOB)).toBe(true);
    expect(fake.deleted).toEqual([]);
    expect(fake.created).toEqual([]);
    expect(fake.dispatched).toEqual([]);
  });

  it("is a session room's while its lesson is prepared, and the usual wait once it is ready", () => {
    expect(sessionRoomOptions("r", true).emptyTimeout).toBe(LIMITS.livekit.prepareRoomEmptyTimeoutSeconds);
    expect(sessionRoomOptions("r", false)).toEqual({
      name: "r",
      emptyTimeout: LIMITS.livekit.emptyTimeoutSeconds,
      departureTimeout: LIMITS.livekit.departureTimeoutSeconds,
      maxParticipants: LIMITS.livekit.maxParticipants,
    });
  });

  it("is the one a session room is made again with while its lesson is prepared", async () => {
    const handoff = {
      contractVersion: LIMITS.session.launchContractVersion,
      tenantId: "t",
      sessionId: "s",
      studentId: "u",
      launch: {} as never,
    };
    await ensureTutorDispatch(handoff, { lessonPreparing: true });
    await ensureTutorDispatch(handoff);
    expect(fake.created.map((room) => room.emptyTimeout)).toEqual([
      LIMITS.livekit.prepareRoomEmptyTimeoutSeconds,
      LIMITS.livekit.emptyTimeoutSeconds,
    ]);
  });
});
