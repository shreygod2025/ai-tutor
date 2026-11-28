import { createHash } from "node:crypto";
import { NextResponse } from "next/server";
import { LIMITS } from "@tutor/contracts";
import { readSessionAccess } from "@/lib/auth/sessionAccess";
import { buildAssetKey, mintAssetId } from "@/lib/storage/assetKey";
import { estimatePdfPageCount, isEncryptedPdf } from "@/lib/storage/pdfInspect";
import { readCappedBody } from "@/lib/storage/readCappedBody";
import { isAllowedMimeType, sniffMimeType, SIGNATURE_WINDOW_BYTES } from "@/lib/storage/sniffMime";
import { getStorage } from "@/lib/storage/storage";
import { uploadError, UPLOAD_REASONS } from "@/lib/storage/uploadErrors";

export const runtime = "nodejs";

export async function POST(request: Request, context: { params: Promise<{ sessionId: string }> }) {
  const access = await readSessionAccess();
  if (!access) return uploadError(UPLOAD_REASONS.unauthorized);
  const { sessionId } = await context.params;
  if (sessionId !== access.sessionId) return uploadError(UPLOAD_REASONS.forbidden);

  const declared = Number(request.headers.get("content-length") ?? "");
  if (Number.isFinite(declared) && declared > LIMITS.upload.maxBytes) {
    return uploadError(UPLOAD_REASONS.tooLarge);
  }
  const body = await readCappedBody(request.body, {
    maxBytes: LIMITS.upload.maxBytes,
    prefixBytes: SIGNATURE_WINDOW_BYTES,
    acceptPrefix: (prefix) => isAllowedMimeType(sniffMimeType(prefix)),
  });
  if (!body.ok) {
    return uploadError(body.failure === "too_large" ? UPLOAD_REASONS.tooLarge : body.failure === "empty" ? UPLOAD_REASONS.empty : UPLOAD_REASONS.mimeNotAllowed);
  }
  const mimeType = sniffMimeType(body.bytes);
  if (!mimeType || !isAllowedMimeType(mimeType)) return uploadError(UPLOAD_REASONS.mimeNotAllowed);
  if (mimeType === "application/pdf") {
    if (isEncryptedPdf(body.bytes)) return uploadError(UPLOAD_REASONS.pdfEncrypted);
    const pages = estimatePdfPageCount(body.bytes);
    if (pages === null) return uploadError(UPLOAD_REASONS.pdfPageCountIndeterminate);
    if (pages > LIMITS.upload.maxPdfPages) return uploadError(UPLOAD_REASONS.pdfTooManyPages);
  }

  const assetId = mintAssetId();
  const key = buildAssetKey({ tenantId: access.tenantId, sessionId, assetId });
  try {
    await getStorage().put(key, body.bytes, mimeType);
  } catch (error) {
    console.error("[upload] storage write failed", error);
    return uploadError(UPLOAD_REASONS.storageUnavailable);
  }
  return NextResponse.json({
    assetId,
    mimeType,
    bytes: body.byteLength,
    sha256: createHash("sha256").update(body.bytes).digest("hex"),
  }, { status: 201 });
}
