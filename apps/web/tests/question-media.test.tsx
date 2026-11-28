import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { LIMITS, type MediaAsset } from "@tutor/contracts";
import { ActiveQuestion } from "@/components/tutor/ActiveQuestion";
import { acknowledgeDecodedImage, MediaEventQueue, questionMediaReady } from "@/lib/media/lessonMedia";
import { publishStudentAction } from "@/lib/ui/SessionShell";

const image: MediaAsset = { id: "diagram", assetId: "f041f982-2111-42cb-a0b7-b713af81f001", kind: "image", mimeType: "image/png", title: "Water treatment process", alt: "A tank feeds a filter and storage reservoir." };
const audio: MediaAsset = { id: "listening", assetId: "f041f982-2111-42cb-a0b7-b713af81f002", kind: "audio", mimeType: "audio/mpeg", title: "Process description" };

describe("scheduled question media", () => {
  it("never equates image mounting or download with successful decoding", async () => {
    let resolveDecode!: () => void;
    const decoded = new Promise<void>((resolve) => { resolveDecode = resolve; });
    const acknowledge = vi.fn(async () => undefined);
    const task = acknowledgeDecodedImage({ decode: () => decoded }, acknowledge);
    expect(acknowledge).not.toHaveBeenCalled();
    resolveDecode();
    await task;
    expect(acknowledge).toHaveBeenCalledOnce();
    await expect(acknowledgeDecodedImage({ decode: async () => { throw new Error("corrupt image"); } }, acknowledge)).rejects.toThrow("corrupt image");
    expect(acknowledge).toHaveBeenCalledOnce();
  });

  it("discards a late decode acknowledgement from a removed question attempt", async () => {
    const acknowledge = vi.fn(async () => undefined);
    await acknowledgeDecodedImage({ decode: async () => undefined }, acknowledge, () => false);
    expect(acknowledge).not.toHaveBeenCalled();
  });

  it("gates answers for missing, failed, and playing media until all context is ready", () => {
    const media = [image, audio];
    expect(questionMediaReady(media, {})).toBe(false);
    expect(questionMediaReady(media, { [image.assetId]: "ready", [audio.assetId]: "error" })).toBe(false);
    expect(questionMediaReady(media, { [image.assetId]: "ready", [audio.assetId]: "playing" })).toBe(false);
    expect(questionMediaReady(media, { [image.assetId]: "ready", [audio.assetId]: "ready" })).toBe(true);
    expect(questionMediaReady([], {})).toBe(true);
  });

  it("serializes a rapid play/pause/end sequence and deduplicates only successful readiness", async () => {
    const queue = new MediaEventQueue();
    const seen: string[] = [];
    const publish = vi.fn(async (event: { action: string }) => { seen.push(event.action); return true; });
    await Promise.all([
      queue.send({ action: "media_ready", assetId: audio.assetId }, publish),
      queue.send({ action: "media_ready", assetId: audio.assetId }, publish),
      queue.send({ action: "media_play", assetId: audio.assetId }, publish),
      queue.send({ action: "media_pause", assetId: audio.assetId }, publish),
      queue.send({ action: "media_ended", assetId: audio.assetId }, publish),
    ]);
    expect(seen).toEqual(["media_ready", "media_play", "media_pause", "media_ended"]);
    await queue.send({ action: "media_error", assetId: audio.assetId }, publish);
    await queue.send({ action: "media_ready", assetId: audio.assetId }, publish);
    expect(seen.at(-1)).toBe("media_ready");
    const unavailable = new MediaEventQueue();
    const failThenReady = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    expect(await unavailable.send({ action: "media_ready", assetId: image.assetId }, failThenReady)).toBe(false);
    expect(await unavailable.send({ action: "media_ready", assetId: image.assetId }, failThenReady)).toBe(true);
    expect(failThenReady).toHaveBeenCalledTimes(2);
  });

  it("renders authenticated image and audio controls without autoplay or provider URLs", () => {
    const markup = renderToStaticMarkup(<ActiveQuestion question={{ quizId: "q1", attemptId: "attempt1", stepId: "step1", prompt: "Which tank comes after filtration?", inputType: "text", options: [], media: [image, audio] }} disabled={false} onAnswer={async () => true} />);
    expect(markup).toContain(LIMITS.paths.asset.replace("{assetId}", image.assetId));
    expect(markup).toContain(LIMITS.paths.asset.replace("{assetId}", audio.assetId));
    expect(markup).toContain('preload="metadata"');
    expect(markup).not.toContain("autoPlay");
    expect(markup).not.toContain("autoplay");
    expect(markup).toContain("Your tutor and microphone pause while you listen.");
    expect(markup).toContain('aria-label="Expand Water treatment process"');
    expect(markup).toContain("Question media must load before you submit.");
  });

  it("publishes media lifecycle with current question and attempt identity", async () => {
    let sent = "";
    await publishStudentAction({ participant: { publishData: async (data) => { sent = new TextDecoder().decode(data); } }, sessionId: "00000000-0000-4000-8000-000000000001", syncEpochUs: "1", action: "media_play", assetId: audio.assetId, quizId: "q1", attemptId: "attempt1", stepId: "step1" });
    expect(JSON.parse(sent)).toMatchObject({ action: "media_play", assetId: audio.assetId, quizId: "q1", attemptId: "attempt1", stepId: "step1" });
  });
});
