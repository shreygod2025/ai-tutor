"use client";

/**
 * W2-T14 — `UploadButton`, the third of BP9 §11's seven components.
 *
 * BP9 gives it three jobs and no others: "File picker, upload progress, error
 * display". It is the visible half of client acceptance check 7 ("Accepts an
 * uploaded file and uses it") — the invisible half is W2-T10's endpoint and
 * W2-T12's board `image` op.
 *
 * THE UPLOAD BOUNDARY IS ONE-WAY. `CLAUDE.md`'s "Never" list: photo, screenshot,
 * short PDF and text go IN. Handwritten-question OCR, student-ink interpretation
 * and maths extraction do not come out. This component picks a file and posts it.
 * It does not read it, draw it, or interpret it, and nothing here should ever be
 * extended to.
 *
 * THE CLIENT IS NOT THE VALIDATOR. The pre-flight below refuses an obviously
 * over-cap or wrong-typed file so a student on cellular does not spend eight
 * megabytes to be told no. It is a courtesy, not a control: `File.type` is a
 * browser guess derived from the extension and is attacker-supplied the moment
 * anyone posts directly. The server sniffs the actual bytes (`docs/operations/security.md`
 * step 2), and the server's answer is the one that counts — which is why every
 * rejection status below is handled even for a file the pre-flight let through.
 *
 * `XMLHttpRequest`, not `fetch`. `fetch` has no upload-progress event: a request
 * body stream is not observable, so "upload progress" is unimplementable with it.
 * BP9 asks for progress, so this uses the one API that reports it.
 *
 * NOT ONE VALUE IS TYPED HERE. The cap and the type list are `LIMITS.upload`.
 */
import React from "react";
import { LIMITS } from "@tutor/contracts";
import { Paperclip } from "lucide-react";
import { useCallback, useId, useRef, useState } from "react";

import { tutorLog } from "@/lib/ui/log";

/* -------------------------------------------------------------------------- */
/* What the endpoint answers with                                              */
/* -------------------------------------------------------------------------- */

/**
 * The success shape this component codes against.
 *
 * `assetId` is the only field it needs, and it is the only field BP2a §5 promises:
 * "DataChannel `STROKE_BATCH` may include an `image` op referencing `assetId`". No
 * URL is expected and none would be used — a public bucket URL in the browser is
 * exactly what `docs/operations/security.md` step 6 forbids.
 */
export interface UploadedAsset {
  readonly assetId: string;
  readonly mimeType?: string;
  readonly bytes?: number;
}

/** BP2a §8's error body: `{ code, message, sessionId? }`. `message` is UI-safe. */
interface UploadErrorBody {
  readonly code?: string;
  readonly message?: string;
}

/* -------------------------------------------------------------------------- */
/* Pre-flight and copy                                                         */
/* -------------------------------------------------------------------------- */

const BYTES_PER_MEGABYTE = 1024 * 1024;

/** `8 MB` from `LIMITS.upload.maxBytes`, never spelled. */
export function formatUploadCap(): string {
  const megabytes = LIMITS.upload.maxBytes / BYTES_PER_MEGABYTE;
  return `${Number.isInteger(megabytes) ? megabytes : megabytes.toFixed(1)} MB`;
}

/** The `accept` attribute, straight off `LIMITS.upload.allowedMimeTypes`. */
export const UPLOAD_ACCEPT = LIMITS.upload.allowedMimeTypes.join(",");

export type PreflightOutcome = { readonly ok: true } | { readonly ok: false; readonly message: string };

/** The file the picker returned, in the only two properties this needs. */
export interface PickedFile {
  readonly size: number;
  readonly type: string;
}

/**
 * The courtesy check, in the server's own order (`docs/operations/security.md`): size first,
 * then type. Size first because it is the one that costs the student data.
 */
export function preflightUpload(file: PickedFile): PreflightOutcome {
  if (file.size > LIMITS.upload.maxBytes) {
    return { ok: false, message: `That file is larger than ${formatUploadCap()}. Try a smaller one.` };
  }
  if (file.size === 0) {
    return { ok: false, message: "That file is empty." };
  }
  // An empty `type` means the browser could not guess. Let it through and let the
  // server sniff the bytes — refusing here would block a valid file on a phone
  // whose picker reports nothing.
  const allowed: readonly string[] = LIMITS.upload.allowedMimeTypes;
  if (file.type !== "" && !allowed.includes(file.type)) {
    return { ok: false, message: "Send a photo, a screenshot, a short PDF, or a text file." };
  }
  return { ok: true };
}

/**
 * The server's rejections, as copy a fifteen-year-old can act on.
 *
 * Every status BP2a §8 lists for this route is here, plus the two the upload
 * pipeline adds (`415` wrong type, `422` too many pages or encrypted). A status
 * that is not in the table still produces a message — silence on an unmapped code
 * is how an upload appears to hang.
 *
 * The server's own `message` wins when it sent one: BP2a §8 states it is safe for
 * UI, and it can say which of `422`'s two causes actually applied.
 */
