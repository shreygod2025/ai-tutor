/**
 * Registering a lesson PDF: the files it links are stored once with the lesson, an
 * ordinary hyperlink keeps its words, and the same bytes are never registered twice.
 */
import { randomBytes } from "node:crypto";

import sharp from "sharp";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LIMITS } from "@tutor/contracts";

const store = vi.hoisted(() => ({
  rows: new Map<string, Record<string, unknown>>(),
  documents: new Map<string, Record<string, unknown>>(),
}));

vi.mock("@/lib/lessons/repository", async (original) => {
  const actual = await original<typeof import("@/lib/lessons/repository")>();
  const current = (await import("@tutor/contracts")).LIMITS.lesson.extractorVersion;
  const key = (tenantId: string, lessonId: string, version: string) =>
    `${tenantId}/${lessonId}/${version}`;
  return {
    ...actual,
    findLesson: async (tenantId: string, lessonId: string, version: string) =>
      store.rows.get(key(tenantId, lessonId, version)) ?? null,
    insertLesson: async (lesson: Record<string, string>) => {
      const id = key(lesson.tenantId, lesson.lessonId, lesson.version);
      if (store.rows.has(id)) return null;
      const row = {
        tenant_id: lesson.tenantId,
        lesson_id: lesson.lessonId,
        version: lesson.version,
        title: lesson.title,
        category_id: lesson.categoryId,
        category_name: lesson.categoryName,
        locale: lesson.locale,
        source_url: lesson.sourceUrl,
        status: "preparing",
        sources: lesson.sources,
        blueprint: null,
        error: null,
        extractor_version: current,
      };
      store.rows.set(id, row);
      return row;
    },
    rereadLesson: async (lesson: Record<string, unknown>) => {
      const row = store.rows.get(
        key(String(lesson.tenantId), String(lesson.lessonId), String(lesson.version)),
      );
      if (!row || row.extractor_version === current) return null;
      // The plan learners are taught is kept: only the preparation starts again.
      Object.assign(row, {
        title: lesson.title ?? row.title,
        sources: lesson.sources,
        status: "preparing",
        error: null,
        extractor_version: current,
        document_id: lesson.documentId,
      });
      return row;
    },
    upsertDocument: async (document: Record<string, unknown>) => {
      const row = { id: `doc-${store.documents.size + 1}`, ...document, report: (document.ir as { report: unknown }).report };
      store.documents.set(row.id, row);
      return row;
    },
    findDocument: async () => [...store.documents.values()].at(-1) ?? null,
    republishDocument: async () => [...store.documents.values()].at(-1) ?? null,
    republishLesson: async () => undefined,
    retryLesson: async (tenantId: string, lessonId: string, version: string) => {
      const row = store.rows.get(key(tenantId, lessonId, version));
      if (row) Object.assign(row, { status: "preparing", error: null });
      return row ?? null;
    },
  };
});

import { extractPdfLesson, mediaMarker } from "@/lib/lessonPlan/extractPdfLesson";
import {
  LessonRegistrationError,
  LessonStorageError,
  registerLesson,
  validateLesson,
} from "@/lib/lessons/registerLesson";
import { lessonPdfStorageKey } from "@/lib/lessons/repository";
import type { StoragePort } from "@/lib/storage/StoragePort";

import { pdf, solidJpeg, solidPng } from "./support/pdf";

const HOST = LIMITS.session.htmlIngestion.allowedHosts[0];
const AUDIO = `https://${HOST}/ai-tutor/clip-one.mp3`;
const IMAGE = `https://${HOST}/ai-tutor/scoring.png`;
const PAGE = `https://${HOST}/ai-tutor/score-guide`;
const ELSEWHERE = "https://example.org/reference";

const MP3 = Uint8Array.from([0x49, 0x44, 0x33, 0x04, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4]);
const PNG = Uint8Array.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 1]);
const HTML = new TextEncoder().encode("<html><body>Score guide</body></html>");

