/**
 * The turn journal against a real Postgres: the worker's route appends a session's turns
 * in full, a batch sent again changes nothing, a stored row is never written over, and the
 * journal goes with the session's learner data.
 *
 * Opt-in (`DB_INTEGRATION=1` with `DATABASE_URL` pointing at a migrated database),
 * because it writes rows.
 *
 * Env (the repo `.env` is not read under test): `DB_INTEGRATION`, `DATABASE_URL`, and the
 * worker bearer as the route reads it (`WORKER_SHARED_SECRET`, else `LIVEKIT_API_SECRET`).
 */
import { randomUUID } from "node:crypto";

import pg from "pg";
import { describe, expect, it } from "vitest";

import { LIMITS } from "@tutor/contracts";

import { POST } from "@/app/api/internal/session/[sessionId]/turns/route";
import { query as sql } from "@/lib/db/client";
import { finalizeSessionRecord, insertSessionRecord } from "@/lib/db/sessions";
import { learnerWords } from "@/lib/db/turns";
import { eraseSession } from "@/lib/privacy/erase";

import { workerSecret } from "./support/worker";

const post = (sessionId: string, body: unknown) =>
  POST(
    new Request(`https://tutor.test/api/internal/session/${sessionId}/turns`, {
      method: "POST",
      headers: { authorization: `Bearer ${workerSecret()}`, "content-type": "application/json" },
      body: JSON.stringify(body),
    }),
    { params: Promise.resolve({ sessionId }) },
  );

async function session(tenantId: string) {
  const sessionId = randomUUID();
  await insertSessionRecord({
    sessionId,
    tenantId,
    userId: "stu-1",
    mode: LIMITS.enums.mode[0],
    lessonPlanId: "pte-read-aloud",
    locale: LIMITS.enums.locale[0],
  });
  return sessionId;
}

const said = "Because the pauses between thought groups let the listener follow. ".repeat(200).trim();
const turns = [
  { turnId: 3, seq: 0, at: "2026-11-03T10:00:00.000Z", role: "learner", kind: "said", text: said, spoken: true, beat: "grade", targetId: "s1" },
  {
    turnId: 3, seq: 1, at: "2026-11-03T10:00:05.000Z", role: "tutor", kind: "generated",
    text: "Yes [[k1]]: the pause marks the group. Which word ends the first group?",
    heard: "Yes: the pause marks the group.", spoken: true, interrupted: true, beat: "grade",
    targetId: "s1", stage: "check", verdict: "correct", action: "advance",
    latencyMs: { queueWait: 12, decidedToHeard: 1650 },
  },
];

const rows = async (sessionId: string) =>
  (await sql<Record<string, unknown>>(
    "SELECT turn_id, seq, role, kind, text, heard, interrupted, verdict, latency_ms FROM session_turns WHERE session_id=$1 ORDER BY turn_id, seq",
    [sessionId],
  )) ?? [];