export function uploadRejectionMessage(status: number, serverMessage?: string): string {
  if (serverMessage !== undefined && serverMessage.trim() !== "") {
    return serverMessage.trim();
  }
  switch (status) {
    case 401:
    case 403:
      return "This session is no longer allowed to upload. Start the lesson again.";
    case 413:
      return `That file is larger than ${formatUploadCap()}. Try a smaller one.`;
    case 415:
      return "Send a photo, a screenshot, a short PDF, or a text file.";
    case 422:
      return `That PDF has more than ${LIMITS.upload.maxPdfPages} pages, or it is password protected.`;
    case 429:
      return "Too many uploads just now. Wait a moment and try again.";
    case 503:
      return "Uploads are unavailable right now. Your lesson carries on.";
    default:
      return "That upload did not go through. Try again.";
  }
}

/* -------------------------------------------------------------------------- */
/* The request                                                                 */
/* -------------------------------------------------------------------------- */

export class UploadRejected extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "UploadRejected";
  }
}

/** The subset of `XMLHttpRequest` this uses. Injectable, so tests need no network. */
export interface UploadTransport {
  open(method: string, url: string): void;
  setRequestHeader?(name: string, value: string): void;
  send(body: File): void;
  abort(): void;
  status: number;
  responseText: string;
  upload: { onprogress: ((event: { loaded: number; total: number; lengthComputable: boolean }) => void) | null };
  onload: (() => void) | null;
  onerror: (() => void) | null;
  onabort: (() => void) | null;
}

const HTTP_OK_MIN = 200;
const HTTP_OK_MAX = HTTP_OK_MIN + 100;

export interface UploadRequest {
  readonly assetsPath: string;
  readonly file: File;
  readonly onProgress?: (fraction: number) => void;
  readonly transport?: UploadTransport;
}

/**
 * One bounded raw-byte POST, with progress.
 *
 * The route sniffs the bytes and does not trust this Content-Type. Sending the File
 * directly lets the server enforce its streaming cap before buffering the body.
 */
export function uploadSessionAsset(request: UploadRequest): Promise<UploadedAsset> {
  const xhr = request.transport ?? (new XMLHttpRequest() as unknown as UploadTransport);
  return new Promise<UploadedAsset>((resolve, reject) => {
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) {
        request.onProgress?.(event.loaded / event.total);
      }
    };
    xhr.onerror = () => reject(new UploadRejected(0, "Upload failed. Check your connection."));
    xhr.onabort = () => reject(new UploadRejected(0, "Upload cancelled."));
    xhr.onload = () => {
      let parsed: unknown = null;
      try {
        parsed = JSON.parse(xhr.responseText);
      } catch {
        parsed = null;
      }
      if (xhr.status < HTTP_OK_MIN || xhr.status >= HTTP_OK_MAX) {
        const body = (parsed ?? {}) as UploadErrorBody;
        reject(new UploadRejected(xhr.status, uploadRejectionMessage(xhr.status, body.message)));
        return;
      }
      const asset = parsed as Partial<UploadedAsset> | null;
      if (asset === null || typeof asset.assetId !== "string" || asset.assetId === "") {
        // A 2xx with no assetId is a broken contract, not a successful upload: the
        // board has nothing to reference, so this must not read as success.
        reject(new UploadRejected(xhr.status, "The upload finished but returned no file id."));
        return;
      }
      resolve({ assetId: asset.assetId, mimeType: asset.mimeType, bytes: asset.bytes });
    };
    xhr.open("POST", request.assetsPath);
    xhr.setRequestHeader?.("Content-Type", request.file.type || "application/octet-stream");
    xhr.send(request.file);
  });
}

/* -------------------------------------------------------------------------- */
/* Component                                                                   */
/* -------------------------------------------------------------------------- */

export type UploadPhase = "idle" | "uploading" | "done" | "error";

export interface UploadButtonProps {
  /** `sessionAssetsPath(sessionId)` from `SessionProvider`. */
  readonly assetsPath: string;
  /** Handed the stored asset so the caller can tell the tutor about it. */
  readonly onUploaded?: (asset: UploadedAsset) => void;
  readonly disabled?: boolean;
  readonly className?: string;
  /** Injectable transport, for tests. */
  readonly transport?: UploadTransport;
}

const PERCENT = 100;

