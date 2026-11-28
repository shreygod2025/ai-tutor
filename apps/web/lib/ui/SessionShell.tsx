"use client";

/**
 * Live lesson composition. The ordered lesson cursor belongs to the worker;
 * the student viewport belongs to the board. STROKE_BATCH still passes through
 * the three-clock release gate, and committed ink survives interruptions.
 */
import {
  BargeInEnvelopeSchema,
  DataChannelEnvelopeSchema,
  InitializeSessionResponseSchema,
  LIMITS,
  StudentActionEnvelopeSchema,
  type BargeInEnvelope,
  type CaptionEnvelope,
  type DataChannelEnvelope,
  type EndReason,
  type InitializeSessionResponse,
  type JudgementAction,
  type SessionCostEnvelope,
  type StudentActionEnvelope,
  type StudentActionKind,
} from "@tutor/contracts";
import {
  Room,
  RoomEvent,
  ParticipantKind,
  Track,
  type AudioCaptureOptions,
  type Participant,
  type RemoteParticipant,
  type RemoteTrack,
  type RoomOptions,
} from "livekit-client";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { PrefsPills } from "@/components/tutor/SessionHeader";
import { MODEL_LABEL, selectedVoiceLabel } from "@/lib/prefs";
import { TranscriptDialog } from "@/components/tutor/TranscriptDialog";
import { Board } from "@/components/tutor/Board";
import { DevTracePanel } from "@/components/tutor/DevTracePanel";
import { useDevTraceStore } from "@/store/useDevTraceStore";
import { ActiveQuestion, type QuestionResponse } from "@/components/tutor/ActiveQuestion";
import { QuestionMedia } from "@/components/tutor/QuestionMedia";
import { LessonReading, lessonReading } from "@/components/tutor/LessonReading";
import { TITLE_SUBTITLE_SEPARATOR } from "@/lib/lessonPlan/titleSeparator";
import { prefetchLessonImages, releaseLessonImages, type LessonMediaEvent } from "@/lib/media/lessonMedia";
import { Clock3, Download, LogOut, Menu, MessageSquare, Pause, Play, Volume2, VolumeX } from "lucide-react";
import { CharacterStage } from "@/components/tutor/CharacterStage";
import { uploadRequest, type ChatDraft } from "@/components/tutor/ChatComposer";
import { ChatPanel, reconcileChatCaption, upsertChatMessage, type ChatMessage } from "@/components/tutor/ChatPanel";
import { JoinLessonOverlay } from "@/components/tutor/JoinLessonOverlay";
import { ListeningMic, micCue } from "@/components/tutor/ListeningMic";
import {
  LiveCaptions,
  placeCaption,
  upsertCaption,
  type CaptionEntry,
  type CaptionStatus,
  type HeldCaption,
} from "@/components/tutor/LiveCaptions";
import { UploadButton, type UploadedAsset } from "@/components/tutor/UploadButton";
import { useSession } from "@/components/tutor/SessionProvider";
import {
  audioSegmentClock,
  isSilentSegment,
  ThreeClockSyncManager,
  type CharacterController,
} from "@/components/tutor/ThreeClockSyncManager";
import type { CanvasCommandApplier } from "@/lib/canvas/CanvasPort";
import { inkArrived } from "@/lib/canvas/inkLedger";
import { livekitUrlForPage } from "@/lib/livekit/clientUrl";
import { endCard } from "@/lib/ui/endCard";
import { tutorLog } from "@/lib/ui/log";
import { newCaptionWords } from "@/lib/ui/lipSync";
import { useVoiceLevel, voiceAudio } from "@/lib/ui/useVoiceLevel";
import {
  CONNECTION_STATUS,
  CHECKPOINT,
  selectConnection,
  selectCursor,
  selectLearnerTurn,
  selectQuiz,
  selectQuizJudgement,
  selectTurnState,
  useTutorSessionStore,
  type TurnSignal,
} from "@/store/useTutorSessionStore";

const [LESSON_PREPARING, , LESSON_FAILED] = LIMITS.enums.lessonStatus;

/** Where `app/page.tsx` parked the initialize response for this session. */
function bootKey(sessionId: string): string {
  return `tutor.session.${sessionId}`;
}

/**
 * Why the session could not be loaded, in words for the learner. `retryable` is false when
 * asking again cannot help (no access, no such session, a payload for another session).
 */
export class SessionBootstrapError extends Error {
  constructor(message: string, readonly retryable: boolean) {
    super(message);
    this.name = "SessionBootstrapError";
  }
}

/** Resolve the same-origin form handoff, retaining the development storage path. */
export async function loadSessionBootstrap(
  sessionId: string,
  stored: string | null,
  signal: AbortSignal,
  fetcher: typeof fetch = fetch,
): Promise<InitializeSessionResponse> {
  let payload: unknown;
  if (stored !== null) {
    try { payload = JSON.parse(stored); }
    catch { throw new SessionBootstrapError("The saved lesson could not be read. Please start the lesson again from the home page.", false); }
  } else {
    let response: Response;
    try {
      response = await fetcher(LIMITS.paths.sessionBootstrap.replace("{sessionId}", encodeURIComponent(sessionId)), {
        credentials: "same-origin", cache: "no-store", signal,
      });
    } catch (reason) {
      if (signal.aborted) throw reason;
      throw new SessionBootstrapError("We could not reach your lesson. Check your connection, then refresh this page.", true);
    }
    if (!response.ok) {
      if (response.status === 401 || response.status === 403) throw new SessionBootstrapError("Your lesson access has expired. Please start the lesson again from the home page.", false);
      if (response.status === 404) throw new SessionBootstrapError("This lesson session is no longer available. Please start it again from the home page.", false);
      throw new SessionBootstrapError("Your lesson is temporarily unavailable. Please refresh this page in a moment.", true);
    }
    try { payload = await response.json(); }
    catch { throw new SessionBootstrapError("Your lesson could not be loaded. Please refresh this page or start it again from the home page.", true); }
  }
  if (signal.aborted) throw new DOMException("Lesson loading was cancelled.", "AbortError");
  const checked = InitializeSessionResponseSchema.safeParse(payload);
  if (!checked.success || checked.data.sessionId !== sessionId) {
    throw new SessionBootstrapError("The lesson information does not match this session. Please start it again from the home page.", false);
  }
  return checked.data;
}

/**
 * Ask the bootstrap for the lesson's state every `pollMs` while it is being prepared, and
 * hand each answer to `onBoot`, until the lesson is ready or has failed. A request that did
 * not get through (a dropped connection, a busy server) is asked again at the next tick;
 * one the server refuses for good ends the wait through `onRefused`, so the start card
 * never waits for an answer that cannot come. Aborting `signal` stops it.
 */
export function watchLessonStatus(
  sessionId: string,
  signal: AbortSignal,
  onBoot: (boot: InitializeSessionResponse) => void,
  onRefused: (message: string) => void,
  fetcher: typeof fetch = fetch,
): void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  signal.addEventListener("abort", () => clearTimeout(timer), { once: true });
  const askLater = () => {
    timer = setTimeout(() => {
      loadSessionBootstrap(sessionId, null, signal, fetcher).then(
        (boot) => {
          if (signal.aborted) return;
          onBoot(boot);
          if (boot.lessonStatus?.state === LESSON_PREPARING) askLater();
        },
        (reason: unknown) => {
          if (signal.aborted) return;
          if (reason instanceof SessionBootstrapError && !reason.retryable) onRefused(reason.message);
          else askLater();
        },
      );
    }, LIMITS.session.lessonStatus.pollMs);
  };
  if (!signal.aborted) askLater();
}

const VOICE_CAPTURE_OPTIONS: AudioCaptureOptions = Object.freeze({
  autoGainControl: true,
  channelCount: 1,
  echoCancellation: true,
  noiseSuppression: true,
  voiceIsolation: true,
});

/**
 * The room the learner joins. Each transport is configured with the server's ICE settings
 * at creation: the single-PC join path reconfigures an existing PeerConnection, which some
 * embedded browsers reject before the learner can join. The microphone is published as
 * plain Opus, without RED (`audio/red`): RED repeats each packet inside the next to cover
 * what a UDP path loses, and on a TCP-only media path it only doubles the bytes.
 */
export const ROOM_OPTIONS: RoomOptions = Object.freeze({
  adaptiveStream: true,
  dynacast: true,
  singlePeerConnection: false,
  publishDefaults: Object.freeze({ red: false }),
});

type TutorParticipantLike = {
  readonly identity?: string;
  readonly kind?: ParticipantKind;
};

export function isTutorParticipant(participant: TutorParticipantLike): boolean {
  return participant.identity === "tutor-bot" || participant.kind === ParticipantKind.AGENT;
}

type FailedRoomLike = {
  readonly localParticipant: {
    readonly trackPublications: ReadonlyMap<
      unknown,
      { readonly track?: { stop: () => void } | null }
    >;
    unpublishTrack: (track: { stop: () => void }) => Promise<unknown> | unknown;
  };
  disconnect: () => Promise<unknown> | unknown;
};

type ControlPublisher = Pick<Room["localParticipant"], "publishData">;

interface ClientPauseOptions {
  readonly participant: ControlPublisher;
  readonly sessionId: string;
  readonly syncEpochUs: string;
  readonly freezeVisuals: () => void;
  readonly invalidateAndPause: (envelope: BargeInEnvelope) => void;
}

