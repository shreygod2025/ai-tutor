/**
 * The migration runner (scripts/migrate.mjs) against a real Postgres: a migration whose lock
 * a live transaction holds waits at most `LIMITS.database.migrationLockTimeoutSeconds`, then
 * fails and changes nothing, and the next run applies it.
 *
 * Opt-in (`DB_INTEGRATION=1` with `DATABASE_URL`): it creates a database of its own on that
 * server, migrates it, and drops it.
 */
import { execFile } from "node:child_process";
import { randomBytes } from "node:crypto";
import { resolve } from "node:path";
import { promisify } from "node:util";

import pg from "pg";
import { describe, expect, it } from "vitest";

import { LIMITS } from "@tutor/contracts";

const run = promisify(execFile);
const MIGRATE = resolve(__dirname, "../../../scripts/migrate.mjs");
const WAIT_MS = LIMITS.database.migrationLockTimeoutSeconds * 1000;

/** The test server's address, on `database`. */
function on(database: string): string {
  const url = new URL(process.env.DATABASE_URL ?? "");
  url.pathname = `/${database}`;
  return url.toString();
}

/** One run of the runner: its exit code (-1 when it had to be killed) and what it printed. */
async function migrate(url: string): Promise<{ code: number; out: string }> {
  try {
    const { stdout, stderr } = await run(process.execPath, [MIGRATE], {
      env: { ...process.env, DATABASE_URL: url },
      timeout: WAIT_MS * 4,
    });
    return { code: 0, out: stdout + stderr };
  } catch (error) {
    const failed = error as { code?: number; killed?: boolean; stdout?: string; stderr?: string };
    return {
      code: failed.killed ? -1 : (failed.code ?? 1),
      out: `${failed.stdout ?? ""}${failed.stderr ?? ""}`,
    };
  }
}

describe.skipIf(process.env.DB_INTEGRATION !== "1")("the migration runner", () => {
  it(
    "gives up a migration whose lock is held past the timeout, and applies it on the next run",
    async () => {
      const database = `migrate_lock_${randomBytes(6).toString("hex")}`;
      const admin = new pg.Client({ connectionString: process.env.DATABASE_URL });
      await admin.connect();
      await admin.query(`CREATE DATABASE ${database}`);
      const url = on(database);
      const writer = new pg.Client({ connectionString: url });
      try {
        expect((await migrate(url)).code).toBe(0);
        await writer.connect();
        // The turn journal's migration is due again, and a live transaction is writing to
        // sessions, which its foreign key must lock.
        await writer.query("DROP TABLE session_turns");
        await writer.query("DELETE FROM schema_migrations WHERE name='0014_session_turns.sql'");
        await writer.query("BEGIN");
        await writer.query("LOCK TABLE sessions IN ROW EXCLUSIVE MODE");
        const started = Date.now();
        const blocked = await migrate(url);
        const waited = Date.now() - started;
        await writer.query("ROLLBACK");
        // It failed of itself after the timeout, rather than waiting until it was killed.
        expect(blocked.code).toBeGreaterThan(0);
        expect(waited).toBeGreaterThanOrEqual(WAIT_MS);
        expect(waited).toBeLessThan(WAIT_MS * 3);
        expect(blocked.out).toMatch(/Not applied 0014_session_turns\.sql.*lock_timeout/);
        const recorded = await writer.query(
          "SELECT 1 FROM schema_migrations WHERE name='0014_session_turns.sql'",
        );
        expect(recorded.rows).toEqual([]);
        const again = await migrate(url);
        expect(again.code).toBe(0);
        expect(again.out).toMatch(/Applied 0014_session_turns\.sql/);
      } finally {
        await writer.end().catch(() => undefined);
        await admin.query(`DROP DATABASE IF EXISTS ${database} WITH (FORCE)`);
        await admin.end();
      }
    },
    WAIT_MS * 12,
  );
});
