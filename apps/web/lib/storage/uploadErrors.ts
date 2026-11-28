/**
 * The upload endpoint's refusal vocabulary (W2-T10).
 *
 * Shaped to W2-T04's typed error contract rather than inventing one: BP2a
 * section 8 defines `{ error, code, reason }` with 401 / 403 / 409 / 413 / 429 /
 * 503, and T04 (same week, a different lane) lands it in
 * `packages/contracts`. When it does, these constants move there and this module
 * re-exports them — the reason STRINGS are the part the client and the eval
 * fixtures depend on, so they are chosen now and not renamed later.
 *
 * ONE STATUS T04 DOES NOT LIST: 415. Neither a wrong file type nor an
 * unreadable PDF is any of T04's six, and answering 400 for all three would
 * make "your file is a GIF", "your PDF has too many pages" and "your PDF is
 * password-protected" indistinguishable to the upload button that has to explain
 * them. 415 Unsupported Media Type is the accurate status; the `reason` is what
 * the UI switches on. Flagged for the T04 join agent.
 *
 * WHAT A REASON MAY NOT CONTAIN: anything the caller sent back verbatim. These
 * are fixed strings. An upload error that echoes a filename is a reflected-XSS
 * surface in whatever renders it, and it tells a prober what the server parsed.
 */
import { NextResponse } from "next/server";

/**
 * Machine-readable refusal reasons. Fixed strings — a client switches on these.
 *
 * They are NOT in `packages/contracts/limits.json`: limits.json owns numbers,
 * enum lists that both runtimes validate against, and path templates. These are
 * an HTTP surface belonging to the error contract T04 owns.
 */
export const UPLOAD_REASONS = {
  /** No bearer token, or the token did not verify. */
  unauthorized: "upload_unauthorized",
  /** The token verified but does not authorise this session. */
  forbidden: "upload_forbidden",
  /** The route segment or a claim is not a usable storage-key token. */
  invalidTarget: "upload_invalid_target",
  /** No request body at all. */
  empty: "upload_empty_body",
  /** Over `LIMITS.upload.maxBytes`. Step 1. */
  tooLarge: "upload_too_large",
  /** Sniffed type is not in `LIMITS.upload.allowedMimeTypes`. Step 2. */
  mimeNotAllowed: "upload_mime_not_allowed",
  /** Over `LIMITS.upload.maxPdfPages`. Step 3. */
  pdfTooManyPages: "pdf_too_many_pages",
  /** No page-count signal could be read. Step 3, fail closed. */
  pdfPageCountIndeterminate: "pdf_page_count_indeterminate",
  /** The PDF carries an `/Encrypt` entry. Step 4. */
  pdfEncrypted: "pdf_encrypted",
  /** The bytes validated but storage refused them. Step 5. */
  storageUnavailable: "upload_storage_unavailable",
} as const;

export type UploadReason = (typeof UPLOAD_REASONS)[keyof typeof UPLOAD_REASONS];

/** Human-facing message per reason. Fixed text; never interpolates caller input. */
const MESSAGES: Record<UploadReason, string> = {
  [UPLOAD_REASONS.unauthorized]: "upload requires a valid platform token",
  [UPLOAD_REASONS.forbidden]: "this token does not authorise uploads to this session",
  [UPLOAD_REASONS.invalidTarget]: "session or tenant identifier is not usable",
  [UPLOAD_REASONS.empty]: "request has no body",
  [UPLOAD_REASONS.tooLarge]: "file is larger than the upload size limit",
  [UPLOAD_REASONS.mimeNotAllowed]: "file type is not accepted",
  [UPLOAD_REASONS.pdfTooManyPages]: "PDF has more pages than the limit allows",
  [UPLOAD_REASONS.pdfPageCountIndeterminate]:
    "PDF page count could not be read; re-save or print this PDF and try again",
  [UPLOAD_REASONS.pdfEncrypted]: "password-protected PDFs cannot be accepted",
  [UPLOAD_REASONS.storageUnavailable]: "upload storage is unavailable",
};

/** HTTP status per reason. See the 415 note in the module docstring. */
const STATUSES: Record<UploadReason, number> = {
  [UPLOAD_REASONS.unauthorized]: 401,
  [UPLOAD_REASONS.forbidden]: 403,
  [UPLOAD_REASONS.invalidTarget]: 403,
  [UPLOAD_REASONS.empty]: 400,
  [UPLOAD_REASONS.tooLarge]: 413,
  [UPLOAD_REASONS.mimeNotAllowed]: 415,
  [UPLOAD_REASONS.pdfTooManyPages]: 422,
  [UPLOAD_REASONS.pdfPageCountIndeterminate]: 422,
  [UPLOAD_REASONS.pdfEncrypted]: 422,
  [UPLOAD_REASONS.storageUnavailable]: 503,
};

/** Build the refusal. `code` mirrors `reason` until T04's contract supersedes both. */
export function uploadError(reason: UploadReason): NextResponse {
  return NextResponse.json(
    { error: MESSAGES[reason], code: reason, reason },
    { status: STATUSES[reason] },
  );
}

/** The status this reason answers with. Exported so a test can assert it directly. */
export function statusForReason(reason: UploadReason): number {
  return STATUSES[reason];
}
