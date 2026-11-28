/**
 * The demo catalogue (`LIMITS.paths.demoCatalogue`): what the home page offers beside an
 * upload. A request names a lesson by its id only; the file read is the catalogue's own, a
 * bare file name in the catalogue's folder. An entry that is not well formed is left out
 * rather than taking the home page down.
 */
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { beforeEach, describe, expect, it, vi } from "vitest";
import { LIMITS } from "@tutor/contracts";

import {
  findDemoLesson,
  readDemoCatalogue,
  readDemoLessonPdf,
  summaryOf,
} from "@/lib/dev/demoLessons";
import { repoPath } from "@/lib/repoRoot";

const NEWTON = {
  id: "newtons-second-law",
  title: "Newton's Second Law of Motion",
  subject: "Physics",
  level: "Class 11",
  minutes: 20,
  summary: "F = m a, its units and a worked example.",
  file: "newtons-second-law.pdf",
};

let dir: string;
let cataloguePath: string;

function catalogue(entries: unknown): void {
  writeFileSync(cataloguePath, JSON.stringify(entries));
}

beforeEach(() => {
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  dir = mkdtempSync(path.join(tmpdir(), "demo-lessons-"));
  cataloguePath = path.join(dir, "catalogue.json");
  writeFileSync(path.join(dir, NEWTON.file), "%PDF-1.4 newton");
  writeFileSync(path.join(dir, "photosynthesis.pdf"), "%PDF-1.4 leaf");
  writeFileSync(path.join(path.dirname(dir), "outside.pdf"), "%PDF-1.4 outside");
});

describe("the demo catalogue", () => {
  it("offers each well-formed lesson in order, and the home page never sees its file", async () => {
    const leaf = {
      ...NEWTON,
      id: "photosynthesis",
      title: "Photosynthesis",
      file: "photosynthesis.pdf",
    };
    catalogue([NEWTON, leaf]);
    const lessons = await readDemoCatalogue({ cataloguePath });
    expect(lessons.map((lesson) => lesson.id)).toEqual(["newtons-second-law", "photosynthesis"]);
    expect(summaryOf(lessons[0])).toEqual({
      id: NEWTON.id,
      title: NEWTON.title,
      subject: NEWTON.subject,
      level: NEWTON.level,
      minutes: NEWTON.minutes,
      summary: NEWTON.summary,
    });
    expect(summaryOf(lessons[0])).not.toHaveProperty("file");
  });

  it("leaves out an entry whose file is not a bare PDF name in its own folder", async () => {
    catalogue([
      { ...NEWTON, id: "up-one", file: "../outside.pdf" },
      { ...NEWTON, id: "absolute", file: path.join(path.dirname(dir), "outside.pdf") },
      { ...NEWTON, id: "nested", file: "sub/newtons-second-law.pdf" },
      { ...NEWTON, id: "not-a-pdf", file: "catalogue.json" },
      { ...NEWTON, id: "missing", file: "missing.pdf" },
      NEWTON,
    ]);
    expect((await readDemoCatalogue({ cataloguePath })).map((lesson) => lesson.id)).toEqual([
      NEWTON.id,
    ]);
  });

  it("leaves out an entry that is not well formed or repeats an id", async () => {
    catalogue([
      { ...NEWTON, id: "Newton's Law" },
      { ...NEWTON, id: "no-title", title: "" },
      { ...NEWTON, id: "no-minutes", minutes: 0 },
      { ...NEWTON, id: "long-summary", summary: "x".repeat(LIMITS.session.guide.maxTextChars + 1) },
      NEWTON,
      { ...NEWTON, title: "A second Newton" },
    ]);
    const lessons = await readDemoCatalogue({ cataloguePath });
    expect(lessons).toEqual([NEWTON]);
  });

  it("is empty with no catalogue, or one that is not a list", async () => {
    expect(await readDemoCatalogue({ cataloguePath })).toEqual([]);
    catalogue({ lessons: [NEWTON] });
    expect(await readDemoCatalogue({ cataloguePath })).toEqual([]);
    writeFileSync(cataloguePath, "not json");
    expect(await readDemoCatalogue({ cataloguePath })).toEqual([]);
  });
});

describe("a lesson named by a request", () => {
  beforeEach(() => catalogue([NEWTON]));

  it("is the catalogue's lesson of that id, with the catalogue's own PDF", async () => {
    const lesson = await findDemoLesson("newtons-second-law", { cataloguePath });
    expect(lesson).toEqual(NEWTON);
    expect(Buffer.from(await readDemoLessonPdf(lesson!, { cataloguePath })).toString()).toBe(
      "%PDF-1.4 newton",
    );
  });

  it("is nothing for an id the catalogue does not hold", async () => {
    expect(await findDemoLesson("photosynthesis", { cataloguePath })).toBeNull();
  });

  it("is nothing for a path, a file name or anything that is not an id", async () => {
    for (const id of [
      "../outside",
      "../../AGENTS.md",
      "newtons-second-law.pdf",
      "newtons-second-law/../x",
      "C:\\Windows\\win.ini",
      "/etc/passwd",
      "NEWTONS-SECOND-LAW",
      "",
      "x".repeat(LIMITS.lesson.prepare.maxTopicIdChars + 1),
      42,
      null,
      { id: "newtons-second-law" },
    ]) {
      expect(await findDemoLesson(id, { cataloguePath }), String(id)).toBeNull();
    }
  });

  it("is refused when its PDF is over the upload budget", async () => {
    writeFileSync(path.join(dir, NEWTON.file), Buffer.alloc(LIMITS.upload.maxBytes + 1));
    await expect(readDemoLessonPdf(NEWTON, { cataloguePath })).rejects.toThrow(/budget/);
  });
});

describe("the catalogue this repository ships", () => {
  it("is offered whole, from the repository root, with Newton's second law first", async () => {
    const shipped = JSON.parse(
      readFileSync(repoPath(LIMITS.paths.demoCatalogue), "utf8"),
    ) as unknown[];
    const lessons = await readDemoCatalogue();
    expect(lessons).toHaveLength(shipped.length);
    expect(lessons[0]?.id).toBe("newtons-second-law");
    for (const lesson of lessons)
      expect((await readDemoLessonPdf(lesson)).byteLength).toBeGreaterThan(0);
  });
});
