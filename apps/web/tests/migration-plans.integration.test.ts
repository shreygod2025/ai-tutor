/**
 * Migration 0015 (documents and plans) against a database the release before it left:
 * it waits for a running claim instead of deadlocking with it, and it seeds every existing
 * copy of a lesson as a plan of its own tenant, topic and version.
 *
 * Opt-in (`DB_INTEGRATION=1` with `DATABASE_URL`): it creates a database of its own on that
 * server, applies the migrations before 0015 by hand, writes the earlier release's rows,
 * runs the runner (scripts/migrate.mjs) for the rest, and drops the database.
 */
import { execFile } from "node:child_process";
import { randomBytes, randomUUID } from "node:crypto";
import { readdir, readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { promisify } from "node:util";

import pg from "pg";
import { describe, expect, it } from "vitest";

import { LIMITS } from "@tutor/contracts";

/** The runner's own checksum, so the runner reads the hand-applied migrations as its own. */
const CHECKSUM_MODULE = pathToFileURL(resolve(__dirname, "../../../scripts/migration-checksum.mjs")).href;

const run = promisify(execFile);
const MIGRATE = resolve(__dirname, "../../../scripts/migrate.mjs");
const MIGRATIONS = resolve(__dirname, "../../../migrations");
const PLANS = "0015_documents_and_plans.sql";
const WAIT_MS = LIMITS.database.migrationLockTimeoutSeconds * 1000;
const DEADLOCK = "40P01";

function on(database: string): string {
  const url = new URL(process.env.DATABASE_URL ?? "");
  url.pathname = `/${database}`;
  return url.toString();
}

/** The migrations before 0015, applied and recorded as the runner records them. */
async function migrateBefore(client: pg.Client, last: string): Promise<void> {
  const { migrationChecksums } = (await import(CHECKSUM_MODULE)) as {
    migrationChecksums: (sql: string, name: string) => { canonical: string };
  };
  await client.query(
    "CREATE TABLE IF NOT EXISTS schema_migrations(name text PRIMARY KEY, sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())",
  );
  for (const name of (await readdir(MIGRATIONS)).filter((file) => /^\d+.*\.sql$/.test(file)).sort()) {
    if (name >= last) break;
    const sql = await readFile(resolve(MIGRATIONS, name), "utf8");
    await client.query(sql);
    await client.query("INSERT INTO schema_migrations(name,sha256) VALUES($1,$2)", [
      name,
      migrationChecksums(sql, name).canonical,
    ]);
  }
}

/** A lesson as the release before plans stored it, and a session pinned to a copy of it. */
async function earlierLesson(client: pg.Client, tenantId: string, lessonId: string, version: string) {
  const blueprint = { title: "Repeat Sentence", segments: [{ id: "s1" }], compilerVersion: "2026-10-30.1" };
  const sources = [{ id: "page-1", title: "Page 1", text: "You hear one sentence once." }];
  await client.query(
    `INSERT INTO lessons(tenant_id,lesson_id,version,title,locale,status,sources,blueprint)
     VALUES($1,$2,$3,'Repeat Sentence','en','ready',$4::jsonb,$5::jsonb)`,
    [tenantId, lessonId, version, JSON.stringify(sources), JSON.stringify(blueprint)],
  );
  const sessionId = randomUUID();
  await client.query(
    `INSERT INTO session_lessons(session_id,tenant_id,lesson_id,version,compiled_lesson)
     SELECT $1,tenant_id,lesson_id,version,to_jsonb(l) FROM lessons l
     WHERE tenant_id=$2 AND lesson_id=$3 AND version=$4`,
    [sessionId, tenantId, lessonId, version],
  );
  return sessionId;
}

describe.skipIf(process.env.DB_INTEGRATION !== "1")("migration 0015", () => {
  it(
    "waits for a running claim, then seeds each tenant's, topic's and version's copy as its own plan",
    async () => {
      const database = `migrate_plans_${randomBytes(6).toString("hex")}`;
      const admin = new pg.Client({ connectionString: process.env.DATABASE_URL });
      await admin.connect();
      await admin.query(`CREATE DATABASE ${database}`);
      const url = on(database);
      const setup = new pg.Client({ connectionString: url });
      const claim = new pg.Client({ connectionString: url });
      try {
        await setup.connect();
        await claim.connect();
        await migrateBefore(setup, PLANS);
        // The same bytes and the same plan, under two tenants and two topics.
        const version = "a".repeat(64);
        const pinned = {
          tcy: await earlierLesson(setup, "tcy", "688557", version),
          other: await earlierLesson(setup, "other", "688557", version),
          twin: await earlierLesson(setup, "tcy", "688558", version),
        };

        // A claim of the running release has its target, `session_lessons`, and is about to
        // read `lessons` (UPDATE session_lessons ... FROM lessons) when the migration starts.
        await claim.query("BEGIN");
        await claim.query("LOCK TABLE session_lessons IN ROW EXCLUSIVE MODE");
        const migrated = run(process.execPath, [MIGRATE], {
          env: { ...process.env, DATABASE_URL: url },
          timeout: WAIT_MS * 4,
        }).catch((error: { stdout?: string; stderr?: string }) => ({
          stdout: `${error.stdout ?? ""}${error.stderr ?? ""}`,
        }));
        // The migration waits on the claim's table, holding nothing the claim needs.
        const claimPid = (await claim.query<{ pid: number }>("SELECT pg_backend_pid() AS pid")).rows[0].pid;
        for (let tries = 0; ; tries += 1) {
          const waiting = await setup.query(
            `SELECT 1 FROM pg_locks w JOIN pg_locks h ON h.relation=w.relation AND h.granted
             WHERE NOT w.granted AND w.relation='session_lessons'::regclass AND h.pid=$1`,
            [claimPid],
          );
          if (waiting.rows.length) break;
          if (tries > WAIT_MS / 50) throw new Error("the migration never waited on the claim");
          await new Promise((wake) => setTimeout(wake, 50));
        }
        await claim.query(`SET LOCAL statement_timeout=${WAIT_MS / 2}`);
        const read = await claim.query("SELECT count(*)::int AS n FROM lessons").catch((error: { code?: string }) => error);
        expect((read as { code?: string }).code).not.toBe(DEADLOCK);
        expect((read as pg.QueryResult<{ n: number }>).rows?.[0]?.n).toBe(3);
        await claim.query("COMMIT");
        const { stdout } = await migrated;
        expect(stdout).toMatch(/Applied 0015_documents_and_plans\.sql/);

        // Each copy is its own tenant's, topic's and version's plan; none is shared.
        const plans = await setup.query<{ tenant_id: string; topic_id: string }>(
          "SELECT tenant_id,topic_id FROM lesson_plans ORDER BY tenant_id,topic_id",
        );
        expect(plans.rows).toEqual([
          { tenant_id: "other", topic_id: "688557" },
          { tenant_id: "tcy", topic_id: "688557" },
          { tenant_id: "tcy", topic_id: "688558" },
        ]);
        const crossed = await setup.query(
          `SELECT s.session_id FROM session_lessons s JOIN lesson_plans p ON p.id=s.plan_id
           WHERE p.tenant_id<>s.tenant_id OR p.topic_id<>s.lesson_id OR p.version<>s.version`,
        );
        expect(crossed.rows).toEqual([]);
        const pins = await setup.query<{ session_id: string; plan_id: string }>(
          "SELECT session_id,plan_id FROM session_lessons",
        );
        expect(pins.rows.every((row) => row.plan_id)).toBe(true);
        expect(new Set(pins.rows.map((row) => row.plan_id)).size).toBe(Object.keys(pinned).length);
        const current = await setup.query(
          `SELECT t.tenant_id FROM topic_current t JOIN lesson_plans p ON p.id=t.plan_id
           WHERE p.tenant_id<>t.tenant_id OR p.topic_id<>t.topic_id`,
        );
        expect(current.rows).toEqual([]);
        expect((await setup.query("SELECT 1 FROM topic_current")).rows).toHaveLength(3);
      } finally {
        await claim.query("ROLLBACK").catch(() => undefined);
        await claim.end().catch(() => undefined);
        await setup.end().catch(() => undefined);
        await admin.query(`DROP DATABASE IF EXISTS ${database} WITH (FORCE)`);
        await admin.end();
      }
    },
    WAIT_MS * 12,
  );
});
