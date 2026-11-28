/**
 * The uploaded lesson-plan lane, exercised on real PDFs.
 *
 * The fixtures are TCY's own instruction chapters, because they are the only
 * real, checked-in PDFs in the repository and they are exactly the kind of
 * document this lane exists to be tried on: headings, prose, tables, page
 * furniture. The assertions are about the two properties that matter — the
 * document is read whole and identified by its bytes, and the launch names the
 * lesson without carrying or inventing any of its content.
 */
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { describe, expect, it } from "vitest";
import { LaunchPayloadSchema, LIMITS } from "@tutor/contracts";

import { UPLOAD_TENANT_ID, uploadedLessonId } from "@/lib/dev/uploadedLesson";
import { extractPdfLesson, LessonPdfError } from "@/lib/lessonPlan/extractPdfLesson";
import { lessonLaunch } from "@/lib/lessons/openLesson";
import type { LessonRow } from "@/lib/lessons/repository";
import { repoPath } from "@/lib/repoRoot";

const CHAPTER = "content/tcy/pte-mock-test-1/instructions/read-aloud/PTE_Read_Aloud_Concise_Chapter-3.pdf";
/** A second real PDF, so "one document, one lesson" can actually be tested. */
const OTHER_CHAPTER =
  "content/tcy/pte-mock-test-1/instructions/repeat-sentence/PTE_Repeat_Sentence_Concise_Chapter.pdf";

/** A twenty-minute lesson — a length the picker actually offers. */
const DURATION_SECONDS = 20 * LIMITS.session.secondsPerMinute;

function chapterBytes(relativePath = CHAPTER): Uint8Array {
  return new Uint8Array(readFileSync(repoPath(relativePath)));
}

/** The lesson row the bench registers for these bytes, as `registerLesson` stores it. */
async function registered(relativePath = CHAPTER) {
  const extracted = await extractPdfLesson(chapterBytes(relativePath));
  const lesson: LessonRow = {
    tenant_id: UPLOAD_TENANT_ID,
    lesson_id: uploadedLessonId(extracted.sha256),
    version: extracted.sha256,
    title: extracted.title,
    category_id: "upload",
    category_name: "upload",
    locale: LIMITS.enums.locale[0],
    source_url: null,
    status: LIMITS.enums.lessonStatus[0],
    extractor_version: LIMITS.lesson.extractorVersion,
    sources: extracted.pages.map((page) => ({ id: `page-${page.page}`, title: `Page ${page.page}`, text: page.text })),
    blueprint: null,
    error: null,
    lease_owner: null,
    attempt_count: 0,
    document_id: null,
    failures: 0,
  };
  return {
    extracted,
    lesson,
    launch: lessonLaunch(lesson, { studentId: `bench-${lesson.lesson_id}`, durationSeconds: DURATION_SECONDS }),
  };
}

describe("lesson plan extraction", () => {
  it("reads a real PDF into its pages, whole and in order", async () => {
    const extracted = await extractPdfLesson(chapterBytes());
    expect(extracted.pageCount).toBe(3);
    expect(extracted.pages.map((page) => page.page)).toEqual([1, 2, 3]);
    expect(extracted.title).toBe("PTE Read Aloud");
    expect(extracted.subtitle).toMatch(/^How to read clearly/);
    // Prose survives whole: nothing is grouped, split or rewritten before the planner.
    expect(extracted.pages[1].text).toContain("Fluency does not mean speaking fast.");
    expect(extracted.chars).toBeLessThanOrEqual(LIMITS.materials.maxExtractedChars);
  });

  it("drops the running header even when its page number changes", async () => {
    const extracted = await extractPdfLesson(chapterBytes());
    for (const page of extracted.pages) {
      expect(page.text).not.toMatch(/Concise Training Chapter Page \d/);
    }
  });

  it("digests the bytes it was handed, not what the parser left behind", async () => {
    // The PDF parser takes ownership of its input and detaches the buffer. A
    // digest taken after extraction is therefore the digest of an EMPTY array —
    // the same value for every upload, which silently gives every uploaded plan
    // one shared lesson id. Both halves are asserted here: the digest is the
    // file's own, and the caller's bytes are still intact afterwards.
    const bytes = chapterBytes();
    const expected = createHash("sha256").update(bytes).digest("hex");
    const extracted = await extractPdfLesson(bytes);
    expect(extracted.sha256).toBe(expected);
    expect(extracted.sha256).not.toBe(createHash("sha256").update(new Uint8Array()).digest("hex"));
    expect(bytes.byteLength).toBeGreaterThan(0);
  });

  it("gives two different documents two different digests", async () => {
    const [one, two] = await Promise.all([
      extractPdfLesson(chapterBytes()),
      extractPdfLesson(chapterBytes(OTHER_CHAPTER)),
    ]);
    expect(one.sha256).not.toBe(two.sha256);
  });

  it("refuses what it cannot read, with a reason the uploader can act on", async () => {
    await expect(extractPdfLesson(new TextEncoder().encode("not a pdf"))).rejects.toMatchObject({
      code: "not_a_pdf",
    });
    const encrypted = new TextEncoder().encode("%PDF-1.7\n/Encrypt 1 0 R\n");
    await expect(extractPdfLesson(encrypted)).rejects.toBeInstanceOf(LessonPdfError);
    const empty = new TextEncoder().encode("%PDF-1.7\n/Type /Page\n/Type /Pages /Count 1\n");
    await expect(extractPdfLesson(empty)).rejects.toBeInstanceOf(LessonPdfError);
  });
});

describe("uploaded lesson", () => {
  it("launches as a teach launch pinned to the document's own version", async () => {
    const { extracted, lesson, launch } = await registered();
    expect(() => LaunchPayloadSchema.parse(launch)).not.toThrow();
    expect(launch.mode).toBe("teach");
    expect(launch.lesson).toEqual({ lessonId: lesson.lesson_id, version: extracted.sha256 });
    expect(launch.lessonPlanId).toBe(lesson.lesson_id);
    expect(launch.topicTitle).toBe("PTE Read Aloud");
    expect(launch.sessionDuration).toEqual({ value: DURATION_SECONDS, unit: "seconds" });
  });

  it("carries none of the document: the worker loads the lesson by reference", async () => {
    const { extracted, launch } = await registered();
    const serialized = JSON.stringify(launch);
    for (const page of extracted.pages) {
      expect(serialized).not.toContain(page.text.slice(0, 40));
    }
    expect(Object.keys(launch).sort()).toEqual(
      ["contractVersion", "lesson", "lessonPlanId", "locale", "mode", "sessionDuration", "student", "topicId", "topicTitle"],
    );
  });

  it("gives two different documents two different lessons", async () => {
    const [one, two] = await Promise.all([registered(), registered(OTHER_CHAPTER)]);
    expect(one.launch.lessonPlanId).not.toBe(two.launch.lessonPlanId);
    expect(one.launch.lesson!.version).not.toBe(two.launch.lesson!.version);
    expect(one.launch.topicTitle).not.toBe(two.launch.topicTitle);
  });

  it("is the same lesson every time the same file is uploaded", async () => {
    const first = await registered();
    const second = await registered();
    expect(first.launch.lessonPlanId).toBe(second.launch.lessonPlanId);
    expect(JSON.stringify(first.launch)).toBe(JSON.stringify(second.launch));
  });
});
