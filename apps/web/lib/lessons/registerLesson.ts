/**
 * Register a lesson PDF: read it, store the files it links, and queue it for preparing.
 *
 * The same bytes are the same lesson, so registering a PDF that is already known does
 * nothing and returns what is stored. Understanding the linked files and compiling the
 * blueprint need provider keys, which only the tutor worker holds; this module leaves
 * the lesson `preparing` for it.
 *
 * LINKS. An `https` link to an allowed host is fetched once. When it is a recording or
 * an image it is stored with the lesson and its place in the text stays marked. Any
 * other link is an ordinary hyperlink: its words go back into the text and nothing is
 * stored. A link to an allowed host that cannot be fetched fails the registration, so a
 * lesson never goes out silently missing a recording.
 *
 * PICTURES. An image drawn on a page is stored the same way, under the same size and count
 * budgets: a plain JPEG the document embeds as the JPEG it is, any other picture (a figure
 * rendered from vector drawing among them) as PNG. A picture over the byte budget is
 * stored smaller rather than dropped: as JPEG when it has no transparency, scaled down
 * until it fits. One that still does not fit, or comes past the count budget, is left out
 * and its marker removed: a lesson is still published without a picture, never without a
 * recording. It is never left out silently: its page records it with the reason
 * (`omitted`), and the prepare result lists it among the lesson's media warnings.
 *
 * DOCUMENTS. The PDF's own bytes are kept in the object store (`lessonPdfStorageKey`), so a
 * better reader can read them again without the publisher. Each reading is a `documents`
 * row with its DocumentIR and publication report, approved at once unless the tenant signs
 * off (`LIMITS.lesson.publication.signOffTenants`). A reading by a newer reader prepares the
 * version again while learners keep the plan they are taught (`rereadLesson`).
 *
 * DRY RUN. `validateLesson` reads the PDF and fetches what it links exactly as publishing
 * does, stores nothing, and returns the report the publisher would get.
 */
import { createHash } from "node:crypto";

import { LIMITS } from "@tutor/contracts";

import { serverEnv } from "@/lib/config";
import {
  extractPdfLesson,
  mediaMarker,
  type ExtractedLessonPdf,
  type LessonImage,
  type LessonLink,
} from "@/lib/lessonPlan/extractPdfLesson";
import { TITLE_SUBTITLE_SEPARATOR } from "@/lib/lessonPlan/titleSeparator";
import { lessonMediaMime } from "@/lib/media/mediaMime";
import { mintAssetId } from "@/lib/storage/assetKey";
import type { StoragePort } from "@/lib/storage/StoragePort";

import { resolveMedia } from "@/lib/lessonPlan/documentBlocks";
import type { DocumentIR, PublicationReport } from "@/lib/lessonPlan/documentIr";

import {
  findDocument,
  findLesson,
  insertLesson,
  lessonAssetStorageKey,
  lessonPdfStorageKey,
  rereadLesson,
  republishDocument,
  republishLesson,
  retryLesson,
  signsOff,
  upsertDocument,
  type DocumentRow,
  type DocumentState,
  type LessonMedia,
  type LessonOmission,
  type LessonPage,
  type LessonRow,
} from "./repository";
import { validateLessonSourceUrl, type ResolveHost } from "./sourceUrl";

const M = LIMITS.session.media;
const FAILED = LIMITS.enums.lessonStatus[2];
const [DRAFT, APPROVED] = LIMITS.enums.documentState;
const PDF_MIME = "application/pdf";

export class LessonRegistrationError extends Error {
  constructor(
    readonly code: "lesson_source_unavailable" | "lesson_media_unavailable" | "lesson_too_many_links",
    message: string,
  ) {
    super(message);
    this.name = "LessonRegistrationError";
  }
}

/** The object store could not take a file: an outage on our side, never the publisher's. */
export class LessonStorageError extends Error {
  readonly code = "storage_unavailable";
  constructor() {
    super("the lesson's recordings and pictures could not be stored: the object store is unreachable or its bucket does not exist");
  }
}

async function store(deps: RegisterLessonDeps, key: string, bytes: Uint8Array, mimeType: string): Promise<void> {
  try {
    await deps.storage.put(key, bytes, mimeType);
  } catch (error) {
    console.error("[lessons] storage put failed", { name: (error as { name?: string })?.name ?? "unknown" });
    throw new LessonStorageError();
  }
}