export function UploadButton({
  assetsPath,
  onUploaded,
  disabled = false,
  className,
  transport,
}: UploadButtonProps) {
  const inputId = useId();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [phase, setPhase] = useState<UploadPhase>("idle");
  const [progress, setProgress] = useState(0);
  const [message, setMessage] = useState<string | null>(null);
  const [fileName, setFileName] = useState<string | null>(null);

  const handleFile = useCallback(
    async (file: File) => {
      setFileName(file.name);
      const preflight = preflightUpload(file);
      if (!preflight.ok) {
        setPhase("error");
        setMessage(preflight.message);
        tutorLog.warn("upload.preflight_refused", { bytes: file.size, type: file.type });
        return;
      }
      setPhase("uploading");
      setProgress(0);
      setMessage(null);
      try {
        const asset = await uploadSessionAsset({
          assetsPath,
          file,
          transport,
          onProgress: setProgress,
        });
        setPhase("done");
        setProgress(1);
        setMessage("Sent to your tutor.");
        tutorLog.info("upload.stored", { assetId: asset.assetId });
        onUploaded?.(asset);
      } catch (reason: unknown) {
        const rejected = reason instanceof UploadRejected;
        setPhase("error");
        setMessage(rejected ? reason.message : uploadRejectionMessage(0));
        tutorLog.warn("upload.rejected", {
          status: rejected ? reason.status : 0,
          // The file NAME only. Never the bytes, and never the parsed content —
          // the upload boundary is one-way.
          file: file.name,
        });
      }
    },
    [assetsPath, onUploaded, transport],
  );

  const busy = phase === "uploading";

  return (
    <div className={`upload${className ? ` ${className}` : ""}`} data-phase={phase}>
      {/*
       * A real `<input type="file">`, visually hidden but focusable and labelled.
       * A `<button>` that calls `input.click()` loses the file picker on some
       * mobile browsers when the click is not the user's own gesture; a label tied
       * to the input keeps the gesture intact and keeps the control keyboard
       * reachable. `--tap` (44 px) is the target size BP9 §9 requires.
       */}
      <input
        ref={inputRef}
        id={inputId}
        className="upload__input"
        type="file"
        accept={UPLOAD_ACCEPT}
        disabled={disabled || busy}
        onChange={(event) => {
          const file = event.target.files?.[0];
          // Clear the input so picking the SAME file twice fires `change` again —
          // otherwise a retry after a server rejection silently does nothing.
          event.target.value = "";
          if (file !== undefined) {
            void handleFile(file);
          }
        }}
      />
      {/*
       * A paperclip in the chat panel's input row (`ChatComposer.attachSlot`).
       * The cap and the accepted kinds live in the title, so the row stays one
       * line and the information is still one hover (or long-press) away.
       */}
      <label
        className="upload__label"
        htmlFor={inputId}
        aria-disabled={disabled || busy}
        title={`Add a photo or PDF · up to ${formatUploadCap()} · photo, screenshot, short PDF or text`}
      >
        <Paperclip className="upload__glyph" size={21} strokeWidth={2.1} aria-hidden="true" />
        <span className="sr-only">{busy ? "Sending…" : "Add a photo or PDF"}</span>
      </label>

      {busy ? (
        <div
          className="upload__progress"
          role="progressbar"
          aria-label="Upload progress"
          aria-valuemin={0}
          aria-valuemax={PERCENT}
          aria-valuenow={Math.round(progress * PERCENT)}
        >
          <span
            className="upload__progress-bar"
            style={{ width: `${Math.round(progress * PERCENT)}%` }}
          />
        </div>
      ) : null}

      {/*
       * One live region for both outcomes. `assertive` on the error branch because
       * a refused upload needs the student to do something; `polite` on success
       * because the lesson is still talking.
       */}
      <p
        className="upload__status"
        role={phase === "error" ? "alert" : "status"}
        aria-live={phase === "error" ? "assertive" : "polite"}
      >
        {message ?? (fileName !== null && busy ? `Sending ${fileName}` : "")}
      </p>

    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W2-T14): the two routes this button needs                */
/* -------------------------------------------------------------------------- */
/*
 * NEITHER ROUTE EXISTS YET, and they are different routes owned by different tasks:
 *
 *   POST /api/session/{sessionId}/assets   W2-T10. Where this posts. It must
 *       answer `{ assetId }` on success and BP2a §8's `{ code, message }` on
 *       413 / 415 / 422 / 429 / 503, all of which are handled above.
 *   GET  /api/assets/{assetId}             W2-T12. Where the BOARD reads the image
 *       back — `assetUrl()` in `lib/canvas/NativeSvgAdapter.tsx` already hardcodes
 *       it, and `characterArtworkUrl()` in the store now uses it too. Until it
 *       exists, an `image` op renders a broken `<image>`.
 *
 * Both are server-side proxies by design. The browser never receives a bucket URL
 * for the raw object (`docs/operations/security.md` step 6, BP2a §5 step 4), and this
 * component must never be "optimised" into a presigned direct-to-storage PUT.
 *
 * Nothing renders this button yet either — `lib/ui/SessionShell.tsx` composes the
 * session tree and belongs to another lane. It plugs in as
 *     <UploadButton assetsPath={useSession().assetsPath} />
 * inside the teaching chrome, and W2-T12 is what turns the returned `assetId` into
 * ink on the board.
 */
