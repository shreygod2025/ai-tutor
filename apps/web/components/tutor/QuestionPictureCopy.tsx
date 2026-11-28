"use client";

/**
 * A small copy of the picture a question is asked on, beside the question (TCY 12 Nov, point
 * 20: "Student must scroll between questions, images and references").
 *
 * The board is one continuous page, so a picture put up early can be far above the question
 * asked on it. The question's line names where its case begins (`caseTop`); when that case
 * is a picture already on the board (`questionPicture`), the board keeps the two in view
 * together if they fit, and otherwise follows the question and stands this copy beside it
 * while the picture is out of view (`pictureCopyPlace`). Tapping the copy enlarges it.
 *
 * It copies a picture the board has already put up and nothing else: the same approved
 * bytes, the same object URL (`prefetchedLessonImage`), never a picture before its time.
 * Its size is the stylesheet's (`.board-question-picture`); its place is written by
 * `BoardViewport` straight onto the element as the board scrolls, never through React.
 */
import React, { forwardRef, useRef } from "react";

import { lessonAssetUrl, prefetchedLessonImage } from "@/lib/media/lessonMedia";

/** A span on screen, in pixels from the top of the board's visible frame. */
export interface ScreenSpan {
  readonly top: number;
  readonly bottom: number;
}

/**
 * Where the copy goes, from the top of the frame: its top edge (`above` false, under the
 * question) or its bottom edge (`above` true, over it), and how tall it may be.
 */
export interface PictureCopyPlace {
  readonly top: number;
  readonly above: boolean;
  readonly maxHeight: number;
}

/**
 * Where the copy of a question's picture stands, or null when it is not wanted: the picture
 * is wholly in view, or the question is not in view (the learner has scrolled away to read).
 * `frameHeight` is the height of the board's visible frame free for it. The copy goes under
 * the question, where nothing is written while the question is open, or over it when there
 * is more room there; it never covers the question's line.
 */
export function pictureCopyPlace(picture: ScreenSpan, line: ScreenSpan, frameHeight: number, gap: number): PictureCopyPlace | null {
  if (picture.top >= 0 && picture.bottom <= frameHeight) return null;
  if (line.bottom <= 0 || line.top >= frameHeight) return null;
  const below = frameHeight - line.bottom - gap * 2;
  const above = line.top - gap * 2;
  if (Math.max(below, above) <= 0) return null;
  return below >= above
    ? { top: line.bottom + gap, above: false, maxHeight: below }
    : { top: line.top - gap, above: true, maxHeight: above };
}

export interface QuestionPictureCopyProps {
  readonly assetId: string;
  readonly alt?: string;
}

/**
 * Rendered hidden; `BoardViewport` shows and places it (`data-shown`, `data-above`, `style`).
 * The enlarged picture is a sibling, so hiding the copy never hides it while it is open.
 */
export const QuestionPictureCopy = forwardRef<HTMLDivElement, QuestionPictureCopyProps>(function QuestionPictureCopy({ assetId, alt }, ref) {
  const dialog = useRef<HTMLDialogElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const src = prefetchedLessonImage(assetId) ?? lessonAssetUrl(assetId);
  const name = alt?.trim() || "Lesson picture";
  return (
    <>
      <div ref={ref} className="board-question-picture" data-shown="false" data-above="false" data-asset-id={assetId}>
        <button ref={opener} type="button" className="board-question-picture__copy" aria-label={`The picture this question is about: ${name}. Enlarge it.`} onClick={() => dialog.current?.showModal()}>
          <span className="board-question-picture__label" aria-hidden="true">The picture</span>
          {/* The board's own picture, already on screen: same-origin, approved bytes. */}
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={src} alt="" draggable={false} />
        </button>
      </div>
      <dialog ref={dialog} className="question-image-dialog" aria-label={name} onClose={() => opener.current?.focus()}>
        <header><strong>{name}</strong><button type="button" onClick={() => dialog.current?.close()} autoFocus aria-label="Close enlarged picture">Close ×</button></header>
        <div tabIndex={0} aria-label="Enlarged picture. Scroll to inspect.">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={src} alt={name} />
        </div>
      </dialog>
    </>
  );
});
