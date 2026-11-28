/**
 * The demo lessons' preparation command (`scripts/prepare-demo-lessons.mjs`) against a
 * stand-in for the web app's internal route: it says how many preparations it will start
 * before starting any, starts none on a dry run, starts only the lessons not ready or
 * already being prepared (a failed one again), and reports until each is ready or failed.
 */
import { execFile } from "node:child_process";
import { createServer, type IncomingMessage, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { resolve } from "node:path";
import { promisify } from "node:util";

import { afterEach, describe, expect, it } from "vitest";

import { LIMITS } from "@tutor/contracts";

const run = promisify(execFile);
const SCRIPT = resolve(__dirname, "../../../scripts/prepare-demo-lessons.mjs");
const SECRET = "prepare-demo-test-secret";
const [PREPARING, READY, FAILED] = LIMITS.enums.lessonStatus;

interface Lesson {
  id: string;
  title: string;
  lessonId: string;
  version: string;
  status: string | null;
  error: string | null;
}

const lesson = (id: string, status: string | null): Lesson => ({
  id,
  title: id,
  lessonId: `upload-${id}`,
  version: id.padEnd(64, "0"),
  status,
  error: status === FAILED ? "the compile was refused" : null,
});

/** The web app: a lesson asked for is preparing, and every one preparing is made by the third listing. */
function webApp(lessons: Lesson[], outcome: (lesson: Lesson) => "ready" | "failed") {
  const started: string[] = [];
  let lists = 0;
  const body = async (request: IncomingMessage) => {
    let text = "";
    for await (const chunk of request) text += chunk;
    return JSON.parse(text) as { id: string };
  };
  const server = createServer(async (request, response) => {
    if (
      request.headers.authorization !== `Bearer ${SECRET}` ||
      request.url !== LIMITS.paths.demoLessonPrepare
    ) {
      response.writeHead(401).end();
      return;
    }
    response.setHeader("content-type", "application/json");
    if (request.method === "POST") {
      const { id } = await body(request);
      const asked = lessons.find((item) => item.id === id)!;
      started.push(id);
      asked.status = PREPARING;
      asked.error = null;
      response.end(
        JSON.stringify({
          id,
          lessonId: asked.lessonId,
          version: asked.version,
          status: PREPARING,
          started: true,
        }),
      );
      return;
    }
    lists += 1;
    if (lists > 2) {
      for (const item of lessons.filter((each) => each.status === PREPARING)) {
        item.status = outcome(item) === "failed" ? FAILED : READY;
        if (item.status === FAILED) item.error = "the lesson failed 1 check";
      }
    }
    response.end(JSON.stringify({ lessons }));
  });
  return { server, started };
}

let server: Server | null = null;

async function listen(app: ReturnType<typeof webApp>): Promise<string> {
  server = app.server;
  await new Promise<void>((ready) => app.server.listen(0, "127.0.0.1", ready));
  return `http://127.0.0.1:${(app.server.address() as AddressInfo).port}`;
}

async function prepare(url: string, args: string[]): Promise<{ code: number; out: string }> {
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

afterEach(async () => {
  await new Promise((closed) => (server ? server.close(closed) : closed(undefined)));
  server = null;
});

describe("the demo lessons' preparation command", () => {
  it("says what it would start, and starts nothing on a dry run", async () => {
    const app = webApp(
      [
        lesson("newtons-second-law", READY),
        lesson("photosynthesis", null),
        lesson("compound-interest", FAILED),
      ],
      () => "ready",
    );
    const { code, out } = await prepare(await listen(app), ["--dry-run"]);
    expect(code).toBe(0);
    expect(out).toContain("3 in the catalogue");
    expect(out).toContain(
      "1 ready; this run starts 2 preparation(s), each a compile the worker pays for",
    );
    expect(out).toContain("dry run, nothing started");
    expect(app.started).toEqual([]);
  });

  it("prepares each lesson not ready, watches one already preparing, and exits 0 once all are ready", async () => {
    const app = webApp(
      [
        lesson("newtons-second-law", READY),
        lesson("photosynthesis", null),
        lesson("precision-and-recall", PREPARING),
        lesson("compound-interest", FAILED),
      ],
      () => "ready",
    );
    const { code, out } = await prepare(await listen(app), []);
    expect(app.started).toEqual(["photosynthesis", "compound-interest"]);
    expect(out).toContain("started 2; watching 3");
    expect(out).toContain("done in");
    expect(out).toContain("4 of 4 ready, 0 failed, 0 still preparing");
    expect(code).toBe(0);
  }, 30_000);

  it("names a lesson whose preparation failed and exits 1", async () => {
    const app = webApp([lesson("photosynthesis", null)], () => "failed");
    const { code, out } = await prepare(await listen(app), ["--only", "photosynthesis"]);
    expect(out).toContain("failed: photosynthesis: the lesson failed 1 check");
    expect(code).toBe(1);
  }, 30_000);
});