function lessonPdf(): Promise<Uint8Array> {
  return pdf([{ lines: [
    { text: "Play Audio 1", x: 450, y: 610, link: AUDIO },
    { text: "Repeat Sentence Basics", x: 50, y: 700 },
    { text: "You hear one sentence once and repeat it into the microphone.", x: 50, y: 680 },
    { text: "Example 1", x: 50, y: 610 },
    { text: "Hold the sentence in meaning groups and keep going.", x: 50, y: 590 },
    { text: "Scoring table", x: 50, y: 520, link: IMAGE },
    { text: "Three traits decide the score for this task.", x: 50, y: 500 },
    { text: "Pearson Score Guide", x: 50, y: 430, link: PAGE },
    { text: "Read more", x: 50, y: 370, link: ELSEWHERE },
    { text: "Practise every day with the same steady routine.", x: 50, y: 310 },
  ] }]);
}

function deps(bodies: Record<string, Uint8Array | null>) {
  /** The lesson's files; the PDFs' own bytes are kept apart in `pdfs`. */
  const stored = new Map<string, { bytes: Uint8Array; contentType: string }>();
  const pdfs = new Map<string, { bytes: Uint8Array; contentType: string }>();
  const fetched: string[] = [];
  const shelf = (key: string) => (key.endsWith("/source.pdf") ? pdfs : stored);
  const storage: StoragePort = {
    driver: "memory",
    put: async (key, bytes, contentType) => void shelf(key).set(key, { bytes, contentType }),
    get: async (key) => (shelf(key).has(key) ? { key, ...shelf(key).get(key)! } : null),
    head: async () => null,
    delete: async (key) => void shelf(key).delete(key),
    deletePrefix: async () => 0,
  };
  const fetchImpl = (async (input: URL | string) => {
    const url = String(input);
    fetched.push(url);
    const body = bodies[url];
    return body ? new Response(Buffer.from(body)) : new Response(null, { status: 404 });
  }) as typeof fetch;
  return { stored, pdfs, fetched, deps: { storage, fetchImpl, resolveHost: async () => ["93.184.216.34"] } };
}

const BODIES = { [AUDIO]: MP3, [IMAGE]: PNG, [PAGE]: HTML };

beforeEach(() => {
  store.rows.clear();
  store.documents.clear();
});

