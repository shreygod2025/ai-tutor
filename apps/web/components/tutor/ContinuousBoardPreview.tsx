"use client";

import React, { useRef, useState } from "react";
import { Menu, Keyboard, Mic, Pause, Volume2, MessageSquare } from "lucide-react";
import { TutorBoard } from "@/lib/canvas/NativeSvgAdapter";
import { CharacterStage } from "@/components/tutor/CharacterStage";
import { ActiveQuestion } from "@/components/tutor/ActiveQuestion";
import { TranscriptDialog } from "@/components/tutor/TranscriptDialog";
import { ChatPanel } from "@/components/tutor/ChatPanel";
import type { CharacterController } from "@/components/tutor/ThreeClockSyncManager";
import { LIMITS, type StrokeCommand } from "@tutor/contracts";

const commands: StrokeCommand[] = [
  {op: "highlight", points: [[60, 52], [LIMITS.canvas.boardWidth / 2, 52]], size: 65, color: "#ffe89a"},
  {op: "text", x: 50, y: 65, text: "Reading: finding the right answer", fontSize: 42},
  {op: "text", x: 58, y: 145, text: "Read for meaning, not matching words.", fontSize: 32},
  {op: "text", x: 58, y: 210, text: "1. Notice the question", fontSize: 30, color: "#2c718e"},
  {op: "rect", x: 58, y: 235, w: 270, h: 112, color: "#2c718e"},
  {op: "text", x: 78, y: 278, text: "What is the writer's\nmain purpose?", fontSize: 28},
  {op: "arrow", x1: 340, y1: 289, x2: 405, y2: 289, color: "#2c718e"},
  {op: "text", x: 425, y: 210, text: "2. Find the evidence", fontSize: 30, color: "#a77020"},
  {op: "rect", x: 425, y: 235, w: 278, h: 112, color: "#c48b28"},
  {op: "text", x: 445, y: 278, text: "Locate the idea.\nRead around it.", fontSize: 28},
  {op: "arrow", x1: 715, y1: 289, x2: 770, y2: 289, color: "#2c718e"},
  {op: "text", x: 795, y: 210, text: "3. Compare", fontSize: 30, color: "#297d70"},
  {op: "rect", x: 790, y: 235, w: 278, h: 112, color: "#297d70"},
  {op: "text", x: 810, y: 278, text: "Check meaning.\nEliminate distractors.", fontSize: 28},
  {op: "text", x: 60, y: 430, text: "A useful reminder", fontSize: 34},
  {op: "highlight", points: [[60, 483], [LIMITS.canvas.boardWidth * 0.56, 483]], size: 34, color: "#ffe89a"},
  {op: "text", x: 60, y: 492, text: "The same idea can be expressed in different words.", fontSize: 30},
  {op: "text", x: 60, y: 620, text: "Look for evidence before choosing an option.", fontSize: 31, color: "#297d70"},
];

/** Explicit fixture preview: no provider session, microphone, or simulated grading. */
export function ContinuousBoardPreview() {
  const character = useRef<CharacterController | null>(null);
  const [chat, setChat] = useState(false);
  const [question, setQuestion] = useState(false);
  return <main className="session continuous-session">
    <header className="lesson-topbar"><div className="lesson-identity"><button className="lesson-icon" aria-label="Show preview question" onClick={() => setQuestion(!question)}><Menu /></button><span className="lesson-brand"><span className="lesson-brand__wordmark">Shiftora.ai</span></span><small style={{color: "#65716c", fontSize: 11}}>Design preview · synthetic notes · no tutor audio</small></div></header>
    <div className="lesson-board"><section className="board"><TutorBoard continuous className="board__engine" onApplierReady={(applier) => applier?.applyCommands(commands.map((command, commandIndex) => ({command, meta: {batchId: commandIndex < 3 ? "preview-intro" : commandIndex < 14 ? "preview-flow" : commandIndex < 17 ? "preview-reminder" : "preview-takeaway", commandIndex, syncEpochUs: "1", audioSegmentId: "preview"}})))} /></section></div>
    {question ? <ActiveQuestion question={{quizId: "preview", stepId: "preview", attemptId: "preview", inputType: "single", prompt: "What should you do before choosing an answer?", options: [{id: "a", text: "Choose the option with matching words."}, {id: "b", text: "Find evidence and compare the meaning."}]}} disabled submissionEnabled={false} tutorConnected={false} onAnswer={async () => false} /> : null}
    <footer className="lesson-dock"><div className="lesson-dock__left"><div className="lesson-avatar"><CharacterStage controllerRef={character} /></div><button className="lesson-icon" aria-label="Toggle transcript" onClick={() => setChat(!chat)}><MessageSquare /></button><button className="lesson-icon" aria-label="Pause unavailable in preview" disabled><Pause /></button><button className="lesson-icon" aria-label="Audio unavailable in preview" disabled><Volume2 /></button></div><section className="caption-dock"><div className="caption-dock__line"><span className="caption-dock__text">Notice how we compare the meaning, even when the passage uses different words.</span></div></section><div className="lesson-dock__right"><button className="lesson-icon" aria-label="Open preview transcript" onClick={() => setChat(!chat)}><Keyboard /></button><button className="lesson-icon lesson-mic" aria-label="Microphone unavailable in preview" disabled><Mic /></button></div></footer>
    {chat ? <TranscriptDialog onClose={() => setChat(false)}><ChatPanel messages={[]} disabled onSend={() => {}} /></TranscriptDialog> : null}
  </main>;
}
