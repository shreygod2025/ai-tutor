"use client";

import React from "react";

/**
 * The chat panel's input row.
 *
 * Enter or Send publishes a STUDENT_ACTION `chat` (the caller does the
 * publishing) and clears the field. The paperclip (`UploadButton`) is handed in
 * as `attachSlot` and sits left of the field, so an upload is one tap from the
 * keyboard and the control bar over the board carries no attach button. Whatever
 * is typed when a file is attached goes with the file as the student's request
 * (`draftRef`), so "solve question 3" and the photo arrive as one message.
 *
 * The length cap is `LIMITS.session.slides.maxStudentTextChars` — the same
 * number the envelope schema enforces, imported rather than typed.
 */
import { Send } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent, type MutableRefObject, type ReactNode } from "react";

import { LIMITS } from "@tutor/contracts";

export interface ChatComposerProps {
  readonly disabled?: boolean;
  readonly onSend: (text: string) => void;
  readonly attachSlot?: ReactNode;
  /** Lets an upload take the unsent draft as its request, clearing the field. */
  readonly draftRef?: MutableRefObject<ChatDraft | null>;
}

/** What an upload asks for when the student typed nothing with it. */
export const UPLOAD_DEFAULT_REQUEST =
  "Please read my uploaded file and explain how it relates to the current lesson.";

/** The request that travels with an upload: the student's own words when there are any. */
export function uploadRequest(draft: string | undefined): string {
  const words = (draft ?? "").trim().slice(0, LIMITS.session.slides.maxStudentTextChars);
  return words === "" ? UPLOAD_DEFAULT_REQUEST : words;
}

export interface ChatDraft {
  /** The trimmed draft, capped like a sent line; the field is cleared. */
  take(): string;
}

export function ChatComposer({ disabled = false, onSend, attachSlot, draftRef }: ChatComposerProps) {
  const [text, setText] = useState("");
  const latest = useRef(text);
  latest.current = text;

  useEffect(() => {
    if (draftRef === undefined) return;
    draftRef.current = {
      take() {
        const draft = latest.current.trim().slice(0, LIMITS.session.slides.maxStudentTextChars);
        setText("");
        return draft;
      },
    };
    return () => {
      draftRef.current = null;
    };
  }, [draftRef]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const trimmed = text.trim().slice(0, LIMITS.session.slides.maxStudentTextChars);
    if (trimmed === "" || disabled) {
      return;
    }
    onSend(trimmed);
    setText("");
  };

  return (
    <form className="composer" onSubmit={submit} aria-label="Type to your tutor">
      {attachSlot !== undefined && attachSlot !== null ? (
        <div className="composer__attach">{attachSlot}</div>
      ) : null}
      <input
        className="composer__input"
        type="text"
        inputMode="text"
        autoComplete="off"
        maxLength={LIMITS.session.slides.maxStudentTextChars}
        placeholder="Type a message…"
        aria-label="Message to your tutor"
        value={text}
        disabled={disabled}
        onChange={(event) => setText(event.target.value)}
      />
      <button
        type="submit"
        className="composer__send"
        aria-label="Send message"
        disabled={disabled || text.trim() === ""}
      >
        <Send size={17} strokeWidth={2.2} aria-hidden="true" />
      </button>
    </form>
  );
}
