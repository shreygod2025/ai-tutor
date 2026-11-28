"use client";

import React, { useEffect, useRef, type ReactNode } from "react";
import { X } from "lucide-react";

/** Non-modal: students can keep reviewing the board while the transcript is open. */
export function TranscriptDialog({ children, onClose }: { children: ReactNode; onClose: () => void }) {
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const input = root.current?.querySelector<HTMLInputElement>('input:not(:disabled)');
    (input ?? root.current)?.focus();
    return () => { if (opener?.isConnected) opener.focus(); };
  }, []);
  return <div ref={root} className="lesson-transcript" role="dialog" aria-label="Lesson transcript" aria-modal="false" tabIndex={-1}
    onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
    <button type="button" className="lesson-icon lesson-transcript__close" aria-label="Close transcript" onClick={onClose}><X /></button>
    {children}
  </div>;
}
