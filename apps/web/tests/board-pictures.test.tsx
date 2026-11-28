/**
 * A picture from the lesson is put up, not handwritten (TCY, 23 Oct 2026: "look at the graph
 * below" was said twelve seconds before the graph appeared). It never waits behind the pen
 * or holds it, it fades in over `canvas.imageFadeMs`, its bytes are fetched once, and its
 * `media_ready` goes out once it is on screen whatever the lesson cursor did meanwhile.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LIMITS } from "@tutor/contracts";

import { cameraFocus, writingFront } from "@/components/tutor/BoardViewport";
import type { NormalizedTutorCommand } from "@/lib/canvas/CanvasPort";
import { shapePhases } from "@/lib/canvas/boardHand";
import { inkArrived } from "@/lib/canvas/inkLedger";
import {
  NativeSvgCanvasApplier,
  NativeSvgStore,
  Shape,
  boardImageOnScreen,
  revealDurationMs,
  settleBoardImage,
  type BoardImageNode,
  type BoardImageReceipt,
  type FrameScheduler,
  type NativeShape,
} from "@/lib/canvas/NativeSvgAdapter";
import {
  lessonAssetUrl,
  prefetchLessonImage,
  prefetchLessonImages,
  prefetchedLessonImage,
  releaseLessonImages,
  type LessonImageLoader,
} from "@/lib/media/lessonMedia";
import { useTutorSessionStore } from "@/store/useTutorSessionStore";

const manual: FrameScheduler = { request: () => 1, cancel: () => {}, now: () => 0 };
const ASSET = "0123456789abcdef0123456789abcdef";
const picture = { op: "image", assetId: ASSET, x: 0, y: 210, w: 410, h: 270, alt: "Rainfall chart" };

function item(batchId: string, index: number, command: Record<string, unknown>): NormalizedTutorCommand {
  return { command: command as never, meta: { batchId, commandIndex: index, syncEpochUs: "1", audioSegmentId: "seg_1" } };
}
const line = (text: string, y: number) => ({ op: "text", text, x: 10, y });
/** Four rows of an instruction note: about twelve seconds of pen at the estimate. */
const INSTRUCTION = [
  "Look at the graph below. It shows the rainfall in four cities",
  "across the twelve months of one year, in millimetres. Note the",
  "title, the labels on both axes and the units before you say",
  "anything about the trend. You will have forty seconds to speak.",
];

function logged(spy: ReturnType<typeof vi.spyOn>, event: string): Record<string, unknown>[] {
  return spy.mock.calls
    .filter((call: unknown[]) => call[0] === "[tutor]" && call[1] === event)
    .map((call: unknown[]) => call[2] as Record<string, unknown>);
}

/** A loader that counts its network requests and hands out fake object URLs. */
function countingLoader(overrides: Partial<LessonImageLoader> = {}) {
  const fetches: string[] = [];
  const decoded: string[] = [];
  const revoked: string[] = [];
  let made = 0;
  const loader: LessonImageLoader = {
    fetch: async (url) => {
      fetches.push(url);
      return { ok: true, status: 200, blob: async () => new Blob(["png"]) };
    },
    createObjectURL: () => `blob:lesson/${(made += 1)}`,
    revokeObjectURL: (url) => { revoked.push(url); },
    decode: async (url) => { decoded.push(url); },
    ...overrides,
  };
  return { loader, fetches, decoded, revoked };
}