describe("registerLesson", () => {
  it("stores each linked recording and image once and marks where it sits", async () => {
    const world = deps(BODIES);
    const lesson = (await registerLesson(
      { tenantId: "tcy", categoryId: "100140", categoryName: "pte", lessonId: "pte-repeat-sentence", bytes: await lessonPdf() },
      world.deps,
    )).lesson;

    expect(lesson.status).toBe("preparing");
    expect(lesson.version).toMatch(/^[a-f0-9]{64}$/);
    const media = lesson.sources[0].media ?? [];
    expect(media.map((item) => [item.kind, item.title, item.mimeType, item.about])).toEqual([
      ["audio", "Play Audio 1", "audio/mpeg", ""],
      ["image", "Scoring table", "image/png", ""],
    ]);
    const text = lesson.sources[0].text;
    expect(text).toContain(`Example 1 ${mediaMarker(media[0].id)}`);
    expect(text).toContain(mediaMarker(media[1].id));
    expect(text).not.toContain("Play Audio 1");
    // Stored under the lesson, never under a session, with the sniffed type.
    expect(world.stored.size).toBe(2);
    for (const [key, object] of world.stored) {
      expect(key).toContain(`lesson:${lesson.version}`);
      expect(["audio/mpeg", "image/png"]).toContain(object.contentType);
    }
  });

  it("stores a picture drawn on a page as PNG, like a linked image", async () => {
    const world = deps({});
    const lesson = (await registerLesson(
      {
        tenantId: "tcy",
        categoryId: "100140",
        categoryName: "pte",
        lessonId: "pte-describe-image",
        bytes: await pdf([
          {
            lines: [
              { text: "Describe Image", x: 50, y: 700 },
              { text: "Study the chart, then describe it.", x: 50, y: 600 },
            ],
            pictures: [{ png: await solidPng(224, 168, [30, 30, 99]), x: 50, y: 400, width: 224, height: 168 }],
          },
        ]),
      },
      world.deps,
    )).lesson;
    const media = lesson.sources[0].media ?? [];
    expect(media.map((item) => [item.kind, item.title, item.mimeType, item.about])).toEqual([
      ["image", "Image 1", "image/png", ""],
    ]);
    expect(lesson.sources[0].text).toContain(`Study the chart, then describe it. ${mediaMarker(media[0].id)}`);
    expect(world.fetched).toEqual([]);
    expect(world.stored.size).toBe(1);
    const [stored] = world.stored.values();
    expect(stored.contentType).toBe("image/png");
    expect([...stored.bytes.subarray(0, 4)]).toEqual([0x89, 0x50, 0x4e, 0x47]);
  });

  it("stores a JPEG drawn on a page as the JPEG it is", async () => {
    const world = deps({});
    const photo = await solidJpeg(232, 152, [30, 90, 150]);
    const lesson = (await registerLesson(
      {
        tenantId: "tcy",
        categoryId: "100140",
        categoryName: "pte",
        lessonId: "pte-describe-photo",
        bytes: await pdf([
          {
            lines: [{ text: "Describe the photograph.", x: 50, y: 600 }],
            pictures: [{ jpeg: photo, x: 50, y: 304, width: 232, height: 152 }],
          },
        ]),
      },
      world.deps,
    )).lesson;
    expect((lesson.sources[0].media ?? []).map((item) => [item.kind, item.mimeType])).toEqual([["image", "image/jpeg"]]);
    const [stored] = world.stored.values();
    expect(stored.contentType).toBe("image/jpeg");
    expect(Buffer.from(stored.bytes).equals(Buffer.from(photo))).toBe(true);
  });

  it("stores a picture over the byte budget smaller instead of leaving it out", { timeout: 60_000 }, async () => {
    const world = deps({});
    const max = LIMITS.session.media.maxImageBytes;
    const bytes = await pdf([
      {
        lines: [{ text: "Two photographs of the same street.", x: 50, y: 700 }],
        pictures: [
          { png: await solidPng(224, 168, [99, 30, 30]), x: 50, y: 420, width: 224, height: 168 },
          { png: await solidPng(224, 168, [30, 30, 99]), x: 50, y: 180, width: 224, height: 168 },
        ],
      },
    ]);
    // Noise in place of their pixels: as PNG, each is over the budget. The first is opaque,
    // the second has transparency to keep.
    const extracted = await extractPdfLesson(bytes);
    const opaqueSide = Math.ceil(Math.sqrt(max / 3)) + 8;
    const clearSide = Math.ceil(Math.sqrt(max / 4)) + 8;
    const noise = (side: number, channels: 3 | 4) => ({
      width: side,
      height: side,
      channels,
      data: new Uint8ClampedArray(randomBytes(side * side * channels)),
    });
    const [first, second] = extracted.images;
    const lesson = (await registerLesson(
      {
        tenantId: "tcy",
        categoryId: "100140",
        categoryName: "pte",
        lessonId: "pte-large-photos",
        bytes,
        extracted: { ...extracted, images: [{ ...first, ...noise(opaqueSide, 3) }, { ...second, ...noise(clearSide, 4) }] },
      },
      world.deps,
    )).lesson;
    const media = lesson.sources[0].media ?? [];
    expect(lesson.sources[0].omitted).toBeUndefined();
    expect(media.map((item) => item.mimeType)).toEqual(["image/jpeg", "image/png"]);
    const stored = [...world.stored.values()];
    expect(stored.map((object) => object.contentType)).toEqual(["image/jpeg", "image/png"]);
    for (const object of stored) expect(object.bytes.length).toBeLessThanOrEqual(max);
    // The opaque one keeps its size as JPEG; the one with transparency is scaled down as PNG.
    expect((await sharp(stored[0].bytes).metadata()).width).toBe(opaqueSide);
    expect((await sharp(stored[1].bytes).metadata()).width).toBeLessThan(clearSide);
  });

  it("never leaves a picture out silently: its page records which and why, for the prepare result", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const world = deps({});
    // One picture more than a lesson may store, five to a page, each its own (a picture
    // repeated on every page is a logo, not lesson material).
    const count = LIMITS.session.media.maxAssets + 1;
    const pngs = await Promise.all(Array.from({ length: count }, (_, n) => solidPng(120, 100, [n * 9, 200 - n * 7, 40 + n * 5])));
    const said = ["Rainfall rises through the monsoon.", "Sales fall after the second quarter.", "Exports double in ten years.", "Prices stay flat all winter.", "Imports peak in the last month.", "Visitors grow every spring."];
    const pages = Array.from({ length: Math.ceil(count / 5) }, (_, page) => ({
      lines: [{ text: said[page % said.length], x: 50, y: 760 }],
      pictures: Array.from({ length: Math.min(5, count - page * 5) }, (_, index) => ({
        png: pngs[page * 5 + index], x: 50 + (index % 2) * 270, y: 40 + Math.floor(index / 2) * 230, width: 120, height: 100,
      })),
    }));
    const lesson = (await registerLesson(
      { tenantId: "tcy", categoryId: "100140", categoryName: "pte", lessonId: "pte-many-charts", bytes: await pdf(pages) },
      world.deps,
    )).lesson;
    const stored = lesson.sources.flatMap((page) => page.media ?? []);
    const omitted = lesson.sources.flatMap((page) => page.omitted ?? []);
    expect(stored).toHaveLength(LIMITS.session.media.maxAssets);
    expect(omitted).toEqual([{ id: expect.any(String), reason: expect.stringContaining(String(LIMITS.session.media.maxAssets)) }]);
    const page = lesson.sources.find((source) => source.omitted?.length)!;
    expect(page.text).not.toContain(mediaMarker(omitted[0].id));
    expect(warn).toHaveBeenCalledWith("[lessons] picture left out", omitted[0]);
    warn.mockRestore();
  });

  it("keeps an ordinary hyperlink's words and never fetches a host that is not allowed", async () => {
    const world = deps(BODIES);
    const lesson = (await registerLesson(
      { tenantId: "tcy", categoryId: "100140", categoryName: "pte", lessonId: "pte-repeat-sentence", bytes: await lessonPdf() },
      world.deps,
    )).lesson;
    const text = lesson.sources[0].text;
    expect(text).toContain("Pearson Score Guide");
    expect(text).toContain("Read more");
    expect(text.match(/\{\{media:/g)).toHaveLength(2);
    expect(world.fetched).not.toContain(ELSEWHERE);
  });

  it("reads the same bytes again when the reader has changed since they were registered", async () => {
    const world = deps(BODIES);
    const bytes = await lessonPdf();
    const input = { tenantId: "tcy", categoryId: "100140", categoryName: "pte", lessonId: "l1", bytes };
    const first = (await registerLesson(input, world.deps)).lesson;
    expect(first.extractor_version).toBe(LIMITS.lesson.extractorVersion);
    const row = store.rows.get(`tcy/l1/${first.version}`)!;
    Object.assign(row, { status: "ready", blueprint: { title: "old plan" }, extractor_version: "2026-01-01.1" });
    const copies = world.stored.size;

    const reread = (await registerLesson(input, world.deps)).lesson;
    expect(reread.version).toBe(first.version);
    expect(reread.status).toBe("preparing");
    // The plan learners are taught is not taken away while the version is prepared again.
    expect(reread.blueprint).toEqual({ title: "old plan" });
    // The PDF's bytes are kept once, under its version.
    expect([...world.pdfs.keys()]).toEqual([lessonPdfStorageKey("tcy", first.version)]);
    expect(reread.extractor_version).toBe(LIMITS.lesson.extractorVersion);
    expect(reread.sources[0].text).toBe(first.sources[0].text);
    // Its recordings and images are stored afresh beside the old copies, which sessions
    // on the old plan may still be playing.
    expect(world.stored.size).toBe(copies * 2);
  });

  it("names a store that cannot take a file as a storage outage and keeps nothing", async () => {
    const world = deps(BODIES);
    let puts = 0;
    const put = world.deps.storage.put;
    world.deps.storage.put = async (key, bytes, type) => {
      if ((puts += 1) === 2) throw Object.assign(new Error("The specified bucket does not exist"), { name: "NoSuchBucket" });
      await put(key, bytes, type);
    };
    await expect(
      registerLesson({ tenantId: "tcy", categoryId: "100140", categoryName: "pte", lessonId: "l1", bytes: await lessonPdf() }, world.deps),
    ).rejects.toBeInstanceOf(LessonStorageError);
    expect(world.stored.size).toBe(0);
    expect(store.rows.size).toBe(0);
  });

  it("does nothing the second time the same bytes are registered", async () => {
    const bytes = await lessonPdf();
    const first = deps(BODIES);
    const lesson = await registerLesson({ tenantId: "tcy", categoryId: "100140", categoryName: "pte", lessonId: "l1", bytes }, first.deps);
    const second = deps(BODIES);
    const again = await registerLesson({ tenantId: "tcy", categoryId: "100140", categoryName: "pte", lessonId: "l1", bytes }, second.deps);
    expect(again.lesson).toBe(lesson.lesson);
    expect(again.document).toBe(lesson.document);
    expect(second.fetched).toEqual([]);
    expect(second.stored.size).toBe(0);
    expect(second.pdfs.size).toBe(0);
  });

  it("records the reading as a document whose report says which links are recordings", async () => {
    const world = deps(BODIES);
    const { document } = await registerLesson(
      { tenantId: "tcy", categoryId: "100140", categoryName: "pte", lessonId: "l1", bytes: await lessonPdf() },
      world.deps,
    );
    expect(document?.state).toBe(LIMITS.enums.documentState[1]);
    expect(document?.report.recordings.linked).toBe(1);
    expect(document?.ir.media.map((item) => item.resolved)).toEqual(["audio", "image", "plain", "plain"]);
  });

  it("validates a PDF the way publishing reads it, and stores nothing", async () => {
    const world = deps(BODIES);
    const validated = await validateLesson({ tenantId: "tcy", bytes: await lessonPdf() }, world.deps);
    expect(validated.state).toBe(LIMITS.enums.documentState[1]);
    expect(validated.report.recordings.linked).toBe(1);
    expect(world.fetched).toContain(AUDIO);
    expect(world.stored.size + world.pdfs.size).toBe(0);
    expect(store.rows.size + store.documents.size).toBe(0);
    // A recording that cannot be fetched fails the dry run as it would fail publishing.
    const broken = deps({ ...BODIES, [AUDIO]: null });
    await expect(validateLesson({ tenantId: "tcy", bytes: await lessonPdf() }, broken.deps)).rejects.toBeInstanceOf(
      LessonRegistrationError,
    );
  });

  it("refuses a lesson whose recording cannot be fetched and leaves nothing stored", async () => {
    const world = deps({ ...BODIES, [IMAGE]: null });
    await expect(
      registerLesson({ tenantId: "tcy", categoryId: "100140", categoryName: "pte", lessonId: "l1", bytes: await lessonPdf() }, world.deps),
    ).rejects.toBeInstanceOf(LessonRegistrationError);
    expect(world.stored.size).toBe(0);
    expect(store.rows.size).toBe(0);
  });
});
