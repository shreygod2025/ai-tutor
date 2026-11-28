/**
 * The demo lessons: ready-made PDFs the home page offers beside an upload.
 *
 * The catalogue is `LIMITS.paths.demoCatalogue`, a JSON list of `{ id, title, subject,
 * level, minutes, summary, file }` read from disk where the web app runs, relative to the
 * repository root (`repoRoot`: `next dev` and `next start` run from `apps/web`, the image
 * holds the whole repository). Each `file` is a PDF in the catalogue's own folder. A demo
 * lesson is taught as an upload of its PDF is: the bench lane registers its bytes, so a PDF
 * prepared once on the server starts at once for everyone after.
 *
 * WHAT A REQUEST CAN NAME. Only an id, checked against its shape and then looked up in the
 * catalogue; the file read is the catalogue's own, a bare file name inside its folder. A
 * request never names a path. An entry that is not well formed, repeats an id, or names a
 * PDF that is not there is left out, with a warning, so one bad line never takes the home
 * page down.
 */
import { promises as fs } from "node:fs";
import path from "node:path";

import { z } from "zod";
import { LIMITS } from "@tutor/contracts";

import { repoPath } from "@/lib/repoRoot";

/** A catalogue id: lower-case words joined by single dashes, `newtons-second-law`. */
export const DemoLessonIdSchema = z
  .string()
  .min(1)
  .max(LIMITS.lesson.prepare.maxTopicIdChars)
  .regex(/^[a-z0-9]+(?:-[a-z0-9]+)*$/);

/** A PDF's bare file name in the catalogue's folder: no separator, no leading dot. */
const PdfFileNameSchema = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._-]*\.pdf$/i);

const line = z.string().trim().min(1).max(LIMITS.session.guide.maxTitleChars);

const DemoLessonSchema = z.object({
  id: DemoLessonIdSchema,
  title: line,
  subject: line,
  level: line,
  minutes: z.number().int().positive().max(LIMITS.session.safetyStopMinutes),
  summary: z.string().trim().min(1).max(LIMITS.session.guide.maxTextChars),
  file: PdfFileNameSchema,
});

export type DemoLesson = z.infer<typeof DemoLessonSchema>;

/** What the home page is given: never the file. */
export type DemoLessonSummary = Omit<DemoLesson, "file">;

export interface DemoCatalogueOptions {
  /** The catalogue file; `LIMITS.paths.demoCatalogue` under the repository root by default. */
  cataloguePath?: string;
}

function cataloguePathOf(options: DemoCatalogueOptions): string {
  return options.cataloguePath ?? repoPath(LIMITS.paths.demoCatalogue);
}

/** Where an entry's PDF is: inside the catalogue's folder, or nowhere. */
function pdfPathOf(lesson: Pick<DemoLesson, "file">, options: DemoCatalogueOptions): string | null {
  if (!PdfFileNameSchema.safeParse(lesson.file).success) return null;
  const folder = path.dirname(path.resolve(cataloguePathOf(options)));
  const file = path.resolve(folder, lesson.file);
  return path.dirname(file) === folder ? file : null;
}

async function exists(file: string): Promise<boolean> {
  try {
    return (await fs.stat(file)).isFile();
  } catch {
    return false;
  }
}

/** Every well-formed entry whose PDF is there, in the catalogue's order. Empty when there is no catalogue. */
export async function readDemoCatalogue(options: DemoCatalogueOptions = {}): Promise<DemoLesson[]> {
  let raw: unknown;
  try {
    raw = JSON.parse(await fs.readFile(cataloguePathOf(options), "utf8"));
  } catch (error) {
    if ((error as { code?: string })?.code !== "ENOENT") {
      console.warn(
        `[demo-lessons] the catalogue could not be read: ${(error as Error)?.name ?? "error"}`,
      );
    }
    return [];
  }
  if (!Array.isArray(raw)) {
    console.warn("[demo-lessons] the catalogue is not a list");
    return [];
  }
  const lessons: DemoLesson[] = [];
  for (const [index, entry] of raw.entries()) {
    const parsed = DemoLessonSchema.safeParse(entry);
    if (!parsed.success) {
      console.warn(
        `[demo-lessons] entry ${index} left out: ${parsed.error.issues[0]?.path.join(".") || "shape"}`,
      );
      continue;
    }
    if (lessons.some((lesson) => lesson.id === parsed.data.id)) {
      console.warn(
        `[demo-lessons] entry ${index} left out: id ${parsed.data.id} is listed already`,
      );
      continue;
    }
    const file = pdfPathOf(parsed.data, options);
    if (!file || !(await exists(file))) {
      console.warn(
        `[demo-lessons] ${parsed.data.id} left out: its PDF is not in the catalogue's folder`,
      );
      continue;
    }
    lessons.push(parsed.data);
  }
  return lessons;
}

/** A lesson as the home page shows it: everything but its file. */
export function summaryOf({
  id,
  title,
  subject,
  level,
  minutes,
  summary,
}: DemoLesson): DemoLessonSummary {
  return { id, title, subject, level, minutes, summary };
}

/** The catalogue's lesson of this id; null for anything else, whatever it is. */
export async function findDemoLesson(
  id: unknown,
  options: DemoCatalogueOptions = {},
): Promise<DemoLesson | null> {
  const parsed = DemoLessonIdSchema.safeParse(id);
  if (!parsed.success) return null;
  return (await readDemoCatalogue(options)).find((lesson) => lesson.id === parsed.data) ?? null;
}

/** The demo lesson's PDF. Throws when it cannot be read or is over the upload budget. */
export async function readDemoLessonPdf(
  lesson: DemoLesson,
  options: DemoCatalogueOptions = {},
): Promise<Uint8Array> {
  const file = pdfPathOf(lesson, options);
  if (!file) throw new Error("the demo lesson's file is not in the catalogue's folder");
  const bytes = new Uint8Array(await fs.readFile(file));
  if (bytes.byteLength === 0 || bytes.byteLength > LIMITS.upload.maxBytes) {
    throw new Error("the demo lesson's PDF is empty or over the upload budget");
  }
  return bytes;
}
