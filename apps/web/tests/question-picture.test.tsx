/**
 * TCY 12 Nov, point 20: "Student must scroll between questions, images and references".
 *
 * A question asked on a picture names where the picture begins (`caseTop`, the picture's
 * frame `y`, `ContinuousBoard.top_of`). While the question is home the camera keeps the two
 * in view together when they fit; when they do not, it follows the question, and a small
 * copy of the picture stands beside it while the picture is out of view.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { LIMITS } from "@tutor/contracts";

import { cameraFocus, heldAim, questionPicture } from "@/components/tutor/BoardViewport";
import { pictureCopyPlace, QuestionPictureCopy } from "@/components/tutor/QuestionPictureCopy";
import { commandBounds, type NativeShape } from "@/lib/canvas/NativeSvgAdapter";
import { lessonAssetUrl } from "@/lib/media/lessonMedia";

const ASSET = "0123456789abcdef0123456789abcdef";
const SIZE = 25;

function note(id: string, y: number, committedAtMs: number, text = id, batchId = id): NativeShape {
  return { id, batchId, committedAtMs, command: { op: "text", x: 64, y, text, fontSize: SIZE } };
}

/** A question row asked on the case that begins at board y `caseTop` (`ContinuousBoard.write`). */
function asked(id: string, y: number, committedAtMs: number, caseTop: number, batchId = id): NativeShape {
  const line = note(id, y, committedAtMs, `Question: ${id}`, batchId);
  return { ...line, command: { ...line.command, caseTop } as NativeShape["command"] };
}

/** A lesson picture as `ContinuousBoard.diagram("image")` puts it up. */
const picture: NativeShape = {
  id: "picture", batchId: "picture", committedAtMs: 0,
  command: { op: "image", assetId: ASSET, x: 64, y: 400, w: 1152, h: 540, alt: "Bar chart of rainfall by month" },
};

describe("the picture a question is asked on", () => {
  const between = note("notes", 1100, 1, "What the chart shows");

  it("is the lesson image drawn at the caseTop its question line names, above the line", () => {
    const question = asked("q", 1810, 10_000, 400);
    expect(questionPicture(question, [picture, between, question])).toBe(picture);
  });

  it("is nothing for a question on words, a line asked on nothing, or a picture below the line", () => {
    const caseLine = note("case", 900, 0, "An image shows a bar chart");
    expect(questionPicture(asked("q", 1810, 10_000, 900), [picture, caseLine, asked("q", 1810, 10_000, 900)])).toBeNull();
    expect(questionPicture(note("plain", 1810, 10_000), [picture, between])).toBeNull();
    const above = asked("q", 310, 10_000, 400);
    expect(questionPicture(above, [picture, above])).toBeNull();
  });

  it("travels with the camera's hold, with the question's rows, and only on a picture", () => {
    const first = asked("q-1", 1810, 10_000, 400, "question");
    const second = asked("q-2", 1850, 10_001, 400, "question");
    const focus = cameraFocus([picture, between, first, second], 12_000);
    expect(focus).toMatchObject({ hold: true, shapeId: "q-2" });
    expect(focus.picture).toBe(picture);
    const rows = [commandBounds(first.command)!, commandBounds(second.command)!];
    expect(focus.question?.y).toBe(rows[0].y);
    expect((focus.question?.y ?? 0) + (focus.question?.h ?? 0)).toBe(rows[1].y + rows[1].h);

    const caseLine = note("case", 900, 0, "An image shows a bar chart");
    const onWords = cameraFocus([caseLine, between, asked("w", 1810, 10_000, 900)], 12_000);
    expect(onWords).toMatchObject({ hold: true, picture: null, question: null });
  });
});

describe("what the camera keeps in view while a question on a picture is home", () => {
  const question = asked("q", 1810, 10_000, 400);
  const focus = cameraFocus([picture, question], 12_000);

  it("keeps the picture and the question together when they fit", () => {
    expect(heldAim(focus, true)).toEqual({ box: focus.box, together: true });
  });

  it("follows the question alone when they do not, so the copy can stand beside it", () => {
    expect(heldAim(focus, false)).toEqual({ box: focus.question, together: false });
  });

  it("changes nothing for a case in words, or for a line that holds nothing", () => {
    const caseLine = note("case", 900, 0, "An image shows a bar chart");
    const onWords = cameraFocus([caseLine, asked("w", 1810, 10_000, 900)], 12_000);
    expect(heldAim(onWords, false)).toEqual({ box: onWords.box, together: true });
    const free = cameraFocus([note("free", 310, 0)], 1);
    expect(heldAim(free, false)).toEqual({ box: free.box, together: false });
  });
});

describe("where the copy stands", () => {
  const gap = LIMITS.canvas.cameraPadding / 4;
  const frame = 600;

  it("is not wanted while the picture itself is in view", () => {
    expect(pictureCopyPlace({ top: 20, bottom: 310 }, { top: 340, bottom: 390 }, frame, gap)).toBeNull();
  });

  it("stands under the question, where nothing is written while it is open, when the picture is out of view", () => {
    expect(pictureCopyPlace({ top: -900, bottom: -310 }, { top: 150, bottom: 190 }, frame, gap))
      .toEqual({ top: 190 + gap, above: false, maxHeight: frame - 190 - gap * 2 });
    // A picture partly in view is out of view: the whole of it is in the copy.
    expect(pictureCopyPlace({ top: -200, bottom: 100 }, { top: 150, bottom: 190 }, frame, gap)).not.toBeNull();
  });

  it("hangs over the question when there is more room there, never over its line", () => {
    const place = pictureCopyPlace({ top: -900, bottom: -310 }, { top: 480, bottom: 520 }, frame, gap);
    expect(place).toEqual({ top: 480 - gap, above: true, maxHeight: 480 - gap * 2 });
  });

  it("is not shown while the learner has scrolled the question out of view", () => {
    expect(pictureCopyPlace({ top: -900, bottom: -310 }, { top: -100, bottom: -60 }, frame, gap)).toBeNull();
    expect(pictureCopyPlace({ top: 900, bottom: 1300 }, { top: 700, bottom: 740 }, frame, gap)).toBeNull();
  });
});

describe("the copy itself", () => {
  it("copies the board's own picture by its asset route, hidden until the board places it", () => {
    const html = renderToStaticMarkup(<QuestionPictureCopy assetId={ASSET} alt="Bar chart of rainfall by month" />);
    expect(html).toContain('data-shown="false"');
    expect(html).toContain(`src="${lessonAssetUrl(ASSET)}"`);
    expect(html.match(/<img /g)).toHaveLength(2); // the copy and its enlargement, the same bytes
    expect(html.match(/src="[^"]+"/g)?.every((src) => src === `src="${lessonAssetUrl(ASSET)}"`)).toBe(true);
    expect(html).toContain("Bar chart of rainfall by month");
    expect(html).toContain("Enlarge it.");
  });
});
