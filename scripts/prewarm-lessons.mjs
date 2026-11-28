// The pre-warm, run once right after an upgrade that changes the lesson plan's shape
// (LIMITS.lesson.blueprintSchemaVersion). A topic whose current plan has an earlier shape is
// taught to nobody until it is planned again, and its first learner would otherwise wait
// for that on the start screen. This asks the web app to plan every such topic again, then
// reports until each is ready or failed. A topic whose current plan is degraded (made with
// something standing in for a compile call that failed) is taught as it is, and planned
// again by each run that finds it; one whose new plan is degraded again is named. With
// --compiler, a topic whose current plan a compiler other than LIMITS.lesson.compilerVersion
// made is planned again too, so no learner is taught that plan while a launch re-plans it
// in the background; one whose new plan another compiler made again (a worker of an
// earlier release took the job) is named. Each re-plan is one compile the worker pays for,
// so it first says how many it will start; --dry-run stops there.
//
//   node scripts/prewarm-lessons.mjs [--dry-run] [--compiler] [--limit N] [--tenant TENANT_ID]
//
// Needs TUTOR_WEB_INTERNAL_URL and WORKER_SHARED_SECRET, as the worker and the retention
// sweep do. docs/operations/runbooks/prewarm-lessons.md is the procedure.
import { readFile } from "node:fs/promises";
import { parseArgs } from "node:util";

import { MS, elapsed, watch } from "./lesson-watch.mjs";

const limits = JSON.parse(
  await readFile(new URL("../packages/contracts/limits.json", import.meta.url), "utf8"),
);
const PREPARE = limits.lesson.prepare;
const [PREPARING, READY, FAILED] = limits.enums.lessonStatus;
const [SHAPE, DEGRADED, COMPILER] = limits.enums.replanReason;

const { values: flags } = parseArgs({
  options: {
    "dry-run": { type: "boolean", default: false },
    compiler: { type: "boolean", default: false },
    limit: { type: "string" },
    tenant: { type: "string" },
  },
});
const limit = flags.limit === undefined ? Infinity : Number(flags.limit);
if (!Number.isInteger(limit) && limit !== Infinity) throw new Error("--limit takes a whole number");
if (limit < 0) throw new Error("--limit takes a whole number");

const base = process.env.TUTOR_WEB_INTERNAL_URL;
const secret = process.env.WORKER_SHARED_SECRET;
if (!base || !secret) throw new Error("TUTOR_WEB_INTERNAL_URL and WORKER_SHARED_SECRET are required");
const headers = { Authorization: `Bearer ${secret}`, "Content-Type": "application/json" };
const route = new URL("/api/internal/lessons/replan", base);

const key = (topic) => `${topic.tenantId}/${topic.topicId}`;
/** The compiler that made a topic's plan, as the list names it. */
const compilerOf = (topic) => topic.compilerVersion || "(none recorded)";
/** Why a topic is listed, as its line says it: asked with --compiler, every reason is named. */
const why = (topic) =>
  flags.compiler
    ? `  ${topic.reason}` + (topic.reason === COMPILER ? ` ${compilerOf(topic)}` : "")
    : topic.degraded
      ? "  degraded"
      : "";
const line = (topic) =>
  `  ${topic.tenantId}  ${topic.topicId}  ${topic.version.slice(0, 12)}  ${topic.status}` +
  why(topic) +
  (topic.status === FAILED ? `  (${topic.failures} of ${PREPARE.replanAttempts} attempts failed)` : "");

/**
 * Every topic whose current plan has an earlier shape or is degraded, or with --compiler
 * was made by another compiler, of the tenant asked for or all.
 */
async function outdated() {
  const url = new URL(route);
  if (flags.tenant) url.searchParams.set("tenantId", flags.tenant);
  if (flags.compiler) url.searchParams.set("compiler", "true");
  const response = await fetch(url, { headers });
  if (!response.ok) throw new Error(`the web app refused the list: ${response.status}`);
  return (await response.json()).topics;
}

async function replan(topic) {
  const response = await fetch(route, {
    method: "POST",
    headers,
    body: JSON.stringify({
      tenantId: topic.tenantId,
      topicId: topic.topicId,
      ...(flags.compiler ? { compiler: true } : {}),
    }),
  });
  if (!response.ok) throw new Error(`the web app refused ${key(topic)}: ${response.status}`);
  return response.json();
}

