// The local stack load: many real sessions against a web app running on this machine, at
// no cost. Seeds the sessions in the web app's database, runs `python -m eval.load.stack`
// in the agent worker's image (the real session code, a fake LiveKit, a scripted model),
// samples Postgres, the web app's own probe and the containers while it runs, and writes
// tmp/load/<name>/report.json with a summary on the terminal. See eval/load/README.md.
//
//   node eval/load/stack.mjs --sessions 60 --image <agent verification image> \
//     --base-url http://127.0.0.1:3200 --web-probe <file> --postgres-container <name>
//
// With the web app in a container too, `--network <docker network>` runs the sessions on
// that network and `--worker-base-url` is the web app's address there. Docker Desktop's
// path from a container to the host drops new connections under load, so on Docker Desktop
// the web app runs in a container (README).
//
// DATABASE_URL is the web app's database as this machine reaches it; WORKER_SHARED_SECRET
// (or --secret-env) is the web app's worker secret, passed to the container by name and
// never printed.
import { spawn } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import pg from "pg";

const ROOT = path.resolve(fileURLToPath(new URL("../../", import.meta.url)));
const LIMITS = JSON.parse(readFileSync(path.join(ROOT, "packages/contracts/limits.json"), "utf8"));
const FIXTURE = path.join(ROOT, "eval/tutor_lab/fixtures/realpath-lesson.json");
const TENANT = "load-stack";
const LESSON = "load-stack-lesson";
const SAMPLE_MS = 1000;

const { values: options } = parseArgs({
  options: {
    sessions: { type: "string", default: String(LIMITS.slo.concurrentSessions) },
    turns: { type: "string", default: "16" },
    "ramp-seconds": { type: "string", default: "60" },
    processes: { type: "string" },
    "lesson-copies": { type: "string", default: "4" },
    "base-url": { type: "string", default: "http://127.0.0.1:3200" },
    "worker-base-url": { type: "string" },
    "database-url": { type: "string" },
    "secret-env": { type: "string", default: "WORKER_SHARED_SECRET" },
    image: { type: "string" },
    "docker-context": { type: "string" },
    "web-probe": { type: "string" },
    "web-container": { type: "string" },
    network: { type: "string" },
    "postgres-container": { type: "string" },
    name: { type: "string" },
  },
});

const sessions = Number(options.sessions);
const processes = Number(options.processes ?? Math.max(1, Math.ceil(sessions / 10)));
const databaseUrl = options["database-url"] ?? process.env.DATABASE_URL;
const secret = process.env[options["secret-env"]];
if (!options.image) throw new Error("--image: the agent worker's image (its verification target)");
if (!databaseUrl) throw new Error("--database-url or DATABASE_URL: the web app's database");
if (!secret) throw new Error(`${options["secret-env"]} must hold the web app's worker secret`);
if (options.network && !options["worker-base-url"])
  throw new Error("--network: give --worker-base-url, the web app's address on that network");
const baseUrl = options["base-url"].replace(/\/$/, "");
const workerBaseUrl = (
  options["worker-base-url"] ?? baseUrl.replace(/\/\/(127\.0\.0\.1|localhost)\b/, "//host.docker.internal")
).replace(/\/$/, "");
const name = options.name ?? `stack-${sessions}-${new Date().toISOString().replace(/[:.]/g, "-")}`;
const outDir = path.join(ROOT, "tmp", "load", name);

/**
 * The real-path lesson (a `BlueprintV3`), its learning targets taught `copies` times over so
 * a learner never runs out. A copy's ids (the target's, and its chunks', points', board
 * items', examples', checks', criteria's and document questions', which all begin with it)
 * carry the copy's number after an `r` (`s1r2`, `s1r2c1`), so no copy's target id is an
 * original's chunk id (`s1c2`), and it teaches the section its original teaches.
 */
function lessonBlueprint(copies) {
  const fixture = JSON.parse(readFileSync(FIXTURE, "utf8"));
  const ids = fixture.targets.map((target) => target.id);
  const targets = [];
  const copiesOf = new Map(ids.map((id) => [id, []]));
  for (let copy = 1; copy <= copies; copy += 1) {
    for (const target of fixture.targets) {
      let text = JSON.stringify(target);
      if (copy > 1) for (const id of ids) text = text.replaceAll(`"${id}`, `"${id}r${copy}`);
      const clone = JSON.parse(text);
      if (copy > 1) clone.displayTitle = `${clone.displayTitle} ${copy}`;
      targets.push(clone);
      copiesOf.get(target.id).push(clone.id);
    }
  }
  const sections = fixture.sections.map((section) => ({
    ...section,
    targetIds: section.targetIds.flatMap((id) => copiesOf.get(id) ?? [id]),
  }));
  return { ...fixture, compilerVersion: LIMITS.lesson.compilerVersion, sections, targets };
}