/** Publish client cancellation before establishing the local pause boundary. */
export async function beginClientPause(options: ClientPauseOptions): Promise<{
  envelope: BargeInEnvelope;
  published: boolean;
}> {
  const envelope = BargeInEnvelopeSchema.parse({
    kind: "BARGE_IN",
    topic: "tutor.control.v1",
    sessionId: options.sessionId,
    reason: "client_cancel",
    syncEpochUs: options.syncEpochUs,
  });
  let published = true;
  try {
    await options.participant.publishData(new TextEncoder().encode(JSON.stringify(envelope)), {
      reliable: true,
      topic: envelope.topic,
    });
  } catch {
    published = false;
  }
  options.freezeVisuals();
  options.invalidateAndPause(envelope);
  return { envelope, published };
}

/* -------------------------------------------------------------------------- */
/* STUDENT_ACTION, the one browser -> worker envelope                          */
/* -------------------------------------------------------------------------- */

export interface StudentActionFields {
  readonly assetId?: string;
  readonly presentationId?: string;
  readonly quizId?: string;
  readonly optionId?: string;
  readonly optionIds?: string[];
  readonly attemptId?: string;
  readonly stepId?: string;
  readonly slideId?: string;
  readonly text?: string;
}

export interface StudentActionOptions extends StudentActionFields {
  readonly participant: ControlPublisher;
  readonly sessionId: string;
  readonly syncEpochUs: string;
  readonly action: StudentActionKind;
}

/**
 * Same pattern as `beginClientPause`: validate against the shared schema, then
 * publish reliably on the control topic. The schema is the guard — an over-long
 * chat or an action outside `LIMITS.enums.studentActionKind` throws here, before
 * it can reach the worker.
 */
export async function publishStudentAction(options: StudentActionOptions): Promise<{
  envelope: StudentActionEnvelope;
  published: boolean;
}> {
  const envelope = StudentActionEnvelopeSchema.parse({
    kind: "STUDENT_ACTION",
    topic: "tutor.control.v1",
    sessionId: options.sessionId,
    syncEpochUs: options.syncEpochUs,
    action: options.action,
    ...(options.assetId !== undefined ? { assetId: options.assetId } : {}),
    ...(options.presentationId !== undefined ? { presentationId: options.presentationId } : {}),
    ...(options.quizId !== undefined ? { quizId: options.quizId } : {}),
    ...(options.optionId !== undefined ? { optionId: options.optionId } : {}),
    ...(options.optionIds !== undefined ? { optionIds: options.optionIds } : {}),
    ...(options.attemptId !== undefined ? { attemptId: options.attemptId } : {}),
    ...(options.stepId !== undefined ? { stepId: options.stepId } : {}),
    ...(options.slideId !== undefined ? { slideId: options.slideId } : {}),
    ...(options.text !== undefined ? { text: options.text } : {}),
  });
  let published = true;
  try {
    await options.participant.publishData(new TextEncoder().encode(JSON.stringify(envelope)), {
      reliable: true,
      topic: envelope.topic,
    });
  } catch {
    published = false;
  }
  return { envelope, published };
}

export async function cleanupFailedRoom(room: FailedRoomLike): Promise<void> {
  for (const publication of room.localParticipant.trackPublications.values()) {
    const track = publication.track;
    if (track === null || track === undefined) continue;
    try {
      track.stop();
    } catch {
      /* Continue cleaning up the remaining resources. */
    }
    try {
      await room.localParticipant.unpublishTrack(track);
    } catch {
      /* Disconnect still matters. */
    }
  }
  try {
    await room.disconnect();
  } catch {
    /* The failed room is already unusable. */
  }
}

/**
 * Whether the learner-facing chrome shows what the session is costing. It does not: a
 * learner sees the lesson's time, never its price; an operator reads costs on
 * `/admin/costs`.
 *
 * Metering itself is untouched: `SESSION_COST` envelopes are still received and
 * still enforce `LIMITS.cost.maxUsdPerSession` in the worker. This only decides
 * whether the figure is painted on screen. Flip to `true` to restore the meter and
 * the status-line figure together, for a local run.
 */
const SHOW_SESSION_COST = false;

/** The reading pane's share of the workspace, in percent: default and the drag bounds. */
const READING_WIDTH_DEFAULT_PCT = 40;
const READING_WIDTH_MIN_PCT = 20;
const READING_WIDTH_MAX_PCT = 75;
const READING_WIDTH_STORAGE_KEY = "tutor.readingWidth";

const USD = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 3,
  maximumFractionDigits: 3,
});
const INR = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

function formatUsd(value: number): string {
  return USD.format(value);
}

const MS_PER_SECOND = 1000;

/** Where an uploaded image lands on the slide: the default writing band, left side. */
const UPLOAD_IMAGE_W = 460;
/** A lesson recording has no answer gate waiting on its load state. */
const ignoreMediaStatus = (): void => undefined;
const UPLOAD_IMAGE_H = 272;

