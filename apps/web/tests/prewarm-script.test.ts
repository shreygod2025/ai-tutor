/**
 * The pre-warm command (`scripts/prewarm-lessons.mjs`) against a stand-in for the web app's
 * internal route: it says how many re-plans it will start before starting any, starts none
 * on a dry run, starts at most `--limit`, and reports until each is ready or failed. Only
 * with `--compiler` does it ask for, and plan again, a topic another compiler made.
 */
import { execFile } from "node:child_process";
import { createServer, type IncomingMessage, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { resolve } from "node:path";
import { promisify } from "node:util";

import { afterEach, describe, expect, it } from "vitest";

import { LIMITS } from "@tutor/contracts";

const run = promisify(execFile);
const SCRIPT = resolve(__dirname, "../../../scripts/prewarm-lessons.mjs");
const SECRET = "prewarm-test-secret";
const [PREPARING, READY, FAILED] = LIMITS.enums.lessonStatus;
const [SHAPE, DEGRADED, COMPILER] = LIMITS.enums.replanReason;

interface Topic {
  tenantId: string;
  topicId: string;
  version: string;
  status: string;
  error: string | null;
  failures: number;
  degraded?: boolean;
  /** Why it is listed, and the compiler that made its plan: the route says both only when asked with `compiler`. */
  reason?: string;
  compilerVersion?: string;
}

/**
 * The web app as the command sees it: topics drop off the list once their plan is made, and
 * stay on it, ready and degraded, when the new plan is degraded again, or ready, when another
 * compiler made it again (`stale`). A topic listed for its compiler is listed, and each
 * topic says why and which compiler made its plan, only on a listing asked with `compiler`.
 */
function webApp(
  topics: Topic[],
  outcome: (topic: Topic) => "ready" | "failed" | "degraded" | "stale",
) {
  const started: string[] = [];
  const stale = new Set<string>();
  /** Each listing's query, and each start's body, as the command sent them. */
  const queries: string[] = [];
  const bodies: unknown[] = [];
  let lists = 0;
  const body = async (request: IncomingMessage) => {
    let text = "";
    for await (const chunk of request) text += chunk;
    return JSON.parse(text) as { tenantId: string; topicId: string };
  };
  const server = createServer(async (request, response) => {
    if (request.headers.authorization !== `Bearer ${SECRET}`) {
      response.writeHead(401).end();
      return;
    }
    response.setHeader("content-type", "application/json");
    if (request.method === "POST") {
      const sent = await body(request);
      bodies.push(sent);
      const topic = topics.find((item) => item.topicId === sent.topicId)!;
      started.push(sent.topicId);
      topic.status = PREPARING;
      response.end(JSON.stringify({ ...topic, started: true }));
      return;
    }
    const search = new URL(request.url ?? "/", "http://web.test").searchParams;
    queries.push(search.toString());
    const compiler = search.get("compiler") === "true";
    // The second listing after a start finds each started topic made.
    lists += 1;
    if (lists > 2) {
      for (const topic of topics.filter((item) => started.includes(item.topicId))) {
        const made = outcome(topic);
        topic.status = made === "failed" ? FAILED : READY;
        topic.degraded = made === "degraded";
        if (made === "degraded" && topic.reason) topic.reason = DEGRADED;
        if (made === "stale") stale.add(topic.topicId);
        if (topic.status === FAILED) topic.error = "the lesson failed 1 check";
      }
    }
    const listed = topics
      .filter(
        (topic) =>
          !(started.includes(topic.topicId) && topic.status === READY && !topic.degraded && !stale.has(topic.topicId)),
      )
      .filter((topic) => compiler || topic.reason !== COMPILER)
      .map(({ reason, compilerVersion, ...topic }) => (compiler ? { ...topic, reason, compilerVersion } : topic));
    response.end(JSON.stringify({ topics: listed }));
  });
  return { server, started, queries, bodies };
}

let server: Server | null = null;

async function listen(app: ReturnType<typeof webApp>): Promise<string> {
  server = app.server;
  await new Promise<void>((ready) => app.server.listen(0, "127.0.0.1", ready));
  return `http://127.0.0.1:${(app.server.address() as AddressInfo).port}`;
}

async function prewarm(url: string, args: string[]): Promise<{ code: number; out: string }> {
  try {
    const { stdout } = await run(process.execPath, [SCRIPT, ...args], {
      env: { ...process.env, TUTOR_WEB_INTERNAL_URL: url, WORKER_SHARED_SECRET: SECRET },
    });
    return { code: 0, out: stdout };
  } catch (error) {
    const failed = error as { code?: number; stdout?: string; stderr?: string };
    return { code: failed.code ?? 1, out: `${failed.stdout ?? ""}${failed.stderr ?? ""}` };
  }
}

const topic = (topicId: string): Topic => ({
  tenantId: "tcy-lesson-plan-bench",
  topicId,
  version: topicId.padEnd(64, "0"),
  status: READY,
  error: null,
  failures: 0,
});

/** A compiler before the one in force. */
const OLDER = "an-older-compiler";

/** A topic listed for `reason`, its plan made by `compilerVersion`. */
const because = (item: Topic, reason: string, compilerVersion: string = LIMITS.lesson.compilerVersion): Topic => ({
  ...item,
  degraded: reason === DEGRADED,
  reason,
  compilerVersion,
});

afterEach(async () => {
  await new Promise((closed) => (server ? server.close(closed) : closed(undefined)));
  server = null;
});

describe("the pre-warm command", () => {
  it("lists what it would plan again and how many compiles that is, and starts nothing on a dry run", async () => {
    const app = webApp([topic("upload-a"), topic("upload-b")], () => "ready");
    const { code, out } = await prewarm(await listen(app), ["--dry-run"]);
    expect(code).toBe(0);
    expect(out).toContain("2 topic(s) have a plan of an earlier shape");
    expect(out).toContain("upload-a");
    expect(out).toContain("this run starts 2 re-plan(s), each a compile the worker pays for");
    expect(out).toContain("dry run, nothing started");
    expect(app.started).toEqual([]);
  });

  it("starts at most --limit re-plans and reports until each is ready", { timeout: 30_000 }, async () => {
    const app = webApp([topic("upload-a"), topic("upload-b"), topic("upload-c")], () => "ready");
    const { code, out } = await prewarm(await listen(app), ["--limit", "2"]);
    expect(code).toBe(0);
    expect(out).toContain("this run starts 2 re-plan(s), each a compile the worker pays for (--limit 2)");
    expect(app.started).toEqual(["upload-a", "upload-b"]);
    expect(out).toMatch(/done in .*: 2 ready \(0 degraded\), 0 failed, 0 still preparing/);
  });

  it("names the topics that failed and exits non-zero", { timeout: 30_000 }, async () => {
    const app = webApp([topic("upload-a"), topic("upload-b")], (item) => (item.topicId === "upload-b" ? "failed" : "ready"));
    const { code, out } = await prewarm(await listen(app), []);
    expect(code).toBe(1);
    expect(out).toContain("failed: tcy-lesson-plan-bench/upload-b: the lesson failed 1 check");
    expect(out).toMatch(/1 ready \(0 degraded\), 1 failed, 0 still preparing/);
  });

  it("plans a degraded plan again, and names the one whose new plan is degraded again", { timeout: 30_000 }, async () => {
    const app = webApp(
      [topic("upload-a"), { ...topic("upload-b"), degraded: true }, { ...topic("upload-c"), degraded: true }],
      (item) => (item.topicId === "upload-c" ? "degraded" : "ready"),
    );
    const { code, out } = await prewarm(await listen(app), []);
    expect(code).toBe(0);
    expect(out).toContain("1 topic(s) have a plan of an earlier shape than the worker teaches (schemaVersion");
    expect(out).toContain("and 2 a degraded plan");
    expect(out).toMatch(/upload-b {2}\S+ {2}ready {2}degraded/);
    expect(out).toContain("this run starts 3 re-plan(s)");
    expect(app.started).toEqual(["upload-a", "upload-b", "upload-c"]);
    expect(out).toContain("degraded again, taught as it is: tcy-lesson-plan-bench/upload-c");
    expect(out).toMatch(/done in .*: 3 ready \(1 degraded\), 0 failed, 0 still preparing/);
  });

  it("without --compiler, never asks for a topic another compiler made, nor starts one", { timeout: 30_000 }, async () => {
    const app = webApp(
      [because(topic("upload-a"), SHAPE, OLDER), because(topic("upload-c"), COMPILER, OLDER)],
      () => "ready",
    );
    const { code, out } = await prewarm(await listen(app), []);
    expect(code).toBe(0);
    expect(out).toContain("1 topic(s) have a plan of an earlier shape than the worker teaches");
    expect(out).toContain("and 0 a degraded plan\n");
    expect(out).not.toContain("upload-c");
    expect(out).toContain("this run starts 1 re-plan(s), each a compile the worker pays for\n");
    expect(app.queries.every((query) => !query.includes("compiler"))).toBe(true);
    expect(app.bodies).toEqual([{ tenantId: "tcy-lesson-plan-bench", topicId: "upload-a" }]);
    expect(out).toMatch(/done in .*: 1 ready \(0 degraded\), 0 failed, 0 still preparing\n/);
  });

  it("with --compiler, lists the topics another compiler made beside the others, says why each is listed, and counts the compiles of each", async () => {
    const app = webApp(
      [
        because(topic("upload-a"), SHAPE, OLDER),
        because(topic("upload-b"), DEGRADED),
        because(topic("upload-c"), COMPILER, OLDER),
        { ...because(topic("upload-d"), COMPILER, OLDER), status: PREPARING },
      ],
      () => "ready",
    );
    const { code, out } = await prewarm(await listen(app), ["--compiler", "--dry-run"]);
    expect(code).toBe(0);
    expect(out).toContain(
      `1 topic(s) have a plan of an earlier shape than the worker teaches (schemaVersion ${LIMITS.lesson.blueprintSchemaVersion}), ` +
        `1 a degraded plan, and 2 a plan made by a compiler other than the worker's (compilerVersion ${LIMITS.lesson.compilerVersion})`,
    );
    expect(out).toMatch(/upload-a {2}\S+ {2}ready {2}shape\n/);
    expect(out).toMatch(/upload-b {2}\S+ {2}ready {2}degraded\n/);
    expect(out).toMatch(/upload-c {2}\S+ {2}ready {2}compiler an-older-compiler\n/);
    expect(out).toMatch(/upload-d {2}\S+ {2}preparing {2}compiler an-older-compiler\n/);
    expect(out).toContain(
      "this run starts 3 re-plan(s), each a compile the worker pays for (1 shape, 1 degraded, 1 compiler), " +
        "and watches 1 already being made",
    );
    expect(out).toContain("dry run, nothing started");
    expect(app.queries).toEqual(["compiler=true"]);
    expect(app.started).toEqual([]);
  });

  it("with --compiler, plans each again until it leaves the list, and names one another compiler made again", { timeout: 30_000 }, async () => {
    const app = webApp(
      [
        because(topic("upload-a"), COMPILER, OLDER),
        because(topic("upload-b"), COMPILER, OLDER),
        because(topic("upload-c"), DEGRADED),
      ],
      (item) => (item.topicId === "upload-b" ? "stale" : "ready"),
    );
    const { code, out } = await prewarm(await listen(app), ["--compiler", "--tenant", "tcy-lesson-plan-bench"]);
    expect(code).toBe(1);
    expect(app.started).toEqual(["upload-a", "upload-b", "upload-c"]);
    expect(app.bodies).toEqual(
      ["upload-a", "upload-b", "upload-c"].map((topicId) => ({ tenantId: "tcy-lesson-plan-bench", topicId, compiler: true })),
    );
    expect(app.queries.every((query) => query === "tenantId=tcy-lesson-plan-bench&compiler=true")).toBe(true);
    expect(out).toContain(
      `made again by compiler an-older-compiler, not ${LIMITS.lesson.compilerVersion}: a worker of another release took it; ` +
        "taught as it is: tcy-lesson-plan-bench/upload-b",
    );
    expect(out).toMatch(/done in .*: 2 ready \(0 degraded\), 0 failed, 1 made by another compiler, 0 still preparing/);
  });
});
