/**
 * A lesson that stopped in a way the learner can come back from is reopened before its
 * deadline, through the real Postgres boundaries: the bootstrap's reopen and the worker's
 * claim. Anything else stays ended.
 *
 * Opt-in (`DB_INTEGRATION=1` with `DATABASE_URL` pointing at a migrated database),
 * because it writes rows.
 *
 * Env (the repo `.env` is not read under test): `DB_INTEGRATION`, `DATABASE_URL`, nothing else.
 */
import { randomUUID } from "node:crypto";
import { describe, expect, it } from "vitest";
import { AgentDispatchHandoffSchema, LIMITS } from "@tutor/contracts";
import { changeCheckpoint, readCheckpoint, reopenSession } from "@/lib/db/checkpoints";
import { query } from "@/lib/db/client";
import { loadSessionContext, saveSessionContext } from "@/lib/db/sessionContext";
import { insertSessionRecord } from "@/lib/db/sessions";
import launchFixture from "./fixtures/tcy-demo-handoff.json";

async function endedSession(endReason: string, options: { deadlinePassed?: boolean; joined?: boolean } = {}) {
  const tenantId = `reopen-${randomUUID()}`;
  const sessionId = randomUUID();
  await insertSessionRecord({
    sessionId, tenantId, userId: "student", mode: LIMITS.enums.mode[0], locale: LIMITS.enums.locale[0],
  });
  const handoff = AgentDispatchHandoffSchema.parse({
    contractVersion: LIMITS.session.launchContractVersion, sessionId, tenantId, studentId: "student",
    launch: { ...launchFixture, student: { id: "student" } },
  });
  await saveSessionContext(handoff, randomUUID(), "e".repeat(64));
  if (options.joined || options.deadlinePassed) {
    await query(
      `INSERT INTO session_checkpoints(session_id,tenant_id,first_joined_at,deadline_at)
       VALUES($1,$2,clock_timestamp(),clock_timestamp() + ($3 * interval '1 second'))`,
      [sessionId, tenantId, options.deadlinePassed ? -1 : LIMITS.livekit.tokenTtlSeconds],
    );
  }
  await query(
    "INSERT INTO session_dispatches(session_id,tenant_id,attempts) VALUES($1,$2,$3)",
    [sessionId, tenantId, LIMITS.session.tutorRedispatchMaxAttempts],
  );
  await query("UPDATE sessions SET ended_at=clock_timestamp(), end_reason=$3 WHERE id=$1 AND tenant_id=$2", [
    sessionId, tenantId, endReason,
  ]);
  return { sessionId, tenantId };
}

async function row(sessionId: string) {
  const [session] = (await query<{ ended_at: Date | null; end_reason: string | null }>(
    "SELECT ended_at,end_reason FROM sessions WHERE id=$1", [sessionId],
  )) ?? [];
  const [dispatch] = (await query<{ attempts: number }>(
    "SELECT attempts FROM session_dispatches WHERE session_id=$1", [sessionId],
  )) ?? [];
  return { ...session, attempts: dispatch?.attempts };
}

describe.skipIf(process.env.DB_INTEGRATION !== "1")("reopening a stopped lesson", () => {
  it("reopens every resumable end before the deadline, and the learner gets a tutor again", async () => {
    for (const reason of LIMITS.enums.resumableEndReason) {
      const { sessionId, tenantId } = await endedSession(reason, { joined: true });
      expect(await loadSessionContext(sessionId, tenantId)).toBeNull();
      expect(await reopenSession(sessionId, tenantId)).toBe(true);
      expect(await row(sessionId)).toMatchObject({ ended_at: null, end_reason: null, attempts: 0 });
      expect(await loadSessionContext(sessionId, tenantId)).not.toBeNull();
      // Once open, there is nothing more to reopen.
      expect(await reopenSession(sessionId, tenantId)).toBe(false);
    }
  });

  it("leaves a finished, timed-out, exited or capped lesson ended", async () => {
    for (const reason of LIMITS.enums.endReason.filter((r) => !(LIMITS.enums.resumableEndReason as readonly string[]).includes(r))) {
      const { sessionId, tenantId } = await endedSession(reason, { joined: true });
      expect(await reopenSession(sessionId, tenantId)).toBe(false);
      expect((await row(sessionId)).end_reason).toBe(reason);
    }
  });

  it("never reopens past the deadline, in another tenant, or with a dispatch count it should keep", async () => {
    const late = await endedSession("disconnected", { deadlinePassed: true });
    expect(await reopenSession(late.sessionId, late.tenantId)).toBe(false);
    const other = await endedSession("error", { joined: true });
    expect(await reopenSession(other.sessionId, `${other.tenantId}-other`)).toBe(false);
    expect((await row(other.sessionId)).end_reason).toBe("error");
    // Never joined: reopened, but the watchdog's bound on dispatches stays.
    const never = await endedSession("disconnected");
    expect(await reopenSession(never.sessionId, never.tenantId)).toBe(true);
    expect((await row(never.sessionId)).attempts).toBe(LIMITS.session.tutorRedispatchMaxAttempts);
  });

  it("lets a worker read and claim a resumable session, reopening it with the claim", async () => {
    const { sessionId, tenantId } = await endedSession("voice_unavailable", { joined: true });
    const read = await readCheckpoint(sessionId, tenantId);
    const claimed = await changeCheckpoint(sessionId, {
      tenantId, workerId: randomUUID(), operationId: randomUUID(),
      operation: "claim", expectedRevision: read.revision,
    });
    expect(claimed).toMatchObject({ sessionEnded: false });
    expect(await row(sessionId)).toMatchObject({ ended_at: null, end_reason: null });
    const exited = await endedSession("student", { joined: true });
    await expect(readCheckpoint(exited.sessionId, exited.tenantId)).rejects.toMatchObject({ status: 404 });
  });
});