function handoff(sessionId, studentId, version) {
  const contractVersion = LIMITS.session.launchContractVersion;
  return {
    contractVersion,
    sessionId,
    tenantId: TENANT,
    studentId,
    launch: {
      contractVersion,
      mode: LIMITS.enums.mode[0],
      lessonPlanId: LESSON,
      locale: LIMITS.enums.locale[0],
      sessionDuration: { value: 60, unit: "minutes" },
      student: { id: studentId, displayName: "Load Learner" },
      lesson: { lessonId: LESSON, version },
    },
  };
}

/**
 * One ready lesson, its plan (written once, as `completeLesson` writes it) as the topic's
 * current plan, and `count` sessions pinned to that plan, as a launch leaves them.
 */
async function seed(db, count) {
  const blueprint = lessonBlueprint(Number(options["lesson-copies"]));
  const version = createHash("sha256").update(JSON.stringify(blueprint)).digest("hex");
  await db.query(
    `INSERT INTO lessons(tenant_id,lesson_id,version,title,locale,status,sources,blueprint,category_id,category_name)
     VALUES($1,$2,$3,$4,$5,'ready','[]'::jsonb,$6::jsonb,'load','Load') ON CONFLICT DO NOTHING`,
    [TENANT, LESSON, version, blueprint.title, LIMITS.enums.locale[0], JSON.stringify(blueprint)],
  );
  const planned = await db.query(
    `WITH found AS (
       SELECT id FROM lesson_plans WHERE tenant_id=$1 AND topic_id=$2 AND version=$3 LIMIT 1
     ), made AS (
       INSERT INTO lesson_plans(id,tenant_id,topic_id,version,compiler_version,title,locale,sources,blueprint)
       SELECT gen_random_uuid(),$1,$2,$3,$4,$5,$6,'[]'::jsonb,$7::jsonb WHERE NOT EXISTS (SELECT 1 FROM found)
       RETURNING id
     )
     SELECT id FROM made UNION ALL SELECT id FROM found`,
    [TENANT, LESSON, version, blueprint.compilerVersion, blueprint.title, LIMITS.enums.locale[0], JSON.stringify(blueprint)],
  );
  const planId = planned.rows[0].id;
  await db.query(
    `INSERT INTO topic_current(tenant_id,topic_id,plan_id) VALUES($1,$2,$3)
     ON CONFLICT (tenant_id,topic_id) DO UPDATE SET plan_id=EXCLUDED.plan_id,updated_at=now()`,
    [TENANT, LESSON, planId],
  );
  const run = randomUUID().slice(0, 8);
  const rows = Array.from({ length: count }, (_, i) => ({
    sessionId: randomUUID(),
    studentId: `load-${run}-${String(i).padStart(3, "0")}`,
  }));
  const ids = rows.map((row) => row.sessionId);
  const students = rows.map((row) => row.studentId);
  await db.query(
    `INSERT INTO sessions(id,tenant_id,user_id,mode,lesson_plan_id,topic_id,topic_title,locale,started_at)
     SELECT id,$2,student,$4,$5,$5,$6,$7,clock_timestamp() FROM unnest($1::uuid[],$3::text[]) AS t(id,student)`,
    [ids, TENANT, students, LIMITS.enums.mode[0], LESSON, blueprint.title, LIMITS.enums.locale[0]],
  );
  await db.query(
    `INSERT INTO session_context(session_id,tenant_id,launch_id,launch_sha256,handoff)
     SELECT id,$2,gen_random_uuid(),encode(sha256(convert_to(h::text,'UTF8')),'hex'),h
     FROM unnest($1::uuid[],$3::jsonb[]) AS t(id,h)`,
    [ids, TENANT, rows.map((row) => JSON.stringify(handoff(row.sessionId, row.studentId, version)))],
  );
  await db.query(
    `INSERT INTO session_lessons(session_id,tenant_id,lesson_id,version,plan_id)
     SELECT id,$2,$3,$4,$5 FROM unnest($1::uuid[]) AS t(id)`,
    [ids, TENANT, LESSON, version, planId],
  );
  return { version, rows };
}

