/**
 * The Node the app runs on. `engines` is what Railway builds with; CI and the Dockerfile are
 * what is tested. When they differ, what was tested is not what is served: pdf.js on an older
 * Node loses a PDF's pictures with only a warning. So the three name one major, and the reader
 * refuses to run on a Node that would lose them.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { afterEach, describe, expect, it } from "vitest";

import { extractPdfLesson, LessonPdfError } from "@/lib/lessonPlan/extractPdfLesson";

import { pdf } from "./support/pdf";

const ROOT = resolve(__dirname, "../../..");
const read = (path: string) => readFileSync(resolve(ROOT, path), "utf8");

const engine = JSON.parse(read("package.json")).engines.node as string;
const major = /^>=(\d+)\.\d+\.\d+ <(\d+)$/.exec(engine);

describe("one Node across production, CI and the image", () => {
  it("engines name a single major, so a build cannot resolve to another", () => {
    expect(major).not.toBeNull();
    expect(Number(major![2])).toBe(Number(major![1]) + 1);
  });

  it("the lockfile carries the same engines", () => {
    expect(JSON.parse(read("package-lock.json")).packages[""].engines.node).toBe(engine);
  });

  it("CI tests on that major", () => {
    const versions = [...read(".github/workflows/ci.yml").matchAll(/node-version:\s*"(\d+)"/g)].map(
      (match) => match[1],
    );
    expect(versions.length).toBeGreaterThan(0);
    expect(new Set(versions)).toEqual(new Set([major![1]]));
  });

  it("the Dockerfile builds on that major", () => {
    const versions = [...read("apps/web/Dockerfile").matchAll(/^FROM node:(\d+)/gm)].map(
      (match) => match[1],
    );
    expect(versions.length).toBeGreaterThan(0);
    expect(new Set(versions)).toEqual(new Set([major![1]]));
  });
});

describe("a Node that would lose a PDF's pictures", () => {
  const method = Object.getOwnPropertyDescriptor(ArrayBuffer.prototype, "transferToFixedLength");

  afterEach(() => {
    if (method) Object.defineProperty(ArrayBuffer.prototype, "transferToFixedLength", method);
  });

  it("is refused as our fault, naming the Node, and never read", async () => {
    const bytes = await pdf([{ lines: [{ text: "A lesson page", x: 72, y: 700 }] }]);
    delete (ArrayBuffer.prototype as { transferToFixedLength?: unknown }).transferToFixedLength;
    const refused = await extractPdfLesson(bytes).catch((error: unknown) => error);
    expect(refused).toBeInstanceOf(Error);
    expect(refused).not.toBeInstanceOf(LessonPdfError);
    expect(String(refused)).toContain("cannot read a PDF's pictures");
  });
});