/** `mm:ss` for the lesson clock; minutes keep growing past 59. */
export function formatElapsed(totalSeconds: number): string {
  const perMinute = LIMITS.session.secondsPerMinute;
  const minutes = Math.floor(totalSeconds / perMinute);
  const seconds = totalSeconds % perMinute;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

function formatInr(value: number): string {
  return INR.format(value);
}

/** What the start card is covering: the lesson before Start, while it starts, or when it cannot go on. */
export interface StartCardState {
  readonly micGranted: boolean;
  /** Start was pressed and the tutor has not been heard yet. */
  readonly starting: boolean;
  readonly voiceUnavailable: boolean;
  readonly lessonFailed: boolean;
}

/**
 * Whether the start card covers the lesson: before Start, while the lesson starts (until the
 * tutor's first word is heard), or when it has to say the lesson cannot go on.
 */
export function startCardShown(card: StartCardState): boolean {
  return !card.micGranted || card.starting || card.voiceUnavailable || card.lessonFailed;
}

/**
 * Nothing is written on the board while the start card covers it (TCY 12 Nov, point 25:
 * "Lesson title appears before the Ready pop-up closes"). The worker writes the lesson's
 * title as the greeting starts, on a silent segment the release gate lets through on
 * arrival, and the card stays up until the tutor is heard, so the title was being written
 * behind it. The board's release is held while the card is up and given back when it goes,
 * unless the learner has paused: the ink waits in its queue, nothing is dropped, and the pen
 * starts with the hello.
 */
export function holdBoardForStartCard(shown: boolean, userPaused: boolean, store = useTutorSessionStore.getState()): void {
  store.setVisualReleasePaused(shown || userPaused);
}

/** The tutor caption last seen, to tell which words the next one adds. */
export interface SeenCaption {
  readonly utteranceId: string;
  readonly text: string;
}

/**
 * The words a caption adds that the learner is hearing now, and the caption to compare the
 * next one with. The worker adds each tutor word to an interim caption as it becomes
 * audible, so those are the words; a learner's caption and a final caption add none (the
 * learner hears themselves, and the final caption comes after the voice).
 */
export function heardCaptionWords(
  seen: SeenCaption | null,
  caption: Pick<CaptionEnvelope, "utteranceId" | "speaker" | "text" | "final">,
): { readonly words: string[]; readonly seen: SeenCaption | null } {
  if (caption.speaker !== "tutor" || caption.final) {
    return { words: [], seen };
  }
  const before = seen?.utteranceId === caption.utteranceId ? seen.text : "";
  return {
    words: newCaptionWords(before, caption.text),
    seen: { utteranceId: caption.utteranceId, text: caption.text },
  };
}

export function SessionShell({ sessionId }: { sessionId: string }) {
  const sessionContext = useSession();
  const router = useRouter();
  const acceptBootstrap = sessionContext.acceptBootstrap;
  /* --- store-backed session state (no envelope ever re-renders this tree) --- */
  const connection = useTutorSessionStore(selectConnection);
  const turnState = useTutorSessionStore(selectTurnState);
  const learnerTurn = useTutorSessionStore(selectLearnerTurn);
  const cursor = useTutorSessionStore(selectCursor);
  const quiz = useTutorSessionStore(selectQuiz);
  const quizJudgement = useTutorSessionStore(selectQuizJudgement);
  const [transcriptOpen, setTranscriptOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);

  /* --- local, presentational -------------------------------------------- */
  const [boot, setBoot] = useState<InitializeSessionResponse | null>(null);
  const [bootLoading, setBootLoading] = useState(true);
  const [micGranted, setMicGranted] = useState(false);
  const [hasExited, setHasExited] = useState(false);
  // The worker ended the lesson (TURN_STATE ended) and closed the room itself: why, and
  // whether the learner can rejoin and carry on. Each reason has its own card.
  const [ended, setEnded] = useState<{ reason?: EndReason; resumable?: boolean } | null>(null);
  // The tutor's voice failed for good: the learner is told so, on the start card,
  // instead of waiting for a hello that cannot come.
  const voiceUnavailable = ended?.reason === "voice_unavailable";
  const [micMuted, setMicMuted] = useState(false);
  const [busy, setBusy] = useState(false);
  const [playbackBusy, setPlaybackBusy] = useState(false);
  const playbackPendingRef = useRef(false);
  const [agentHere, setAgentHere] = useState(false);
  const [lastJudgement, setLastJudgement] = useState<JudgementAction | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [captions, setCaptions] = useState<CaptionEntry[]>([]);
  const [captionStatus, setCaptionStatus] = useState<CaptionStatus>("waiting");
  /**
   * The chat panel's transcript: final captions (both speakers) and the
   * student's typed lines, in the order they happened. Interim captions never
   * land here — they are the subtitle over the board, not the record.
   */
  const [chatLog, setChatLog] = useState<ChatMessage[]>([]);
  const lastChatEpochUsRef = useRef(0);
  const chatDraftRef = useRef<ChatDraft | null>(null);
  const [sessionCost, setSessionCost] = useState<SessionCostEnvelope | null>(null);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [lessonStartedAt, setLessonStartedAt] = useState<number | null>(null);
  const [everConnected, setEverConnected] = useState(false);
  const [voiceStarted, setVoiceStarted] = useState(false);
  useEffect(() => {
    if (connection === CONNECTION_STATUS.connected) setEverConnected(true);
  }, [connection]);
  // Until the tutor's voice starts, a spinner sits in the middle of the board.
  const awaitingVoice = everConnected && !voiceStarted;
  // Start was pressed: every bit of waiting (the microphone, the room, a first-time
  // document being prepared, the tutor joining, its first word) happens on the card,
  // however long it takes. The board appears with the hello. Past startCardMaxSeconds
  // the card says it is taking longer than usual; it never gives way to a blank board.
  const [startTakingLong, setStartTakingLong] = useState(false);
  const startingLesson = micGranted && !voiceStarted && !hasExited && ended === null && error === null;
  useEffect(() => {
    if (!micGranted || voiceStarted) return;
    const timer = window.setTimeout(() => setStartTakingLong(true), LIMITS.session.startCardMaxSeconds * MS_PER_SECOND);
    return () => window.clearTimeout(timer);
  }, [micGranted, voiceStarted]);
  // Dev-only: `__tutorDebug()` in the browser console answers "why is the board
  // blank?" without a debugger — audio element state, queued ink, last barge-in,
  // and how many shapes the SVG board actually holds.
  useEffect(() => {
    if (process.env.NODE_ENV === "production" || typeof window === "undefined") {
      return;
    }
    const debugWindow = window as Window & { __tutorDebug?: () => Record<string, unknown> };
    debugWindow.__tutorDebug = () => {
      const state = useTutorSessionStore.getState();
      const element = audioRef.current;
      return {
        connection: state.connection,
        turnState: state.turnState,
        audio:
          element === null
            ? null
            : {
                paused: element.paused,
                hasTrack: element.srcObject !== null,
                muted: element.muted,
              },
        queuedStrokes: state.strokeQueue.length,
        queuedCues: state.cueQueue.length,
        lastBargeInEpochUs: state.lastBargeInEpochUs,
        boardEngine: document.querySelector(".board")?.getAttribute("data-engine") ?? null,
        boardShapes: document.querySelectorAll(".board__engine [data-shape-id]").length,
        captions: captions.length,
        quiz: state.quiz?.quizId ?? null,
      };
    };
    return () => {
      delete debugWindow.__tutorDebug;
    };
  }, [captions.length]);

  /**
   * Tutor watchdog. `createDispatch` succeeding at initialize only means the SFU
   * accepted the request; handing it to a worker can still fail silently (a
   * worker restart, a load flap). Then the student sits in a room with the mic
   * open and nobody there. If no tutor participant has shown up after
   * `LIMITS.session.tutorJoinTimeoutSeconds`, ask for one again — a bounded
   * number of times, with the room token as proof of membership. A lesson whose
   * preparation failed is not asked for: no tutor can teach it.
   */
  const [tutorCalls, setTutorCalls] = useState(0);
  useEffect(() => {
    if (boot === null || boot.lessonStatus?.state === LESSON_FAILED || connection !== CONNECTION_STATUS.connected || agentHere) {
      return;
    }
    if (tutorCalls >= LIMITS.session.tutorRedispatchMaxAttempts) {
      return;
    }
    const timer = setTimeout(() => {
      setTutorCalls((count) => count + 1);
      tutorLog.warn("tutor.missing", {
        afterSeconds: LIMITS.session.tutorJoinTimeoutSeconds,
        attempt: tutorCalls + 1,
      });
      void fetch("/api/session/redispatch", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ sessionId: boot.sessionId, livekitToken: boot.livekitToken }),
      })
        .then(async (response) => {
          tutorLog.info("tutor.redispatch", {
            status: response.status,
            body: await response.text(),
          });
        })
        .catch((reason: unknown) => {
          tutorLog.error("tutor.redispatch_failed", { reason: String(reason) });
        });
    }, LIMITS.session.tutorJoinTimeoutSeconds * MS_PER_SECOND);
    return () => clearTimeout(timer);
  }, [agentHere, boot, connection, tutorCalls]);

  // Lesson clock: starts with the worker's first SESSION_COST (published the moment
  // the tutor's metering starts, before the greeting) and keeps counting through
  // reconnects, so the clock and the cost next to it begin at the same instant.
  useEffect(() => {
    if (lessonStartedAt === null) {
      return;
    }
    const startedAt = lessonStartedAt;
    const tick = () => setElapsedSeconds(Math.floor((Date.now() - startedAt) / MS_PER_SECOND));
    tick();
    const interval = setInterval(tick, MS_PER_SECOND);
    return () => clearInterval(interval);
  }, [lessonStartedAt]);
  const [boardNotes, setBoardNotes] = useState<string[]>([]);
  // The reading pane / notes split is the learner's to drag; the choice is kept
  // per browser so a returning learner finds the board where they left it.
  const [readingWidth, setReadingWidth] = useState<number>(READING_WIDTH_DEFAULT_PCT);
  const [resizing, setResizing] = useState(false);
  const workspaceRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    try {
      const saved = Number(window.localStorage.getItem(READING_WIDTH_STORAGE_KEY));
      if (Number.isFinite(saved) && saved >= READING_WIDTH_MIN_PCT && saved <= READING_WIDTH_MAX_PCT) setReadingWidth(saved);
    } catch {
      // Storage may be blocked; the default split is fine.
    }
  }, []);
  const startResize = useCallback((event: React.PointerEvent<HTMLDivElement>) => {
    const workspace = workspaceRef.current;
    if (workspace === null) return;
    event.preventDefault();
    const handle = event.currentTarget;
    handle.setPointerCapture(event.pointerId);
    setResizing(true);
    let latest = readingWidth;
    const onMove = (move: PointerEvent) => {
      const rect = workspace.getBoundingClientRect();
      const pct = ((move.clientX - rect.left) / rect.width) * 100;
      latest = Math.min(READING_WIDTH_MAX_PCT, Math.max(READING_WIDTH_MIN_PCT, pct));
      setReadingWidth(latest);
    };
    const onUp = () => {
      handle.removeEventListener("pointermove", onMove);
      handle.removeEventListener("pointerup", onUp);
      handle.removeEventListener("pointercancel", onUp);
      setResizing(false);
      try {
        window.localStorage.setItem(READING_WIDTH_STORAGE_KEY, String(Math.round(latest)));
      } catch {
        // Quota or privacy mode: the split still applies for this page.
      }
    };
    handle.addEventListener("pointermove", onMove);
    handle.addEventListener("pointerup", onUp);
    handle.addEventListener("pointercancel", onUp);
  }, [readingWidth]);
  const [paused, setPaused] = useState(false);
  const [volumeMuted, setVolumeMuted] = useState(false);
  const [mediaHoldingAudio, setMediaHoldingAudio] = useState(false);
  const mediaPlayingRef = useRef<string | null>(null);
  const mediaAudioRestoreRef = useRef<{ micMuted: boolean; volumeMuted: boolean } | null>(null);

  /* --- the wiring the queues and the clock hang off ---------------------- */
  const applierRef = useRef<CanvasCommandApplier | null>(null);
  const characterRef = useRef<CharacterController | null>(null);
  const roomRef = useRef<Room | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  /**
   * The avatar's halo and mouth follow the tutor's real voice: the subscribed remote
   * audio track is metered, its loudness written to `--voice-level` on the avatar
   * and its spectrum's mouth shape handed to the character controller.
   */
  const avatarRef = useRef<HTMLDivElement | null>(null);
  const [tutorVoiceTrack, setTutorVoiceTrack] = useState<MediaStreamTrack | null>(null);
  useVoiceLevel(tutorVoiceTrack, avatarRef, characterRef);
  /**
   * The tutor's caption as last seen, so each caption's new words (the ones that have
   * just become audible) reach the mouth while the meter cannot hear the voice.
   */
  const spokenCaptionRef = useRef<SeenCaption | null>(null);
  /** The caption of the utterance being spoken: what an update's `offset` is read against. */
  const heldCaptionRef = useRef<HeldCaption | null>(null);

  /**
   * Segments announced by an AUDIO_SYNC_TAG that are not yet audible.
   *
   * This is the honest half of the playhead feed. A tag says a segment EXISTS; it
   * does not make it audible, and the join rule turns on the second fact, not the
   * first. So a tag parks the id here and it is promoted only once the audio
   * element is genuinely playing. Nothing releases while the tab is silent.
   */
  const pendingSegmentsRef = useRef<string[]>([]);
  const pendingBoardNotesRef = useRef(new Map<string, string[]>());
  // User intent must outrank transport events. A speaking state, sync tag, or
  // newly subscribed track may recover playback after an automatic barge-in,
  // but must never undo an explicit Pause press.
  const userPausedRef = useRef(false);

  /* ---------------------------------------------------------------------- */
  /* Audio                                                                   */
  /* ---------------------------------------------------------------------- */

  const flushPlayheads = useCallback(() => {
    const element = audioRef.current;
    if (element === null || element.paused || pendingSegmentsRef.current.length === 0) {
      return;
    }
    const pending = pendingSegmentsRef.current;
    pendingSegmentsRef.current = [];
    for (const audioSegmentId of pending) {
      audioSegmentClock.markPlaying(audioSegmentId);
      const taughtLines = pendingBoardNotesRef.current.get(audioSegmentId) ?? [];
      pendingBoardNotesRef.current.delete(audioSegmentId);
      if (taughtLines.length > 0) {
        setBoardNotes((current) => [...new Set([...current, ...taughtLines])]);
      }
    }
  }, []);

  /** The voice is playing: segments become audible, and a suspended meter context is asked to run. */
  const handleVoicePlaying = useCallback(() => {
    voiceAudio.resume();
    flushPlayheads();
  }, [flushPlayheads]);

  const resumeRemoteAudio = useCallback(() => {
    const element = audioRef.current;
    if (element === null || !element.paused || userPausedRef.current || mediaPlayingRef.current !== null) {
      return;
    }
    void element.play().catch((reason: unknown) => {
      // Autoplay refused. Nothing is released while it stays paused, which is the
      // safe direction: silence with a still board beats ink over silence.
      tutorLog.warn("audio.play_refused", { reason: String(reason) });
    });
  }, []);

  /**
   * The element pausing without anyone asking is always a fault — a stalled track,
   * an autoplay refusal, a browser reclaiming audio focus. On the real path the
   * tutor's voice is one long-lived track, so nothing downstream will start it
   * again on its own and the lesson would run to the end behind a live caption
   * stream with no sound. Recovering here is the last line; the learner's own
   * Pause and a playing clip both own the element and are left alone.
   */
  const handleUnexpectedPause = useCallback(() => {
    if (userPausedRef.current || mediaPlayingRef.current !== null) {
      return;
    }
    tutorLog.warn("audio.unexpected_pause", {});
    resumeRemoteAudio();
  }, [resumeRemoteAudio]);

  /* ---------------------------------------------------------------------- */
  /* Barge-in — docs/reference/board.md's order, exactly                              */
  /* ---------------------------------------------------------------------- */

  /**
   * W1-T20, client side. The six steps, in the order that page gives them:
   *
   *   1. Pause remote audio immediately.                       — here, first
   *   2. Drop queued stroke batches at or before the epoch.    — registerBargeIn
   *   3. Drop queued character cues on the same test.          — registerBargeIn
   *   4. Abort in-flight parse jobs in the worker (ABORT_ALL). — sync manager
   *   5. Character to `listening`.                             — sync manager
   *   6. DO NOT undo committed shapes.                         — see below
   *
   * Steps 4 and 5 are not missing: `registerBargeIn` records the epoch, and
   * `ThreeClockSyncManager` subscribes to it. Zustand notifies synchronously, so
   * they run on this same tick — the work the store cannot see (parse jobs already
   * inside the Web Worker, and the mouth) is done by the component that owns them.
   *
   * STEP 6 IS THE ONE THAT GETS BROKEN, and it is enforced by omission: there is no
   * `applierRef.current.clearBoard()` here and no `deleteShapes()`, and there must
   * never be one. Committed ink is what the student was already taught. Wiping the
   * board because they asked a question turns an interruption into a punishment,
   * and it is the first thing the Client will notice.
   *
   * This is INVALIDATION ONLY. Resume-in-place is Week 3; nothing here replays,
   * rewinds, or restores a cursor.
   */
  const handleBargeIn = useCallback((envelope: BargeInEnvelope) => {
    // 1., but only when the learner asked for silence. The tutor's voice is ONE
    // live WebRTC track: pausing the element discards audio permanently and only
    // an explicit resume signal starts it again. A server barge-in the worker
    // later reconsiders therefore used to silence the rest of the turn while the
    // captions ran on — the "voice cuts out, subtitles keep going" bug. On a real
    // barge-in LiveKit has already stopped sending tutor audio, so the pause buys
    // nothing; on the learner's own Pause press it is the entire point.
    if (userPausedRef.current) {
      audioRef.current?.pause();
    }
    // Segments announced but not yet audible belong to the turn being cut off —
    // their epochs are necessarily earlier than this one. Promoting them when
    // audio resumes would start a clock for a turn that no longer exists.
    pendingSegmentsRef.current = [];
    pendingBoardNotesRef.current.clear();
    // 2 + 3, and the record that keeps late arrivals rejected.
    const dropped = useTutorSessionStore.getState().registerBargeIn(envelope.syncEpochUs);
    tutorLog.info("barge_in", {
      reason: envelope.reason,
      droppedStrokes: dropped.strokes,
      droppedCues: dropped.cues,
    });
    // 4 + 5 run in ThreeClockSyncManager, off that same epoch.
    // 6. Nothing. Deliberately, permanently nothing.
  }, []);

  const handleCaption = useCallback((envelope: CaptionEnvelope) => {
    // An interim tutor caption carries only the words it adds, from `offset`: the whole
    // caption is the one held for its utterance up to there, then those words. It is
    // placed even while paused, so the words after the pause still have their base.
    const placed = placeCaption(heldCaptionRef.current, envelope);
    heldCaptionRef.current = placed.held;
    // Paused means nothing new on screen either: a caption still in flight is dropped.
    if (userPausedRef.current) return;
    if (placed.text === null) {
      tutorLog.warn("caption.unplaced", { utteranceId: envelope.utteranceId, offset: envelope.offset ?? null });
      return;
    }
    const caption: CaptionEntry = {
      utteranceId: envelope.utteranceId,
      speaker: envelope.speaker,
      text: placed.text,
      final: envelope.final,
    };
    // The words just heard move the mouth wherever the browser cannot measure the voice;
    // the controller ignores them while the meter hears it.
    const heard = heardCaptionWords(spokenCaptionRef.current, caption);
    spokenCaptionRef.current = heard.seen;
    if (heard.words.length > 0) characterRef.current?.speakWords(heard.words);
    setCaptionStatus("available");
    setCaptions((entries) => upsertCaption(entries, caption));
    if (caption.final) {
      setChatLog((log) =>
        reconcileChatCaption(log, {
          id: `caption:${caption.utteranceId}`,
          speaker: caption.speaker,
          text: caption.text,
          source: "voice",
          atMs: Date.now(),
        }),
      );
    }
  }, []);

  /* ---------------------------------------------------------------------- */
  /* The envelope router                                                     */
  /* ---------------------------------------------------------------------- */

  /**
   * One switch, fifteen kinds, and not a single call that draws through a clock
   * it does not own.
   *
   * Everything visual goes into a queue and waits for its audio; everything else
   * is session state. That split is the whole of BP0 §3.4 as seen from the client,
   * and it is why this function can afford to run on the DataChannel callback.
   */
  const routeEnvelope = useCallback(
    (envelope: DataChannelEnvelope) => {
      const store = useTutorSessionStore.getState();
      switch (envelope.kind) {
        case "AUDIO_SYNC_TAG": {
          audioSegmentClock.register(envelope);
          if (isSilentSegment(envelope)) {
            // A board, not speech: nothing will ever play for this segment, so it
            // is audible now. Marking it here (not via the pending list) means a
            // barge-in cannot clear it before it is released and committed. Ink drawn
            // as the tutor speaks rides such a segment too: the worker publishes it when
            // the learner hears its sentence (`speechOut.playoutLeadMs` after the worker's
            // playout reaches it), so drawing it on arrival is drawing it on time.
            audioSegmentClock.markPlaying(envelope.audioSegmentId);
            // Silent for this segment, but proof the worker is mid-lesson: if the
            // element is still paused from an earlier interruption, nothing after
            // this will ever be heard. Resuming is a no-op when it is already playing.
            resumeRemoteAudio();
            return;
          }
          // The segment now EXISTS. It becomes audible in `flushPlayheads`.
          pendingSegmentsRef.current.push(envelope.audioSegmentId);
          // A new segment after an interruption means the tutor has the floor
          // again; un-pause what the barge-in paused. This is audio playback
          // resuming, not the lesson resuming — that is Week 3.
          resumeRemoteAudio();
          flushPlayheads();
          return;
        }
        case "STROKE_BATCH": {
          inkArrived(envelope);
          // A picture's bytes are asked for now, once, while its batch waits for release,
          // so the board puts it up the moment the gate lets it. Fetching is not drawing:
          // nothing is shown before the release rule says so.
          prefetchLessonImages(envelope.commands);
          store.enqueueStrokeBatch(envelope);
          const taughtLines = envelope.commands.flatMap((command) =>
            command.op === "text" && typeof command.text === "string" && command.text.trim() !== ""
              ? [command.text.trim()]
              : [],
          );
          if (taughtLines.length > 0) {
            if (audioSegmentClock.hasStarted(envelope.audioSegmentId)) {
              // A board on a silent segment is audible already (see AUDIO_SYNC_TAG
              // above), so its text is a note now, not when a playhead moves.
              setBoardNotes((current) => [...new Set([...current, ...taughtLines])]);
            } else {
              const pending = pendingBoardNotesRef.current.get(envelope.audioSegmentId) ?? [];
              pendingBoardNotesRef.current.set(envelope.audioSegmentId, [
                ...pending,
                ...taughtLines,
              ]);
            }
          }
          return;
        }
        case "CHARACTER_CUE": {
          store.enqueueCharacterCue(envelope);
          return;
        }
        case "BARGE_IN": {
          handleBargeIn(envelope);
          return;
        }
        case "TURN_STATE": {
          // `listening` says whether the floor is the learner's: the mic shows "Your turn".
          const turn: TurnSignal = envelope;
          store.setTurnState(turn.state, turn.learnerTurn);
          // Any state but a live interruption or the end of the session means the
          // lesson is running and this element should be playing. Resuming only on
          // `speaking` left the audio dead whenever the worker never published a
          // fresh `speaking` — and `agent_state_changed` dedupes, so it often
          // doesn't. `resumeRemoteAudio` is a no-op when the element is already
          // playing or the learner pressed Pause, so the wide net costs nothing
          // and the narrow one cost the rest of the lesson.
          if (envelope.state !== "interrupted" && envelope.state !== "ended") {
            resumeRemoteAudio();
          }
          // The worker says its closing line, publishes this, then closes the room: an
          // ending, not a dropped connection, so it must never read as "you are
          // disconnected". The first one is the lesson's end.
          if (envelope.state === "ended") {
            tutorLog.info("lesson.ended", { reason: envelope.reason ?? null, resumable: envelope.resumable ?? null });
            setEnded((current) => current ?? { reason: envelope.reason, resumable: envelope.resumable });
          }
          return;
        }
        case "SESSION_COST": {
          setSessionCost(envelope);
          setLessonStartedAt((current) => current ?? Date.now());
          return;
        }
        case "LESSON_CURSOR": {
          // The store drops a quiz whose step is over.
          store.setCursor({
            unitId: envelope.unitId,
            stepId: envelope.stepId,
            checkpoint: envelope.checkpoint,
            readingSources: envelope.readingSources,
            presentation: envelope.presentation,
            media: envelope.media,
            lessonTitle: envelope.lessonTitle,
            lessonSubtitle: envelope.lessonSubtitle,
          });
          return;
        }
        case "JUDGEMENT": {
          // Rendered as a NEUTRAL label and nothing else. `praiseAllowed` is
          // computed in the worker after `judge_student_answer`; this side has no
          // congratulation to gate, which is the only safe way to hold that line.
          setLastJudgement(envelope.action);
          store.applyQuizJudgement(envelope);
          return;
        }
        case "CAPTION": {
          handleCaption(envelope);
          return;
        }
        case "QUIZ_PROMPT": {
          store.setQuizPrompt({
            quizId: envelope.quizId,
            attemptId: envelope.attemptId,
            inputType: envelope.inputType,
            slideId: envelope.slideId,
            stepId: envelope.stepId,
            prompt: envelope.prompt,
            options: envelope.options,
            passage: envelope.passage,
            media: envelope.media,
          });
          return;
        }
        case "STUDENT_ACTION": {
          // Browser -> worker only. One coming back is our own echo or another
          // participant's; either way it is not for this side to act on.
          return;
        }
        case "DEV_TRACE": {
          // ADR-041: the worker sends these only with TUTOR_DEV_TRACE. Observation
          // only — it goes to its own store and never touches lesson state.
          useDevTraceStore.getState().apply(envelope);
          return;
        }
        default: {
          // Exhaustiveness. A sixteenth envelope kind is a compile error here.
          const unreachable: never = envelope;
          return unreachable;
        }
      }
    },
    [flushPlayheads, handleBargeIn, handleCaption, resumeRemoteAudio],
  );

  /* ---------------------------------------------------------------------- */
  /* Boot                                                                    */
  /* ---------------------------------------------------------------------- */

  useEffect(() => {
    const controller = new AbortController();
    let stored: string | null = null;
    // Storage can be unavailable in restricted browser modes. The HttpOnly
    // same-origin bootstrap remains usable without persisting room credentials.
    try { stored = sessionStorage.getItem(bootKey(sessionId)); } catch { /* Use authenticated bootstrap. */ }
    setBoot(null);
    setBootLoading(true);
    setError(null);
    void loadSessionBootstrap(sessionId, stored, controller.signal)
      .then((response) => {
        if (controller.signal.aborted) return;
        setBoot(response);
        acceptBootstrap(response);
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Your lesson could not be opened. Please start it again from the home page.");
      })
      .finally(() => { if (!controller.signal.aborted) setBootLoading(false); });
    return () => controller.abort();
  }, [acceptBootstrap, sessionId]);

  // A pinned lesson is loaded, or prepared, by the worker after dispatch, on every lane
  // (a TCY launch, an upload). Until the worker reports it ready, "Start lesson" stays
  // disabled and the bootstrap is asked again every pollMs; a failure replaces the card
  // with the failure instead of a silent room.
  // The poll goes on after Start too: a lesson the worker prepares again when the
  // session opens (a changed compiler, a re-read document) is `preparing` while the
  // card is up, and the card says so until the tutor is heard.
  const lessonStatus = boot?.lessonStatus ?? null;
  const booted = boot !== null;
  useEffect(() => {
    if (!booted || lessonStatus?.state !== LESSON_PREPARING || (micGranted && voiceStarted)) return;
    const controller = new AbortController();
    watchLessonStatus(sessionId, controller.signal, setBoot, setError);
    return () => controller.abort();
  }, [booted, lessonStatus?.state, micGranted, sessionId, voiceStarted]);
  // A failed prepare ends the wait: the worker has left, so the room (and the microphone,
  // if Start was pressed) is let go.
  const lessonFailed = lessonStatus?.state === LESSON_FAILED;
  useEffect(() => {
    if (!lessonFailed) return;
    roomRef.current?.disconnect();
    roomRef.current = null;
  }, [lessonFailed]);
  // The board writes nothing while the start card covers it; the pen starts with the hello.
  const startCard = startCardShown({ micGranted, starting: startingLesson, voiceUnavailable, lessonFailed });
  useEffect(() => {
    holdBoardForStartCard(startCard, userPausedRef.current);
  }, [startCard]);

  /** One teardown for the whole session, however the component goes away. */
  useEffect(() => {
    return () => {
      roomRef.current?.disconnect();
      roomRef.current = null;
      audioSegmentClock.reset();
      pendingSegmentsRef.current = [];
      pendingBoardNotesRef.current.clear();
      // The board's pictures go with the session: their object URLs are let go.
      releaseLessonImages();
      // The voice meter's audio context goes with the session; the next one makes its own.
      voiceAudio.close();
      spokenCaptionRef.current = null;
      heldCaptionRef.current = null;
      useTutorSessionStore.getState().resetSession();
      useDevTraceStore.getState().clear();
    };
  }, []);

  /* ---------------------------------------------------------------------- */
  /* Join                                                                   */
  /* ---------------------------------------------------------------------- */

  const enableMicAndConnect = useCallback(async () => {
    if (boot === null || roomRef.current !== null) {
      return;
    }
    setBusy(true);
    setError(null);
    const store = useTutorSessionStore.getState();
    try {
      // The voice meter's audio context is made and started here, inside the tap: the
      // tutor's track arrives seconds later, outside any gesture, when Safari, iOS and
      // embedded web views would keep a new context suspended until the next tap.
      voiceAudio.resume();
      /*
       * Audio only. The camera is never requested, in either direction — ADR-013
       * makes the character 2D and cue-driven, so there is no media track to ask
       * for and no permission prompt to explain (BP9 §1.2).
       *
       * This call is also the user gesture iOS Safari requires before any audio
       * will play at all (BP9 §7.1), which is why joining hangs off the same tap.
       */
      const permissionStream = await navigator.mediaDevices.getUserMedia({
        audio: VOICE_CAPTURE_OPTIONS,
      });
      // This first capture exists only to obtain permission inside the user's
      // tap (required by mobile Safari). Stop it before LiveKit creates the
      // track that is actually published; otherwise some phones retain an
      // unpublished capture while the tutor waits on a different track.
      for (const track of permissionStream.getTracks()) {
        track.stop();
      }
      setMicGranted(true);
      store.setConnection(CONNECTION_STATUS.connecting);

      const room = new Room(ROOM_OPTIONS);
      roomRef.current = room;

      room.on(RoomEvent.DataReceived, (payload: Uint8Array) => {
        if (payload.byteLength > LIMITS.datachannel.maxEnvelopeBytes) {
          tutorLog.warn("envelope.oversized", { bytes: payload.byteLength });
          return;
        }
        let decoded: unknown;
        try {
          decoded = JSON.parse(new TextDecoder().decode(payload));
        } catch {
          return;
        }
        const parsed = DataChannelEnvelopeSchema.safeParse(decoded);
        if (!parsed.success) {
          // The single most expensive silent failure this app has had: an envelope
          // the worker sent and the browser threw away. Always loud.
          const kind = (decoded as { kind?: unknown } | null)?.kind;
          tutorLog.warn("envelope.rejected", { kind, issues: parsed.error.issues.slice(0, 3) });
          return;
        }
        if (parsed.data.sessionId !== boot.sessionId) {
          tutorLog.warn("envelope.wrong_session", {
            kind: parsed.data.kind,
            sessionId: parsed.data.sessionId,
          });
          return;
        }
        tutorLog.debug("envelope", { kind: parsed.data.kind });
        routeEnvelope(parsed.data);
      });

      // The spinner ends when sound actually arrives: the server's speaker detection
      // fires on the tutor's audio energy, not on a cue the worker sends ahead of playout.
      room.on(RoomEvent.ActiveSpeakersChanged, (speakers: Participant[]) => {
        if (speakers.some((participant) => !participant.isLocal)) setVoiceStarted(true);
      });

      room.on(RoomEvent.TrackSubscribed, (track: RemoteTrack) => {
        tutorLog.info("track.subscribed", { kind: track.kind, sid: track.sid });
        if (track.kind !== Track.Kind.Audio || audioRef.current === null) {
          return;
        }
        track.attach(audioRef.current);
        setTutorVoiceTrack(track.mediaStreamTrack);
        resumeRemoteAudio();
      });

      room.on(RoomEvent.TrackUnsubscribed, (track: RemoteTrack) => {
        if (audioRef.current !== null) {
          track.detach(audioRef.current);
        }
        if (track.kind === Track.Kind.Audio) {
          const ended = track.mediaStreamTrack;
          setTutorVoiceTrack((current) => (current === ended ? null : current));
        }
      });

      const noteAgent = (participant: RemoteParticipant) => {
        tutorLog.info("participant", {
          identity: participant.identity,
          kind: participant.kind,
          tutor: isTutorParticipant(participant),
        });
        if (isTutorParticipant(participant)) setAgentHere(true);
      };
      room.on(RoomEvent.ParticipantConnected, noteAgent);
      room.on(RoomEvent.ParticipantDisconnected, (participant: RemoteParticipant) => {
        if (isTutorParticipant(participant)) {
          setAgentHere([...room.remoteParticipants.values()].some(isTutorParticipant));
        }
      });
      room.on(RoomEvent.Reconnecting, () => store.setConnection(CONNECTION_STATUS.reconnecting));
      room.on(RoomEvent.Reconnected, () => store.setConnection(CONNECTION_STATUS.connected));
      room.on(RoomEvent.Disconnected, (reason?: unknown) => {
        tutorLog.warn("room.disconnected", { reason: String(reason) });
        store.setConnection(CONNECTION_STATUS.disconnected);
        setAgentHere(false);
        setTutorVoiceTrack(null);
        setCaptionStatus("unavailable");
        audioSegmentClock.reset();
        pendingSegmentsRef.current = [];
        pendingBoardNotesRef.current.clear();
      });

      const url = livekitUrlForPage(boot.livekitUrl, window.location);
      tutorLog.info("room.connecting", { url, room: boot.roomName, identity: boot.identity });
      await room.connect(url, boot.livekitToken);
      tutorLog.info("room.connected", {
        participants: [...room.remoteParticipants.values()].map((p) => p.identity),
      });
      await room.localParticipant.setMicrophoneEnabled(true, VOICE_CAPTURE_OPTIONS);
      // A page capturing the microphone may start audio: a context the browser suspended
      // while the permission prompt was open runs again.
      voiceAudio.resume();
      setMicMuted(false);
      store.setConnection(CONNECTION_STATUS.connected);
      for (const participant of room.remoteParticipants.values()) {
        noteAgent(participant);
      }
    } catch (err) {
      const failedRoom = roomRef.current;
      if (failedRoom !== null) {
        await cleanupFailedRoom(failedRoom as unknown as FailedRoomLike);
      }
      store.setConnection(CONNECTION_STATUS.failed);
      setAgentHere(false);
      setCaptionStatus("unavailable");
      const message = err instanceof Error ? err.message : "Could not join the session.";
      tutorLog.error("room.join_failed", { message });
      store.setError({ code: "JOIN_FAILED", message });
      setError(message);
      roomRef.current = null;
    } finally {
      setBusy(false);
    }
  }, [boot, resumeRemoteAudio, routeEnvelope]);

  const toggleMute = useCallback(async () => {
    const room = roomRef.current;
    if (room === null || busy || mediaHoldingAudio) {
      return;
    }
    const next = !micMuted;
    setBusy(true);
    try {
      await room.localParticipant.setMicrophoneEnabled(!next, VOICE_CAPTURE_OPTIONS);
      setMicMuted(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not change the microphone state.");
    } finally {
      setBusy(false);
    }
  }, [busy, micMuted, mediaHoldingAudio]);

  const restoreMediaAudio = useCallback(async () => {
    const saved = mediaAudioRestoreRef.current;
    if (!saved || userPausedRef.current || mediaPlayingRef.current !== null) return;
    const room = roomRef.current;
    const audio = audioRef.current;
    if (!room || !audio) return;
    await room.localParticipant.setMicrophoneEnabled(!saved.micMuted, VOICE_CAPTURE_OPTIONS);
    audio.muted = saved.volumeMuted;
    setMicMuted(saved.micMuted);
    setVolumeMuted(saved.volumeMuted);
    mediaAudioRestoreRef.current = null;
    setMediaHoldingAudio(false);
    resumeRemoteAudio();
  }, [resumeRemoteAudio]);

  const endSession = useCallback(() => {
    setHasExited(true);
    roomRef.current?.disconnect();
    roomRef.current = null;
    audioSegmentClock.reset();
    pendingSegmentsRef.current = [];
    useTutorSessionStore.getState().setConnection(CONNECTION_STATUS.disconnected);
  }, []);

  useEffect(() => {
    if (ended === null) return;
    // Let the last of the goodbye play out of the audio buffer before leaving the room.
    const timer = setTimeout(endSession, LIMITS.session.lessonCompleteLeaveMs);
    return () => clearTimeout(timer);
  }, [ended, endSession]);

  const togglePlayback = useCallback(async () => {
    const audio = audioRef.current;
    const room = roomRef.current;
    if (audio === null || room === null || boot === null || playbackPendingRef.current) return;
    playbackPendingRef.current = true;
    setPlaybackBusy(true);
    setError(null);
    try {
      if (!userPausedRef.current) {
        // Prevent concurrent speaking events from undoing the local cancellation.
        userPausedRef.current = true;
        // Pause is instant on this device: the voice stops, the board freezes and the
        // caption being spoken goes away before anything is sent to the tutor.
        audio.pause();
        useTutorSessionStore.getState().setVisualReleasePaused(true);
        setCaptions((entries) => entries.filter((entry) => entry.final));
        setPaused(true);
        const cancelled = await beginClientPause({
          participant: room.localParticipant,
          sessionId: boot.sessionId,
          syncEpochUs: String(Date.now() * MS_PER_SECOND),
          freezeVisuals: () => useTutorSessionStore.getState().setVisualReleasePaused(true),
          invalidateAndPause: handleBargeIn,
        });
        const result = await publishStudentAction({
          participant: room.localParticipant,
          sessionId: boot.sessionId,
          syncEpochUs: String(Date.now() * MS_PER_SECOND),
          action: "pause",
        });
        setPaused(true);
        if (!cancelled.published || !result.published) {
          setError("Audio is paused on this device, but the tutor could not be paused. Check your connection before resuming.");
        }
        return;
      }
      // Establish browser playback first. If the gesture is refused, leave the
      // worker paused rather than silently consuming the next teaching turn.
      await audio.play();
      userPausedRef.current = false;
      useTutorSessionStore.getState().setVisualReleasePaused(false);
      const result = await publishStudentAction({
        participant: room.localParticipant,
        sessionId: boot.sessionId,
        syncEpochUs: String(Date.now() * MS_PER_SECOND),
        action: "resume",
      });
      if (!result.published) throw new Error("Could not resume your tutor. Check your connection and try again.");
      await restoreMediaAudio();
      setPaused(false);
    } catch (reason) {
      userPausedRef.current = true;
      audio.pause();
      useTutorSessionStore.getState().setVisualReleasePaused(true);
      setPaused(true);
      setError(reason instanceof Error ? reason.message : "Could not change tutor playback. Please try again.");
    } finally {
      playbackPendingRef.current = false;
      setPlaybackBusy(false);
    }
  }, [boot, handleBargeIn, restoreMediaAudio]);

  const toggleVolume = useCallback(() => {
    const audio = audioRef.current;
    if (audio === null) return;
    audio.muted = !audio.muted;
    setVolumeMuted(audio.muted);
  }, []);

  /**
   * Acceptance check 9: the notes as a PDF. The sheet is built on the server from the
   * lesson's plan and this session's checkpoint (`lib/notes/notesForSession.ts`), so the
   * browser only follows the link; the session cookie authorises it. It works during
   * the lesson, with what has been taught so far, and after it.
   */
  const notesHref = LIMITS.paths.sessionNotes.replace("{sessionId}", encodeURIComponent(sessionId));
  const downloadLesson = useCallback(() => {
    const link = document.createElement("a");
    link.href = notesHref;
    link.download = "";
    link.click();
  }, [notesHref]);

  /* ---------------------------------------------------------------------- */
  /* What the student can do                                                */
  /* ---------------------------------------------------------------------- */

  /**
   * Every student gesture goes out through this one function. Not joined yet
   * (no room) is a logged no-op, not an error: the UI is inert before the join
   * tap anyway.
   */
  const sendStudentAction = useCallback(
    async (action: StudentActionKind, fields: StudentActionFields = {}, syncEpochUs = String(Date.now() * MS_PER_SECOND)): Promise<boolean> => {
      const room = roomRef.current;
      if (room === null || boot === null) {
        tutorLog.warn("student_action.no_room", { action });
        return false;
      }
      const result = await publishStudentAction({
        participant: room.localParticipant,
        sessionId: boot.sessionId,
        syncEpochUs,
        action,
        ...fields,
      });
      if (!result.published) {
        tutorLog.warn("student_action.publish_failed", { action });
      } else {
        tutorLog.info("student_action", { action, slideId: fields.slideId ?? null });
      }
      return result.published;
    },
    [boot],
  );

  const handleQuizAnswer = useCallback(async (answer: QuestionResponse) => {
    if (!quiz) return false;
    return sendStudentAction("quiz_answer", { quizId: quiz.quizId, attemptId: quiz.attemptId, stepId: quiz.stepId, ...answer });
  }, [quiz, sendStudentAction]);

  const handleMediaEvent = useCallback(async (event: LessonMediaEvent, fields: StudentActionFields = {}) => {
    if (event.action === "media_play") {
      if (userPausedRef.current || (mediaPlayingRef.current !== null && mediaPlayingRef.current !== event.assetId)) return false;
      const room = roomRef.current;
      const audio = audioRef.current;
      if (!room || !audio) return false;
      mediaAudioRestoreRef.current ??= { micMuted, volumeMuted: audio.muted };
      mediaPlayingRef.current = event.assetId;
      // Local silence is established before waiting for the network or mic API.
      audio.pause();
      audio.muted = true;
      setMediaHoldingAudio(true);
      setMicMuted(true);
      try { await room.localParticipant.setMicrophoneEnabled(false); }
      catch { setError("Could not pause microphone capture for this clip. Retry playback."); return false; }
    }
    const sent = await sendStudentAction(event.action, { ...fields, assetId: event.assetId });
    if (!sent) return false;
    if ((event.action === "media_pause" || event.action === "media_ended" || event.action === "media_error") && mediaPlayingRef.current === event.assetId) {
      mediaPlayingRef.current = null;
      try { await restoreMediaAudio(); }
      catch { setError("The clip stopped, but your microphone could not be restored. Retry the microphone control."); setMediaHoldingAudio(false); return false; }
    }
    return true;
  }, [micMuted, restoreMediaAudio, sendStudentAction]);

  const handleQuestionMedia = useCallback((event: LessonMediaEvent) => handleMediaEvent(event, {
    quizId: quiz?.quizId, attemptId: quiz?.attemptId, stepId: quiz?.stepId,
  }), [handleMediaEvent, quiz]);
  const handleBoardMedia = useCallback((event: LessonMediaEvent) => handleMediaEvent(event, {
    stepId: event.stepId ?? useTutorSessionStore.getState().cursor?.stepId,
  }), [handleMediaEvent]);
  /** The recordings the lesson step on screen works with (LESSON_CURSOR.media). */
  const lessonRecordings = useMemo(
    () => (cursor?.media ?? []).filter((asset) => asset.kind === "audio"),
    [cursor?.media],
  );

  /** A typed line, or an upload's request: shown in the chat panel at once, then published as `chat`. */
  const handleChat = useCallback(
    (text: string, assetId?: string) => {
      // Monotonic within this shell, including two intentional sends in one ms.
      // The worker preserves this stamp in its typed ChatMessage id and caption.
      lastChatEpochUsRef.current = Math.max(Date.now() * MS_PER_SECOND, lastChatEpochUsRef.current + 1);
      const syncEpochUs = String(lastChatEpochUsRef.current);
      const id = `typed:${syncEpochUs}`;
      setChatLog((log) =>
        upsertChatMessage(log, {
          id,
          speaker: "student",
          text,
          source: "typed",
          atMs: Date.now(),
        }),
      );
      void sendStudentAction("chat", assetId === undefined ? { text } : { text, assetId }, syncEpochUs).then((published) => {
        if (published) return;
        setChatLog((log) => log.filter((message) => message.id !== id));
        setError("Your message could not be sent. Check your connection and try again.");
      }).catch(() => {
        setChatLog((log) => log.filter((message) => message.id !== id));
        setError("Your message could not be sent. Please try again.");
      });
    },
    [sendStudentAction],
  );

  /** An uploaded file: an image goes on the board, and the file reaches the tutor
   *  with whatever the student had typed, or a plain request when they typed nothing. */
  const handleUploadedAsset = useCallback((asset: UploadedAsset) => {
    if (asset.mimeType?.startsWith("image/")) applierRef.current?.applyCommands([
      {
        command: {
          op: "image",
          assetId: asset.assetId,
          x: LIMITS.canvas.cameraPadding,
          y: LIMITS.canvas.cameraPadding,
          w: UPLOAD_IMAGE_W,
          h: UPLOAD_IMAGE_H,
          alt: "Student upload",
        },
        meta: {
          batchId: `upload_${asset.assetId}`,
          commandIndex: 0,
          syncEpochUs: String(Date.now() * MS_PER_SECOND),
          audioSegmentId: `upload_${asset.assetId}`,
        },
      },
    ]);
    handleChat(uploadRequest(chatDraftRef.current?.take()), asset.assetId);
  }, [handleChat]);

  /**
   * The learner leaves on purpose: the tutor is told (`leave`, recorded as the learner's
   * own end) before the room is left, so the lesson ends instead of waiting for them to
   * come back as it does after a reload or a dropped network. Told only over a live
   * connection: a reconnecting room would hold the leave until it gives up.
   */
  const leaveLesson = useCallback(async () => {
    if (ended === null && useTutorSessionStore.getState().connection === CONNECTION_STATUS.connected) {
      try {
        await sendStudentAction("leave");
      } catch (reason) {
        tutorLog.warn("lesson.leave_failed", { reason: String(reason) });
      }
    }
    endSession();
  }, [ended, endSession, sendStudentAction]);

  /** The exit button: one confirmation, then the session ends and the homepage opens. */
  const exitLesson = useCallback(() => {
    if (!window.confirm("Leave this lesson and go back to the homepage?")) return;
    void leaveLesson().finally(() => router.replace("/"));
  }, [leaveLesson, router]);

  /** Rejoin: the page loads again, and the session is reopened where the lesson stopped. */
  const rejoinLesson = useCallback(() => window.location.reload(), []);

  // The compiled lesson's title (the topic's name, from the worker's cursor) wins over
  // the launch's, which for an upload is the PDF's first heading.
  const lessonTitle =
    cursor?.lessonTitle ??
    sessionContext.lessonTitle ??
    (cursor === null ? "Preparing your lesson…" : cursor.unitId);
  // The document's own heading, fixed at the top of the board in normal type; an upload
  // carries its subtitle after an em dash.
  const boardTitle = (() => {
    // The planner's title, read from the whole document, wins over the launch's heuristic.
    if (cursor?.lessonTitle) return { main: cursor.lessonTitle, subtitle: cursor.lessonSubtitle ?? "" };
    const [main, ...rest] = lessonTitle.split(TITLE_SUBTITLE_SEPARATOR);
    return { main: main.trim(), subtitle: rest.join(TITLE_SUBTITLE_SEPARATOR).trim() };
  })();

  const statusLine = (
    <>
      <span className="status__state">
        {error ??
          (connection !== CONNECTION_STATUS.connected
            ? connection
            : agentHere
              ? turnState
              : tutorCalls > 0
                ? `calling your tutor again (${tutorCalls}/${LIMITS.session.tutorRedispatchMaxAttempts})`
                : "waiting for your tutor")}
      </span>
      {lastJudgement ? <span className="status__judgement"> · {lastJudgement}</span> : null}
      {lessonStartedAt !== null ? (
        <span className="status__clock"> · {formatElapsed(elapsedSeconds)}</span>
      ) : null}
      {SHOW_SESSION_COST && sessionCost ? (
        <span
          className="status__cost"
          title={`STT ${formatUsd(sessionCost.sttUsd)} · TTS ${formatUsd(sessionCost.ttsUsd)} · LLM ${formatUsd(sessionCost.llmUsd)} · cap ${formatUsd(sessionCost.capUsd)}`}
        >
          {" · "}
          {sessionCost.pricingComplete === false ? "Estimated " : ""}{formatInr(sessionCost.meteredInr)} ({formatUsd(sessionCost.meteredUsd)})
        </span>
      ) : null}
    </>
  );

  const joined = micGranted && connection === CONNECTION_STATUS.connected;
  // The rejoin card is for a lesson that was lost, never for the seconds spent
  // connecting the first time: it needs a connection that existed, or a failure. A lesson
  // that could not be prepared was not lost: its start card says so, with no Rejoin.
  const lostConnection =
    micGranted && !joined && !hasExited && ended === null && !lessonFailed && (everConnected || connection === CONNECTION_STATUS.failed);
  // A lost connection is shown on the same card as an ended lesson, with Rejoin, once the
  // room has stopped trying to reconnect on its own.
  const reconnecting = lostConnection && connection === CONNECTION_STATUS.reconnecting;
  const shownEnd =
    ended !== null && !voiceUnavailable
      ? endCard(ended.reason, ended.resumable)
      : lostConnection && !reconnecting
        ? endCard("disconnected", true)
        : null;
  const handleReadingPresented = useCallback((stepId: string, presentationId: string, ready: boolean) => {
    const active = useTutorSessionStore.getState().cursor;
    if (active?.stepId !== stepId || active.presentation?.id !== presentationId) return;
    void sendStudentAction(ready ? "presentation_ready" : "presentation_error", { stepId, presentationId });
  }, [sendStudentAction]);
  const reading = lessonReading(cursor?.readingSources ?? [], quiz?.passage);

  return (
    <main className="session continuous-session">
      {/* Renders nothing. It is the thing that decides when anything may. */}
      <ThreeClockSyncManager canvasApplierRef={applierRef} characterControllerRef={characterRef} />

      {/*
       * `playsInline` is required or iOS takes the element fullscreen (BP9 §7.2).
       * Playback is driven from code, never autoplay, so the first sound always
       * follows the tap that granted the microphone.
       */}
      <audio
        ref={audioRef}
        playsInline
        autoPlay={false}
        onPlaying={handleVoicePlaying}
        onTimeUpdate={flushPlayheads}
        onPause={handleUnexpectedPause}
      />

      <header className="lesson-topbar">
        <div className="lesson-identity"><button type="button" className="lesson-icon" aria-label="Lesson menu" aria-expanded={menuOpen} onClick={() => setMenuOpen(!menuOpen)}><Menu /></button><span className="lesson-brand"><span className="lesson-brand__wordmark">Shiftora.ai</span></span></div>
        <div className="lesson-topbar__right">
          <div
            className="lesson-meter"
            role="timer"
            aria-label={SHOW_SESSION_COST ? "Lesson time and cost" : "Lesson time"}
            title={SHOW_SESSION_COST ? (sessionCost ? `STT ${formatUsd(sessionCost.sttUsd)} · TTS ${formatUsd(sessionCost.ttsUsd)} · LLM ${formatUsd(sessionCost.llmUsd)} · cap ${formatUsd(sessionCost.capUsd)}` : "Waiting for metered usage") : undefined}
          >
            <Clock3 className="lesson-meter__icon" aria-hidden="true" />
            <span className="lesson-meter__clock">{lessonStartedAt !== null ? formatElapsed(elapsedSeconds) : "--:--"}</span>
            {SHOW_SESSION_COST ? (
              <>
                <span className="lesson-meter__cost">{sessionCost ? `${sessionCost.pricingComplete === false ? "Estimated " : ""}${formatInr(sessionCost.meteredInr)}` : "Cost pending"}</span>
                <span className="lesson-meter__usd">{sessionCost ? formatUsd(sessionCost.meteredUsd) : ""}</span>
              </>
            ) : null}
          </div>
          {sessionContext.preferences && !hasExited ? <PrefsPills className="lesson-prefs" preferences={sessionContext.preferences} /> : null}
          <nav className="lesson-utilities" aria-label="Lesson utilities">
            <button type="button" className="lesson-icon" aria-label="Download lesson notes" onClick={downloadLesson}><Download /></button>
            <button type="button" className="lesson-icon" aria-label="Exit lesson" onClick={exitLesson}><LogOut /></button>
          </nav>
        </div>
      </header>
      {!error && micGranted && !hasExited && connection === CONNECTION_STATUS.connected && !agentHere ? <p className="lesson-reconnect" role="status">Connecting to your tutor…</p> : null}
      {menuOpen ? <aside className="lesson-menu" aria-label="Lesson information"><p className="lesson-menu__eyebrow">Your lesson</p><h1>{lessonTitle}</h1><div role="status">{statusLine}</div>{sessionContext.preferences ? <dl className="lesson-menu__settings"><div><dt>Model</dt><dd>{MODEL_LABEL[sessionContext.preferences.llmProvider]}</dd></div><div><dt>Voice</dt><dd>{selectedVoiceLabel(sessionContext.preferences)}</dd></div></dl> : null}<p>Scroll freely to revisit your notes. Choose Follow tutor to return to the explanation.</p><button type="button" onClick={() => { setTranscriptOpen(true); setMenuOpen(false); }}>Open transcript</button></aside> : null}
      <div
        ref={workspaceRef}
        className="lesson-workspace"
        data-reading={reading.length > 0}
        style={{ "--reading-width": `${readingWidth}%` } as React.CSSProperties}
      >
        {reading.length > 0 ? <LessonReading key={cursor?.stepId} sources={reading} stepId={cursor?.stepId} presentation={cursor?.presentation} onPresented={handleReadingPresented} /> : null}
        {reading.length > 0 ? (
          <div
            className="lesson-divider"
            role="separator"
            aria-orientation="vertical"
            aria-label="Resize the reading pane"
            aria-valuenow={Math.round(readingWidth)}
            aria-valuemin={READING_WIDTH_MIN_PCT}
            aria-valuemax={READING_WIDTH_MAX_PCT}
            data-dragging={resizing}
            onPointerDown={startResize}
          />
        ) : null}
        <section className="lesson-writing" aria-label="Tutor notes and practice">
          {reading.length > 0 ? <p className="lesson-writing__label">Tutor notes</p> : null}
          <div className="lesson-board">
            {startCard ? null : (
              <div className="board-title" aria-hidden="true">
                <strong>{boardTitle.main}</strong>
              </div>
            )}
            <Board applierRef={applierRef} continuous onMediaEvent={handleBoardMedia} />
            <DevTracePanel />
            {awaitingVoice ? <div className="intro-wave" role="status" aria-label="Your tutor is about to speak"><span className="intro-spinner" /></div> : null}
          </div>
          {!quiz && lessonRecordings.length > 0 ? (
            <div className="lesson-recordings" aria-label="Lesson recordings">
              {lessonRecordings.map((asset) => (
                <QuestionMedia key={asset.assetId} asset={asset} disabled={!joined || paused} onEvent={handleBoardMedia} onStatus={ignoreMediaStatus} />
              ))}
            </div>
          ) : null}
          {quiz ? <ActiveQuestion key={`${quiz.quizId}:${quiz.attemptId ?? "legacy"}`} passageInReadingArea={reading.length > 0} question={quiz} judgement={quizJudgement} audioReviewReady={cursor?.stepId === quiz.stepId && cursor?.checkpoint === CHECKPOINT.done} disabled={!joined || paused} onAnswer={handleQuizAnswer} onMediaEvent={handleQuestionMedia} /> : null}
        </section>
      </div>
      <footer className="lesson-dock">
        <div className="lesson-dock__left"><div ref={avatarRef} className="lesson-avatar"><CharacterStage controllerRef={characterRef} /></div>
          <button type="button" className="lesson-icon" aria-label="Toggle transcript" aria-expanded={transcriptOpen} onClick={() => setTranscriptOpen(!transcriptOpen)}><MessageSquare /></button>
          <button type="button" className="lesson-icon" aria-label={paused ? "Resume tutor audio" : "Pause tutor audio"} disabled={!joined || playbackBusy} onClick={() => void togglePlayback()}>{paused ? <Play /> : <Pause />}</button>
          <button type="button" className="lesson-icon" aria-label={volumeMuted ? "Turn tutor sound on" : "Mute tutor sound"} disabled={!joined || mediaHoldingAudio} onClick={toggleVolume}>{volumeMuted ? <VolumeX /> : <Volume2 />}</button>
        </div>
        <LiveCaptions entries={captions} status={captionStatus} />
        <ListeningMic
          cue={micCue({ joined, tutorHere: agentHere, paused, mediaHolding: mediaHoldingAudio, micMuted, turnState, learnerTurn })}
          micMuted={micMuted}
          disabled={busy || !joined || mediaHoldingAudio}
          onToggle={() => void toggleMute()}
        />
      </footer>
      {error && micGranted ? <p className="lesson-error" role="alert">{error}</p> : null}
      {reconnecting ? <div className="lesson-reconnect" role="status"><p>Reconnecting to your lesson…</p></div> : null}
      {shownEnd ? (
        <div className="lesson-complete" role="status" data-end-reason={ended?.reason ?? "disconnected"} data-rejoin={shownEnd.rejoin}>
          <strong>{shownEnd.title}</strong>
          <p>{shownEnd.body}</p>
          <div className="lesson-complete__actions">
            {shownEnd.rejoin ? <button type="button" disabled={busy} onClick={rejoinLesson}>Rejoin lesson</button> : null}
            <button type="button" className={shownEnd.rejoin ? "lesson-complete__secondary" : undefined} onClick={downloadLesson}><Download aria-hidden="true" /> Download notes</button>
          </div>
        </div>
      ) : hasExited && !voiceUnavailable ? <p className="lesson-reconnect" role="status">You have left the lesson. You can still download your notes.</p> : null}
      {transcriptOpen ? <TranscriptDialog onClose={() => setTranscriptOpen(false)}><ChatPanel messages={chatLog} studentLabel={sessionContext.studentFirstName ?? undefined} disabled={!joined} onSend={handleChat} draftRef={chatDraftRef} attachSlot={<UploadButton assetsPath={sessionContext.assetsPath} disabled={!joined} onUploaded={handleUploadedAsset} />} /></TranscriptDialog> : null}

      {startCard ? (
        <JoinLessonOverlay busy={busy} preparing={bootLoading} ready={boot !== null} lessonStatus={lessonStatus} starting={startingLesson} slow={startingLesson && startTakingLong} voiceUnavailable={voiceUnavailable} onRejoin={voiceUnavailable && ended?.resumable === true ? rejoinLesson : undefined} error={error} onStart={() => void enableMicAndConnect()} />
      ) : null}
    </main>
  );
}

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W1-T22): the per-segment playhead                        */
/* -------------------------------------------------------------------------- */
/*
 * `flushPlayheads` above is the Week 1 approximation of the audio clock, and it is
 * an approximation in one specific way: a single LiveKit audio track carries every
 * segment, so the client can tell that SOUND is playing but not WHICH segment is
 * playing. It therefore promotes a segment the moment its tag has arrived AND the
 * element is genuinely unpaused — which is correct at a segment boundary and drifts
 * inside a long one.
 *
 * The replacement is per-segment playback reporting from the worker: a message on
 * the audio topic when a segment's first frame is handed to the encoder. When that
 * exists, delete `pendingSegmentsRef` and call
 *
 *     audioSegmentClock.markPlaying(audioSegmentId)
 *
 * from that report and nowhere else. The rule does not change and must not be
 * relaxed to get a demo moving: mark it when the segment is AUDIBLE — not when its
 * tag arrived, not when the track subscribed, not when `play()` resolved. Marking
 * early is exactly how ink gets ahead of the voice, and that is the one failure a
 * viewer reads as broken.
 */

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W1-T20): local barge-in, ahead of the server             */
/* -------------------------------------------------------------------------- */
/*
 * `handleBargeIn` runs on the SERVER's BARGE_IN envelope. BP9 §4.1 also wants the
 * instant local response — client VAD pausing audio and switching the character to
 * `listening` before the server confirms, then reverting if no BARGE_IN follows
 * because the noise was not speech.
 *
 * That belongs here, calling the same `handleBargeIn` path, and it changes nothing
 * about the six steps: a local guess may drop QUEUED work and pause audio, and it
 * still may not undo committed shapes. Resume-in-place — restoring the lesson
 * cursor and continuing the interrupted unit — is Week 3 and is the worker's
 * business (`docs/reference/agent-worker.md`), not this component's.
 */