/** Postgres, once a second: this database's backends and its counters. */
async function samplePostgres(db) {
  const { rows } = await db.query(
    `SELECT extract(epoch FROM clock_timestamp())*1000 AS t,
       (SELECT count(*) FROM pg_stat_activity a WHERE a.datname=current_database()
          AND a.backend_type='client backend' AND a.pid<>pg_backend_pid())::int AS connections,
       (SELECT count(*) FROM pg_stat_activity a WHERE a.datname=current_database()
          AND a.state<>'idle' AND a.pid<>pg_backend_pid())::int AS busy,
       (SELECT count(*) FROM pg_stat_activity a WHERE a.datname=current_database()
          AND a.wait_event_type='Lock')::int AS lock_waits,
       d.xact_commit::float8, d.xact_rollback::float8, d.tup_inserted::float8, d.tup_updated::float8,
       d.tup_deleted::float8, d.tup_fetched::float8, d.blks_read::float8, d.blks_hit::float8,
       (SELECT sum(o.xact_commit) FROM pg_stat_database o
          WHERE o.datname IS NOT NULL AND o.datname<>current_database())::float8 AS others_commit,
       pg_current_wal_lsn()::text AS lsn
     FROM pg_stat_database d WHERE d.datname=current_database()`,
  );
  return rows[0];
}

/** `docker stats` as a stream: one CPU and memory reading a second for each container. */
function dockerStats(context, containers, readings) {
  const args = [...context, "stats", "--format", "{{json .}}", ...containers];
  const child = spawn("docker", args, { stdio: ["ignore", "pipe", "ignore"] });
  let buffer = "";
  child.stdout.on("data", (chunk) => {
    buffer += chunk.toString("utf8");
    const lines = buffer.split(/\r?\n/);
    buffer = lines.pop() ?? "";
    for (const line of lines) {
      const start = line.indexOf("{");
      if (start === -1) continue;
      try {
        const row = JSON.parse(line.slice(start));
        readings.push({ t: Date.now(), name: row.Name, cpu: parseFloat(row.CPUPerc), mem: row.MemUsage });
      } catch {
        // A partial line: the next reading follows within a second.
      }
    }
  });
  return child;
}

function percentile(values, share) {
  if (!values.length) return null;
  const ordered = [...values].sort((a, b) => a - b);
  return ordered[Math.max(0, Math.ceil(share * ordered.length) - 1)];
}

function spread(values) {
  const round = (v) => (v === null ? null : Math.round(v * 10) / 10);
  return {
    n: values.length,
    p50: round(percentile(values, 0.5)),
    p95: round(percentile(values, 0.95)),
    p99: round(percentile(values, 0.99)),
    max: round(values.length ? Math.max(...values) : null),
  };
}

