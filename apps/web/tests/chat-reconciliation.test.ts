import { describe, expect, it } from "vitest";
import { reconcileChatCaption, upsertChatMessage, type ChatMessage } from "@/components/tutor/ChatPanel";

const typed = (stamp: string, text = "Explain again"): ChatMessage => ({
  id: `typed:${stamp}`, speaker: "student", text, source: "typed", atMs: 1,
});
const echo = (stamp: string, text = "Explain again"): ChatMessage => ({
  id: `caption:student-typed:${stamp}`, speaker: "student", text, source: "voice", atMs: 100,
});

describe("typed message acknowledgement", () => {
  it("replaces the optimistic row in place and tolerates re-finalised echoes", () => {
    const reply: ChatMessage = { id: "caption:tutor-1", speaker: "tutor", text: "Let us try", source: "voice", atMs: 50 };
    let log = reconcileChatCaption([typed("1"), reply], echo("1"));
    expect(log).toHaveLength(2);
    expect(log[0]).toEqual({ ...echo("1"), source: "typed", atMs: 1 });
    log = reconcileChatCaption(log, echo("1", "Explain again."));
    expect(log).toHaveLength(2);
    expect(log[0].text).toBe("Explain again.");
    expect(log[0].atMs).toBe(1);
  });

  it("preserves two intentional equal messages even when echoes arrive out of order", () => {
    let log = upsertChatMessage([typed("1")], typed("2"));
    log = reconcileChatCaption(log, echo("2"));
    log = reconcileChatCaption(log, echo("1"));
    expect(log.map((message) => message.id)).toEqual([echo("1").id, echo("2").id]);
    expect(log.map((message) => message.text)).toEqual(["Explain again", "Explain again"]);
  });

  it("never merges an equal voice caption or another learner message with pending text", () => {
    const spoken = { ...echo("1"), id: "caption:student-voice-1" };
    let log = reconcileChatCaption([typed("1")], spoken);
    log = reconcileChatCaption(log, echo("2"));
    expect(log).toHaveLength(3);
    expect(log[1].source).toBe("voice");
    expect(log[0].id).toBe("typed:1");
  });
});
