"use client";

import React, { useEffect, useId, useState } from "react";
import { LIMITS } from "@tutor/contracts";
import type { QuizJudgement, QuizPrompt } from "@/store/useTutorSessionStore";
import { QuestionMedia } from "./QuestionMedia";
import { questionMediaReady, type LessonMediaEvent, type MediaStatus } from "@/lib/media/lessonMedia";

export interface QuestionResponse { optionId?: string; optionIds?: string[]; text?: string }

export function questionReviewState(judgement: QuizJudgement | null, state: "ready" | "sending" | "sent", disabled: boolean, audioReviewReady = false) {
  const mediaLocked = disabled || (state !== "ready" && judgement === null);
  return {
    answerLocked: disabled || state !== "ready" || judgement !== null,
    mediaLocked,
    audioLocked: mediaLocked || (judgement !== null && !audioReviewReady),
    feedback: judgement === null ? null : {
      accept: "Answer accepted. You can review the question.",
      hint: "Your tutor is offering a hint. Wait for the next attempt to answer again.",
      retry: "This answer needs another try. Your tutor will open a new attempt.",
      correct: "Answer reviewed. Follow your tutor’s correction, then review the question and media.",
    }[judgement.action],
  };
}

/** Mounted by attempt identity, so only a server-issued retry unlocks submission. */
export function ActiveQuestion({ question, disabled, onAnswer, onMediaEvent = async () => false, submissionEnabled = true, tutorConnected = true, judgement = null, audioReviewReady = false, passageInReadingArea = false }: {
  question: QuizPrompt; disabled: boolean; onAnswer: (answer: QuestionResponse) => Promise<boolean>;
  onMediaEvent?: (event: LessonMediaEvent) => Promise<boolean>;
  submissionEnabled?: boolean;
  tutorConnected?: boolean;
  judgement?: QuizJudgement | null;
  audioReviewReady?: boolean;
  passageInReadingArea?: boolean;
}) {
  const bodyId = useId();
  const [collapsed, setCollapsed] = useState(false);
  const [announcement, setAnnouncement] = useState("");
  useEffect(() => { setAnnouncement(`Your turn. ${question.prompt}`); }, [question.prompt]);
  const [selected, setSelected] = useState<string[]>([]);
  const [text, setText] = useState("");
  const [state, setState] = useState<"ready" | "sending" | "sent">("ready");
  const [error, setError] = useState<string | null>(null);
  const [mediaStatuses, setMediaStatuses] = useState<Record<string, MediaStatus>>({});
  const media = question.media ?? [];
  const mediaReady = questionMediaReady(media, mediaStatuses);
  const playingAssetId = Object.keys(mediaStatuses).find((assetId) => mediaStatuses[assetId] === "playing");
  const inputType = question.inputType ?? "single";
  const review = questionReviewState(judgement, state, disabled, audioReviewReady);
  const locked = review.answerLocked;
  const canSubmit = submissionEnabled && mediaReady && (inputType === "text" ? text.trim().length > 0 : selected.length > 0);
  return <section className="active-question" data-collapsed={collapsed} data-judgement={judgement?.action} aria-labelledby="active-question-title">
    <span className="sr-only" aria-live="polite" aria-atomic="true">{announcement}</span>
    <div className="active-question__header"><p className="active-question__eyebrow">{judgement?.action === "accept" ? "Answer accepted" : judgement ? "Answer reviewed" : "Your turn"}</p><button className="active-question__toggle" type="button" aria-expanded={!collapsed} aria-controls={bodyId} onClick={() => setCollapsed(!collapsed)}>{collapsed ? "Return to question" : "Review board"}</button></div>
    <div id={bodyId} hidden={collapsed}>
    <h2 id="active-question-title">{question.prompt}</h2>
    {question.passage && !passageInReadingArea ? <details open><summary>Read the passage</summary><p className="active-question__passage">{question.passage}</p></details> : null}
    {media.map((asset) => <QuestionMedia key={asset.assetId} asset={asset} tutorConnected={tutorConnected} disabled={(asset.kind === "audio" ? review.audioLocked : review.mediaLocked) || (playingAssetId !== undefined && playingAssetId !== asset.assetId && asset.kind === "audio")} onEvent={onMediaEvent} onStatus={(assetId, status) => setMediaStatuses((current) => current[assetId] === status ? current : { ...current, [assetId]: status })} />)}
    {judgement && !audioReviewReady && media.some((asset) => asset.kind === "audio") ? <p className="active-question__review-status" role="status">Audio review unlocks when your tutor finishes feedback.</p> : null}
    <form onSubmit={async (event) => {
      event.preventDefault();
      if (locked || !canSubmit) return;
      setState("sending"); setError(null);
      try {
        const sent = await onAnswer(inputType === "text" ? { text: text.trim() } : inputType === "multi" ? { optionIds: selected } : { optionId: selected[0] });
        if (!sent) throw new Error("Your answer was not sent. Please try again.");
        setState("sent");
      } catch (reason) { setState("ready"); setError(reason instanceof Error ? reason.message : "Could not send your answer."); }
    }}>
      {inputType === "text" ? <textarea aria-label="Your answer" value={text} maxLength={LIMITS.session.slides.maxStudentTextChars} disabled={locked} onChange={(event) => setText(event.target.value)} /> :
        <fieldset disabled={locked}><legend className="sr-only">{inputType === "multi" ? "Select all that apply" : "Choose one answer"}</legend>
          {question.options.map((option) => <label key={option.id} className="active-question__option" data-selected={selected.includes(option.id)}>
            <input type={inputType === "multi" ? "checkbox" : "radio"} name="answer" value={option.id} checked={selected.includes(option.id)} onChange={() => setSelected((current) => inputType === "multi" ? current.includes(option.id) ? current.filter((id) => id !== option.id) : [...current, option.id] : [option.id])} />
            <span>{option.text}</span>
          </label>)}
        </fieldset>}
      <div className="active-question__footer"><span role="status">{review.feedback ?? (state === "sent" ? "Answer sent. Your tutor is reviewing it." : !mediaReady ? Object.values(mediaStatuses).includes("playing") ? "Pause the clip when you are ready to answer." : "Question media must load before you submit." : inputType === "multi" ? "Select all that apply" : "Take your time.")}</span><button type="submit" disabled={locked || !canSubmit}>{judgement ? judgement.action === "accept" ? "Accepted" : "Reviewed" : state === "sending" ? "Sending…" : state === "sent" ? "Submitted" : "Submit answer"}</button></div>
      {error ? <p role="alert">{error}</p> : null}
    </form>
    </div>
  </section>;
}