export interface RegisterLessonDeps {
  storage: StoragePort;
  fetchImpl?: typeof fetch;
  resolveHost?: ResolveHost;
}

/** Hosts a lesson PDF and its linked files may come from. */
export function lessonAllowedHosts(): string[] {
  const configured = (serverEnv.LESSON_ALLOWED_HOSTS ?? "")
    .split(",")
    .map((host) => host.trim().toLowerCase())
    .filter(Boolean);
  return [...new Set([...configured, ...LIMITS.session.htmlIngestion.allowedHosts])];
}

async function readBounded(response: Response, cap: number): Promise<Uint8Array> {
  if (!response.ok || !response.body) throw new Error("unavailable");
  if (Number(response.headers.get("content-length")) > cap) throw new Error("too_large");
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.length;
      if (total > cap) throw new Error("too_large");
      chunks.push(value);
    }
  } finally {
    await reader.cancel().catch(() => undefined);
  }
  if (!total) throw new Error("empty");
  return Buffer.concat(chunks, total);
}

async function fetchAllowed(raw: string, cap: number, deps: RegisterLessonDeps): Promise<Uint8Array> {
  const url = await validateLessonSourceUrl(raw, deps.resolveHost, lessonAllowedHosts());
  const response = await (deps.fetchImpl ?? fetch)(url, {
    redirect: "error",
    cache: "no-store",
    signal: AbortSignal.timeout(M.fetchTimeoutMs),
  });
  return readBounded(response, cap);
}

/** The lesson PDF's bytes from its URL, under the same host and size rules as its links. */
export async function fetchLessonPdf(pdfUrl: string, deps: RegisterLessonDeps): Promise<Uint8Array> {
  try {
    return await fetchAllowed(pdfUrl, LIMITS.upload.maxBytes, deps);
  } catch {
    throw new LessonRegistrationError(
      "lesson_source_unavailable",
      "the lesson PDF could not be fetched; check the link and that its host is allowed",
    );
  }
}

function allowedHost(raw: string): boolean {
  try {
    return lessonAllowedHosts().includes(new URL(raw).hostname);
  } catch {
    return false;
  }
}

interface ImportedLinks {
  media: Map<string, LessonMedia>;
  /** Links that are ordinary hyperlinks: their label goes back into the text. */
  plain: LessonLink[];
  /** Pictures that did not fit the budget, and why: their marker leaves the text. */
  dropped: LessonOmission[];
  keys: string[];
}

/** Whether every pixel is fully opaque: a picture with nothing to lose as JPEG. */
function opaque(image: LessonImage): boolean {
  if (image.channels !== 4) return true;
  const solid = 0xff;
  for (let alpha = 3; alpha < image.data.length; alpha += 4) if (image.data[alpha] !== solid) return false;
  return true;
}

/**
 * The bytes a picture is stored as, and their type. A JPEG the document embeds is kept as
 * it is; any other picture is PNG. One over `maxImageBytes` is made smaller instead of
 * left out: JPEG when it has no transparency, then scaled down until it fits or until its
 * shorter side would fall under `embeddedImageMinSide` (the caller then leaves it out).
 * The tutor lab's ingest stores its pictures with it, so the lab describes the bytes a
 * published lesson stores.
 */
export async function encodePicture(image: LessonImage): Promise<{ bytes: Uint8Array; mimeType: string }> {
  if (image.jpeg && image.jpeg.length <= M.maxImageBytes) return { bytes: image.jpeg, mimeType: "image/jpeg" };
  const sharp = (await import("sharp")).default;
  const { channels, data } = image;
  const pixels = Buffer.from(data.buffer, data.byteOffset, data.byteLength);
  const raw = { width: image.width, height: image.height, channels };
  const png = new Uint8Array(await sharp(pixels, { raw }).png().toBuffer());
  if (png.length <= M.maxImageBytes) return { bytes: png, mimeType: "image/png" };
  const asJpeg = opaque(image);
  const encode = async (width: number, height: number) => {
    let picture = sharp(pixels, { raw });
    if (width !== image.width || height !== image.height) picture = picture.resize({ width, height, fit: "fill" });
    if (!asJpeg) return new Uint8Array(await picture.png().toBuffer());
    return new Uint8Array(await picture.removeAlpha().jpeg().toBuffer());
  };
  let width = image.width;
  let height = image.height;
  let bytes = asJpeg ? await encode(width, height) : png;
  while (bytes.length > M.maxImageBytes) {
    // Bytes go with the pixel count, so each side shrinks by the square root of the excess.
    const shrink = Math.sqrt(M.maxImageBytes / bytes.length);
    width = Math.floor(width * shrink);
    height = Math.floor(height * shrink);
    if (Math.min(width, height) < M.embeddedImageMinSide) break;
    bytes = await encode(width, height);
  }
  return { bytes, mimeType: asJpeg ? "image/jpeg" : "image/png" };
}

