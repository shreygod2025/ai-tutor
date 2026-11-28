/**
 * The worker's checkpoint fencing through the real Postgres boundary: the tenant's session,
 * the expected revision, the worker's lease and its generation, the deadline, and the
 * operation id of an idempotent retry. A save is the lock and the write, nothing more, and
 * its receipt keeps what a retry needs, never the checkpoint.
 *
 * Opt-in (`DB_INTEGRATION=1` with `DATABASE_URL` pointing at a migrated database),
 * because it writes rows.
 *
 * Env (the repo `.env` is not read under test): `DB_INTEGRATION`, `DATABASE_URL`, nothing else.
 */
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import pg from "pg";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AgentDispatchHandoffSchema, LIMITS } from "@tutor/contracts";
import { changeCheckpoint, readCheckpoint, type CheckpointOperation } from "@/lib/db/checkpoints";
import { query } from "@/lib/db/client";
import { saveSessionContext } from "@/lib/db/sessionContext";
import { insertSessionRecord } from "@/lib/db/sessions";
import launchFixture from "./fixtures/tcy-demo-handoff.json";

const MIGRATION = readFileSync(
  resolve(__dirname, "../../../migrations/0013_checkpoint_receipts.sql"),
  "utf8",
);
const STOP_MS = LIMITS.session.safetyStopMinutes * LIMITS.session.secondsPerMinute * 1000;
const LESSON = { kind: "lesson", lesson: { engine: { index: 2 } }, board: { commands: [] } };

async function openSession() {
  const tenantId = `fence-${randomUUID()}`;
  const sessionId = randomUUID();
  await insertSessionRecord({
    sessionId, tenantId, userId: "student", mode: LIMITS.enums.mode[0], locale: LIMITS.enums.locale[0],
  });
  const handoff = AgentDispatchHandoffSchema.parse({
    contractVersion: LIMITS.session.launchContractVersion, sessionId, tenantId, studentId: "student",
    launch: { ...launchFixture, student: { id: "student" } },
  });
  await saveSessionContext(handoff, randomUUID(), "e".repeat(64));
  return { sessionId, tenantId };
}

type Op = Omit<CheckpointOperation, "tenantId" | "operationId"> & { operationId?: string };

/** One worker of one session: its writes, each a fresh operation id unless one is given. */
function worker(sessionId: string, tenantId: string, workerId = randomUUID()) {
  return {
    workerId,
    write: (op: Op) =>
      changeCheckpoint(sessionId, { tenantId, ...op, operationId: op.operationId ?? randomUUID() }),
  };
}

/** A session claimed and joined by one worker: the state its next save fences against. */
async function joined() {
  const { sessionId, tenantId } = await openSession();
  const owner = worker(sessionId, tenantId);
  const claim = await owner.write({ workerId: owner.workerId, operation: "claim", expectedRevision: 0 });
  const join = await owner.write({
    workerId: owner.workerId, operation: "join", expectedRevision: claim.revision,
    leaseGeneration: claim.leaseGeneration, checkpoint: LESSON,
  });
  return { sessionId, tenantId, owner, claim, join };
}

async function receipts(sessionId: string) {
  return (await query<{ operation_id: string; response_json: Record<string, unknown> }>(
    "SELECT operation_id,response_json FROM session_checkpoint_operations WHERE session_id=$1",
    [sessionId],
  )) ?? [];
}

const statements = () => vi.spyOn(pg.Client.prototype, "query");

afterEach(() => {
  vi.restoreAllMocks();
});

