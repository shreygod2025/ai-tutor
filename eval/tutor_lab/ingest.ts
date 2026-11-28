/**
 * The tutor lab's source stage: the lesson source, through the web app's own code.
 *
 * `extractPdfLesson` then `lessonLaunch`, exactly as `app/api/dev/lesson-plan/route.ts`
 * does once `registerLesson` has stored the document. This prints the launch the worker
 * later reads back over the session context route, the lesson's pages as the lesson row
 * stores them (`sources`), the DocumentIR the claim hands the worker with them (`ir`), and
 * where each picture's stored file is (`assets`): the worker's lesson source reads the
 * first two, and the lab's prepare loads a picture from its file as the worker loads a
 * stored one.
 * Nothing here reimplements the lane: if it changes, this output changes with it.
 *
 *   node_modules/.bin/vite-node --config apps/web/vitest.config.mts \
 *     eval/tutor_lab/ingest.ts <lesson.pdf> [minutes] [learnerName] [--assets <dir>]
 *
 * Each picture is written to `--assets` (by default `tmp/tutor-lab/ingest/<digest>/`) as
 * `<assetId>.<ext>`, in the bytes `registerLesson` stores (`encodePicture`).
 */
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { LIMITS } from "@tutor/contracts";

import { UPLOAD_TENANT_ID, uploadedLessonId } from "@/lib/dev/uploadedLesson";
import { resolveMedia } from "@/lib/lessonPlan/documentBlocks";
import { extractPdfLesson, mediaMarker } from "@/lib/lessonPlan/extractPdfLesson";
import { lessonLaunch } from "@/lib/lessons/openLesson";
import { encodePicture } from "@/lib/lessons/registerLesson";
import type { LessonRow } from "@/lib/lessons/repository";

/** Same default as the upload route, so an unset duration matches the Railway lane. */
const ROUTE_DEFAULT_MINUTES = 20;
/** Where a run's pictures go when `--assets` names no folder: the lab's untracked output. */
const LAB_OUTPUT = fileURLToPath(new URL("../../tmp/tutor-lab/ingest/", import.meta.url));
/** The file extension of each type a picture is stored as. */
const EXTENSIONS: Record<string, string> = { "image/png": "png", "image/jpeg": "jpg" };

/** A picture's stored file, by its asset id in `sources`. */
interface StoredAsset {
  mediaId: string;
  page: number;
  file: string;
  mimeType: string;
  sha256: string;
  bytes: number;
}

async function main(): Promise<void> {
  const argv = process.argv.slice(2).filter((arg) => arg !== "--");
  const flag = argv.indexOf("--assets");
  const assetsArg = flag >= 0 ? argv.splice(flag, 2)[1] : undefined;
  const [pdfPath, minutesArg, learnerName] = argv;
  if (!pdfPath || (flag >= 0 && !assetsArg)) {
    throw new Error("usage: ingest.ts <lesson.pdf> [minutes] [learnerName] [--assets <dir>]");
  }
  const minutes = minutesArg ? Number(minutesArg) : ROUTE_DEFAULT_MINUTES;
  if (!Number.isFinite(minutes) || minutes <= 0) throw new Error("minutes must be a positive number");

  const started = performance.now();
  const extracted = await extractPdfLesson(new Uint8Array(readFileSync(pdfPath)));
  const extractMs = performance.now() - started;

  // The lesson row `registerLesson` would store, before any linked file is fetched:
  // the pages as sources, with a link's marker left where it sits, and each picture
  // drawn on the page as the image it stores, in the bytes it stores. Nothing is
  // described here, so `about` is empty: the worker's prepare fills it.
  const folder = resolve(assetsArg ?? join(LAB_OUTPUT, extracted.sha256.slice(0, 16)));
  const assets: Record<string, StoredAsset> = {};
  const sources: LessonRow["sources"] = [];
  for (const page of extracted.pages) {
    const media = [];
    for (const image of extracted.images) {
      if (image.page !== page.page || !page.text.includes(mediaMarker(image.id))) continue;
      const { bytes, mimeType } = await encodePicture(image);
      const assetId = `lab-${image.id}`;
      const sha256 = createHash("sha256").update(bytes).digest("hex");
      const file = join(folder, `${assetId}.${EXTENSIONS[mimeType] ?? "bin"}`);
      mkdirSync(folder, { recursive: true });
      writeFileSync(file, bytes);
      assets[assetId] = { mediaId: image.id, page: page.page, file, mimeType, sha256, bytes: bytes.length };
      media.push({ id: image.id, kind: "image" as const, assetId, title: "", about: "", mimeType, sha256 });
    }
    sources.push({
      id: `page-${page.page}`,
      title: `Page ${page.page}`,
      text: page.text,
      ...(media.length ? { media } : {}),
    });
  }
  // The DocumentIR as `registerLesson` stores it, with no link fetched: each picture drawn
  // on a page is an image, and a linked file stays unresolved, as in `sources` above.
  const ir = resolveMedia(extracted.ir, new Map(), []);
  const lesson: LessonRow = {
    tenant_id: UPLOAD_TENANT_ID,
    lesson_id: uploadedLessonId(extracted.sha256),
    version: extracted.sha256,
    title: extracted.title.trim() || fileNameTitle(pdfPath),
    locale: LIMITS.enums.locale[0],
    source_url: null,
    status: LIMITS.enums.lessonStatus[0],
    sources,
    blueprint: null,
    error: null,
    lease_owner: null,
    attempt_count: 0,
    extractor_version: LIMITS.lesson.extractorVersion,
  };
  const compileStarted = performance.now();
  const launch = lessonLaunch(lesson, {
    studentId: `bench-${lesson.lesson_id}`,
    displayName: learnerName,
    durationSeconds: Math.round(minutes * LIMITS.session.secondsPerMinute),
  });
  const compileMs = performance.now() - compileStarted;

  process.stdout.write(
    JSON.stringify({
      lane: "upload",
      extraction: {
        placeholderTitle: extracted.title,
        subtitle: extracted.subtitle,
        pageCount: extracted.pageCount,
        pagesWithText: extracted.pages.length,
        chars: extracted.chars,
        truncated: extracted.truncated,
        sha256: extracted.sha256,
        pages: extracted.pages,
      },
      timingsMs: { extract: extractMs, compile: compileMs },
      launch,
      sources,
      ir,
      assets,
    }),
  );
}

/** A PDF with no heading of its own is named after the file, as the upload route names it. */
function fileNameTitle(pdfPath: string): string {
  const name = pdfPath.split(/[\/]/).pop() ?? pdfPath;
  return name.replace(/\.pdf$/i, "").replace(/[_-]+/g, " ").trim() || "Uploaded lesson plan";
}

main().catch((error: unknown) => {
  process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n`);
  process.exit(1);
});
