import React, { createRef } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { ParticipantKind } from "livekit-client";
import { describe, expect, it, vi } from "vitest";

import { LIMITS } from "@tutor/contracts";

import { CharacterStage } from "@/components/tutor/CharacterStage";
import {
  ChatPanel,
  TUTOR_LABEL,
  upsertChatMessage,
  type ChatMessage,
} from "@/components/tutor/ChatPanel";
import { JoinLessonOverlay } from "@/components/tutor/JoinLessonOverlay";
import {
  LiveCaptions,
  captionPage,
  upsertCaption,
  type CaptionEntry,
} from "@/components/tutor/LiveCaptions";
import { PrefsPills, SessionHeader } from "@/components/tutor/SessionHeader";
import { TeachingControls } from "@/components/tutor/TeachingControls";
import type { CharacterController } from "@/components/tutor/ThreeClockSyncManager";
import { DEFAULT_PREFS } from "@/lib/prefs";
import {
  cleanupFailedRoom,
  formatElapsed,
  isTutorParticipant,
} from "@/lib/ui/SessionShell";

describe("immersive teaching character", () => {
  it("renders the teacher's face carrying the states the avatar ring keys on", () => {
    const controllerRef = createRef<CharacterController | null>();
    const markup = renderToStaticMarkup(<CharacterStage controllerRef={controllerRef} />);

    expect(markup).toContain('src="/teacher-avatar.png"');
    expect(markup).toContain('class="character__portrait"');
    expect(markup).toContain('role="img"');
    expect(markup).toContain('aria-label="Tutor is idle"');
    expect(markup).toContain('data-character-state="idle"');
    expect(markup).toContain('data-turn-state="listening"');
    expect(markup).not.toContain("PLACEHOLDER");
    // A sharp face, a mouth layer from the viseme sheet, and a CSS ring on the
    // avatar box. No level meter, no spinner badge, no frame or aura elements.
    expect(markup).not.toContain("<svg");
    expect(markup).toContain('class="character__mouth"');
    expect(markup).not.toContain("character__voice-meter");
    expect(markup).not.toContain("character__voice-bar");
    expect(markup).not.toContain("character__orbit");
    expect(markup).not.toContain("character__frame");
    expect(markup).not.toContain("character__aura");
  });
});

describe("classroom header", () => {
  const status = <span className="status__state">speaking · 03:12</span>;
  const prefs = { ...DEFAULT_PREFS };

  it("keeps the title, slide counter, model and voice pills and the status line", () => {
    const markup = renderToStaticMarkup(
      <SessionHeader
        title="IELTS Speaking Practice"
        slideIndex={3}
        slideCount={8}
        preferences={prefs}
        status={status}
      />,
    );
    expect(markup).toContain("IELTS Speaking Practice");
    expect(markup).toContain("Slide 4 of 8");
    expect(markup).toContain("Model: </span><span>Expert</span>");
    expect(markup).toContain("Voice: </span>");
    expect(markup).toContain("speaking · 03:12");
  });

  it("states the lesson's model and voice read-only, by Shiftora's names", () => {
    const markup = renderToStaticMarkup(
      <PrefsPills className="lesson-prefs" preferences={{ ...prefs, rumikVoice: LIMITS.enums.rumikVoice[1] }} />,
    );
    expect(markup).toContain('class="header__pills lesson-prefs"');
    expect(markup).toContain('aria-label="Lesson settings"');
    expect(markup).toContain(">Expert<");
    const speaker = LIMITS.enums.rumikVoice[1];
    expect(markup).toContain(`>${speaker.charAt(0).toUpperCase()}${speaker.slice(1)}<`);
    // Nothing to press: a change mid-lesson would end it.
    expect(markup).not.toContain("<button");
    expect(markup).not.toContain("aria-haspopup");
    expect(markup).not.toMatch(/Claude|DeepSeek|Rumik|Mulberry|\$|₹/);
    expect(markup).not.toContain("header__title");
  });

  it("has no End button and no hand-raised badge: the hang-up control ends the lesson", () => {
    const markup = renderToStaticMarkup(
      <SessionHeader
        title="Lesson"
        slideIndex={null}
        slideCount={null}
        preferences={prefs}
        status={status}
      />,
    );
    expect(markup).not.toContain("header__end");
    expect(markup).not.toContain(">End<");
    expect(markup).not.toContain("header__hand");
    expect(markup).not.toContain("Hand raised");
  });
});

