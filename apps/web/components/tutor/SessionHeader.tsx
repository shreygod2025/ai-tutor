"use client";

import React from "react";

/**
 * ADR-028 — the classroom header.
 *
 * Lesson title · "Slide 3 of 9" · model pill · voice pill · status.
 *
 * No End button: the red hang-up in the control bar over the board ends the
 * session.
 *
 * The model and voice pills state the lesson's choice and change nothing: the
 * learner chooses both on the home page before the lesson starts, and a change
 * mid-lesson would end it. The model is named as Shiftora names it (Expert or Fast,
 * `MODEL_LABEL`) and the voice by its speaker, never by a vendor. Both are keyed on
 * the enum members from `LIMITS.enums` through their types, so a member added or
 * renamed in `limits.json` is a compile error, not a pill that reads "undefined".
 */
import { AudioLines, Sparkles } from "lucide-react";
import { type ReactNode } from "react";

import { MODEL_LABEL, selectedVoiceLabel, type TutorPrefs } from "@/lib/prefs";

export interface SessionHeaderProps {
  readonly title: string;
  /** Zero-based; null until a slide is on stage. */
  readonly slideIndex: number | null;
  readonly slideCount: number | null;
  readonly preferences: TutorPrefs | null;
  /** The status / clock line, rendered by the shell. */
  readonly status: ReactNode;
}

/* -------------------------------------------------------------------------- */
/* The model and voice pills                                                   */
/* -------------------------------------------------------------------------- */

export interface PrefsPillsProps {
  readonly preferences: TutorPrefs | null;
  /** Added to the wrapper so a host layout can restyle the pills. */
  readonly className?: string;
}

/**
 * The model pill and the voice pill, read-only. Each reads as "Model: Expert" to a
 * screen reader; on screen the icon stands for the word. The slide classroom header
 * and the continuous lesson top bar both render this.
 */
export function PrefsPills({ preferences, className }: PrefsPillsProps) {
  return (
    <div
      className={className ? `header__pills ${className}` : "header__pills"}
      role="group"
      aria-label="Lesson settings"
    >
      <span className="pill pill--static" data-pref="model">
        <Sparkles size={15} strokeWidth={2.2} aria-hidden="true" />
        <span className="sr-only">Model: </span>
        <span>{preferences === null ? "Model" : MODEL_LABEL[preferences.llmProvider]}</span>
      </span>
      <span className="pill pill--static" data-pref="voice">
        <AudioLines size={15} strokeWidth={2.2} aria-hidden="true" />
        <span className="sr-only">Voice: </span>
        <span>{preferences === null ? "Voice" : selectedVoiceLabel(preferences)}</span>
      </span>
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* The header                                                                  */
/* -------------------------------------------------------------------------- */

export function SessionHeader({
  title,
  slideIndex,
  slideCount,
  preferences,
  status,
}: SessionHeaderProps) {
  const counter =
    slideIndex !== null && slideCount !== null && slideCount > 0
      ? `Slide ${slideIndex + 1} of ${slideCount}`
      : slideCount !== null && slideCount > 0
        ? `${slideCount} slides`
        : null;

  return (
    <header className="classroom__header">
      <div className="header__lesson">
        <span className="header__eyebrow">Live lesson</span>
        <h1 className="header__title" title={title}>{title}</h1>
      </div>
      {counter !== null ? <span className="header__counter" aria-live="polite">{counter}</span> : null}
      <PrefsPills preferences={preferences} />
      <div className="header__status" aria-live="polite">{status}</div>
    </header>
  );
}
