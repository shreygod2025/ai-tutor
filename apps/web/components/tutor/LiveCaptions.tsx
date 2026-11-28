"use client";

import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { LIMITS, type CaptionEnvelope, type CaptionSpeaker } from "@tutor/contracts";
import { captionPages, type CaptionPage } from "./captionLayout";

export interface CaptionEntry {
  utteranceId: string;
  speaker: CaptionSpeaker;
  text: string;
  final: boolean;
}

/** The caption of the utterance being spoken, as the browser holds it: what `offset` is read against. */
export interface HeldCaption {
  readonly utteranceId: string;
  readonly text: string;
}

/**
 * The whole caption an update stands for, and the caption to hold for the next one.
 *
 * Without `offset`, `text` is the whole caption. With it, `text` replaces the held caption
 * of its utterance from that code point on, so an update that arrives twice gives the same
 * caption. One that cannot be placed (no caption of its utterance held, or an offset past
 * it) gives null and changes nothing: the final caption, always whole, puts the line right.
 * The held caption never shrinks while its utterance is spoken, as `upsertCaption` never
 * rewinds a line, and is let go with its final caption.
 */
export function placeCaption(
  held: HeldCaption | null,
  update: Pick<CaptionEnvelope, "utteranceId" | "text" | "final" | "offset">,
): { readonly text: string | null; readonly held: HeldCaption | null } {
  let text: string | null = update.text;
  if (update.offset !== undefined) {
    const base = held !== null && held.utteranceId === update.utteranceId ? Array.from(held.text) : null;
    text = base !== null && update.offset <= base.length
      ? base.slice(0, update.offset).join("") + update.text
      : null;
  }
  if (text === null) return { text, held };
  const same = held !== null && held.utteranceId === update.utteranceId;
  if (update.final) return { text, held: same ? null : held };
  if (same && text.length < held.text.length) return { text, held };
  return { text, held: { utteranceId: update.utteranceId, text } };
}

export function upsertCaption(
  entries: readonly CaptionEntry[],
  incoming: CaptionEntry,
): CaptionEntry[] {
  const existingIndex = entries.findIndex(
    (entry) => entry.utteranceId === incoming.utteranceId,
  );
  const next = [...entries];
  if (existingIndex === -1) next.push(incoming);
  else {
    const previous = next[existingIndex];
    // Late interim packets must never rewind a line or revive a finished utterance.
    if (!incoming.final && (previous.final || incoming.text.length < previous.text.length)) return next;
    next[existingIndex] = incoming;
  }
  return next.slice(-LIMITS.datachannel.captionHistoryMaxItems);
}

/**
 * The words a viewer can read at a glance: the tail of the utterance, the way a
 * broadcast caption rolls, instead of a growing paragraph.
 */
export function captionTail(text: string, words = LIMITS.datachannel.captionTailWords): string {
  const tokens = text.trim().split(/\s+/).filter((token) => token !== "");
  return tokens.slice(-words).join(" ");
}

/** Keep a subtitle page fixed as words arrive; roll only when the page is full. */
export function captionPage(text: string, words = LIMITS.datachannel.captionTailWords): string {
  const tokens = text.trim().split(/\s+/).filter(Boolean);
  const start = Math.floor(Math.max(0, tokens.length - 1) / words) * words;
  return tokens.slice(start, start + words).join(" ");
}

export interface LiveCaptionsProps {
  entries: readonly CaptionEntry[];
  status: CaptionStatus;
}

export type CaptionStatus = "waiting" | "available" | "unavailable";

function speakerLabel(speaker: CaptionSpeaker): string {
  return speaker === "tutor" ? "Tutor" : "You";
}

interface CaptionMetrics {
  width: number;
  font: string;
  lineHeight: number;
  measure: (text: string) => number;
}

interface VisiblePage extends CaptionPage {
  key: string;
  contentKey: string;
  final: boolean;
}

function PageWords({ page }: { page: VisiblePage }) {
  return page.words.map((word, index) => (
    <React.Fragment key={page.start + index}>
      {index > 0 ? " " : null}
      <span className="caption-dock__word">{word}</span>
    </React.Fragment>
  ));
}

