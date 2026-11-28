/**
 * W2-T14 acceptance — `UploadButton` and `SessionProvider`.
 *
 * BP9 §11 gives `UploadButton` three jobs: picker, progress, error display. All
 * three are asserted here, and every rejection W2-T10's route is specified to
 * return has a case, keeping browser behavior stable across server failures.
 *
 * `environment: "node"` means React effects never run, so the component is checked
 * through `renderToStaticMarkup` for the picker and its markup contract, and the
 * upload path is driven directly through `uploadSessionAsset` with a fake
 * transport. That split is deliberate: the request logic is where the failure
 * modes live, and it is pure enough to test without a DOM or a network.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { LIMITS } from "@tutor/contracts";

import {
  BOOT_FAILURE_MESSAGE,
  readSessionBootPayload,
  sessionAssetsPath,
  sessionBootStorageKey,
} from "@/components/tutor/SessionProvider";
import {
  UPLOAD_ACCEPT,
  UploadButton,
  UploadRejected,
  formatUploadCap,
  preflightUpload,
  uploadRejectionMessage,
  uploadSessionAsset,
  type UploadTransport,
} from "@/components/tutor/UploadButton";

const SESSION_ID = "11111111-1111-4111-8111-111111111111";
const ASSETS_PATH = sessionAssetsPath(SESSION_ID);

/**
 * A scripted `XMLHttpRequest`. `send` runs the response synchronously, after
 * emitting the progress events the test asked for.
 */
function fakeTransport(script: {
  status: number;
  responseText: string;
  progress?: readonly number[];
  fail?: "error" | "abort";
}): UploadTransport & { opened: { method: string; url: string } | null; sentFile: File | null } {
  const transport = {
    opened: null as { method: string; url: string } | null,
    sentFile: null as File | null,
    status: script.status,
    responseText: script.responseText,
    upload: { onprogress: null as UploadTransport["upload"]["onprogress"] },
    onload: null as (() => void) | null,
    onerror: null as (() => void) | null,
    onabort: null as (() => void) | null,
    open(method: string, url: string) {
      this.opened = { method, url };
    },
    setRequestHeader() {},
    send(body: File) {
      this.sentFile = body;
      for (const fraction of script.progress ?? []) {
        this.upload.onprogress?.({ loaded: fraction * 100, total: 100, lengthComputable: true });
      }
      if (script.fail === "error") {
        this.onerror?.();
        return;
      }
      if (script.fail === "abort") {
        this.onabort?.();
        return;
      }
      this.onload?.();
    },
    abort() {
      this.onabort?.();
    },
  };
  return transport;
}

function file(name = "workbook.jpg", type = "image/jpeg", size = 1024): File {
  // Node 22 has File; the size is what the pre-flight reads, so pad the content.
  return new File([new Uint8Array(size)], name, { type });
}

describe("W2-T14: the picker", () => {
  it("offers exactly the MIME types limits.json allows, and nothing else", () => {
    expect(UPLOAD_ACCEPT).toBe(LIMITS.upload.allowedMimeTypes.join(","));
    const markup = renderToStaticMarkup(<UploadButton assetsPath={ASSETS_PATH} />);
    expect(markup).toContain(`accept="${LIMITS.upload.allowedMimeTypes.join(",")}"`);
    expect(markup).toContain('type="file"');
  });

  it("states the cap from limits.json rather than a typed number", () => {
    const megabytes = LIMITS.upload.maxBytes / (1024 * 1024);
    expect(formatUploadCap()).toContain(String(megabytes));
    const markup = renderToStaticMarkup(<UploadButton assetsPath={ASSETS_PATH} />);
    expect(markup).toContain(formatUploadCap());
  });

  it("labels the control and keeps a live region for the outcome", () => {
    const markup = renderToStaticMarkup(<UploadButton assetsPath={ASSETS_PATH} />);
    expect(markup).toContain("Add a photo or PDF");
    expect(markup).toContain('aria-live="polite"');
    expect(markup).toContain('data-phase="idle"');
  });
});

describe("W2-T14: the pre-flight is a courtesy, and refuses the obvious cases", () => {
  it("refuses one byte over LIMITS.upload.maxBytes", () => {
    const over = preflightUpload({ size: LIMITS.upload.maxBytes + 1, type: "image/jpeg" });
    expect(over.ok).toBe(false);
    expect(preflightUpload({ size: LIMITS.upload.maxBytes, type: "image/jpeg" }).ok).toBe(true);
  });

  it("refuses a type outside the allow-list and an empty file", () => {
    expect(preflightUpload({ size: 10, type: "video/mp4" }).ok).toBe(false);
    expect(preflightUpload({ size: 0, type: "image/png" }).ok).toBe(false);
  });

  it("lets a file through when the browser could not guess its type", () => {
    // The server sniffs the bytes; refusing here would block a valid photo from a
    // phone picker that reports no type at all.
    expect(preflightUpload({ size: 10, type: "" }).ok).toBe(true);
  });
});

