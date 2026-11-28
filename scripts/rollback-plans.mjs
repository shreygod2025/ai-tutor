// Before rolling back to a release that teaches an earlier plan shape: give that release the
// plans it can teach, so it teaches them as they were instead of preparing every topic again
// while a learner waits.
//
// `--to-schema <n>` is the shape the release rolled back to teaches: its
// LIMITS.lesson.blueprintSchemaVersion, or 1 for the segment-shaped plans that carry no
// `schemaVersion` (6c2ea62 and earlier). `--to-compiler` is that release's
// LIMITS.lesson.compilerVersion.
//
// Every plan a release makes is kept in `lesson_plans`, and the newer release writes each plan
// it makes onto the version's `lessons` row too, moves `topic_current` to it, and leaves a
// version whose re-plan failed `failed`. A release of shape 2 or later teaches a topic from
// `topic_current`: a current plan of another shape is planned again on the first launch (a
// paid compile while the learner waits). A release of shape 1 reads only the `lessons` row: it
// would wipe a plan of another shape and compile again, and refuse a `failed` version although
// its plan of shape 1 is intact. So, for each version that has a plan of shape <n>:
//
// - a version whose row holds a plan of another shape, or that is `failed` or `preparing`, or
//   (shape 2 or later) whose topic is current on a plan of this version of another shape,
//   gets one plan of shape <n>: the newest made by `--to-compiler`, else the newest. A plan
//   made by another compiler is planned again by that release's own rule, while its learners
//   are taught it.
// - Its row gets that plan's blueprint, pages and title, is `ready` with no lease, and is
//   planned again (`target_compiler_version` '', no failures counted) when the newer release
//   is deployed again.
// - Shape 2 or later: a topic current on a plan of this version of another shape is made
//   current on that plan, when its document is approved (or it has none), as the web's own
//   promotion does. Shape 1 leaves `topic_current` alone, since that release never reads it.
//
// A version with no plan of shape <n> (first prepared by the newer release) is left: the
// release rolled back to prepares it on its first launch, or its pre-warm does. Sessions,
// `lesson_plans` and documents are not changed.
//
//   node scripts/rollback-plans.mjs --to-schema <n> --to-compiler <version> [--apply]
//
// A dry run unless --apply; it prints counts only. --apply refuses while a lesson is running
// or a preparation holds a lease. Reads DATABASE_DIRECT_URL, else DATABASE_URL.
// docs/operations/runbooks/release-lesson-plans.md is the procedure.
import { readFile } from "node:fs/promises";
import { parseArgs } from "node:util";
import pg from "pg";

if (!process.env.DATABASE_URL && !process.env.DATABASE_DIRECT_URL) {
  try { process.loadEnvFile?.(".env"); } catch { /* explicit environment also supported */ }
}
const connectionString = process.env.DATABASE_DIRECT_URL || process.env.DATABASE_URL;
if (!connectionString) throw new Error("DATABASE_DIRECT_URL or DATABASE_URL is required");
const limits = JSON.parse(
  await readFile(new URL("../packages/contracts/limits.json", import.meta.url), "utf8"),
);
const [PREPARING, READY, FAILED] = limits.enums.lessonStatus;
const APPROVED = limits.enums.documentState[1];
/** The shape of the plans that carry no `schemaVersion`. */
const FIRST_SHAPE = 1;

const { values: flags } = parseArgs({
  options: {
    "to-schema": { type: "string" },
    "to-compiler": { type: "string" },
    apply: { type: "boolean", default: false },
  },
});
const target = flags["to-compiler"];
if (!target) throw new Error("--to-compiler: LIMITS.lesson.compilerVersion of the release rolled back to");
const shape = Number(flags["to-schema"]);
if (!Number.isInteger(shape) || shape < FIRST_SHAPE) {
  throw new Error(
    `--to-schema: LIMITS.lesson.blueprintSchemaVersion of the release rolled back to (${FIRST_SHAPE} for plans with no schemaVersion)`,
  );
}
/** Whether that release reads `topic_current`: every release of a later shape than the first. */
const readsCurrent = shape > FIRST_SHAPE;