/** A picture left out of the lesson: never silently, its id and the reason are kept. */
function leaveOut(imported: ImportedLinks, id: string, reason: string): void {
  imported.dropped.push({ id, reason });
  console.warn("[lessons] picture left out", { id, reason });
}

async function importMedia(
  links: LessonLink[],
  images: LessonImage[],
  tenantId: string,
  version: string,
  deps: RegisterLessonDeps,
  /** Fetch and check everything, store nothing: a publisher's dry run. */
  dryRun = false,
): Promise<ImportedLinks> {
  const keep = async (key: string, bytes: Uint8Array, mimeType: string) => {
    if (dryRun) return;
    imported.keys.push(key);
    await store(deps, key, bytes, mimeType);
  };
  if (links.length > M.maxAssets) {
    throw new LessonRegistrationError(
      "lesson_too_many_links",
      `a lesson may link at most ${M.maxAssets} files`,
    );
  }
  const imported: ImportedLinks = { media: new Map(), plain: [], dropped: [], keys: [] };
  const byUrl = new Map<string, LessonMedia>();
  let total = 0;
  let recordings = 0;
  let pictures = 0;
  try {
    for (const link of links) {
      if (!allowedHost(link.url)) {
        imported.plain.push(link);
        continue;
      }
      const known = byUrl.get(link.url);
      if (known) {
        imported.media.set(link.id, { ...known, id: link.id });
        continue;
      }
      let bytes: Uint8Array;
      try {
        bytes = await fetchAllowed(link.url, Math.min(M.maxAudioBytes, M.maxTotalBytes - total), deps);
      } catch {
        throw new LessonRegistrationError(
          "lesson_media_unavailable",
          `the file linked as "${link.label || link.id}" on page ${link.page} could not be fetched`,
        );
      }
      const mimeType = lessonMediaMime(bytes);
      const isImage = mimeType !== null && M.imageMimeTypes.includes(mimeType);
      const isAudio = mimeType !== null && M.audioMimeTypes.includes(mimeType);
      if (!mimeType || (!isImage && !isAudio) || (isImage && bytes.length > M.maxImageBytes)) {
        imported.plain.push(link);
        continue;
      }
      total += bytes.length;
      const assetId = mintAssetId();
      const key = lessonAssetStorageKey(tenantId, version, assetId);
      await keep(key, bytes, mimeType);
      const title =
        link.label || (isAudio ? `Recording ${(recordings += 1)}` : `Image ${(pictures += 1)}`);
      const media: LessonMedia = {
        id: link.id,
        kind: isAudio ? "audio" : "image",
        assetId,
        title,
        about: "",
        mimeType,
        sha256: createHash("sha256").update(bytes).digest("hex"),
      };
      byUrl.set(link.url, media);
      imported.media.set(link.id, media);
    }
    for (const image of images) {
      // Pictures take what the link budget leaves, in reading order.
      if (imported.media.size >= M.maxAssets) {
        leaveOut(imported, image.id, `over the lesson's ${M.maxAssets} files`);
        continue;
      }
      let encoded: { bytes: Uint8Array; mimeType: string } | null = null;
      try {
        encoded = await encodePicture(image);
      } catch {
        encoded = null;
      }
      if (encoded === null) {
        leaveOut(imported, image.id, "could not be encoded");
        continue;
      }
      const { bytes, mimeType } = encoded;
      if (bytes.length > M.maxImageBytes) {
        leaveOut(imported, image.id, `${bytes.length} bytes, over the ${M.maxImageBytes} a picture may have`);
        continue;
      }
      if (total + bytes.length > M.maxTotalBytes) {
        leaveOut(imported, image.id, `over the lesson's ${M.maxTotalBytes} bytes of files`);
        continue;
      }
      total += bytes.length;
      const assetId = mintAssetId();
      const key = lessonAssetStorageKey(tenantId, version, assetId);
      await keep(key, bytes, mimeType);
      imported.media.set(image.id, {
        id: image.id,
        kind: "image",
        assetId,
        title: `Image ${(pictures += 1)}`,
        about: "",
        mimeType,
        sha256: createHash("sha256").update(bytes).digest("hex"),
      });
    }
    return imported;
  } catch (error) {
    await Promise.allSettled(imported.keys.map((key) => deps.storage.delete(key)));
    throw error;
  }
}

