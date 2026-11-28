/**
 * How the bench names an uploaded lesson.
 *
 * An upload has no publisher and no `lessonId` of its own, so it is named by its bytes
 * and registered under the bench tenant, which no TCY launch can read
 * (`LIMITS.lesson.bench`). It is taught as a lesson TCY published is.
 */
import { LIMITS } from "@tutor/contracts";

/** The category an upload is filed under: it has no TCY category. */
export const UPLOAD_CATEGORY = LIMITS.lesson.bench.category;

/** Its own tenant: bench lessons never share a boundary with TCY content. */
export const UPLOAD_TENANT_ID = LIMITS.lesson.bench.tenantId;

/** The lesson id of an uploaded PDF: the same bytes are always the same lesson. */
export function uploadedLessonId(sha256: string): string {
  return `upload-${sha256.slice(0, 16)}`;
}