const VALUES = {
  compiler: target,
  preparing: PREPARING,
  failed: FAILED,
  ready: READY,
  shape: String(shape),
  approved: APPROVED,
  ttl: limits.livekit.tokenTtlSeconds,
};

/** A statement written with `:name` placeholders, bound positionally to the values it uses. */
function bound(text) {
  const names = [];
  const sql = text.replace(/(?<!:):([a-z]+)\b/g, (_, name) => {
    if (!(name in VALUES)) throw new Error(`rollback-plans: no value for :${name}`);
    if (!names.includes(name)) names.push(name);
    return `$${names.indexOf(name) + 1}`;
  });
  return [sql, names.map((name) => VALUES[name])];
}

/** Whether the plan on `alias` has the shape restored. */
const ofShape = (alias) =>
  readsCurrent
    ? `COALESCE((${alias}.blueprint->>'schemaVersion')=:shape,false)`
    : `((${alias}.blueprint->>'schemaVersion') IS NULL)`;

/** The topic is current on a plan of the version `l`, of another shape. */
const CURRENT_OTHER = `EXISTS (SELECT 1 FROM topic_current t JOIN lesson_plans c ON c.id=t.plan_id
    WHERE t.tenant_id=l.tenant_id AND t.topic_id=l.lesson_id AND c.version=l.version AND NOT ${ofShape("c")})`;

/** The versions to restore and the plan each gets: the newest of the target compiler first. */
const PICK = `
  SELECT DISTINCT ON (l.tenant_id, l.lesson_id, l.version)
         l.tenant_id, l.lesson_id, l.version, p.id AS plan_id, p.document_id, p.blueprint, p.sources,
         p.title, p.compiler_version
  FROM lessons l
  JOIN lesson_plans p ON p.tenant_id=l.tenant_id AND p.topic_id=l.lesson_id AND p.version=l.version
  WHERE ${ofShape("p")}
    AND (NOT ${ofShape("l")} OR l.status IN (:preparing, :failed)${readsCurrent ? ` OR ${CURRENT_OTHER}` : ""})
  ORDER BY l.tenant_id, l.lesson_id, l.version, (p.compiler_version=:compiler) DESC, p.created_at DESC`;

/** The topics current on a plan of another shape that the picked plan of their version replaces. */
const MOVES = `
  SELECT t.tenant_id, t.topic_id, pick.plan_id, pick.document_id
  FROM topic_current t
  JOIN lesson_plans c ON c.id=t.plan_id AND NOT ${ofShape("c")}
  JOIN pick ON pick.tenant_id=t.tenant_id AND pick.lesson_id=t.topic_id AND pick.version=c.version
  LEFT JOIN documents d ON d.id=pick.document_id
  WHERE pick.document_id IS NULL OR d.state=:approved`;

