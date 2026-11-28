"use client";

import React, { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { LIMITS, type LlmProvider } from "@tutor/contracts";

import type { DemoLessonOffer } from "@/lib/dev/demoLessonStates";
import { startLesson, type LessonChoice } from "@/lib/dev/startSession";
import {
  DEFAULT_PREFS,
  MODEL_BLURB,
  MODEL_LABEL,
  OFFERED_LLM_PROVIDERS,
  RUMIK_VOICES,
  readPrefs,
  selectedVoice,
  selectedVoiceLabel,
  withVoice,
  writePrefs,
  type TutorPrefs,
} from "@/lib/prefs";

/** A sentence on the chosen model, under the switch. */
const MODEL_EXPLAINER: Readonly<Record<LlmProvider, string>> = {
  anthropic: "Expert explains in more depth and is the one we recommend.",
  deepseek: "Fast replies a little sooner, with shorter explanations.",
};

/** The two ways in: a demo lesson, prepared on the server, or a PDF of one's own. */
const SOURCES = [
  { id: "demo", label: "Demo lesson", blurb: "Starts at once" },
  { id: "upload", label: "Your own PDF", blurb: "Any PDF you have" },
] as const;

type Source = (typeof SOURCES)[number]["id"];

const UPLOAD_BLURB =
  "Any PDF. The tutor reads it, plans the lesson (sections, board points, questions) and teaches it to you. If the PDF links recordings or images, choose those files together with it.";

/** What the picker offers: the lesson PDF, and the recordings and images it links. */
const LESSON_FILE_TYPES = [
  "application/pdf",
  ...LIMITS.session.media.audioMimeTypes,
  ...LIMITS.session.media.imageMimeTypes,
].join(",");

const BYTES_PER_MB = 1_048_576;

/** The upload budget, in whole megabytes, as the page states it to the uploader. */
const MAX_UPLOAD_MB = Math.round(LIMITS.upload.maxBytes / BYTES_PER_MB);

/** Why this file cannot be a lesson plan, or null when it can be tried. */
function uploadProblem(file: File): string | null {
  if (!/\.pdf$/i.test(file.name)) return "That is not a PDF. Choose a lesson plan exported as PDF.";
  if (file.size === 0) return "That file is empty.";
  if (file.size > LIMITS.upload.maxBytes) {
    return `That PDF is ${Math.ceil(file.size / BYTES_PER_MB)} MB. The limit is ${MAX_UPLOAD_MB} MB.`;
  }
  return null;
}

const MAX_MINUTES = LIMITS.session.blueprint.maxDurationSeconds / LIMITS.session.secondsPerMinute;

/** Whether the chosen demo lesson is prepared, as a line under it; nothing when unknown. */
function readiness(lesson: DemoLessonOffer): string | null {
  if (lesson.ready === null) return null;
  return lesson.ready
    ? "Prepared on our server: the lesson starts at once."
    : "Not prepared yet: its first start takes a few minutes while the tutor plans it.";
}

/**
 * The lesson setup card: a demo lesson from the catalogue, or a PDF of one's own, then
 * the learner's name, the tutor's model and its voice. A demo lesson is the first choice
 * whenever the catalogue has one.
 */
export function LessonSetup({ demoLessons }: { demoLessons: readonly DemoLessonOffer[] }) {
  const router = useRouter();
  const hasDemos = demoLessons.length > 0;
  const [source, setSource] = useState<Source>(hasDemos ? "demo" : "upload");
  const [demoId, setDemoId] = useState<string>(demoLessons[0]?.id ?? "");
  const [prefs, setPrefs] = useState<TutorPrefs>({ ...DEFAULT_PREFS });
  const [learnerName, setLearnerName] = useState("");
  const [file, setFile] = useState<File | null>(null);
  /** The recordings and images chosen beside the PDF: they stand in for its links. */
  const [media, setMedia] = useState<File[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement | null>(null);

  const demo = demoLessons.find((lesson) => lesson.id === demoId) ?? demoLessons[0];
  const usingDemo = source === "demo" && demo !== undefined;

  // localStorage is read after mount so the server render and the first client
  // render agree (no hydration mismatch), and `lib/prefs` never sees `window`
  // at import time.
  useEffect(() => {
    setPrefs(readPrefs());
  }, []);

  function choose(next: Partial<TutorPrefs>) {
    setPrefs((current) => {
      const merged = { ...current, ...next };
      writePrefs(merged);
      return merged;
    });
  }

  async function begin() {
    let choice: LessonChoice;
    if (usingDemo) {
      choice = { kind: "demo", id: demo.id };
    } else {
      if (!file) {
        setError("Choose a PDF first.");
        return;
      }
      // The route checks both of these again — this is not the guard, it is the
      // faster answer. Uploading 40 MB to be told the budget is 10 is a minute
      // of a reviewer's time for something the browser already knew.
      const problem = uploadProblem(file);
      if (problem) {
        setError(problem);
        return;
      }
      choice = { kind: "upload", file, media };
    }
    setBusy(true);
    setError(null);
    try {
      const { sessionId } = await startLesson(choice, {
        preferences: {
          llmProvider: prefs.llmProvider,
          ...(prefs.rumikVoice ? { rumikVoice: prefs.rumikVoice } : {}),
        },
        learnerName,
        // Every lesson runs to the session cap; the length picker was removed.
        durationMinutes: MAX_MINUTES,
      });
      router.push(`/session/${sessionId}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start the lesson");
      setBusy(false);
    }
  }

  return (
    <section className="hero" aria-labelledby="hero-title">
      <h2 id="hero-title">Set up your lesson</h2>
      <p className="hero-blurb">
        {hasDemos
          ? "Start a ready-made lesson at once, or upload a PDF of your own."
          : "Upload what you want to learn, then choose how your tutor sounds."}
      </p>

      <div className="hero-controls">
        {hasDemos ? (
          <div className="segmented source-switch" role="radiogroup" aria-label="How to start">
            {SOURCES.map((option) => (
              <button
                key={option.id}
                type="button"
                role="radio"
                aria-checked={source === option.id}
                className={source === option.id ? "segment segment-active" : "segment"}
                onClick={() => {
                  setSource(option.id);
                  setError(null);
                }}
                disabled={busy}
              >
                {option.label}
                <small>{option.blurb}</small>
              </button>
            ))}
          </div>
        ) : null}

        {usingDemo ? (
          <fieldset className="pref-group">
            <legend>
              <label htmlFor="demo-lesson">Choose a demo lesson</label>
            </legend>
            <select
              id="demo-lesson"
              className="lesson-select"
              value={demo.id}
              disabled={busy}
              onChange={(event) => {
                setDemoId(event.target.value);
                setError(null);
              }}
            >
              {demoLessons.map((lesson) => (
                <option key={lesson.id} value={lesson.id}>
                  {lesson.title} · {lesson.subject}
                </option>
              ))}
            </select>
            <article className="demo-card" aria-live="polite" data-demo-lesson={demo.id}>
              <p className="demo-card__meta">
                <span className="demo-card__subject">{demo.subject}</span>
                <span>
                  {demo.level} · about {demo.minutes} min
                </span>
              </p>
              <h3 className="demo-card__title">{demo.title}</h3>
              <p className="demo-card__summary">{demo.summary}</p>
              {readiness(demo) ? (
                <p
                  className={
                    demo.ready ? "demo-card__ready demo-card__ready--yes" : "demo-card__ready"
                  }
                >
                  {readiness(demo)}
                </p>
              ) : null}
            </article>
          </fieldset>
        ) : (
          <fieldset className="pref-group">
            <legend>
              <label htmlFor="lesson-file">Upload your own PDF</label>
            </legend>
            <input
              id="lesson-file"
              ref={fileInput}
              className="lesson-file"
              type="file"
              accept={LESSON_FILE_TYPES}
              multiple
              disabled={busy}
              onChange={(event) => {
                const chosen = Array.from(event.target.files ?? []);
                const pdf = chosen.find((item) => /\.pdf$/i.test(item.name)) ?? chosen[0] ?? null;
                setFile(pdf);
                setMedia(chosen.filter((item) => item !== pdf));
                setError(null);
              }}
            />
            <p className="lesson-blurb">{UPLOAD_BLURB}</p>
            <p className="lesson-facts">
              Up to {MAX_UPLOAD_MB} MB and {LIMITS.materials.maxPdfPages} pages. A new PDF takes a
              few minutes to prepare the first time. The tutor teaches what the document contains
              and says so when a question falls outside it.
            </p>
          </fieldset>
        )}

        <fieldset className="pref-group">
          <legend>
            <label htmlFor="learner-name">Your name</label>
          </legend>
          <input
            id="learner-name"
            className="lesson-text"
            type="text"
            value={learnerName}
            placeholder="Optional — what the tutor calls you"
            maxLength={LIMITS.session.guide.maxTitleChars}
            disabled={busy}
            onChange={(event) => setLearnerName(event.target.value)}
          />
        </fieldset>

        {OFFERED_LLM_PROVIDERS.length > 1 ? (
          <fieldset className="pref-group">
            <legend>Tutor model</legend>
            <div className="segmented" role="radiogroup" aria-label="Tutor model">
              {OFFERED_LLM_PROVIDERS.map((provider) => (
                <button
                  key={provider}
                  type="button"
                  role="radio"
                  aria-checked={prefs.llmProvider === provider}
                  className={prefs.llmProvider === provider ? "segment segment-active" : "segment"}
                  onClick={() => choose({ llmProvider: provider })}
                  disabled={busy}
                >
                  {MODEL_LABEL[provider]}
                  <small>{MODEL_BLURB[provider]}</small>
                </button>
              ))}
            </div>
          </fieldset>
        ) : null}
        <p className="model-explainer">{MODEL_EXPLAINER[prefs.llmProvider]}</p>
        <fieldset className="pref-group pref-group--wide">
          <legend>Speaking voice</legend>
          <select
            className="prefs__select"
            aria-label="Voice"
            value={selectedVoice(prefs)}
            disabled={busy}
            onChange={(event) => choose(withVoice(prefs, event.target.value))}
          >
            {RUMIK_VOICES.map((voice) => (
              <option key={voice} value={voice}>
                {selectedVoiceLabel(withVoice(prefs, voice))}
              </option>
            ))}
          </select>
        </fieldset>
      </div>

      <button
        type="button"
        className="start-button"
        onClick={begin}
        disabled={busy}
        aria-busy={busy}
      >
        {busy
          ? usingDemo
            ? "Opening your lesson…"
            : "Planning your lesson…"
          : usingDemo
            ? "Start demo lesson"
            : "Start lesson"}
      </button>
      <p className="hero-note">Your model and voice stay the same for the whole lesson.</p>
      {error ? (
        <p className="error" role="alert">
          {error}
        </p>
      ) : null}
    </section>
  );
}