describe.skipIf(process.env.DB_INTEGRATION !== "1")("the turn journal", () => {
  it("appends a batch in full, once, however often it is sent", async () => {
    const tenantId = `it-${randomUUID()}`;
    const sessionId = await session(tenantId);

    const first = await post(sessionId, { tenantId, turns });
    expect(first.status).toBe(200);
    expect(await first.json()).toEqual({ accepted: 2, duplicates: 0, conflicts: [] });
    const again = await post(sessionId, { tenantId, turns });
    expect(await again.json()).toEqual({ accepted: 0, duplicates: 2, conflicts: [] });

    const stored = await rows(sessionId);
    expect(stored).toHaveLength(2);
    expect(stored[0]).toMatchObject({ turn_id: "3", seq: 0, role: "learner", kind: "said", text: said });
    expect(stored[1]).toMatchObject({
      role: "tutor", heard: "Yes: the pause marks the group.", interrupted: true, verdict: "correct",
      latency_ms: { queueWait: 12, decidedToHeard: 1650 },
    });
    // The learner's words, whole, for the notes to quote; only this tenant's.
    expect(await learnerWords(sessionId, tenantId)).toEqual([said]);
    expect(await learnerWords(sessionId, "another-tenant")).toEqual([]);
  });

  it("keeps a stored row as it is: other words under its key are a reported conflict", async () => {
    const tenantId = `it-${randomUUID()}`;
    const sessionId = await session(tenantId);
    await post(sessionId, { tenantId, turns });
    const other = { ...turns[0], text: "Something else entirely." };
    const response = await post(sessionId, { tenantId, turns: [other, { ...turns[1], turnId: 4, seq: 0 }] });
    expect(await response.json()).toEqual({ accepted: 1, duplicates: 0, conflicts: [{ turnId: 3, seq: 0 }] });
    expect((await rows(sessionId))[0].text).toBe(said);
    await expect(sql("UPDATE session_turns SET text='x' WHERE session_id=$1", [sessionId])).rejects.toThrow(
      /append-only/,
    );
  });

  it("belongs to the session's tenant, and goes with the session's learner data", async () => {
    const tenantId = `it-${randomUUID()}`;
    const sessionId = await session(tenantId);
    expect((await post(sessionId, { tenantId: "another-tenant", turns })).status).toBe(404);
    expect((await post(randomUUID(), { tenantId, turns })).status).toBe(404);

    await post(sessionId, { tenantId, turns });
    expect(
      await finalizeSessionRecord({
        sessionId, tenantId, endReason: "completed", durationSeconds: 60, breakdown: [],
      }),
    ).toBe(true);
    expect(await eraseSession(tenantId, sessionId)).toBe("erased");
    expect(await rows(sessionId)).toEqual([]);
    // A post that arrives after the erasure writes nothing back.
    expect((await post(sessionId, { tenantId, turns })).status).toBe(404);
    expect(await rows(sessionId)).toEqual([]);
  });

  it("an append that meets an erasure in flight waits for it, then writes nothing", async () => {
    const tenantId = `it-${randomUUID()}`;
    const sessionId = await finished(tenantId);
    await post(sessionId, { tenantId, turns });
    // An erasure has deleted the journal and marked the session, and has not committed.
    const eraser = await connection();
    try {
      await eraser.query("BEGIN");
      await eraser.query("DELETE FROM session_turns WHERE session_id=$1", [sessionId]);
      await eraser.query("UPDATE sessions SET erased_at=clock_timestamp() WHERE id=$1", [sessionId]);
      const late = post(sessionId, { tenantId, turns: [{ ...turns[0], turnId: 9 }] });
      const waited = await blockedBy(eraser);
      await eraser.query("COMMIT");
      expect(waited).toBe(true);
      expect((await late).status).toBe(404);
      expect(await rows(sessionId)).toEqual([]);
    } finally {
      await eraser.end();
    }
  });

  it("an erasure waits for an append in flight, then erases what it wrote", async () => {
    const tenantId = `it-${randomUUID()}`;
    const sessionId = await finished(tenantId);
    // An append has checked the session (as lib/db/turns.ts does) and written, uncommitted.
    const appender = await connection();
    try {
      await appender.query("BEGIN");
      await appender.query(
        "SELECT 1 FROM sessions WHERE id=$1 AND tenant_id=$2 AND erased_at IS NULL FOR SHARE",
        [sessionId, tenantId],
      );
      await appender.query(
        "INSERT INTO session_turns (session_id, tenant_id, turn_id, seq, at, role, kind, text) VALUES ($1,$2,7,0,clock_timestamp(),'learner','said',$3)",
        [sessionId, tenantId, said],
      );
      const erasing = eraseSession(tenantId, sessionId);
      const waited = await blockedBy(appender);
      await appender.query("COMMIT");
      expect(waited).toBe(true);
      expect(await erasing).toBe("erased");
      expect(await rows(sessionId)).toEqual([]);
    } finally {
      await appender.end();
    }
  });
});

/** A session that ended, so it may be erased. */
async function finished(tenantId: string) {
  const sessionId = await session(tenantId);
  expect(
    await finalizeSessionRecord({ sessionId, tenantId, endReason: "completed", durationSeconds: 60, breakdown: [] }),
  ).toBe(true);
  return sessionId;
}

/** A connection of its own, outside the app's pool: the other side of a race. */
async function connection() {
  const client = new pg.Client({ connectionString: process.env.DATABASE_URL });
  await client.connect();
  return client;
}

/** Whether another backend comes to wait on a lock `holder` holds, within a few seconds. */
async function blockedBy(holder: pg.Client): Promise<boolean> {
  const pid = (await holder.query<{ pid: number }>("SELECT pg_backend_pid() AS pid")).rows[0].pid;
  for (let tries = 0; tries < 100; tries += 1) {
    const [row] =
      (await sql<{ n: string }>(
        "SELECT count(*) AS n FROM pg_stat_activity WHERE $1 = ANY(pg_blocking_pids(pid))",
        [pid],
      )) ?? [];
    if (Number(row?.n) > 0) return true;
    await new Promise((resolve) => setTimeout(resolve, 30));
  }
  return false;
}