describe("chat panel", () => {
  const message = (
    id: string,
    speaker: ChatMessage["speaker"],
    text: string,
    source: ChatMessage["source"] = "voice",
  ): ChatMessage => ({ id, speaker, text, source, atMs: 0 });

  it("renders the transcript newest-last with speaker labels and the input row", () => {
    const markup = renderToStaticMarkup(
      <ChatPanel
        messages={[
          message("caption:u1", "tutor", "Welcome back, Rahul."),
          message("caption:u2", "student", "Sounds good."),
          message("typed:1", "student", "What is skimming?", "typed"),
        ]}
        onSend={() => {}}
        attachSlot={<span data-testid="attach">clip</span>}
      />,
    );
    expect(markup).toContain('aria-label="Chat"');
    expect(markup).toContain(">Chat<");
    expect(markup).toContain('role="log"');
    expect(markup).toContain(TUTOR_LABEL);
    expect(markup).toContain(">You<");
    expect(markup).toContain('data-source="typed"');
    expect(markup.indexOf("Welcome back, Rahul.")).toBeLessThan(markup.indexOf("Sounds good."));
    expect(markup.indexOf("Sounds good.")).toBeLessThan(markup.indexOf("What is skimming?"));
    // The input row: paperclip slot, field, send.
    expect(markup).toContain('aria-label="Message to your tutor"');
    expect(markup).toContain('aria-label="Send message"');
    expect(markup.indexOf('data-testid="attach"')).toBeLessThan(
      markup.indexOf('aria-label="Message to your tutor"'),
    );
    // No drawer: nothing to close.
    expect(markup).not.toContain("Close chat");
  });

  it("names the student when the session knows the name, and shows an empty state before anything is said", () => {
    const named = renderToStaticMarkup(
      <ChatPanel messages={[message("caption:u2", "student", "Hi")]} studentLabel="Rahul" onSend={() => {}} />,
    );
    expect(named).toContain(">Rahul<");
    expect(named).not.toContain(">You<");

    const empty = renderToStaticMarkup(<ChatPanel messages={[]} onSend={() => {}} />);
    expect(empty).toContain("chat__empty");
    expect(empty).not.toContain("chat__msg");
  });

  it("replaces a re-finalised line in place and caps the log with the shared limit", () => {
    let log: ChatMessage[] = [];
    log = upsertChatMessage(log, { ...message("caption:u1", "tutor", "Try this"), atMs: 10 });
    log = upsertChatMessage(log, message("typed:1", "student", "ok", "typed"));
    log = upsertChatMessage(log, { ...message("caption:u1", "tutor", "Try this one."), atMs: 99 });
    expect(log.map((entry) => entry.text)).toEqual(["Try this one.", "ok"]);
    expect(log[0].atMs).toBe(10);

    for (let index = 0; index <= LIMITS.datachannel.captionHistoryMaxItems; index += 1) {
      log = upsertChatMessage(log, message(`caption:x${index}`, "tutor", `Line ${index}`));
    }
    expect(log).toHaveLength(LIMITS.datachannel.captionHistoryMaxItems);
    expect(log[log.length - 1].text).toBe(`Line ${LIMITS.datachannel.captionHistoryMaxItems}`);
  });
});

describe("lesson clock", () => {
  it("formats elapsed seconds as mm:ss and keeps counting past an hour", () => {
    expect(formatElapsed(0)).toBe("00:00");
    expect(formatElapsed(59)).toBe("00:59");
    expect(formatElapsed(LIMITS.session.secondsPerMinute * 3 + 7)).toBe("03:07");
    expect(formatElapsed(LIMITS.session.secondsPerMinute * 61)).toBe("61:00");
  });
});

