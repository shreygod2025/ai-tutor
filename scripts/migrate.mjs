import { readFile, readdir } from "node:fs/promises";
import { migrationChecksums } from "./migration-checksum.mjs";
import { fileURLToPath } from "node:url";
import pg from "pg";

if (!process.env.DATABASE_URL && !process.env.DATABASE_DIRECT_URL) {
  try { process.loadEnvFile?.(".env"); } catch { /* explicit environment also supported */ }
}
// The runner holds a session-level advisory lock across every file, so it needs one server
// connection for its whole run: Postgres itself, never a transaction-mode pooler such as
// PgBouncer. DATABASE_DIRECT_URL names Postgres directly where DATABASE_URL is a pooler.
const connectionString = process.env.DATABASE_DIRECT_URL || process.env.DATABASE_URL;
if (!connectionString) throw new Error("DATABASE_URL is required for migrations");
const limits = JSON.parse(
  await readFile(new URL("../packages/contracts/limits.json", import.meta.url), "utf8"),
);
// Every lock a migration takes is waited for at most this long. One that would wait longer
// (a live transaction holds its table) fails and changes nothing, instead of queueing every
// write to that table behind it; running the migrations again applies it.
const LOCK_TIMEOUT = `${limits.database.migrationLockTimeoutSeconds}s`;
const LOCK_NOT_AVAILABLE = "55P03";
const client = new pg.Client({ connectionString });
await client.connect();
try {
  await client.query("SELECT pg_advisory_lock(hashtext('tcy-schema-migrations'))");
  await client.query("CREATE TABLE IF NOT EXISTS schema_migrations(name text PRIMARY KEY, sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())");
  const directory = fileURLToPath(new URL("../migrations/", import.meta.url));
  for (const name of (await readdir(directory)).filter(name => /^\d+.*\.sql$/.test(name)).sort()) {
    const sql = await readFile(new URL(`../migrations/${name}`, import.meta.url), "utf8");
    const checksums = migrationChecksums(sql, name);
    const hash = checksums.canonical;
    const prior = await client.query("SELECT sha256 FROM schema_migrations WHERE name=$1", [name]);
    if (prior.rows.length) {
      if (!checksums.compatible.has(prior.rows[0].sha256)) throw new Error(`Applied migration changed: ${name}`);
      continue;
    }
    await client.query("BEGIN");
    try {
      // SET LOCAL lock_timeout: this migration's transaction only.
      await client.query("SELECT set_config('lock_timeout', $1, true)", [LOCK_TIMEOUT]);
      await client.query(sql);
      await client.query("INSERT INTO schema_migrations(name,sha256) VALUES($1,$2)", [name, hash]);
      await client.query("COMMIT");
      console.log(`Applied ${name}`);
    } catch (error) {
      await client.query("ROLLBACK");
      if (error?.code === LOCK_NOT_AVAILABLE) {
        console.error(
          `Not applied ${name}: a lock it needs was held longer than lock_timeout ` +
            `(${LOCK_TIMEOUT}). Nothing of it was applied; run the migrations again.`,
        );
      }
      throw error;
    }
  }
} finally {
  await client.end();
}