describe.skipIf(process.env.DB_INTEGRATION !== "1")("checkpoint fencing", () => {
  it("claims, joins and saves under one lease, the deadline counted once from the first join", async () => {
    const { sessionId, tenantId, owner, claim, join } = await joined();
    expect(claim).toMatchObject({
      revision: 1, workerId: owner.workerId, leaseGeneration: 1, firstJoinedAt: null,
      deadlineAt: null, checkpoint: null, sessionEnded: false, lastOpeningId: "",
    });
    expect(join).toMatchObject({ revision: 2, leaseGeneration: 1, checkpoint: LESSON, sessionEnded: false });
    expect(join).not.toHaveProperty("lastOpeningId");
    expect(Date.parse(join.deadlineAt!) - Date.parse(join.firstJoinedAt!)).toBe(STOP_MS);
    const next = { ...LESSON, lesson: { engine: { index: 3 } } };
    const saved = await owner.write({
      workerId: owner.workerId, operation: "save", expectedRevision: 2, leaseGeneration: 1, checkpoint: next,
    });
    expect(saved).toEqual({
      revision: 3, workerId: owner.workerId, leaseGeneration: 1, firstJoinedAt: join.firstJoinedAt,
      deadlineAt: join.deadlineAt, checkpoint: next, sessionEnded: false,
    });
    expect(await readCheckpoint(sessionId, tenantId)).toMatchObject({ revision: 3, checkpoint: next });
    // A save without a checkpoint renews the lease and keeps what is stored.
    const renewed = await owner.write({
      workerId: owner.workerId, operation: "save", expectedRevision: 3, leaseGeneration: 1,
    });
    expect(renewed).toMatchObject({ revision: 4, checkpoint: next });
  });

  it("is a lock and a write for a save, and at most four statements for a claim", async () => {
    const { sessionId, tenantId } = await openSession();
    const owner = worker(sessionId, tenantId);
    let spy = statements();
    const claim = await owner.write({ workerId: owner.workerId, operation: "claim", expectedRevision: 0 });
    const claimed = spy.mock.calls.map((call) => String(call[0]));
    spy.mockRestore();
    // BEGIN, the statements, COMMIT.
    expect(claimed[0]).toBe("BEGIN");
    expect(claimed.at(-1)).toBe("COMMIT");
    expect(claimed.length - 2).toBeLessThanOrEqual(4);
    spy = statements();
    await owner.write({
      workerId: owner.workerId, operation: "save", expectedRevision: claim.revision,
      leaseGeneration: claim.leaseGeneration, checkpoint: LESSON,
    });
    expect(spy.mock.calls.length - 2).toBe(2);
  });

  it("refuses a stale revision, another worker, another generation and an expired lease", async () => {
    const { sessionId, tenantId, owner, join } = await joined();
    const save = { operation: "save" as const, leaseGeneration: 1, checkpoint: LESSON };
    await expect(owner.write({ ...save, workerId: owner.workerId, expectedRevision: 1 }))
      .rejects.toMatchObject({ code: "checkpoint_conflict", status: 409 });
    await expect(owner.write({ ...save, workerId: randomUUID(), expectedRevision: join.revision }))
      .rejects.toMatchObject({ code: "worker_lease_lost", status: 409 });
    await expect(owner.write({ ...save, workerId: owner.workerId, expectedRevision: join.revision, leaseGeneration: 2 }))
      .rejects.toMatchObject({ code: "worker_lease_lost", status: 409 });
    await expect(owner.write({ operation: "save", workerId: owner.workerId, expectedRevision: join.revision }))
      .rejects.toMatchObject({ code: "worker_lease_lost", status: 409 });
    await query("UPDATE session_checkpoints SET lease_expires_at=clock_timestamp() - interval '1 second' WHERE session_id=$1", [sessionId]);
    await expect(owner.write({ ...save, workerId: owner.workerId, expectedRevision: join.revision }))
      .rejects.toMatchObject({ code: "worker_lease_lost", status: 409 });
    expect((await readCheckpoint(sessionId, tenantId)).revision).toBe(join.revision);
  });

  it("lets a new worker claim only once the old lease has run out, and fences the old one off", async () => {
    const { sessionId, tenantId, owner, join } = await joined();
    const next = worker(sessionId, tenantId);
    await expect(next.write({ workerId: next.workerId, operation: "claim", expectedRevision: join.revision }))
      .rejects.toMatchObject({ code: "worker_lease_held", status: 409 });
    // The holder's own claim again takes the next generation.
    const again = await owner.write({ workerId: owner.workerId, operation: "claim", expectedRevision: join.revision });
    expect(again).toMatchObject({ leaseGeneration: 2, checkpoint: LESSON });
    await query("UPDATE session_checkpoints SET lease_expires_at=clock_timestamp() - interval '1 second' WHERE session_id=$1", [sessionId]);
    const taken = await next.write({ workerId: next.workerId, operation: "claim", expectedRevision: again.revision });
    expect(taken).toMatchObject({ workerId: next.workerId, leaseGeneration: 3, checkpoint: LESSON });
    await expect(owner.write({
      workerId: owner.workerId, operation: "save", expectedRevision: taken.revision, leaseGeneration: 2,
      checkpoint: LESSON,
    })).rejects.toMatchObject({ code: "worker_lease_lost", status: 409 });
  });

  it("refuses a claim or a join past the deadline, and still takes the final save", async () => {
    const { sessionId, owner, join } = await joined();
    await query("UPDATE session_checkpoints SET deadline_at=clock_timestamp() - interval '1 second' WHERE session_id=$1", [sessionId]);
    await expect(owner.write({ workerId: owner.workerId, operation: "join", expectedRevision: join.revision, leaseGeneration: 1 }))
      .rejects.toMatchObject({ code: "session_expired", status: 410 });
    await expect(owner.write({ workerId: owner.workerId, operation: "claim", expectedRevision: join.revision }))
      .rejects.toMatchObject({ code: "session_expired", status: 410 });
    expect(await owner.write({
      workerId: owner.workerId, operation: "save", expectedRevision: join.revision, leaseGeneration: 1, checkpoint: LESSON,
    })).toMatchObject({ revision: join.revision + 1 });
  });

  it("finds no session in another tenant, nor one never launched, nor a closed one to join", async () => {
    const { sessionId, tenantId, owner, join } = await joined();
    const stranger = worker(sessionId, `${tenantId}-other`);
    for (const operation of ["claim", "join", "save"] as const)
      await expect(stranger.write({ workerId: stranger.workerId, operation, expectedRevision: 0 }))
        .rejects.toMatchObject({ code: "session_not_found", status: 404 });
    const unknown = worker(randomUUID(), tenantId);
    await expect(unknown.write({ workerId: unknown.workerId, operation: "claim", expectedRevision: 0 }))
      .rejects.toMatchObject({ code: "session_not_found", status: 404 });
    await query("UPDATE sessions SET ended_at=clock_timestamp(), end_reason='completed' WHERE id=$1", [sessionId]);
    await expect(owner.write({ workerId: owner.workerId, operation: "join", expectedRevision: join.revision, leaseGeneration: 1 }))
      .rejects.toMatchObject({ code: "session_not_found", status: 404 });
    // The terminal accounting save of an ended session is taken, and says it ended.
    expect(await owner.write({
      workerId: owner.workerId, operation: "save", expectedRevision: join.revision, leaseGeneration: 1, checkpoint: LESSON,
    })).toMatchObject({ sessionEnded: true });
  });

  it("refuses a save or a join to a session nobody claimed, as it refuses any foreign lease", async () => {
    const { sessionId, tenantId } = await openSession();
    const owner = worker(sessionId, tenantId);
    await expect(owner.write({ workerId: owner.workerId, operation: "save", expectedRevision: 0, leaseGeneration: 0, checkpoint: LESSON }))
      .rejects.toMatchObject({ code: "worker_lease_lost", status: 409 });
    await expect(owner.write({ workerId: owner.workerId, operation: "join", expectedRevision: 1, leaseGeneration: 0 }))
      .rejects.toMatchObject({ code: "checkpoint_conflict", status: 409 });
    expect(await query("SELECT 1 FROM session_checkpoints WHERE session_id=$1", [sessionId])).toEqual([]);
  });

  it("answers a repeated operation id with its receipt, and a changed body under it with a conflict", async () => {
    const { sessionId, owner, join } = await joined();
    const save = {
      workerId: owner.workerId, operation: "save" as const, expectedRevision: join.revision,
      leaseGeneration: 1, checkpoint: LESSON, operationId: randomUUID(),
    };
    const first = await owner.write(save);
    expect(await owner.write(save)).toEqual(first);
    await expect(owner.write({ ...save, checkpoint: { ...LESSON, kind: "other" } }))
      .rejects.toMatchObject({ code: "operation_conflict", status: 409 });
    await owner.write({ ...save, operationId: randomUUID(), expectedRevision: first.revision });
    // The row has moved on since: the receipt stands, the checkpoint it saved is not claimed.
    expect(await owner.write(save)).toEqual({ ...first, checkpoint: null });
    for (const receipt of await receipts(sessionId)) {
      expect(receipt.response_json).not.toHaveProperty("checkpoint");
      expect(Object.keys(receipt.response_json).sort()).toEqual(
        expect.arrayContaining(["deadlineAt", "firstJoinedAt", "leaseGeneration", "revision", "sessionEnded", "workerId"]),
      );
    }
  });

  it("answers a retry that waited behind its own first attempt with that attempt's receipt", async () => {
    const { owner, join } = await joined();
    const save = {
      workerId: owner.workerId, operation: "save" as const, expectedRevision: join.revision,
      leaseGeneration: 1, checkpoint: LESSON, operationId: randomUUID(),
    };
    const [a, b] = await Promise.all([owner.write(save), owner.write(save)]);
    expect(a).toEqual(b);
    expect(a.revision).toBe(join.revision + 1);
    const clash = { ...save, operationId: randomUUID(), expectedRevision: a.revision };
    const results = await Promise.allSettled([
      owner.write(clash), owner.write({ ...clash, checkpoint: { ...LESSON, kind: "other" } }),
    ]);
    expect(results.filter((r) => r.status === "fulfilled")).toHaveLength(1);
    expect(results.find((r) => r.status === "rejected")).toMatchObject({
      reason: { code: "operation_conflict", status: 409 },
    });
  });

  it("keeps the newest receipts of a session and no more", async () => {
    const { sessionId, owner, join } = await joined();
    const { sessionId: neighbour } = await joined();
    const cap = LIMITS.materials.checkpoint.maxIdempotencyEntries;
    await query(
      `INSERT INTO session_checkpoint_operations(session_id,operation_id,request_sha256,response_json,created_at)
       SELECT $1, gen_random_uuid(), repeat('a',64), '{"revision":0}'::jsonb, clock_timestamp() - (n * interval '1 minute')
       FROM generate_series(1,$2::int) n`,
      [sessionId, cap + 25],
    );
    const operationId = randomUUID();
    await owner.write({
      workerId: owner.workerId, operation: "save", expectedRevision: join.revision, leaseGeneration: 1,
      checkpoint: LESSON, operationId,
    });
    const kept = await receipts(sessionId);
    expect(kept).toHaveLength(cap);
    expect(kept.some((receipt) => receipt.operation_id === operationId)).toBe(true);
    expect(await receipts(neighbour)).toHaveLength(2);
  });

  it("slims a receipt that carries the checkpoint, once, and leaves a slim one as it is", async () => {
    const { sessionId } = await joined();
    const fat = { revision: 1, workerId: "w", leaseGeneration: 1, firstJoinedAt: null, deadlineAt: null, sessionEnded: false };
    await query(
      `INSERT INTO session_checkpoint_operations(session_id,operation_id,request_sha256,response_json)
       VALUES($1,$2,repeat('b',64),$3::jsonb)`,
      [sessionId, randomUUID(), JSON.stringify({ ...fat, checkpoint: LESSON })],
    );
    const before = (await receipts(sessionId)).map((r) => r.response_json);
    await query(MIGRATION);
    const once = (await receipts(sessionId)).map((r) => r.response_json);
    await query(MIGRATION);
    const twice = (await receipts(sessionId)).map((r) => r.response_json);
    expect(once).toEqual(twice);
    expect(once).toContainEqual(fat);
    expect(once.every((receipt) => !("checkpoint" in receipt))).toBe(true);
    expect(before.filter((receipt) => !("checkpoint" in receipt))).toHaveLength(once.length - 1);
  });
});