describe("immersive teaching controls", () => {
  it("makes the required microphone join gesture unmistakable", () => {
    const markup = renderToStaticMarkup(
      <JoinLessonOverlay busy={false} error={null} onStart={() => {}} />,
    );

    expect(markup).toContain("Start lesson");
    expect(markup).toContain('aria-label="Start lesson and allow microphone"');
    expect(markup).toContain("Your lesson is prepared");
  });

  it("renders accessible captions and every reference control", () => {
    const captions = renderToStaticMarkup(
      <LiveCaptions
        entries={[{ utteranceId: "u1", speaker: "tutor", text: "Think of plants as solar panels.", final: true }]}
        status="available"
      />,
    );
    expect(captions).toContain("Think of plants as solar panels.");
    expect(captions).toContain("Tutor");
    expect(captions).toContain('role="log"');
    // Captions are always on: no CC toggle.
    expect(captions).not.toContain("caption-dock__toggle");
    expect(captions).not.toContain("Collapse captions");

    const noop = () => {};
    const controls = renderToStaticMarkup(
      <TeachingControls
        joined
        busy={false}
        micMuted={false}
        paused={false}
        volumeMuted={false}
        notesReady
        onPause={noop}
        onVolume={noop}
        onDownload={noop}
        onExit={noop}
        onMicrophone={noop}
      />,
    );
    const order = [
      "Mute microphone", "Pause tutor audio", "Mute tutor sound", "Download lesson notes",
      "Exit lesson",
    ];
    for (const label of order) expect(controls).toContain(`aria-label="${label}"`);
    // Exactly these five, in this order: mic · pause · volume · download · hang up.
    expect(controls.match(/<button /g)).toHaveLength(order.length);
    const positions = order.map((label) => controls.indexOf(`aria-label="${label}"`));
    expect([...positions].sort((a, b) => a - b)).toEqual(positions);
    for (const label of [
      "Chat", "Raise hand", "Add a photo or PDF", "Open lesson menu", "More actions", "Open keyboard",
    ]) {
      expect(controls).not.toContain(`aria-label="${label}"`);
    }
    expect(controls).not.toContain("upload__label");
    // The live mic is the filled circle; the hang-up is the red one.
    expect(controls).toContain("teaching-control--live");
    expect(controls).toContain("teaching-control--danger");
    expect(controls).toContain("lucide-");
    expect(controls).not.toContain("♩");
  });

  it("shows the mic unfilled once muted and disables what needs a joined room", () => {
    const noop = () => {};
    const markup = renderToStaticMarkup(
      <TeachingControls
        joined={false}
        busy={false}
        micMuted
        paused={false}
        volumeMuted={false}
        notesReady={false}
        onPause={noop}
        onVolume={noop}
        onDownload={noop}
        onExit={noop}
        onMicrophone={noop}
      />,
    );
    expect(markup).not.toContain("teaching-control--live");
    expect(markup).toContain('aria-label="Allow microphone and start lesson"');
    expect(markup.match(/disabled=""/g)).toHaveLength(3);
  });
});

