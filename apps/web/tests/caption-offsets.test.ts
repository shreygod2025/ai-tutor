/**
 * An interim tutor caption carries only the words it adds, from `offset`; the browser
 * holds the utterance's caption and puts each update in place (`placeCaption`). LiveKit's
 * reliable data channel is ordered and the browser drops a reliable packet whose sequence
 * it has seen, so updates arrive once and in order; placing one twice, or an earlier one
 * late, still never changes or rewinds the line.
 */
import { describe, expect, it } from "vitest";

import {
  placeCaption,
  upsertCaption,
  type CaptionEntry,
  type HeldCaption,
} from "@/components/tutor/LiveCaptions";

type Update = { utteranceId: string; text: string; final: boolean; offset?: number };

/** Each update placed in turn, as `handleCaption` does: the line shown after each. */
function shown(updates: readonly Update[]): {
  lines: (string | null)[];
  entries: CaptionEntry[];
  held: HeldCaption | null;
} {
  let held: HeldCaption | null = null;
  let entries: CaptionEntry[] = [];
  const lines: (string | null)[] = [];
  for (const update of updates) {
    const placed = placeCaption(held, update);
    held = placed.held;
    lines.push(placed.text);
    if (placed.text !== null) {
      entries = upsertCaption(entries, {
        utteranceId: update.utteranceId,
        speaker: "tutor",
        text: placed.text,
        final: update.final,
      });
    }
  }
  return { lines, entries, held };
}

describe("a caption sent as the words it adds", () => {
  it("grows word by word from its offsets and ends on the final's exact text", () => {
    const { lines, entries, held } = shown([
      { utteranceId: "u1", text: "Look", final: false },
      { utteranceId: "u1", text: " at", final: false, offset: 4 },
      { utteranceId: "u1", text: " the chart.", final: false, offset: 7 },
      { utteranceId: "u1", text: "Look at the chart.", final: true },
    ]);
    expect(lines).toEqual(["Look", "Look at", "Look at the chart.", "Look at the chart."]);
    expect(entries).toEqual([
      { utteranceId: "u1", speaker: "tutor", text: "Look at the chart.", final: true },
    ]);
    // The final lets the utterance go.
    expect(held).toBeNull();
  });

  it("gives the same line for an update that arrives twice", () => {
    const { lines } = shown([
      { utteranceId: "u1", text: "Look", final: false },
      { utteranceId: "u1", text: " at", final: false, offset: 4 },
      { utteranceId: "u1", text: " at", final: false, offset: 4 },
      { utteranceId: "u1", text: " the", final: false, offset: 7 },
    ]);
    expect(lines).toEqual(["Look", "Look at", "Look at", "Look at the"]);
  });

  it("never rewinds the line for an earlier update that arrives late", () => {
    const { lines, entries, held } = shown([
      { utteranceId: "u1", text: "Look", final: false },
      { utteranceId: "u1", text: " at", final: false, offset: 4 },
      { utteranceId: "u1", text: " the", final: false, offset: 7 },
      { utteranceId: "u1", text: " at", final: false, offset: 4 },
      { utteranceId: "u1", text: " chart", final: false, offset: 11 },
    ]);
    expect(lines.at(-1)).toBe("Look at the chart");
    expect(entries[0]?.text).toBe("Look at the chart");
    expect(held).toEqual({ utteranceId: "u1", text: "Look at the chart" });
  });

  it("places nothing it has no base for, until a whole caption comes", () => {
    // An offset past what is held (updates it never saw), or for an utterance it holds
    // none of, is not guessed at.
    const gap = shown([
      { utteranceId: "u1", text: "Look", final: false },
      { utteranceId: "u1", text: " chart", final: false, offset: 11 },
      { utteranceId: "u2", text: " more", final: false, offset: 3 },
      { utteranceId: "u1", text: "Look at the chart.", final: true },
    ]);
    expect(gap.lines).toEqual(["Look", null, null, "Look at the chart."]);
    expect(gap.entries).toEqual([
      { utteranceId: "u1", speaker: "tutor", text: "Look at the chart.", final: true },
    ]);
  });

  it("starts each utterance whole, and a final of another utterance leaves the spoken one held", () => {
    let held: HeldCaption | null = placeCaption(null, {
      utteranceId: "u1",
      text: "Look at",
      final: false,
    }).held;
    // The learner's own caption is always whole and final.
    const learner = placeCaption(held, { utteranceId: "student-1", text: "ok", final: true });
    expect(learner).toEqual({ text: "ok", held });
    held = placeCaption(held, { utteranceId: "u1", text: " this", final: false, offset: 7 }).held;
    expect(held).toEqual({ utteranceId: "u1", text: "Look at this" });
    const next = placeCaption(held, { utteranceId: "u2", text: "Now", final: false });
    expect(next).toEqual({ text: "Now", held: { utteranceId: "u2", text: "Now" } });
  });

  it("counts the offset in code points, as the worker does", () => {
    const { lines } = shown([
      { utteranceId: "u1", text: "नमस्ते 😀", final: false },
      { utteranceId: "u1", text: " 𝑥 = 2", final: false, offset: Array.from("नमस्ते 😀").length },
      {
        utteranceId: "u1",
        text: " ok",
        final: false,
        offset: Array.from("नमस्ते 😀 𝑥 = 2").length,
      },
    ]);
    expect(lines).toEqual(["नमस्ते 😀", "नमस्ते 😀 𝑥 = 2", "नमस्ते 😀 𝑥 = 2 ok"]);
  });
});