describe("a picture on the board", () => {
  let now = 0;
  beforeEach(() => {
    now = 0;
    vi.spyOn(Date, "now").mockImplementation(() => now);
  });
  afterEach(() => {
    vi.restoreAllMocks();
    releaseLessonImages();
  });

  it("starts the moment it arrives behind four lines of handwriting and leaves the pen queue as it was", () => {
    const info = vi.spyOn(console, "info").mockImplementation(() => {});
    const commands = (withPicture: boolean) => [
      ...INSTRUCTION.map((text, index) => line(text, 40 + index * 40)),
      ...(withPicture ? [picture] : []),
      line("Which city is wettest?", 570),
    ];
    const board = (withPicture: boolean) => {
      const store = new NativeSvgStore();
      const applier = new NativeSvgCanvasApplier(store, manual);
      const batch = withPicture ? "with" : "without";
      const all = commands(withPicture);
      inkArrived({ batchId: batch, audioSegmentId: "seg_1", commands: all });
      applier.applyCommands(all.map((command, index) => item(batch, index, command)));
      applier.flushFrame();
      return store.snapshot();
    };
    const withPicture = board(true);
    const without = board(false);
    const shown = withPicture.find((shape) => shape.command.op === "image");
    // No wait: the picture starts now, not when the four rows are written (about twelve seconds).
    expect(shown?.committedAtMs).toBe(0);
    expect(withPicture[3].committedAtMs ?? 0).toBeGreaterThan(LIMITS.canvas.imageFadeMs);
    // The pen's queue is as it would be without the picture: the question after it starts
    // where it would have, and nothing waits on the picture's fade.
    expect(withPicture.at(-1)?.committedAtMs).toBe(without.at(-1)?.committedAtMs);
    expect(revealDurationMs(picture as never)).toBe(LIMITS.canvas.imageFadeMs);
    // The ledger says so: the picture's ink starts 0 ms after its batch arrived.
    const commit = logged(info, "ink.commit").find((entry) => entry.op === "image");
    expect(commit).toMatchObject({ waitMs: 0, durationMs: LIMITS.canvas.imageFadeMs });
    // The hand has nothing to do for a picture.
    expect(shapePhases(shown as NativeShape)).toEqual([]);
  });

  it("keeps the camera on the picture while the lines delivered before it are still written", () => {
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manual);
    applier.applyCommands(INSTRUCTION.map((text, index) => item("instruction", index, line(text, 40 + index * 40))));
    applier.flushFrame();
    now = 1_000;
    applier.applyCommands([item("picture", 0, picture)]);
    applier.flushFrame();
    const shapes = store.snapshot();
    const lastRow = shapes[INSTRUCTION.length - 1];
    // The pen is still on the instruction (its last row starts later), the hand with it,
    // but the camera stays on the picture: it is the newest thing on the board.
    const later = (lastRow.committedAtMs ?? 0) + 1;
    expect(writingFront(shapes, later).current?.id).toBe(lastRow.id);
    expect(cameraFocus(shapes, later)).toMatchObject({ groupId: "picture", glance: false });
    // Content delivered after it takes the camera when its ink starts.
    now = later;
    applier.applyCommands([item("next", 0, line("Which city is wettest?", 570))]);
    applier.flushFrame();
    const next = store.snapshot().at(-1)!;
    expect(cameraFocus(store.snapshot(), next.committedAtMs ?? 0)).toMatchObject({ groupId: "next" });
  });

  it("is never retimed when the pen catches up", () => {
    const store = new NativeSvgStore();
    const applier = new NativeSvgCanvasApplier(store, manual);
    applier.applyCommands([item("a", 0, line(INSTRUCTION[0], 40)), item("a", 1, picture)]);
    applier.flushFrame();
    now = 400;
    applier.applyCommands([item("b", 0, { ...line("anchored", 310), revealMs: 900 })]);
    applier.flushFrame();
    const shown = store.snapshot().find((shape) => shape.command.op === "image");
    expect(shown?.committedAtMs).toBe(0);
    expect(shown?.revealDurationMs).toBeUndefined();
  });

  it("fades in once its bytes are here instead of being wiped in like ink", async () => {
    const { loader } = countingLoader();
    const url = await prefetchLessonImage(ASSET, loader);
    const fresh = renderToStaticMarkup(<svg><Shape shape={{ id: "p", committedAtMs: 0, command: picture as never }} /></svg>);
    expect(fresh).toContain(`href="${url}"`);
    expect(fresh).toContain("board-image-fade");
    expect(fresh).toContain(`animation-duration:${LIMITS.canvas.imageFadeMs}ms`);
    expect(fresh).not.toContain("board-writing-mask");
    expect(fresh).toContain("<title>Rainfall chart</title>");
    // Up for longer than the fade (a remount, a restored board): no fade again.
    now = LIMITS.canvas.imageFadeMs * 2;
    const settled = renderToStaticMarkup(<svg><Shape shape={{ id: "p", committedAtMs: 0, command: picture as never }} /></svg>);
    expect(settled).toContain(`href="${url}"`);
    expect(settled).not.toContain("board-image-fade");
  });

  it("keeps its place and shows nothing while its bytes are on their way, and never asks the route itself", () => {
    const markup = renderToStaticMarkup(<svg><Shape shape={{ id: "p", committedAtMs: 0, command: picture as never }} /></svg>);
    expect(markup).toContain('data-image-loading="true"');
    expect(markup).not.toContain(lessonAssetUrl(ASSET));
  });
});