/** Audio-paced words with width-aware subtitle pages and visual-only transitions. */
export function LiveCaptions({ entries, status }: LiveCaptionsProps) {
  const newestFinal = entries.findLast((entry) => entry.final);
  // The line follows whoever spoke last: the tutor's words paced to the audio, or the
  // student's final transcript labelled as theirs, so both sides of the lesson are shown.
  const latest = entries.at(-1);
  const current =
    latest?.speaker === "student"
      ? { ...latest, text: `${speakerLabel(latest.speaker)}: ${latest.text}` }
      : entries.findLast((entry) => entry.speaker === "tutor");
  const lineRef = useRef<HTMLDivElement>(null);
  const measureRef = useRef<HTMLSpanElement>(null);
  const previousPage = useRef<VisiblePage | undefined>(undefined);
  const [metrics, setMetrics] = useState<CaptionMetrics | null>(null);
  const [outgoing, setOutgoing] = useState<VisiblePage>();
  const [expiredKey, setExpiredKey] = useState<string>();
  const contentKey = current ? `${current.utteranceId}:${current.text}` : undefined;

  useLayoutEffect(() => {
    const line = lineRef.current;
    const sample = measureRef.current;
    const context = document.createElement("canvas").getContext("2d");
    if (!line || !sample || !context) return;
    let disposed = false;
    const measureLayout = (force = false) => {
      if (disposed) return;
      const style = getComputedStyle(sample);
      const lineStyle = getComputedStyle(line);
      const width = line.clientWidth - parseFloat(lineStyle.paddingLeft) - parseFloat(lineStyle.paddingRight);
      if (width <= 0) return;
      const font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
      const spacing = parseFloat(style.letterSpacing) || 0;
      const lineHeight = parseFloat(style.lineHeight) || parseFloat(style.fontSize);
      context.font = font;
      const cache = new Map<string, number>();
      const measure = (text: string) => {
        let size = cache.get(text);
        if (size === undefined) {
          size = context.measureText(text).width + spacing * text.length;
          cache.set(text, size);
        }
        return size;
      };
      setMetrics(previous => !force && previous?.width === width && previous.font === font
        && previous.lineHeight === lineHeight ? previous : { width, font, lineHeight, measure });
    };
    measureLayout();
    const observer = new ResizeObserver(() => measureLayout());
    observer.observe(line);
    void document.fonts.ready.then(() => measureLayout(true));
    return () => { disposed = true; observer.disconnect(); };
  }, []);

  const page = useMemo<VisiblePage | undefined>(() => {
    if (!current || !contentKey) return undefined;
    const fallbackWords = current.text.trim().split(/\s+/).filter(Boolean);
    const fallbackStart = Math.floor(Math.max(0, fallbackWords.length - 1) / LIMITS.datachannel.captionTailWords)
      * LIMITS.datachannel.captionTailWords;
    const layout = metrics
      ? captionPages(current.text, metrics.width, metrics.measure).at(-1)
      : { start: fallbackStart, words: fallbackWords.slice(fallbackStart) };
    return layout ? { ...layout, key: `${current.utteranceId}:${layout.start}`, contentKey, final: current.final } : undefined;
  }, [current, contentKey, metrics]);

  useLayoutEffect(() => {
    const previous = previousPage.current;
    if (previous && page && previous.key !== page.key && previous.contentKey !== expiredKey) {
      setOutgoing(previous);
    } else if (!page) {
      setOutgoing(undefined);
    }
    previousPage.current = page;
  }, [page, expiredKey]);

  useEffect(() => {
    if (!outgoing) return;
    const timer = setTimeout(() => setOutgoing(undefined), LIMITS.datachannel.captionTransitionMs);
    return () => clearTimeout(timer);
  }, [outgoing]);

  // A finished line stays readable for a moment, then clears like a subtitle would.
  useEffect(() => {
    if (current === undefined || !current.final) return;
    const timer = setTimeout(() => setExpiredKey(contentKey), LIMITS.datachannel.captionFinalHoldMs);
    return () => clearTimeout(timer);
  }, [contentKey, current?.final]);

  const emptyMessage = status === "unavailable"
    ? "Captions are unavailable. Audio will continue."
    : "Captions will appear when speech begins.";
  const showCurrent = page !== undefined && contentKey !== expiredKey;
  const motionStyle = {
    "--caption-transition-duration": `${LIMITS.datachannel.captionTransitionMs}ms`,
    "--caption-word-duration": `${LIMITS.datachannel.captionWordFadeMs}ms`,
    ...(metrics ? { "--caption-block-height": `${metrics.lineHeight * LIMITS.datachannel.captionMaxLines}px` } : {}),
  } as React.CSSProperties;

  return (
    <section className="caption-dock" aria-label="Live captions" data-caption-status={status} style={motionStyle}>
      <span ref={measureRef} className="caption-dock__text caption-dock__measure" aria-hidden="true" />
      <div ref={lineRef} className="caption-dock__line" aria-hidden="true" data-visible={showCurrent}>
        {outgoing ? <span key={`outgoing-${outgoing.key}`} className="caption-dock__text caption-dock__outgoing">
          <PageWords page={outgoing} />
        </span> : null}
        {page ? (
          <span key={page.key} className="caption-dock__text caption-dock__current" data-final={page.final} data-page-start={page.start}>
            <PageWords page={page} />
          </span>
        ) : null}
      </div>
      <div className="caption-dock__history sr-only" role="log">
        {entries.length === 0 ? (
          <p className="caption-dock__empty" role="status">{emptyMessage}</p>
        ) : entries.map((entry) => (
          <p className="caption-dock__entry" key={entry.utteranceId} data-final={entry.final}>
            <strong className="caption-dock__speaker">{speakerLabel(entry.speaker)}</strong>
            <span>{entry.text}</span>
          </p>
        ))}
      </div>
      <div className="caption-dock__announcement sr-only" aria-live="polite" aria-atomic="false">
        {newestFinal === undefined
          ? null
          : `${speakerLabel(newestFinal.speaker)}: ${newestFinal.text}`}
      </div>
    </section>
  );
}