function summarise(worker, pgSamples, walBytes, probe, docker, window) {
  const all = worker.processes.flatMap((one) => one.sessions);
  const requests = all.flatMap((s) => s.requests.map(([kind, at, ms, status, bytes]) => ({ kind, at, ms, status, bytes })));
  const kinds = {};
  for (const request of requests) (kinds[request.kind] ??= []).push(request);
  const byKind = Object.fromEntries(
    Object.entries(kinds)
      .sort()
      .map(([kind, rows]) => [
        kind,
        {
          ...spread(rows.map((r) => r.ms)),
          failed: rows.filter((r) => r.status < 200 || r.status >= 300).length,
          statuses: [...new Set(rows.map((r) => r.status))].sort(),
          meanBytes: Math.round(rows.reduce((sum, r) => sum + r.bytes, 0) / rows.length),
        },
      ]),
  );
  // The steady state: from the last session's start to the first session's end.
  const began = all.map((s) => s.began).filter((v) => v !== null);
  const ended = all.map((s) => s.ended).filter((v) => v !== null);
  const steady = { from: Math.max(...began), to: Math.min(...ended) };
  const inSteady = requests.filter((r) => r.at >= steady.from && r.at <= steady.to);
  const steadyMinutes = Math.max(steady.to - steady.from, 0) / 60;
  const perSecond = {};
  for (const r of inSteady) perSecond[Math.floor(r.at)] = (perSecond[Math.floor(r.at)] ?? 0) + 1;
  const gates = {};
  for (const s of all)
    for (const [gate, row] of Object.entries(s.gates)) {
      gates[gate] ??= { failedSessions: 0, worst: 0, limit: row.limit };
      if (!row.ok) gates[gate].failedSessions += 1;
      gates[gate].worst = Math.max(gates[gate].worst, row.value);
    }
  const outcomes = {};
  for (const s of all) outcomes[s.outcome] = (outcomes[s.outcome] ?? 0) + 1;
  const inRun = (t) => t >= window.start && t <= window.end;
  const pg = pgSamples.filter((s) => inRun(s.t));
  const rate = (field) => {
    if (pg.length < 2) return null;
    const first = pg[0];
    const last = pg.at(-1);
    return Math.round(((last[field] - first[field]) / ((last.t - first.t) / 60000)) * 10) / 10;
  };
  const probeLines = probe.filter((line) => inRun(line.t));
  const byPid = {};
  for (const line of probeLines) (byPid[line.pid] ??= []).push(line);
  const webCpu = [];
  for (const lines of Object.values(byPid))
    for (let i = 1; i < lines.length; i += 1) {
      const used = lines[i].cpuUserUs + lines[i].cpuSystemUs - lines[i - 1].cpuUserUs - lines[i - 1].cpuSystemUs;
      webCpu.push((used / 1000 / (lines[i].t - lines[i - 1].t)) * 100);
    }
  const container = (nameOf) =>
    spread(docker.filter((d) => inRun(d.t) && d.name === nameOf).map((d) => d.cpu));
  const queueWaits = all.flatMap((s) => s.queueWaitsMs);
  return {
    sessions: all.length,
    outcomes,
    steadySeconds: Math.round(steady.to - steady.from),
    requestsMs: byKind,
    webRequestsPerMinute: {
      wholeRun: Math.round((requests.length / ((window.end - window.start) / 60000)) * 10) / 10,
      steady: steadyMinutes ? Math.round((inSteady.length / steadyMinutes) * 10) / 10 : null,
      steadyPeakPerSecond: Math.max(0, ...Object.values(perSecond)),
    },
    queueWaitMs: { ...spread(queueWaits), sessionsOver1s: all.filter((s) => s.queueWaitsMs.some((ms) => ms > 1000)).length },
    replayHeardMs: spread(all.flatMap((s) => s.replayHeardMs ?? [])),
    pauseAckMs: spread(all.flatMap((s) => s.pauseAckMs ?? [])),
    gates,
    harness: {
      loopLagMs: spread(worker.processes.flatMap((one) => one.loopLagMs)),
      cpuSecondsPerSessionMinute:
        Math.round(
          (worker.processes.reduce((sum, one) => sum + one.cpuSeconds, 0) /
            all.reduce((sum, s) => sum + Math.max((s.ended ?? 0) - (s.began ?? 0), 0) / 60, 0)) * 100,
        ) / 100,
      rssBytesPerProcess: worker.processes.map((one) => one.rssBytes),
      crashes: all.reduce((sum, s) => sum + s.crashes.length, 0),
    },
    postgres: {
      connections: spread(pg.map((s) => s.connections)),
      busyConnections: spread(pg.map((s) => s.busy)),
      lockWaitsMax: Math.max(0, ...pg.map((s) => s.lock_waits)),
      commitsPerMinute: rate("xact_commit"),
      // The server's other databases: WAL and the container's CPU are the server's, not this
      // database's, and are this run's only while the others are quiet.
      otherDatabasesCommitsPerMinute: rate("others_commit"),
      rollbacksPerMinute: rate("xact_rollback"),
      rowsInsertedPerMinute: rate("tup_inserted"),
      rowsUpdatedPerMinute: rate("tup_updated"),
      rowsDeletedPerMinute: rate("tup_deleted"),
      blocksReadPerMinute: rate("blks_read"),
      walMegabytesPerMinute: Math.round((walBytes / 1048576 / ((window.end - window.start) / 60000)) * 100) / 100,
      containerCpuPercent: options["postgres-container"] ? container(options["postgres-container"]) : null,
    },
    web: probeLines.length
      ? {
          processes: Object.keys(byPid).length,
          cpuPercent: spread(webCpu),
          loopUtilization: spread(probeLines.map((l) => l.loopUtilization)),
          loopDelayP99Ms: spread(probeLines.map((l) => l.loopDelayP99Ms)),
          loopDelayMaxMs: Math.max(...probeLines.map((l) => l.loopDelayMaxMs)),
          rssBytesMax: Math.max(...probeLines.map((l) => l.rssBytes)),
        }
      : null,
    webContainerCpuPercent: options["web-container"] ? container(options["web-container"]) : null,
    driverContainerCpuPercent: container(window.container),
  };
}

/** The sessions of `planFile` (under the output folder), in the agent's image, as `container`. */
function runSessions(context, container, planFile, resultFile) {
  return new Promise((resolve) => {
    const child = spawn(
      "docker",
      [
        ...context, "run", "--rm", "--name", container,
        ...(options.network ? ["--network", options.network] : ["--add-host", "host.docker.internal:host-gateway"]),
        "-e", "WORKER_SHARED_SECRET",
        "-e", "PYTHONPATH=/workspace/workers/agent/src:/workspace",
        "-v", `${ROOT}:/workspace:ro`, "-v", `${outDir}:/out`, "-w", "/workspace",
        options.image, "python", "-m", "eval.load.stack",
        "--plan", `/out/${planFile}`, "--out", `/out/${resultFile}`,
      ],
      { env: { ...process.env, WORKER_SHARED_SECRET: secret }, stdio: "inherit" },
    );
    child.on("exit", resolve);
  });
}