const listed = await outdated();
const degraded = listed.filter((topic) => topic.degraded).length;
const ofCompiler = listed.filter((topic) => topic.reason === COMPILER).length;
console.log(
  `pre-warm: ${listed.length - degraded - ofCompiler} topic(s) have a plan of an earlier shape than the worker teaches ` +
    `(schemaVersion ${limits.lesson.blueprintSchemaVersion}), ` +
    (flags.compiler
      ? `${degraded} a degraded plan, and ${ofCompiler} a plan made by a compiler other than the worker's ` +
        `(compilerVersion ${limits.lesson.compilerVersion})`
      : `and ${degraded} a degraded plan`) +
    (flags.tenant ? ` in ${flags.tenant}` : ""),
);
for (const topic of listed) console.log(line(topic));
const running = listed.filter((topic) => topic.status === PREPARING);
const toStart = listed.filter((topic) => topic.status !== PREPARING).slice(0, limit);
const starting = (reason) => toStart.filter((topic) => topic.reason === reason).length;
console.log(
  `pre-warm: this run starts ${toStart.length} re-plan(s), each a compile the worker pays for` +
    (flags.compiler
      ? ` (${starting(SHAPE)} ${SHAPE}, ${starting(DEGRADED)} ${DEGRADED}, ${starting(COMPILER)} ${COMPILER})`
      : "") +
    (running.length ? `, and watches ${running.length} already being made` : "") +
    (toStart.length < listed.length - running.length ? ` (--limit ${limit})` : ""),
);
if (flags["dry-run"]) {
  console.log("pre-warm: dry run, nothing started");
  process.exit(0);
}

const watched = new Map(running.map((topic) => [key(topic), topic]));
let started = 0;
for (const topic of toStart) {
  const answer = await replan(topic);
  if (answer.started) {
    started += 1;
    watched.set(key(topic), { ...topic, status: answer.status });
  } else {
    console.log(`  not started: ${key(topic)} is ${answer.status} (already being made, or its attempts are spent)`);
  }
}
console.log(`pre-warm: started ${started}; watching ${watched.size}`);

// A worker takes at most maxConcurrentJobs prepare jobs at once, each under a lease that is
// renewed while it compiles; every wave is given two leases.
const waves = Math.ceil(watched.size / PREPARE.maxConcurrentJobs) + 1;
const deadline = Date.now() + waves * 2 * PREPARE.leaseSeconds * MS;
const since = Date.now();
const readyOnce = new Set();
const outcome = await watch({
  ids: [...watched.keys()],
  deadline,
  pollMs: limits.session.lessonStatus.pollMs,
  list: async () => new Map((await outdated()).map((topic) => [key(topic), topic])),
  settle: (id, now) => {
    const listedNow = now.get(id);
    // Off the list: its new plan is the topic's current plan. Back on it ready: its new
    // plan is current and degraded again. Back on it ready for its compiler, twice running:
    // its new plan is current and another compiler made it (seen once, the topic may have
    // been moving to its new plan as the list was read).
    if (!listedNow) return { ...watched.get(id), status: READY, degraded: false };
    if (listedNow.status === FAILED) return listedNow;
    if (listedNow.status === READY && listedNow.reason !== COMPILER) return listedNow;
    if (listedNow.status === READY && readyOnce.has(id)) return { ...listedNow, stale: true };
    if (listedNow.status === READY) readyOnce.add(id);
    return undefined;
  },
  progress: (settled) => {
    const stale = [...settled.values()].filter((topic) => topic.stale).length;
    const ready = [...settled.values()].filter((topic) => topic.status === READY).length - stale;
    const failed = settled.size - ready - stale;
    return (
      `${ready} ready, ${watched.size - settled.size} preparing, ${failed} failed` +
      (flags.compiler ? `, ${stale} made by another compiler` : "")
    );
  },
  log: (progress) => console.log(`pre-warm: ${progress} (${elapsed(since)})`),
});

const failed = [...outcome.values()].filter((topic) => topic.status === FAILED);
const again = [...outcome.values()].filter((topic) => topic.status === READY && topic.degraded);
const stale = [...outcome.values()].filter((topic) => topic.stale);
const unfinished = [...watched.keys()].filter((id) => !outcome.has(id));
for (const topic of failed) {
  const left = topic.failures < PREPARE.replanAttempts ? "; it is tried again by itself" : "";
  console.log(`  failed: ${key(topic)}: ${topic.error ?? "no reason given"}${left}`);
}
for (const topic of again) console.log(`  degraded again, taught as it is: ${key(topic)}`);
for (const topic of stale) {
  console.log(
    `  made again by compiler ${compilerOf(topic)}, not ${limits.lesson.compilerVersion}: ` +
      `a worker of another release took it; taught as it is: ${key(topic)}`,
  );
}
for (const id of unfinished) console.log(`  still preparing at the deadline: ${id}`);
console.log(
  `pre-warm: done in ${elapsed(since)}: ${outcome.size - failed.length - stale.length} ready (${again.length} degraded), ` +
    `${failed.length} failed, ` +
    (flags.compiler ? `${stale.length} made by another compiler, ` : "") +
    `${unfinished.length} still preparing`,
);
process.exit(failed.length || unfinished.length || stale.length ? 1 : 0);