describe("the picture's one fetch", () => {
  afterEach(() => releaseLessonImages());

  it("fetches each picture once, and the decode and the board share that one object URL", async () => {
    const { loader, fetches, decoded } = countingLoader();
    // The batch arrives (and arrives again, a board restored after a reconnect).
    prefetchLessonImages([picture as never, { op: "text", text: "not a picture" } as never], loader);
    prefetchLessonImages([picture as never], loader);
    // The board mounts it and awaits the same decode.
    const url = await prefetchLessonImage(ASSET, loader);
    expect(fetches).toEqual([lessonAssetUrl(ASSET)]);
    expect(decoded).toEqual([url]);
    expect(prefetchedLessonImage(ASSET)).toBe(url);
  });

  it("forgets a failed fetch so Retry asks again, and lets go of every object URL when the session ends", async () => {
    let fail = true;
    const { loader, fetches, revoked } = countingLoader({
      fetch: async (url) => {
        fetches.push(url);
        return fail
          ? { ok: false, status: 503, blob: async () => new Blob([]) }
          : { ok: true, status: 200, blob: async () => new Blob(["png"]) };
      },
    });
    await expect(prefetchLessonImage(ASSET, loader)).rejects.toThrow("503");
    expect(prefetchedLessonImage(ASSET)).toBeUndefined();
    fail = false;
    const url = await prefetchLessonImage(ASSET, loader);
    expect(fetches).toHaveLength(2);
    releaseLessonImages();
    expect(revoked).toEqual([url]);
    expect(prefetchedLessonImage(ASSET)).toBeUndefined();
  });

  it("lets go of a URL whose bitmap could not be decoded", async () => {
    const { loader, revoked } = countingLoader({ decode: async () => { throw new Error("corrupt"); } });
    await expect(prefetchLessonImage(ASSET, loader)).rejects.toThrow("corrupt");
    expect(revoked).toEqual(["blob:lesson/1"]);
  });
});

describe("the picture's receipt", () => {
  const onScreen: BoardImageNode = {
    isConnected: true,
    scrollIntoView: () => {},
    getBoundingClientRect: () => ({ width: 410, height: 270, top: 110, bottom: 390, left: 0, right: 410 }),
  };
  const viewport = { innerWidth: 810, innerHeight: 610, visible: true };

  afterEach(() => useTutorSessionStore.getState().resetSession());

  it("is sent once the bitmap is on screen, even when the lesson cursor moved meanwhile", async () => {
    useTutorSessionStore.setState({ cursor: { unitId: "u1", stepId: "s1-teach", checkpoint: "enter" } as never });
    let decoded!: () => void;
    const decode = new Promise<void>((resolve) => { decoded = resolve; });
    const receipts: BoardImageReceipt[] = [];
    const settling = settleBoardImage({
      decode: () => decode,
      node: () => onScreen,
      alive: () => true,
      painted: async () => {},
      onScreen: (node) => boardImageOnScreen(node, viewport),
    }, async (receipt) => { receipts.push(receipt); });
    // The turn moved the lesson on before the picture finished decoding.
    useTutorSessionStore.setState({ cursor: { unitId: "u1", stepId: "s2-teach", checkpoint: "enter" } as never });
    decoded();
    await settling;
    expect(receipts).toEqual(["ready"]);
  });

  it("says unseen for a picture off screen, error for one that would not decode, and nothing once unmounted", async () => {
    const hidden = async (node: BoardImageNode, alive = true, decode: () => Promise<void> = async () => {}) => {
      const receipts: BoardImageReceipt[] = [];
      await settleBoardImage({
        decode, node: () => node, alive: () => alive, painted: async () => {},
        onScreen: (shown) => boardImageOnScreen(shown, { ...viewport, visible: false }),
      }, async (receipt) => { receipts.push(receipt); });
      return receipts;
    };
    expect(await hidden(onScreen)).toEqual(["unseen"]);
    expect(await hidden(onScreen, true, async () => { throw new Error("corrupt"); })).toEqual(["error"]);
    expect(await hidden(onScreen, false)).toEqual([]);
    expect(boardImageOnScreen({ ...onScreen, getBoundingClientRect: () => ({ width: 410, height: 270, top: 710, bottom: 980, left: 0, right: 410 }) }, viewport)).toBe(false);
  });
});
