import { describe, expect, it } from "vitest";
import { LIMITS } from "@tutor/contracts";
import { buildAssetKey, mintAssetId } from "@/lib/storage/assetKey";
import { estimatePdfPageCount, isEncryptedPdf } from "@/lib/storage/pdfInspect";
import { readCappedBody } from "@/lib/storage/readCappedBody";
import { isAllowedMimeType, sniffMimeType, SIGNATURE_WINDOW_BYTES } from "@/lib/storage/sniffMime";

function stream(bytes: Uint8Array): ReadableStream<Uint8Array> {
  return new ReadableStream({ start(controller) { controller.enqueue(bytes); controller.close(); } });
}

describe("W2-T10 upload validation order", () => {
  it("stops one byte over the shared cap", async () => {
    const bytes = new Uint8Array(LIMITS.upload.maxBytes + 1); bytes.set([0x89,0x50,0x4e,0x47,0x0d,0x0a,0x1a,0x0a]);
    const result = await readCappedBody(stream(bytes), { maxBytes: LIMITS.upload.maxBytes, prefixBytes: SIGNATURE_WINDOW_BYTES, acceptPrefix: () => true });
    expect(result).toMatchObject({ ok: false, failure: "too_large" });
  });

  it("sniffs bytes instead of trusting a header", () => {
    const png = Uint8Array.from([0x89,0x50,0x4e,0x47,0x0d,0x0a,0x1a,0x0a]);
    expect(sniffMimeType(png)).toBe("image/png");
    expect(isAllowedMimeType(sniffMimeType(png))).toBe(true);
    expect(sniffMimeType(new TextEncoder().encode("<svg onload=alert(1)>"))).toBe("text/plain");
  });

  it("rejects encrypted and over-page PDFs", () => {
    const encrypted = new TextEncoder().encode("%PDF-1.7\n1 0 obj << /Encrypt 2 0 R /Type /Pages /Count 1 >>");
    expect(isEncryptedPdf(encrypted)).toBe(true);
    const many = new TextEncoder().encode(`%PDF-1.7\n1 0 obj << /Type /Pages /Count ${LIMITS.upload.maxPdfPages + 1} >>`);
    expect(estimatePdfPageCount(many)).toBeGreaterThan(LIMITS.upload.maxPdfPages);
  });

  it("mints an opaque id and stores under the tenant/session template, never a URL", () => {
    const key = buildAssetKey({ tenantId: "tcy", sessionId: "11111111-1111-4111-8111-111111111111", assetId: mintAssetId() });
    expect(key).toContain("tenant:tcy/session:11111111-1111-4111-8111-111111111111/asset:");
    expect(key).not.toContain("://");
  });
});
