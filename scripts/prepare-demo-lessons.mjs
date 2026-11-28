// Prepare the demo lessons on the server ahead, so each starts at once from the home page.
// A demo lesson is taught as an upload of its PDF is, and a PDF never prepared on this
// deployment keeps its first learner on "Preparing lesson" while the preparation model
// plans it, minutes on Claude Opus. This asks the web app to register every lesson of the
// demo catalogue (LIMITS.paths.demoCatalogue) that is not ready, exactly as the home page's
// Start does, so a worker prepares it, then reports until each is ready or failed. A lesson
// already ready, or already being prepared, starts nothing; one whose preparation failed is
// prepared again. Each preparation is one compile the worker pays for, so it first says how
// many it will start; --dry-run stops there. --only ID prepares that one lesson.
//
//   node scripts/prepare-demo-lessons.mjs [--dry-run] [--only ID]
//
// Needs TUTOR_WEB_INTERNAL_URL and WORKER_SHARED_SECRET, as the pre-warm does; on Railway,
// run it in a shell on the web service (deploy/railway/README.md).
import { readFile } from "node:fs/promises";
import { parseArgs } from "node:util";

import { MS, elapsed, watch } from "./lesson-watch.mjs";

const limits = JSON.parse(
  await readFile(new URL("../packages/contracts/limits.json", import.meta.url), "utf8"),
);
const PREPARE = limits.lesson.prepare;
const [PREPARING, READY, FAILED] = limits.enums.lessonStatus;

const { values: flags } = parseArgs({
  options: {
    "dry-run": { type: "boolean", default: false },
    only: { type: "string" },
  },
});

const base = process.env.TUTOR_WEB_INTERNAL_URL;
const secret = process.env.WORKER_SHARED_SECRET;
if (!base || !secret)
  throw new Error("TUTOR_WEB_INTERNAL_URL and WORKER_SHARED_SECRET are required");
const headers = { Authorization: `Bearer ${secret}`, "Content-Type": "application/json" };
const route = new URL(limits.paths.demoLessonPrepare, base);

/** Every lesson of the catalogue with its preparation; `status` null for one never registered. */
async function catalogue() {
  const response = await fetch(route, { headers });
  if (!response.ok) throw new Error(`the web app refused the list: ${response.status}`);
  return (await response.json()).lessons;
}

async function prepare(lesson) {
  const response = await fetch(route, {
    method: "POST",
    headers,
    body: JSON.stringify({ id: lesson.id }),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(
      `the web app refused ${lesson.id}: ${response.status} ${body.code ?? ""}`.trim(),
    );
  }
  return response.json();
}

const line = (lesson) =>
  `  ${lesson.id}  ${lesson.version.slice(0, 12)}  ${lesson.status ?? "not prepared"}` +
  (lesson.status === FAILED ? `  (${lesson.error ?? "no reason given"})` : "") +
  `  ${lesson.title}`;

const listed = (await catalogue()).filter((lesson) => !flags.only || lesson.id === flags.only);
if (flags.only && listed.length === 0)
  throw new Error(`--only ${flags.only}: the catalogue has no such lesson`);
console.log(
  `demo lessons: ${listed.length} in the catalogue${flags.only ? ` (--only ${flags.only})` : ""}`,
);
for (const lesson of listed) console.log(line(lesson));
const running = listed.filter((lesson) => lesson.status === PREPARING);
const toStart = listed.filter((lesson) => lesson.status !== READY && lesson.status !== PREPARING);
console.log(
  `demo lessons: ${listed.length - running.length - toStart.length} ready; this run starts ` +
    `${toStart.length} preparation(s), each a compile the worker pays for` +
    (running.length ? `, and watches ${running.length} already being prepared` : ""),
);
if (flags["dry-run"]) {
  console.log("demo lessons: dry run, nothing started");
  process.exit(0);
}

const watched = new Map(running.map((lesson) => [lesson.id, lesson]));
/** Lessons the web app would not register: their PDF cannot be read or stored. */
const refused = [];
let started = 0;
for (const lesson of toStart) {
  let answer;
  try {
    answer = await prepare(lesson);
  } catch (error) {
    refused.push({ ...lesson, status: FAILED, error: error.message });
    continue;
  }
  if (answer.status === READY) continue;
  if (answer.started) started += 1;
  watched.set(lesson.id, { ...lesson, status: answer.status });
}
console.log(`demo lessons: started ${started}; watching ${watched.size}`);

// A worker takes at most maxConcurrentJobs prepare jobs at once; a job turned away is
// dispatched again by this command's own polling once a lease has passed. Each wave is
// given as long as a preparation can take.
const waves = Math.ceil(watched.size / PREPARE.maxConcurrentJobs);
const deadline = Date.now() + waves * limits.livekit.prepareRoomEmptyTimeoutSeconds * MS;
const since = Date.now();
const outcome = await watch({
  ids: [...watched.keys()],
  deadline,
  pollMs: limits.session.lessonStatus.pollMs,
  list: async () => new Map((await catalogue()).map((lesson) => [lesson.id, lesson])),
  settle: (id, now) => {
    const lesson = now.get(id);
    if (!lesson) return { ...watched.get(id), status: FAILED, error: "it left the catalogue" };
    return lesson.status === READY || lesson.status === FAILED ? lesson : undefined;
  },
  progress: (settled) => {
    const ready = [...settled.values()].filter((lesson) => lesson.status === READY).length;
    return `${ready} ready, ${watched.size - settled.size} preparing, ${settled.size - ready} failed`;
  },
  log: (progress) => console.log(`demo lessons: ${progress} (${elapsed(since)})`),
});

const failed = [...refused, ...[...outcome.values()].filter((lesson) => lesson.status === FAILED)];
const unfinished = [...watched.keys()].filter((id) => !outcome.has(id));
for (const lesson of failed)
  console.log(`  failed: ${lesson.id}: ${lesson.error ?? "no reason given"}`);
for (const id of unfinished) console.log(`  still preparing at the deadline: ${id}`);
const ready = listed.length - failed.length - unfinished.length;
console.log(
  `demo lessons: done in ${elapsed(since)}: ${ready} of ${listed.length} ready, ` +
    `${failed.length} failed, ${unfinished.length} still preparing`,
);
process.exit(failed.length || unfinished.length ? 1 : 0);