describe("live caption transcript", () => {
  it("keeps the start of a subtitle page stable as new words arrive", () => {
    expect(captionPage("One two three", 4)).toBe("One two three");
    expect(captionPage("One two three four", 4)).toBe("One two three four");
    expect(captionPage("One two three four five", 4)).toBe("five");
  });

  it("ignores late interim packets after completion and prevents partial rewinds", () => {
    const entry: CaptionEntry = { utteranceId: "u1", speaker: "tutor", text: "Already spoken", final: false };
    expect(upsertCaption([entry], { ...entry, text: "Already" })).toEqual([entry]);
    const final = { ...entry, final: true };
    expect(upsertCaption([final], entry)).toEqual([final]);
  });
  const caption = (utteranceId: string, speaker: CaptionEntry["speaker"], text: string, final: boolean): CaptionEntry => ({
    utteranceId, speaker, text, final,
  });

  it("keeps tutor and student final lines once and in arrival order", () => {
    let entries: CaptionEntry[] = [];
    entries = upsertCaption(entries, caption("u1", "tutor", "Try this.", true));
    entries = upsertCaption(entries, caption("u2", "student", "I will.", true));
    entries = upsertCaption(entries, caption("u1", "tutor", "Try this.", true));

    expect(entries).toEqual([
      caption("u1", "tutor", "Try this.", true),
      caption("u2", "student", "I will.", true),
    ]);
  });

  it("replaces an interim caption with its final form without duplication", () => {
    const interim = upsertCaption([], caption("u1", "student", "I am", false));
    const finalized = upsertCaption(interim, caption("u1", "student", "I am ready.", true));

    expect(finalized).toEqual([caption("u1", "student", "I am ready.", true)]);
  });

  it("caps recent history using the shared contract limit", () => {
    let entries: CaptionEntry[] = [];
    for (let index = 0; index <= LIMITS.datachannel.captionHistoryMaxItems; index += 1) {
      entries = upsertCaption(entries, caption(`u${index}`, "tutor", `Line ${index}`, true));
    }

    expect(entries).toHaveLength(LIMITS.datachannel.captionHistoryMaxItems);
    expect(entries[0]?.utteranceId).toBe("u1");
  });

  it("keeps the full transcript in the DOM and labels speakers without relying on color", () => {
    const markup = renderToStaticMarkup(
      <LiveCaptions
        entries={[
          caption("u1", "tutor", "नमस्ते", true),
          caption("u2", "student", "Hello", true),
        ]}
        status="available"
      />,
    );

    expect(markup).toContain("नमस्ते");
    expect(markup).toContain("Hello");
    expect(markup).toContain("Tutor");
    expect(markup).toContain("You");
    expect(markup).toContain('role="log"');
  });

  it("announces only the newest finalized line in a non-atomic polite region", () => {
    const markup = renderToStaticMarkup(
      <LiveCaptions
        entries={[
          caption("u1", "tutor", "Earlier", true),
          caption("u2", "student", "Still speaking", false),
          caption("u3", "tutor", "Newest final", true),
        ]}
        status="available"
      />,
    );

    expect(markup).toContain('aria-live="polite"');
    expect(markup).toContain('aria-atomic="false"');
    // On screen (the subtitle strip), in the hidden transcript, and in the announcement.
    expect(markup.replace(/<[^>]*>/g, "").match(/Newest final/g)).toHaveLength(3);
    expect(markup.match(/Earlier/g)).toHaveLength(1);
    expect(markup.match(/Still speaking/g)).toHaveLength(1);
  });

  it("distinguishes waiting captions from an unavailable caption channel", () => {
    const waiting = renderToStaticMarkup(<LiveCaptions entries={[]} status="waiting" />);
    const unavailable = renderToStaticMarkup(<LiveCaptions entries={[]} status="unavailable" />);

    expect(waiting).toContain("Captions will appear when speech begins.");
    expect(unavailable).toContain("Captions are unavailable. Audio will continue.");
    expect(unavailable).toContain('role="status"');
    expect(unavailable).toContain('data-caption-status="unavailable"');
  });
});

describe("session trust and cleanup", () => {
  it("ignores ordinary remote participants and accepts only the tutor identity or agent kind", () => {
    expect(isTutorParticipant({ identity: "student-2", kind: ParticipantKind.STANDARD })).toBe(false);
    expect(isTutorParticipant({ identity: "observer", kind: ParticipantKind.STANDARD })).toBe(false);
    expect(isTutorParticipant({ identity: "tutor-bot" })).toBe(true);
    expect(isTutorParticipant({ identity: "generated-agent", kind: ParticipantKind.AGENT })).toBe(true);
  });

  it("stops and unpublishes local tracks before disconnecting after setup failure", async () => {
    const order: string[] = [];
    const track = { stop: vi.fn(() => order.push("stop")) };
    const room = {
      localParticipant: {
        trackPublications: new Map([["mic", { track }]]),
        unpublishTrack: vi.fn(async () => { order.push("unpublish"); }),
      },
      disconnect: vi.fn(async () => { order.push("disconnect"); }),
    };

    await cleanupFailedRoom(room);

    expect(order).toEqual(["stop", "unpublish", "disconnect"]);
  });
});
