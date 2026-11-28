"use client";

/**
 * The classroom's chat panel — the right-hand column of the session.
 *
 * One scrolling transcript and one input row. The transcript is every FINAL
 * utterance from the caption stream (tutor and student, by voice) plus what the
 * student typed. Interim captions stay on the one-line subtitle over the board
 * (`LiveCaptions`) and never land here, so a line in this log is a line that was
 * actually said. Newest at the bottom, scrolled into view as it arrives.
 *
 * The panel publishes nothing. `onSend` is the shell's `handleChat` — the same
 * STUDENT_ACTION `chat` the old keyboard drawer sent — and `attachSlot` is the
 * shell's `UploadButton`, so the upload path is unchanged; it just lives in the
 * input row now instead of the control bar.
 *
 * The transcript cap is `LIMITS.datachannel.captionHistoryMaxItems`, imported: the
 * log is a caption history with the student's typed lines interleaved.
 */
import { LIMITS, type CaptionSpeaker } from "@tutor/contracts";
import React, { useEffect, useRef, type MutableRefObject, type ReactNode } from "react";

import { ChatComposer, type ChatDraft } from "@/components/tutor/ChatComposer";

export interface ChatMessage {
  readonly id: string;
  readonly speaker: CaptionSpeaker;
  readonly text: string;
  /** `voice` arrived as a final caption; `typed` was sent from this panel. */
  readonly source: "voice" | "typed";
  readonly atMs: number;
}

/** The tutor's name in the log. The student's comes from the shell. */
export const TUTOR_LABEL = "AI Tutor";
export const DEFAULT_STUDENT_LABEL = "You";

/**
 * Replace the message with the same id in place, else append; keep the newest
 * `captionHistoryMaxItems`. In-place replacement is what keeps a re-finalised
 * utterance where it was said rather than jumping to the bottom.
 */
export function upsertChatMessage(
  log: readonly ChatMessage[],
  incoming: ChatMessage,
): ChatMessage[] {
  const index = log.findIndex((message) => message.id === incoming.id);
  const next = [...log];
  if (index === -1) next.push(incoming);
  else next[index] = { ...incoming, atMs: log[index].atMs };
  return next.slice(-LIMITS.datachannel.captionHistoryMaxItems);
}

/** Reconcile an identified typed echo; equal spoken or repeated typed text stays distinct. */
export function reconcileChatCaption(log: readonly ChatMessage[], incoming: ChatMessage): ChatMessage[] {
  const typedPrefix = "caption:student-typed:";
  if (incoming.speaker !== "student" || !incoming.id.startsWith(typedPrefix)) {
    return upsertChatMessage(log, incoming);
  }
  const optimisticId = `typed:${incoming.id.slice(typedPrefix.length)}`;
  const pending = log.find((message) => message.id === optimisticId && message.source === "typed");
  if (!pending) return upsertChatMessage(log, { ...incoming, source: "typed" });
  return upsertChatMessage(
    log.map((message) => message.id === optimisticId ? { ...message, id: incoming.id } : message),
    { ...incoming, source: "typed" },
  );
}

const STAMP = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });

function stamp(atMs: number): string {
  return `Today · ${STAMP.format(new Date(atMs))}`;
}

export interface ChatPanelProps {
  readonly messages: readonly ChatMessage[];
  /** The student's first name when the session knows it; "You" otherwise. */
  readonly studentLabel?: string;
  readonly disabled?: boolean;
  readonly onSend: (text: string) => void;
  /** The paperclip (`UploadButton`); rendered inside the input row. */
  readonly attachSlot?: ReactNode;
  /** Handed to the composer so an upload can carry the unsent draft. */
  readonly draftRef?: MutableRefObject<ChatDraft | null>;
}

export function ChatPanel({
  messages,
  studentLabel = DEFAULT_STUDENT_LABEL,
  disabled = false,
  onSend,
  attachSlot,
  draftRef,
}: ChatPanelProps) {
  const logRef = useRef<HTMLOListElement | null>(null);
  const newest = messages[messages.length - 1];

  // Follow the conversation: a new line, or a final replacing an earlier one,
  // scrolls the log to the bottom.
  useEffect(() => {
    const node = logRef.current;
    if (node !== null) node.scrollTop = node.scrollHeight;
  }, [newest?.id, newest?.text]);

  const first = messages[0];

  return (
    <aside className="chat" aria-label="Chat">
      <header className="chat__header">
        <h2 className="chat__title">Chat</h2>
      </header>
      {/*
       * `role="log"` with live announcements OFF: `LiveCaptions` already announces
       * every final line once, and a second polite region would read each twice.
       */}
      <ol ref={logRef} className="chat__log" role="log" aria-live="off">
        {first !== undefined ? (
          <li className="chat__stamp" aria-hidden="true">{stamp(first.atMs)}</li>
        ) : (
          <li className="chat__empty">Your conversation with the tutor appears here.</li>
        )}
        {messages.map((message) => (
          <li
            key={message.id}
            className={`chat__msg chat__msg--${message.speaker}`}
            data-speaker={message.speaker}
            data-source={message.source}
          >
            <span className="chat__who">
              {message.speaker === "tutor" ? TUTOR_LABEL : studentLabel}
            </span>
            <p className="chat__bubble">{message.text}</p>
          </li>
        ))}
      </ol>
      <ChatComposer disabled={disabled} onSend={onSend} attachSlot={attachSlot} draftRef={draftRef} />
    </aside>
  );
}
