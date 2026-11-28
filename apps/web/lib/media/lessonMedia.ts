import { LIMITS, type MediaAsset, type StrokeCommand, type StudentActionKind } from "@tutor/contracts";

export type LessonMediaAction = Extract<StudentActionKind, "media_ready" | "media_play" | "media_pause" | "media_ended" | "media_error">;
export interface LessonMediaEvent { action: LessonMediaAction; assetId: string; stepId?: string }
export type MediaStatus = "loading" | "ready" | "playing" | "error";

export function lessonAssetUrl(assetId: string): string {
  return LIMITS.paths.asset.replace("{assetId}", encodeURIComponent(assetId));
}

/**
 * What loading a board picture needs from the browser; a test hands in fakes. `fetch` is the
 * picture's one network request (the session cookie rides it, same origin), `decode` decodes
 * the bitmap at an object URL.
 */
export interface LessonImageLoader {
  fetch(url: string): Promise<{ ok: boolean; status: number; blob(): Promise<Blob> }>;
  createObjectURL(blob: Blob): string;
  revokeObjectURL(url: string): void;
  decode(url: string): Promise<void>;
}

function browserLoader(): LessonImageLoader | null {
  if (typeof fetch !== "function" || typeof Image === "undefined" || typeof URL.createObjectURL !== "function") return null;
  return {
    fetch: (url) => fetch(url, { credentials: "same-origin" }),
    createObjectURL: (blob) => URL.createObjectURL(blob),
    revokeObjectURL: (url) => URL.revokeObjectURL(url),
    decode: async (url) => {
      const image = new Image();
      image.src = url;
      await image.decode();
    },
  };
}

/** Each picture's one fetch, by asset id: the object URL its decoded bytes are held at. */
const lessonImages = new Map<string, Promise<string>>();
/** The object URLs handed out, to revoke when the session goes away. */
const lessonImageUrls = new Map<string, { url: string; revoke: (url: string) => void }>();

/**
 * Fetch a lesson picture once, into a Blob, and decode it. Started when the picture's
 * STROKE_BATCH arrives, so the bytes are on the device by the time the board puts it up;
 * the board's `<image>` and this decode share the one object URL it resolves to, so the
 * asset route (private, no-store) is asked once per picture. A failed fetch or decode is
 * forgotten, so the board's Retry fetches again.
 */
export function prefetchLessonImage(assetId: string, loader: LessonImageLoader | null = browserLoader()): Promise<string> {
  const known = lessonImages.get(assetId);
  if (known !== undefined) return known;
  // No browser to fetch with (a server render): the board's markup names the route itself.
  if (loader === null) return Promise.resolve(lessonAssetUrl(assetId));
  const pending = (async () => {
    const response = await loader.fetch(lessonAssetUrl(assetId));
    if (!response.ok) throw new Error(`lesson image unavailable: ${response.status}`);
    const url = loader.createObjectURL(await response.blob());
    try {
      await loader.decode(url);
    } catch (error) {
      loader.revokeObjectURL(url);
      throw error;
    }
    lessonImageUrls.set(assetId, { url, revoke: loader.revokeObjectURL });
    return url;
  })();
  lessonImages.set(assetId, pending);
  pending.catch(() => {
    if (lessonImages.get(assetId) === pending) lessonImages.delete(assetId);
  });
  return pending;
}

/** The object URL a picture already has, when its fetch has finished; undefined until then. */
export function prefetchedLessonImage(assetId: string): string | undefined {
  return lessonImageUrls.get(assetId)?.url;
}

/** Start the fetch for every picture in a batch; a failure is reported when the picture mounts. */
export function prefetchLessonImages(commands: readonly StrokeCommand[], loader?: LessonImageLoader | null): void {
  for (const command of commands) {
    if (command.op === "image" && typeof command.assetId === "string") {
      prefetchLessonImage(command.assetId, loader).catch(() => {});
    }
  }
}

/** The session is over: every picture's object URL is revoked and forgotten. */
export function releaseLessonImages(): void {
  for (const { url, revoke } of lessonImageUrls.values()) revoke(url);
  lessonImageUrls.clear();
  lessonImages.clear();
}

/** Question media is required context. Mounting it is never proof it loaded. */
export function questionMediaReady(assets: readonly MediaAsset[], statuses: Readonly<Record<string, MediaStatus>>): boolean {
  return assets.every((asset) => statuses[asset.assetId] === "ready");
}

export async function acknowledgeDecodedImage(
  image: Pick<HTMLImageElement, "decode">,
  acknowledge: () => Promise<void>,
  isCurrent: () => boolean = () => true,
): Promise<void> {
  await image.decode();
  if (isCurrent()) await acknowledge();
}

/** Preserve wire ordering even when play/pause/error events arrive in one tick. */
export class MediaEventQueue {
  private tail: Promise<unknown> = Promise.resolve();
  private lastReady = new Set<string>();

  send(event: LessonMediaEvent, publish: (event: LessonMediaEvent) => Promise<boolean>): Promise<boolean> {
    const task = this.tail.then(async () => {
      if (event.action === "media_ready" && this.lastReady.has(event.assetId)) return true;
      const sent = await publish(event);
      if (sent && event.action === "media_ready") this.lastReady.add(event.assetId);
      if (event.action === "media_error") this.lastReady.delete(event.assetId);
      return sent;
    });
    this.tail = task.catch(() => undefined);
    return task;
  }
}
