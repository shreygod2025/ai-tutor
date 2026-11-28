/**
 * Postgres access for `apps/web`. Thin on purpose — a lazily-created `pg` pool
 * and a typed `query` helper. No ORM, no query builder; the schema is applied by
 * `scripts/migrate.mjs`, not from here.
 *
 * Schema: `migrations/0001_session_records.sql` (BP13 section 2.1).
 * Connection string: `serverEnv.DATABASE_URL`, via `@/lib/config`.
 *
 * THREE RULES THIS MODULE EXISTS TO ENFORCE
 *
 * 1. NO `process.env` HERE. The DSN comes from `serverEnv`, which validates it
 *    and throws if it is ever read from the browser. This module is the only
 *    place in `apps/web` that opens a database connection, and `lib/config.ts`
 *    is the only place that reads the environment.
 *
 * 2. POSTGRES BEING DOWN MUST NOT END A SESSION. Session records are a billing
 *    and audit artefact; they are not on the path that lets a student talk to a
 *    tutor. A demo on a laptop where `docker compose up postgres` was never run
 *    has to work. So `DATABASE_URL` is optional, connection failures are logged
 *    loudly and swallowed by the callers in `sessions.ts`, and nothing here
 *    throws into a request handler. See `isDatabaseConfigured()`.
 *
 * 3. PARAMETERISED QUERIES ONLY. Every value goes through `$1, $2, …`. There is
 *    no string-concatenation path in this file and there should never be one —
 *    `tenant_id` in particular is a tenant isolation boundary (P-R02).
 *
 * 4. NOTHING OUTLIVES ITS TRANSACTION. A statement here may run on a different
 *    server connection from the one before it (PgBouncer in transaction mode), so
 *    no query sets session state: no `SET` (only `SET LOCAL` or `set_config(...,
 *    true)` inside `withTransaction`), no session advisory lock, no `LISTEN`, no
 *    temporary table, no named prepared statement (`pg` sends each query as an
 *    unnamed statement, parsed and executed in one round trip). The migration
 *    runner (`scripts/migrate.mjs`) is the one session-level client: it holds an
 *    advisory lock across its files and so connects to Postgres directly.
 */
// No `import "server-only"`: that package is not a dependency of this workspace,
// and the guard already exists — `serverEnv` is a Proxy that throws on any read
// from the browser (lib/config.ts), so a client bundle importing this module
// fails loudly at the first query rather than connecting with an empty DSN.
import { LIMITS } from "@tutor/contracts";
import { Pool, type PoolClient, type QueryResultRow } from "pg";
import { serverEnv } from "@/lib/config";

/**
 * Fail fast rather than hanging a session-init request behind a dead container.
 * Well under the browser's patience and under any sane request timeout.
 */
const CONNECT_TIMEOUT_MS = 3_000;
const IDLE_TIMEOUT_MS = 30_000;

let pool: Pool | undefined;
/** Latched so a permanently-absent database logs its banner once, not per request. */
let warnedUnconfigured = false;

/**
 * Whether a DSN is configured at all.
 *
 * Callers use this to skip database work silently instead of logging a failure
 * for every request: no `DATABASE_URL` is a legitimate local configuration in
 * Week 1, not an error.
 */
export function isDatabaseConfigured(): boolean {
  return Boolean(serverEnv.DATABASE_URL);
}

/**
 * The process-wide pool, created on first use.
 *
 * Lazy because module-eval-time construction would open sockets during
 * `next build`, and because a missing DSN must not break importing this module.
 * Returns `undefined` — never throws — when nothing is configured.
 */
function getPool(): Pool | undefined {
  const dsn = serverEnv.DATABASE_URL;
  if (!dsn) {
    if (!warnedUnconfigured) {
      warnedUnconfigured = true;
      console.warn(
        "[db] DATABASE_URL is not set — session records will not be written. " +
          "The session itself is unaffected. Set it in .env (see .env.example) " +
          "and run `docker compose up -d postgres` to enable persistence.",
      );
    }
    return undefined;
  }

  if (!pool) {
    pool = new Pool({
      connectionString: dsn,
      // One web replica's share of Postgres's connections (LIMITS.database.$commentPool).
      max: LIMITS.database.poolMaxClients,
      connectionTimeoutMillis: CONNECT_TIMEOUT_MS,
      idleTimeoutMillis: IDLE_TIMEOUT_MS,
    });

    // A pooled client can die between checkouts (container restart, network
    // blip). `pg` emits that on the pool, and an unhandled 'error' event on an
    // EventEmitter takes the whole Node process down — which would turn "the
    // database went away" into "the tutor went away". Log and continue.
    pool.on("error", (err: Error) => {
      console.error("[db] idle client error (pool continues):", err.message);
    });
  }

  return pool;
}

/* -------------------------------------------------------------------------- */
/* Circuit breaker                                                             */
/* -------------------------------------------------------------------------- */
/*
 * A REFUSED connection (container not running) fails in about a millisecond, so
 * it costs a session nothing. A HANGING one does not: an unreachable host, a
 * firewall that drops rather than rejects, or a Postgres that has stopped
 * accepting connections all stall for the full CONNECT_TIMEOUT_MS — and because
 * a failed connect is never pooled, EVERY session-init request pays it again.
 * Three seconds added to every session start is exactly the kind of thing that
 * ruins a demo, which is the failure this whole module is written to avoid.
 *
 * So after a few consecutive failures we stop trying for a cool-off window and
 * fail instantly instead. Writes are still skipped loudly — the breaker changes
 * how long a doomed write takes, never whether its loss is reported.
 */