export interface RegisterLessonInput {
  tenantId: string;
  /** TCY's topic id: the lesson's identity within the tenant. */
  lessonId: string;
  /** TCY's category, by primary key and name. */
  categoryId: string;
  categoryName: string;
  /** The publisher's title; the document's own heading is used when absent. */
  title?: string;
  locale?: (typeof LIMITS.enums.locale)[number];
  bytes: Uint8Array;
  sourceUrl?: string;
  /** These bytes, already read: a caller that needed the text too passes it on. */
  extracted?: ExtractedLessonPdf;
}

/** A registered lesson: its version's preparation and the document it was read into. */
export interface RegisteredLesson {
  lesson: LessonRow;
  /** Null only for a version read before documents were kept and not read since. */
  document: DocumentRow | null;
}

/** The reading's IR with what publication made of each link and picture. */
function documentOf(extracted: ExtractedLessonPdf, imported: ImportedLinks): DocumentIR {
  const resolved = new Map<string, "audio" | "image" | "plain">();
  for (const [id, media] of imported.media) resolved.set(id, media.kind === "audio" ? "audio" : "image");
  for (const link of imported.plain) resolved.set(link.id, "plain");
  return resolveMedia(extracted.ir, resolved, imported.dropped);
}

/**
 * The stored lesson for these bytes, registering it when it is new.
 *
 * Throws `LessonPdfError` for a PDF that cannot be read and `LessonRegistrationError`
 * for a linked file that cannot be fetched.
 */
export async function registerLesson(
  input: RegisterLessonInput,
  deps: RegisterLessonDeps,
): Promise<RegisteredLesson> {
  const extracted = input.extracted ?? (await extractPdfLesson(input.bytes));
  const version = extracted.sha256;
  const existing = await findLesson(input.tenantId, input.lessonId, version);
  if (existing && existing.extractor_version === LIMITS.lesson.extractorVersion) {
    if (existing.status !== FAILED) {
      await republishLesson(input.tenantId, input.lessonId, version);
      const document = await republishDocument(input.tenantId, input.lessonId, version);
      return { lesson: existing, document };
    }
    const lesson = (await retryLesson(input.tenantId, input.lessonId, version)) ?? existing;
    return { lesson, document: await findDocument(input.tenantId, input.lessonId, version, lesson.document_id) };
  }
  const read = await readIntoDocument(
    input.tenantId,
    input.lessonId,
    input.bytes,
    extracted,
    signsOff(input.tenantId) ? DRAFT : APPROVED,
    deps,
  );
  const title = lessonTitle(input, extracted);
  if (existing) {
    // The same bytes, read by a reader that has changed since: the pages are written
    // again and the version prepared again, while learners keep their current plan.
    const reread = await rereadLesson({
      tenantId: input.tenantId,
      lessonId: input.lessonId,
      version,
      title,
      sources: read.sources,
      documentId: read.document.id,
      published: true,
    });
    if (reread) return { lesson: reread, document: read.document };
    await Promise.allSettled(read.keys.map((key) => deps.storage.delete(key)));
    const lesson = (await findLesson(input.tenantId, input.lessonId, version)) ?? existing;
    return { lesson, document: await findDocument(input.tenantId, input.lessonId, version, lesson.document_id) };
  }
  const inserted = await insertLesson({
    tenantId: input.tenantId,
    lessonId: input.lessonId,
    version,
    title,
    categoryId: input.categoryId,
    categoryName: input.categoryName,
    locale: input.locale ?? LIMITS.enums.locale[0],
    sourceUrl: input.sourceUrl ?? null,
    sources: read.sources,
    documentId: read.document.id,
  });
  if (inserted) return { lesson: inserted, document: read.document };
  // Another request registered these bytes first: its copies are the lesson's.
  await Promise.allSettled(read.keys.map((key) => deps.storage.delete(key)));
  const winner = await findLesson(input.tenantId, input.lessonId, version);
  if (!winner) throw new Error("lesson persistence unavailable");
  return { lesson: winner, document: await findDocument(input.tenantId, input.lessonId, version, winner.document_id) };
}