describe("W2-T14: the upload, and every rejection the endpoint can return", () => {
  it("posts bounded raw bytes to the session's own assets path", async () => {
    const transport = fakeTransport({ status: 201, responseText: '{"assetId":"asset_1"}' });
    const asset = await uploadSessionAsset({ assetsPath: ASSETS_PATH, file: file(), transport });
    expect(transport.opened).toEqual({ method: "POST", url: ASSETS_PATH });
    expect(transport.sentFile?.name).toBe("workbook.jpg");
    expect(asset.assetId).toBe("asset_1");
  });

  it("reports progress as a fraction", async () => {
    const seen: number[] = [];
    const transport = fakeTransport({
      status: 200,
      responseText: '{"assetId":"asset_2"}',
      progress: [0.25, 0.5, 1],
    });
    await uploadSessionAsset({
      assetsPath: ASSETS_PATH,
      file: file(),
      transport,
      onProgress: (fraction) => seen.push(fraction),
    });
    expect(seen).toEqual([0.25, 0.5, 1]);
  });

  it.each([
    [413, "larger than"],
    [415, "photo"],
    [422, String(LIMITS.upload.maxPdfPages)],
    [401, "no longer allowed"],
    [403, "no longer allowed"],
    [429, "Wait a moment"],
    [503, "unavailable"],
  ])("surfaces a %i as copy the student can act on", async (status, fragment) => {
    const transport = fakeTransport({ status, responseText: "{}" });
    await expect(
      uploadSessionAsset({ assetsPath: ASSETS_PATH, file: file(), transport }),
    ).rejects.toMatchObject({ status, message: expect.stringContaining(fragment) });
  });

  it("prefers the server's own message, which BP2a §8 says is UI-safe", async () => {
    const transport = fakeTransport({
      status: 422,
      responseText: '{"code":"pdf_encrypted","message":"That PDF is password protected."}',
    });
    await expect(
      uploadSessionAsset({ assetsPath: ASSETS_PATH, file: file(), transport }),
    ).rejects.toThrow("That PDF is password protected.");
  });

  it("treats a 2xx with no assetId as a failure, not a silent success", async () => {
    const transport = fakeTransport({ status: 200, responseText: '{"ok":true}' });
    await expect(
      uploadSessionAsset({ assetsPath: ASSETS_PATH, file: file(), transport }),
    ).rejects.toBeInstanceOf(UploadRejected);
  });

  it("survives a non-JSON error body", async () => {
    const transport = fakeTransport({ status: 413, responseText: "<html>413</html>" });
    await expect(
      uploadSessionAsset({ assetsPath: ASSETS_PATH, file: file(), transport }),
    ).rejects.toThrow(uploadRejectionMessage(413));
  });

  it("reports a transport failure rather than hanging", async () => {
    const transport = fakeTransport({ status: 0, responseText: "", fail: "error" });
    await expect(
      uploadSessionAsset({ assetsPath: ASSETS_PATH, file: file(), transport }),
    ).rejects.toThrow("connection");
  });

  it("never sends a bucket URL or a tenant id — the path carries the session", () => {
    expect(ASSETS_PATH).toBe(`/api/session/${SESSION_ID}/assets`);
    expect(ASSETS_PATH).not.toContain("://");
  });
});

describe("W2-T14: SessionProvider's boot payload read", () => {
  const boot = {
    sessionId: SESSION_ID,
    roomName: "tenant_t1__sess_s1",
    livekitUrl: "ws://localhost:7880",
    livekitToken: "token",
    identity: "student_1",
    expiresAt: 1893456000,
    syncEpochOriginUs: "1723370000000000",
    tenantId: "tenant-1",
    lessonPlanId: "plan-1",
    mode: "teach",
    characterProfileId: "tcy-lead-tutor",
    features: {
      bargeInMsTarget: LIMITS.session.bargeInMsTarget,
      canvasTopic: "tutor.canvas.v1",
      audioSyncTopic: "tutor.audio.sync.v1",
      characterTopic: "tutor.character.v1",
      controlTopic: "tutor.control.v1",
    },
  };

  function storage(entries: Record<string, string>) {
    return { getItem: (key: string) => entries[key] ?? null };
  }

  it("reads the payload the planner parked under the session's key", () => {
    const outcome = readSessionBootPayload(
      SESSION_ID,
      storage({ [sessionBootStorageKey(SESSION_ID)]: JSON.stringify(boot) }),
    );
    expect(outcome.ok).toBe(true);
    if (outcome.ok) {
      expect(outcome.boot.characterProfileId).toBe("tcy-lead-tutor");
    }
  });

  it("distinguishes missing, unreadable and off-contract", () => {
    expect(readSessionBootPayload(SESSION_ID, storage({}))).toEqual({
      ok: false,
      reason: "missing",
    });
    expect(readSessionBootPayload(SESSION_ID, null)).toEqual({ ok: false, reason: "missing" });
    expect(
      readSessionBootPayload(SESSION_ID, storage({ [sessionBootStorageKey(SESSION_ID)]: "{" })),
    ).toEqual({ ok: false, reason: "unreadable" });
    expect(
      readSessionBootPayload(
        SESSION_ID,
        storage({ [sessionBootStorageKey(SESSION_ID)]: '{"sessionId":"nope"}' }),
      ),
    ).toEqual({ ok: false, reason: "off_contract" });
  });

  it("has student-safe copy for each failure and no stack trace", () => {
    for (const message of Object.values(BOOT_FAILURE_MESSAGE)) {
      expect(message).toContain("home page");
      expect(message).not.toContain("Error");
    }
  });
});