const BREAKER_FAILURE_THRESHOLD = 3;
const BREAKER_COOLDOWN_MS = 30000;

let consecutiveFailures = 0;
let breakerOpenUntil = 0;

/** Thrown instead of stalling when the breaker is open. Carries no stack of interest. */
export class DatabaseUnavailableError extends Error {
  constructor(msUntilRetry: number) {
    super(
      `database circuit breaker is open after ${BREAKER_FAILURE_THRESHOLD} ` +
        `consecutive failures; not retrying for ${Math.ceil(msUntilRetry / 1000)}s`,
    );
    this.name = "DatabaseUnavailableError";
  }
}

function recordSuccess(): void {
  if (consecutiveFailures > 0 || breakerOpenUntil > 0) {
    console.warn("[db] connection recovered; circuit breaker closed.");
  }
  consecutiveFailures = 0;
  breakerOpenUntil = 0;
}

function recordFailure(): void {
  consecutiveFailures += 1;
  if (consecutiveFailures >= BREAKER_FAILURE_THRESHOLD && breakerOpenUntil <= Date.now()) {
    breakerOpenUntil = Date.now() + BREAKER_COOLDOWN_MS;
    console.error(
      `[db] ${consecutiveFailures} consecutive failures — circuit breaker OPEN for ` +
        `${BREAKER_COOLDOWN_MS / 1000}s. Session records will be skipped, and sessions ` +
        "will continue to work without them.",
    );
  }
}

/**
 * Run a parameterised query.
 *
 * Returns `undefined` when no database is configured at all, so callers can
 * branch on presence without a try/catch for the ordinary case.
 *
 * Genuine failures (Postgres down, constraint violation, bad SQL) still throw —
 * swallowing those here would hide real bugs, and would make the boolean that
 * `sessions.ts` returns a lie. The decision to continue anyway is made per call
 * site, where it can be reasoned about.
 */
export async function query<Row extends QueryResultRow = QueryResultRow>(
  text: string,
  params: readonly unknown[] = [],
): Promise<Row[] | undefined> {
  const p = getPool();
  if (!p) {
    return undefined;
  }
  const now = Date.now();
  if (breakerOpenUntil > now) {
    throw new DatabaseUnavailableError(breakerOpenUntil - now);
  }
  try {
    const result = await p.query<Row>(text, params as unknown[]);
    recordSuccess();
    return result.rows;
  } catch (err) {
    // Only CONNECTIVITY failures should open the breaker. A SQLSTATE means the
    // server received the statement and answered — the connection is healthy and
    // the bug is in our SQL, which a cool-off period would only hide.
    if (hasSqlState(err)) {
      recordSuccess();
    } else {
      recordFailure();
    }
    throw err;
  }
}

/** True when Postgres itself answered with an error (5-character SQLSTATE). */
function hasSqlState(err: unknown): boolean {
  const code = (err as { code?: unknown } | null)?.code;
  return typeof code === "string" && /^[0-9A-Z]{5}$/.test(code);
}

/**
 * Run several statements on one connection inside a transaction.
 *
 * Unused in Week 1 — session init is a single INSERT. It is here because the
 * Week 5 admin work writes `sessions` and `session_cost_breakdown` together and
 * must not half-write them, and because a second module growing its own pool is
 * how connection leaks start.
 */
export async function withTransaction<T>(
  fn: (client: PoolClient) => Promise<T>,
): Promise<T | undefined> {
  const p = getPool();
  if (!p) {
    return undefined;
  }
  const client = await p.connect();
  try {
    await client.query("BEGIN");
    const out = await fn(client);
    await client.query("COMMIT");
    return out;
  } catch (err) {
    try {
      await client.query("ROLLBACK");
    } catch (rollbackErr) {
      // The connection is already broken; the original error is the useful one.
      console.error(
        "[db] ROLLBACK failed:",
        rollbackErr instanceof Error ? rollbackErr.message : rollbackErr,
      );
    }
    throw err;
  } finally {
    client.release();
  }
}

/**
 * Close the pool. For test teardown and graceful shutdown; Next.js does not call
 * it in dev.
 */
export async function closePool(): Promise<void> {
  if (pool) {
    const p = pool;
    pool = undefined;
    await p.end();
  }
}

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W1-T17): TLS for a non-local Postgres                     */
/* -------------------------------------------------------------------------- */
/*
 * The Compose Postgres is plaintext on localhost, so no `ssl` option is set. A
 * managed instance, or Postgres on a different host inside TCY's network, needs
 * `ssl: { ca, rejectUnauthorized: true }` added to the Pool config above and the
 * CA surfaced through `lib/config.ts` — not read from `process.env` here.
 *
 * Do NOT reach for `rejectUnauthorized: false` to make a certificate error go
 * away. Session records carry tenant identifiers.
 */
