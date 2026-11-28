"use client";

import React, { useEffect, useRef } from "react";
import type { ReadingFocus, ReadingSource } from "@tutor/contracts";

import { readingParagraphs } from "./readingParagraphs";

export { readingParagraphs };

/** Retain complete approved text; never substitute a generated summary. */
export function lessonReading(sources: readonly ReadingSource[], passage?: string): ReadingSource[] {
  if (!passage?.trim()) return [...sources];
  // Question-specific extracts take precedence; avoid repeating the same reading.
  if (sources.some((source) => source.text.trim() === passage.trim())) return [...sources];
  // A code-assembled question passage contains precisely these titles/texts.
  // Deduplicate only that exact assembly; additional approved context must survive.
  const assembled = sources.map((source) => source.title.trim()
    ? `${source.title.trim()}\n${source.text.trim()}` : source.text.trim()).join("\n\n");
  if (assembled === passage.trim()) return [...sources];
  // Keep stable authored IDs available for focus, even when question context combines sources.
  return [{ id: "question-passage", title: "Question passage", text: passage }, ...sources];
}

/** Validate exact text again in the browser; offsets are Unicode code points. */
export function validReadingFocus(sources: readonly ReadingSource[], focus?: ReadingFocus): boolean {
  if (!focus) return false;
  const source = sources.find((entry) => entry.id === focus.sourceId);
  if (!source) return false;
  const points = Array.from(source.text);
  return focus.startOffset >= 0 && focus.endOffset > focus.startOffset && focus.endOffset <= points.length
    && (focus.quote !== undefined
      ? points.slice(focus.startOffset, focus.endOffset).join("") === focus.quote
      : focus.startOffset === 0 && focus.endOffset === points.length);
}

export function LessonReading({ sources, presentation, stepId, onPresented }: {
  sources: readonly ReadingSource[];
  presentation?: ReadingFocus;
  stepId?: string;
  onPresented?: (stepId: string, presentationId: string, ready: boolean) => void;
}) {
  const root = useRef<HTMLElement>(null);
  const valid = validReadingFocus(sources, presentation);
  useEffect(() => {
    if (!presentation || !stepId || !onPresented) return;
    let cancelled = false;
    let paintFrame = 0;
    const layoutFrame = requestAnimationFrame(() => {
      const target = root.current?.querySelector<HTMLElement>('[data-presentation-target="true"]');
      if (!valid || !target || document.visibilityState !== "visible") {
        onPresented(stepId, presentation.id, false);
        return;
      }
      target.scrollIntoView({ behavior: "instant", block: "center", inline: "nearest" });
      // A second frame confirms the committed layout after scroll, not just packet receipt.
      paintFrame = requestAnimationFrame(() => {
        if (cancelled) return;
        const rect = target.getBoundingClientRect();
        const pane = root.current?.getBoundingClientRect();
        const visible = Boolean(target.isConnected && pane && rect.width > 0 && rect.height > 0
          && rect.bottom > Math.max(0, pane.top) && rect.top < Math.min(window.innerHeight, pane.bottom)
          && rect.right > Math.max(0, pane.left) && rect.left < Math.min(window.innerWidth, pane.right)
          && document.visibilityState === "visible");
        onPresented(stepId, presentation.id, visible);
      });
    });
    return () => { cancelled = true; cancelAnimationFrame(layoutFrame); cancelAnimationFrame(paintFrame); };
  }, [presentation, stepId, valid, onPresented]);

  return <aside ref={root} className="lesson-reading" aria-label="Reading">
    <p className="lesson-reading__label">Reading</p>
    {sources.map((source) => {
      const focus = valid && presentation?.sourceId === source.id ? presentation : undefined;
      const points = Array.from(source.text);
      const start = focus ? points.slice(0, focus.startOffset).join("").length : 0;
      const end = focus ? points.slice(0, focus.endOffset).join("").length : 0;
      let searchFrom = 0;
      const renderText = (text: string) => {
        const offset = source.text.indexOf(text, searchFrom);
        searchFrom = offset + text.length;
        if (!focus?.quote || offset < 0 || end <= offset || start >= offset + text.length) return text;
        const localStart = Math.max(0, start - offset);
        const localEnd = Math.min(text.length, end - offset);
        return <>{text.slice(0, localStart)}<mark data-presentation-target="true">{text.slice(localStart, localEnd)}</mark>{text.slice(localEnd)}</>;
      };
      return <article key={source.id} data-source-id={source.id}>
        <h2 data-presentation-target={focus && !focus.quote ? "true" : undefined}>{source.title || "Lesson passage"}</h2>
        <div className="lesson-reading__text">{readingParagraphs(source.text).map((part, index) =>
          <section key={index}>
            {part.label ? <h3>{renderText(part.label)}</h3> : null}
            <p>{renderText(part.text)}</p>
          </section>,
        )}</div>
      </article>;
    })}
  </aside>;
}