/**
 * Keep the PDF's bytes, store what it links and pictures, and record the reading as a
 * document. The caller decides what the reading prepares.
 */
async function readIntoDocument(
  tenantId: string,
  topicId: string,
  bytes: Uint8Array,
  extracted: ExtractedLessonPdf,
  state: DocumentState,
  deps: RegisterLessonDeps,
): Promise<{ document: DocumentRow; sources: LessonPage[]; keys: string[] }> {
  const imported = await importMedia(extracted.links, extracted.images, tenantId, extracted.sha256, deps);
  const pdfKey = lessonPdfStorageKey(tenantId, extracted.sha256);
  try {
    // One copy per version: the same bytes are always the same key.
    await store(deps, pdfKey, bytes, PDF_MIME);
    const document = await upsertDocument({
      tenantId,
      topicId,
      version: extracted.sha256,
      pdfKey,
      ir: documentOf(extracted, imported),
      state,
    });
    return { document, sources: pagesOf(extracted, imported), keys: imported.keys };
  } catch (error) {
    await Promise.allSettled(imported.keys.map((key) => deps.storage.delete(key)));
    throw error;
  }
}

/**
 * Read a version's stored bytes again with the reader in force, keeping the document's
 * state, and prepare the version again from the new reading. Null when the bytes are not
 * kept or this reader has already read them.
 */
export async function rereadStoredLesson(
  lesson: LessonRow,
  document: DocumentRow,
  deps: RegisterLessonDeps,
): Promise<LessonRow | null> {
  if (!document.pdf_key) return null;
  const stored = await deps.storage.get(document.pdf_key);
  if (!stored) return null;
  const extracted = await extractPdfLesson(stored.bytes);
  const read = await readIntoDocument(lesson.tenant_id, lesson.lesson_id, stored.bytes, extracted, document.state, deps);
  const reread = await rereadLesson({
    tenantId: lesson.tenant_id,
    lessonId: lesson.lesson_id,
    version: lesson.version,
    title: null,
    sources: read.sources,
    documentId: read.document.id,
    published: false,
  });
  if (!reread) await Promise.allSettled(read.keys.map((key) => deps.storage.delete(key)));
  return reread;
}

/** What publishing these bytes would report, with nothing stored. */
export async function validateLesson(
  input: Pick<RegisterLessonInput, "tenantId" | "bytes">,
  deps: RegisterLessonDeps,
): Promise<{ version: string; state: DocumentState; report: PublicationReport }> {
  const extracted = await extractPdfLesson(input.bytes);
  const imported = await importMedia(extracted.links, extracted.images, input.tenantId, extracted.sha256, deps, true);
  return {
    version: extracted.sha256,
    state: signsOff(input.tenantId) ? DRAFT : APPROVED,
    report: documentOf(extracted, imported).report,
  };
}

/** The document's pages as the worker reads them, each marker resolved to its stored copy. */
function pagesOf(extracted: ExtractedLessonPdf, imported: ImportedLinks): LessonPage[] {
  return extracted.pages.map((page) => {
    let text = page.text;
    for (const link of imported.plain) {
      text = text.replace(mediaMarker(link.id), link.label);
    }
    const omitted = imported.dropped.filter((item) => text.includes(mediaMarker(item.id)));
    for (const { id } of omitted) {
      text = text.replace(` ${mediaMarker(id)}`, "").replace(mediaMarker(id), "");
    }
    const media = [...imported.media.values()].filter((item) => text.includes(mediaMarker(item.id)));
    return {
      id: `page-${page.page}`,
      title: `Page ${page.page}`,
      text,
      ...(media.length ? { media } : {}),
      ...(omitted.length ? { omitted } : {}),
    };
  });
}

function lessonTitle(input: RegisterLessonInput, extracted: ExtractedLessonPdf): string {
  const fromDocument = extracted.subtitle
    ? `${extracted.title}${TITLE_SUBTITLE_SEPARATOR}${extracted.subtitle}`
    : extracted.title;
  return (input.title?.trim() || fromDocument.trim() || input.lessonId).slice(
    0,
    LIMITS.session.guide.maxTextChars,
  );
}
