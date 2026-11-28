"use client";

/**
 * Dev only: a long lesson written onto the continuous board a block at a time, with no
 * worker, mic or model. It exists to watch the pen write and park, the board follow it
 * down the page, and headings get highlighted and list items ringed.
 * `?every=<ms>` sets the gap between blocks. `?marks=old` then highlights a phrase on a line
 * written long ago, the way the worker's `[[highlight]]` does, and writes a question: the
 * board glances up at the mark and comes back down for the question.
 */
import React, { useEffect, useRef } from "react";
import { notFound } from "next/navigation";
import { LIMITS, type StrokeCommand } from "@tutor/contracts";
import type { CanvasCommandApplier } from "@/lib/canvas/CanvasPort";
import { TutorBoard } from "@/lib/canvas/NativeSvgAdapter";

/** [heading, [note, phrase to highlight, phrase to circle]...] — the shape a compiled lesson sends. */
const SECTIONS: readonly (readonly [string, readonly (readonly [string, string, string])[]])[] = [
  ["Repeat Sentence: One Shot, Two Skills", [["You hear one sentence once, then say it back.", "once", ""], ["It tests Listening and Speaking together.", "", "together"], ["Order matters more than isolated keywords.", "Order", ""]]],
  ["How the Task Works", [["Audio lasts three to nine seconds. No replay.", "No replay", ""], ["The microphone opens when the audio ends.", "", ""], ["You have fifteen seconds to answer.", "", "fifteen seconds"]]],
  ["Scoring: Three Traits", [["Content: words in the correct sequence.", "correct sequence", ""], ["Pronunciation: clear sounds and stress.", "", ""], ["Oral Fluency: smooth, steady rhythm.", "", "smooth"]]],
  ["The Six-Word Anchor Method", [["Listen for where one idea finishes.", "", ""], ["Lock the first five to seven words.", "five to seven words", ""], ["Attach the rest, then speak once, smoothly.", "", "once"]]],
];

interface WrittenLine { x: number; y: number; fontSize: number }

function lesson(): { blocks: StrokeCommand[][]; lines: Map<string, WrittenLine>; end: number } {
  const blocks: StrokeCommand[][] = [];
  const lines = new Map<string, WrittenLine>();
  let y = 64;
  for (const [title, notes] of SECTIONS) {
    // Every heading is highlighted once written, exactly as the worker sends it.
    blocks.push([{ op: "text", x: 64, y: y + 12, text: title, fontSize: 30, marks: [{ kind: "highlight", text: title }] }]);
    y += 73;
    for (const [note, highlight, circle] of notes) {
      const marks = [...(highlight ? [{ kind: "highlight", text: highlight }] : []), ...(circle ? [{ kind: "circle", text: circle }] : [])];
      blocks.push([{ op: "text", x: 64, y: y + 18, text: note, fontSize: 25, color: "#2c718e", ...(marks.length ? { marks } : {}) }]);
      lines.set(note, { x: 64, y: y + 18, fontSize: 25 });
      y += 65;
    }
    y += 30;
  }
  return { blocks, lines, end: y };
}

/** What `ContinuousBoard.mark` publishes: one highlighter stroke, a batch of its own, over a phrase already written. */
function workerHighlight(line: WrittenLine, text: string, phrase: string): StrokeCommand {
  const advance = line.fontSize * LIMITS.canvas.textAdvanceRatio;
  const left = line.x + text.toLowerCase().indexOf(phrase.toLowerCase()) * advance;
  const right = left + phrase.length * advance;
  return { op: "highlight", points: [{ x: left - line.fontSize * 0.1, y: line.y - line.fontSize * 0.3 }, { x: right + line.fontSize * 0.1, y: line.y - line.fontSize * 0.34 }], color: LIMITS.canvas.markHighlightColor, size: Math.max(1, Math.floor(line.fontSize * 0.9)) };
}

/** `?marks=old`: a mark on the first section's last line, then the question the turn ends on. */
function oldMarkThenQuestion(lines: Map<string, WrittenLine>, end: number): StrokeCommand[][] {
  const [, notes] = SECTIONS[0];
  const [text] = notes[notes.length - 1];
  const line = lines.get(text);
  if (!line) return [];
  return [[workerHighlight(line, text, "isolated keywords")], [{ op: "text", x: 64, y: end + 18, text: "Question: which words do you lock first?", fontSize: 25, color: "#2c718e" }]];
}

export default function Page() {
  const applierRef = useRef<CanvasCommandApplier | null>(null);
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const every = Number(params.get("every")) || 2600;
    const { blocks, lines, end } = lesson();
    const extra = params.get("marks") === "old" ? oldMarkThenQuestion(lines, end) : [];
    const timers = [...blocks, ...extra].map((block, blockIndex) => setTimeout(() => {
      applierRef.current?.applyCommands(block.map((command, commandIndex) => ({ command, meta: { batchId: `block-${blockIndex}`, commandIndex, syncEpochUs: "1", audioSegmentId: "dev" } })));
    }, 600 + blockIndex * every));
    return () => timers.forEach(clearTimeout);
  }, []);
  if (process.env.NODE_ENV === "production") notFound();
  return <main className="session continuous-session">
    <div className="lesson-board" style={{ inset: "24px 0 60px" }}>
      <div className="board-title" aria-hidden="true"><strong>Repeat Sentence</strong></div>
      <section className="board"><TutorBoard continuous className="board__engine" onApplierReady={(applier) => { applierRef.current = applier; }} /></section>
    </div>
  </main>;
}