async function counts(db) {
  const { rows } = await db.query(
    ...bound(`WITH pick AS (${PICK}), moves AS (${MOVES})
     SELECT
       (SELECT count(*)::int FROM pick) AS restore,
       (SELECT count(*)::int FROM pick WHERE compiler_version=:compiler) AS restore_as_is,
       (SELECT count(*)::int FROM pick WHERE compiler_version<>:compiler) AS restore_then_recompiled,
       (SELECT count(*)::int FROM lessons l WHERE NOT ${ofShape("l")}
          AND NOT EXISTS (SELECT 1 FROM lesson_plans p WHERE p.tenant_id=l.tenant_id
            AND p.topic_id=l.lesson_id AND p.version=l.version AND ${ofShape("p")})) AS other_shape_only,
       (SELECT count(*)::int FROM lessons l WHERE NOT ${ofShape("l")}) AS rows_other_shape,
       (SELECT count(*)::int FROM lessons WHERE status=:failed) AS rows_failed,
       (SELECT count(*)::int FROM lessons WHERE status=:preparing) AS rows_preparing,
       (SELECT count(*)::int FROM topic_current t JOIN lesson_plans c ON c.id=t.plan_id
          WHERE NOT ${ofShape("c")}) AS topics_other_shape,
       (SELECT count(*)::int FROM moves) AS topics_moved,
       (SELECT count(*)::int FROM session_lessons s JOIN lesson_plans p ON p.id=s.plan_id
          WHERE NOT ${ofShape("p")}) AS sessions_on_other_shape,
       (SELECT count(*)::int FROM sessions WHERE ended_at IS NULL
          AND started_at > now() - (:ttl * interval '1 second')) AS sessions_running,
       (SELECT count(*)::int FROM lessons WHERE lease_expires_at > now()) AS leases_held`),
  );
  return rows[0];
}

function report(label, c) {
  console.log(`rollback-plans: ${label} (to plans of shape ${shape}, compiler ${target})`);
  console.log(`  lessons rows holding a plan of another shape: ${c.rows_other_shape}; failed: ${c.rows_failed}; preparing: ${c.rows_preparing}`);
  console.log(`  versions to restore from their plan of shape ${shape}: ${c.restore}`);
  console.log(`    taught as they are by that release (its compiler ${target}): ${c.restore_as_is}`);
  console.log(`    planned again by that release's own rule (a plan of another compiler): ${c.restore_then_recompiled}`);
  console.log(`  versions with no plan of shape ${shape}, prepared by that release on first launch or by its pre-warm: ${c.other_shape_only}`);
  if (readsCurrent) {
    console.log(`  topics current on a plan of another shape: ${c.topics_other_shape}; made current on their version's plan of shape ${shape}: ${c.topics_moved}`);
  }
  console.log(`  sessions pinned to a plan of another shape (their notes are that release's reading of it): ${c.sessions_on_other_shape}`);
  console.log(`  lessons running now: ${c.sessions_running}; preparations holding a lease: ${c.leases_held}`);
}

const db = new pg.Client({ connectionString });
await db.connect();
try {
  const before = await counts(db);
  report(flags.apply ? "before" : "dry run, nothing changed", before);
  if (!flags.apply) process.exit(0);
  if (before.sessions_running || before.leases_held) {
    console.error("rollback-plans: not applied: a lesson is running or a preparation holds a lease; wait, then run it again");
    process.exit(1);
  }
  await db.query("BEGIN");
  // The topics first, while the pick still finds each version by its row's shape.
  const moved = readsCurrent
    ? await db.query(
        ...bound(`WITH pick AS (${PICK}), moves AS (${MOVES})
         UPDATE topic_current t SET plan_id=moves.plan_id, document_id=moves.document_id, updated_at=now()
         FROM moves WHERE t.tenant_id=moves.tenant_id AND t.topic_id=moves.topic_id
         RETURNING t.topic_id`),
      )
    : { rowCount: 0 };
  const restored = await db.query(
    ...bound(`WITH pick AS (${PICK})
     UPDATE lessons l SET blueprint=pick.blueprint, sources=pick.sources, title=pick.title, status=:ready,
       error=NULL, lease_owner=NULL, lease_expires_at=NULL, target_compiler_version='', failures=0,
       updated_at=now()
     FROM pick WHERE l.tenant_id=pick.tenant_id AND l.lesson_id=pick.lesson_id AND l.version=pick.version
     RETURNING l.version`),
  );
  await db.query("COMMIT");
  console.log(`rollback-plans: restored ${restored.rowCount} version(s); ${moved.rowCount} topic(s) made current on them`);
  report("after", await counts(db));
} catch (error) {
  await db.query("ROLLBACK").catch(() => undefined);
  throw error;
} finally {
  await db.end();
}