/** Resolves once `container` is running (or after a minute, for a container that never starts). */
async function running(context, container) {
  for (let tries = 0; tries < 120; tries += 1) {
    const state = await new Promise((resolve) => {
      const child = spawn("docker", [...context, "inspect", "-f", "{{.State.Running}}", container], {
        stdio: ["ignore", "pipe", "ignore"],
      });
      let out = "";
      child.stdout.on("data", (chunk) => (out += chunk));
      child.on("exit", () => resolve(out.trim()));
    });
    if (state === "true") return;
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
}

async function main() {
  const health = await fetch(`${baseUrl}/api/healthz`).catch(() => null);
  if (!health?.ok) throw new Error(`the web app does not answer at ${baseUrl}/api/healthz`);
  await mkdir(outDir, { recursive: true });
  const db = new pg.Client({ connectionString: databaseUrl });
  await db.connect();
  const context = options["docker-context"] ? ["--context", options["docker-context"]] : [];
  const base = {
    baseUrl: workerBaseUrl,
    tenantId: TENANT,
    lessonId: LESSON,
    settleSeconds: 10,
    // A streaming speech-to-text reports usage all session long (live, 3 Nov 2026).
    latency: { stream_usage_every: 0.75 },
  };
  // The web app loads each route's code on the route's first request, which holds its event
  // loop for seconds; two short sessions first make every measured request a warm one.
  const warm = await seed(db, 2);
  await writeFile(
    path.join(outDir, "warmup-plan.json"),
    JSON.stringify({ ...base, version: warm.version, sessions: warm.rows, turns: 2, rampSeconds: 0, processes: 1 }),
  );
  console.log("load: warming the web app with two short sessions");
  await runSessions(context, `load-warm-${randomUUID().slice(0, 8)}`, "warmup-plan.json", "warmup.json");
  const { version, rows } = await seed(db, sessions);
  const plan = {
    ...base,
    version,
    sessions: rows,
    turns: Number(options.turns),
    rampSeconds: Number(options["ramp-seconds"]),
    processes,
  };
  await writeFile(path.join(outDir, "plan.json"), JSON.stringify(plan));
  const container = `load-stack-${randomUUID().slice(0, 8)}`;
  const pgSamples = [];
  const docker = [];
  const watched = [options["postgres-container"], options["web-container"]].filter(Boolean);
  const streams = watched.map((name) => dockerStats(context, [name], docker));
  const startLsn = (await samplePostgres(db)).lsn;
  const window = { start: Date.now(), end: 0, container };
  const sampler = setInterval(() => {
    samplePostgres(db).then((row) => pgSamples.push(row), () => {});
  }, SAMPLE_MS);
  console.log(`load: ${sessions} sessions, ${processes} processes, ${plan.turns} turns each, ramp ${plan.rampSeconds}s`);
  const finished = runSessions(context, container, "plan.json", "worker.json");
  running(context, container).then(() => streams.push(dockerStats(context, [container], docker)));
  const code = await finished;
  window.end = Date.now();
  clearInterval(sampler);
  for (const stream of streams) stream.kill();
  const endLsn = (await samplePostgres(db)).lsn;
  const walBytes = Number((await db.query("SELECT pg_wal_lsn_diff($1,$2)::float8 AS b", [endLsn, startLsn])).rows[0].b);
  await db.end();
  const workerFile = path.join(outDir, "worker.json");
  if (!existsSync(workerFile)) throw new Error(`the sessions wrote no result (exit ${code})`);
  const worker = JSON.parse(await readFile(workerFile, "utf8"));
  const probe = options["web-probe"] && existsSync(options["web-probe"])
    ? (await readFile(options["web-probe"], "utf8")).split("\n").filter(Boolean).map((line) => JSON.parse(line))
    : [];
  const summary = summarise(worker, pgSamples, walBytes, probe, docker, window);
  await writeFile(
    path.join(outDir, "report.json"),
    JSON.stringify({ summary, plan: { ...plan, sessions: rows.length }, pgSamples, docker }, null, 2),
  );
  console.log(JSON.stringify(summary, null, 2));
  console.log(`report: ${path.join(outDir, "report.json")}`);
  return code;
}

process.exitCode = await main();
