/**
 * The notes of one session, assembled on the server: the pinned lesson's blueprint, the
 * session's checkpoint and its record become a `NotesDocument`, the lesson's pictures
 * are read from storage, and the sheet is rendered. Shared by the learner's route and
 * the administrator's; neither builds anything in a browser.
 */
import { readCheckpointSnapshot } from "@/lib/db/checkpoints";
import { readSessionHandoff } from "@/lib/db/sessionContext";
import { readSessionForNotes } from "@/lib/db/sessions";
import { learnerWords } from "@/lib/db/turns";
import { ServiceError } from "@/lib/lessons/http";
import { lessonAssetStorageKey, sessionLesson } from "@/lib/lessons/repository";
import { getStorage } from "@/lib/storage/storage";

import { buildNotesDocument, type NotesDocument } from "./notesModel";
import { renderNotesPdf, type NotesImage, type NotesImages } from "./renderNotes";

export interface NotesRequest {
  readonly sessionId: string;
  readonly tenantId: string;
  /** The learner's own id when the learner asks; an administrator passes none. */
  readonly studentId?: string;
  readonly now?: Date;
}

export interface NotesPdf {
  readonly bytes: Uint8Array;
  readonly filename: string;
  readonly document: NotesDocument;
}

/** Test seam: the storage read and the renderer, so a route test needs no object store. */
export interface NotesDeps {
  readonly loadImage?: (key: string) => Promise<NotesImage | null>;
  readonly render?: (document: NotesDocument, images: NotesImages) => Promise<Uint8Array>;
}

function engineOf(checkpoint: unknown): unknown | null {
  if (!checkpoint || typeof checkpoint !== "object") return null;
  const lesson = (checkpoint as { lesson?: unknown }).lesson;
  if (!lesson || typeof lesson !== "object") return null;
  return (lesson as { engine?: unknown }).engine ?? null;
}

function firstName(handoff: Awaited<ReturnType<typeof readSessionHandoff>>): string | null {
  const name = handoff?.launch.student.displayName?.trim() ?? "";
  return name ? name.split(/\s+/)[0] : null;
}

export function notesFilename(title: string): string {
  const slug = title.replace(/[^a-z0-9]+/gi, "-").replace(/^-|-$/g, "").toLowerCase();
  return `${slug || "lesson"}-notes.pdf`;
}

async function defaultLoadImage(key: string): Promise<NotesImage | null> {
  const object = await getStorage().get(key);
  return object ? { bytes: object.bytes, contentType: object.contentType } : null;
}

/**
 * The session's notes as a PDF. `session_not_found` when the session is not this
 * learner's or does not exist; `notes_not_available` when the session is pinned to no
 * prepared lesson, which is only a session that never reached a lesson.
 */
export async function notesPdfForSession(request: NotesRequest, deps: NotesDeps = {}): Promise<NotesPdf> {
  const session = await readSessionForNotes(request.sessionId, request.tenantId);
  if (!session || (request.studentId !== undefined && session.userId !== request.studentId)) {
    throw new ServiceError("session_not_found", 404);
  }
  const lesson = await sessionLesson(request.sessionId, request.tenantId);
  if (!lesson || !lesson.blueprint) throw new ServiceError("notes_not_available", 404);
  const [checkpoint, handoff, learnerTurns] = await Promise.all([
    readCheckpointSnapshot(request.sessionId, request.tenantId),
    readSessionHandoff(request.sessionId, request.tenantId),
    // The learner's whole answers, for quoting; without them an answer is quoted only to
    // its last whole sentence, and the sheet still comes.
    learnerWords(request.sessionId, request.tenantId).catch(() => [] as string[]),
  ]);
  const document = buildNotesDocument({
    blueprint: lesson.blueprint,
    engine: engineOf(checkpoint),
    learnerName: firstName(handoff),
    date: request.now ?? session.endedAt ?? session.startedAt,
    learnerTurns,
  });
  const wanted = new Set<string>();
  for (const section of document.sections) {
    for (const block of section.blocks) if (block.kind === "image") wanted.add(block.assetId);
  }
  const loadImage = deps.loadImage ?? defaultLoadImage;
  const images = new Map<string, NotesImage>();
  await Promise.all(
    [...wanted].map(async (assetId) => {
      try {
        const image = await loadImage(lessonAssetStorageKey(request.tenantId, lesson.version, assetId));
        if (image) images.set(assetId, image);
      } catch {
        // A picture that cannot be read leaves its caption on the sheet; the sheet still comes.
      }
    }),
  );
  const bytes = await (deps.render ?? renderNotesPdf)(document, images);
  return { bytes, filename: notesFilename(document.title), document };
}

/** The HTTP response for a rendered sheet: a PDF download, never cached. */
export function pdfResponse(pdf: NotesPdf): Response {
  const body = new Uint8Array(new ArrayBuffer(pdf.bytes.byteLength));
  body.set(pdf.bytes);
  return new Response(body, {
    status: 200,
    headers: {
      "Content-Type": "application/pdf",
      "Content-Disposition": `attachment; filename="${pdf.filename}"`,
      "Cache-Control": "no-store",
    },
  });
}
