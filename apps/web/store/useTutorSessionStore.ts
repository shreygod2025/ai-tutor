/**
 * W1-T05 — the session store.
 *
 * One Zustand store for the whole tutor session: the session slice (identity,
 * connection, turn state, lesson cursor, error) and the two visual queues that
 * `ThreeClockSyncManager` (W1-T12, `LIMITS.paths.threeClockSyncManager`) drains.
 *
 * The queues are load-bearing, not a convenience. Ink and mouth arrive over the
 * DataChannel ahead of the audio they belong to, so they must sit somewhere until
 * their segment starts playing (`docs/reference/board.md`, "Release rule"). That somewhere
 * is here, which is why the store cannot wait for Week 2.
 *
 * `subscribeWithSelector` is required, not decorative: the sync manager subscribes
 * to queue length outside React's render cycle, and re-rendering a component on
 * every enqueue would put parse-and-apply work back on the thread we moved it off.
 *
 * NO VALUE IS TYPED HERE. Turn states, checkpoints and character states are
 * property lookups on frozen maps derived from `LIMITS.enums`, so a member that
 * disappears from `packages/contracts/limits.json` becomes a compile error rather
 * than a string that silently stops matching.
 */
import {
  LIMITS,
  type CharacterCueEnvelope,
  type CharacterState,
  type Checkpoint,
  type QuizPromptEnvelope,
  type ReadingSource,
  type ReadingFocus,
  type JudgementEnvelope,
  type MediaAsset,
  type StrokeBatchEnvelope,
  type TurnState,
} from "@tutor/contracts";
import { create } from "zustand";
import { subscribeWithSelector } from "zustand/middleware";

/* -------------------------------------------------------------------------- */
/* Enum members, derived — never retyped                                       */
/* -------------------------------------------------------------------------- */

/**
 * Turns a `LIMITS.enums` tuple into `{ member: "member" }` so call sites can write
 * `TURN_STATE.listening` and have TypeScript check that member against limits.json.
 * A bare `"listening"` would keep compiling after the enum changed; this cannot.
 */
function enumMap<T extends string>(members: readonly T[]): { readonly [K in T]: K } {
  const out = {} as { [K in T]: K };
  for (const member of members) {
    out[member] = member;
  }
  return Object.freeze(out);
}

/** `LIMITS.enums.turnState`, addressable by name. */
export const TURN_STATE = enumMap<TurnState>(LIMITS.enums.turnState);

/** `LIMITS.enums.checkpoint`, addressable by name. */
export const CHECKPOINT = enumMap<Checkpoint>(LIMITS.enums.checkpoint);

/** `LIMITS.enums.characterState`, addressable by name. */
export const CHARACTER_STATE = enumMap<CharacterState>(LIMITS.enums.characterState);

/**
 * Client-side transport status. Deliberately NOT in limits.json: it describes the
 * browser's LiveKit connection, which neither the Python worker nor the contracts
 * package ever observes. `turnState` is the shared one, and that one is an enum.
 */
export const CONNECTION_STATUS = enumMap<
  "idle" | "initializing" | "connecting" | "connected" | "reconnecting" | "disconnected" | "failed"
>(["idle", "initializing", "connecting", "connected", "reconnecting", "disconnected", "failed"]);

export type ConnectionStatus = keyof typeof CONNECTION_STATUS;

/* -------------------------------------------------------------------------- */
/* Epoch arithmetic                                                            */
/* -------------------------------------------------------------------------- */

/**
 * `syncEpochUs` crosses the wire as a decimal string because microseconds since the
 * session origin leave the exact-integer range of a JS number, and a rounded epoch
 * means ink that lands on the wrong word. So compare as BigInt, never as Number.
 *
 * Returns `null` when either side is not a valid integer string. Callers read that
 * as "cannot prove this is newer", which is the safe direction for invalidation.
 */
export function compareEpochUs(a: string, b: string): number | null {
  let left: bigint;
  let right: bigint;
  try {
    left = BigInt(a);
    right = BigInt(b);
  } catch {
    return null;
  }
  if (left > right) {
    return 1;
  }
  return left < right ? -1 : 0;
}

/** True only when `epochUs` is strictly later than `thanUs`. Unparseable → false. */
export function isEpochAfter(epochUs: string, thanUs: string): boolean {
  const ordering = compareEpochUs(epochUs, thanUs);
  return ordering !== null && ordering > 0;
}

/* -------------------------------------------------------------------------- */
/* W2-T15 — the character profile (BP11 §4)                                    */
/* -------------------------------------------------------------------------- */

/**
 * BP11 §4.1's `CharacterProfile`, **browser half only**.
 *
 * BP11 lists `voiceId`, `voiceIdHindi` and `gender` on the same record. They are
 * deliberately NOT here. Those three select a Sarvam TTS voice, which is provider
 * configuration: resolving them in the browser would put provider config in
 * browser-reachable code, and the worker is the side that speaks. What the browser
 * legitimately needs is the two things it renders — the artwork and any per-tenant
 * viseme naming — so that is all this type carries.
 *
 * BP11 §4.3: the profile is FIXED for the session. There is no mid-session switch,
 * which is why `setCharacterProfileId` is called once at boot and never again.
 */
export interface CharacterProfile {
  /** `characterProfileId` from the launch payload, or `"default"`. */
  readonly id: string;
  /** Display name. BP11 §4.2's tenant default is "Aria". */
  readonly name: string;
  /**
   * Asset-store id for the artwork, resolved through the server-side asset route.
   * Null on the built-in placeholder, which ships as a static public file.
   */
  readonly artworkAssetId: string | null;
  /**
   * What `CharacterStage` actually puts in `src`. Always a same-origin path —
   * never a bucket URL, so the object stays behind the server (`docs/operations/security.md`
   * step 6, "Never a public URL").
   */
  readonly artworkUrl: string;
  /**
   * BP11 §4.1's optional `visemeMap`: incoming viseme id -> the mouth pose key the
   * character runtime knows. Null means "use the runtime's own table".
   */
  readonly visemeMap: Readonly<Record<string, string>> | null;
}

/**
 * The read path for a stored asset. The same route the board's `image` op uses
 * (`lib/canvas/NativeSvgAdapter.tsx`), because there is exactly one way to read an
 * uploaded object and it goes through the server.
 */
export function characterArtworkUrl(artworkAssetId: string): string {
  return `/api/assets/${encodeURIComponent(artworkAssetId)}`;
}

/**
 * The tutor's face, shipped in `public/`: the rest frame of TCY's viseme sheet,
 * cropped square around the face (`scripts/build-character-sprites.mjs`). Its mouth
 * strip, `teacher-mouths.png`, is cut from the same sheet, which is why only this
 * artwork (`artworkAssetId: null`) gets a moving mouth.
 */
const PLACEHOLDER_ARTWORK_URL = "/teacher-avatar.png";

/**
 * BP11 §4.2's tenant default, used whenever the launch payload carries no
 * `characterProfileId`. Its artwork is the built-in face rather than
 * `artworkAssetId: "character-aria-v1"` from the RFC, because that asset does not
 * exist in the store: the face and its mouth sheet are static files (ADR-020).
 * Pointing the default at an id nothing can serve would render a broken portrait.
 */
export const DEFAULT_CHARACTER_PROFILE: CharacterProfile = Object.freeze({
  id: "default",
  name: "Aria",
  artworkAssetId: null,
  artworkUrl: PLACEHOLDER_ARTWORK_URL,
  visemeMap: null,
});

/**
 * Every profile this build can resolve: the tenant default only — see the
 * INTEGRATION POINT at the foot of this file.
 */
export const CHARACTER_PROFILES: Readonly<Record<string, CharacterProfile>> = Object.freeze({
  [DEFAULT_CHARACTER_PROFILE.id]: DEFAULT_CHARACTER_PROFILE,
});

/**
 * BP11 §4.2, exactly: a missing `characterProfileId` resolves to the tenant default.
 *
 * An id that is present but unknown ALSO resolves to the default — a session must
 * not open with a blank face — but it is a visible fallback, not a silent one: the
 * returned profile keeps the requested `id`, so `data-character-profile` on the
 * rendered stage shows which profile was asked for even when the artwork behind it
 * is still the placeholder.
 */
export function resolveCharacterProfile(characterProfileId: string | null): CharacterProfile {
  if (characterProfileId === null || characterProfileId === "") {
    return DEFAULT_CHARACTER_PROFILE;
  }
  const known = CHARACTER_PROFILES[characterProfileId];
  if (known !== undefined) {
    return known;
  }
  return Object.freeze({ ...DEFAULT_CHARACTER_PROFILE, id: characterProfileId });
}

/* -------------------------------------------------------------------------- */
/* Queues                                                                      */
/* -------------------------------------------------------------------------- */

/** A queued visual plus the moment it arrived, for the skew telemetry in W1-T12. */
export interface QueuedVisual<TEnvelope> {
  readonly envelope: TEnvelope;
  readonly enqueuedAtMs: number;
}

export type QueuedStrokeBatch = QueuedVisual<StrokeBatchEnvelope>;
export type QueuedCharacterCue = QueuedVisual<CharacterCueEnvelope>;

/**
 * How much to take off a queue.
 *
 * `where` exists because the release rule is a *gate*, not a head-of-line rule: a
 * batch is runnable only once its own audio segment has started, and the segment
 * that started may not be the one at the head. The sync manager passes that test
 * in here so non-runnable items stay queued instead of being drained and requeued.
 *
 * `limit` is the per-frame budget — the caller passes `LIMITS.canvas.maxApplyPerFrame`.
 * Omit both to take everything.
 */
export interface DrainOptions<TItem> {
  readonly limit?: number;
  readonly where?: (item: TItem) => boolean;
}

interface DrainResult<TItem> {
  readonly taken: TItem[];
  readonly kept: TItem[];
}

function drainQueue<TItem>(
  queue: readonly TItem[],
  options?: DrainOptions<TItem>,
): DrainResult<TItem> {
  const taken: TItem[] = [];
  const kept: TItem[] = [];
  const limit = options?.limit;
  const where = options?.where;
  for (const item of queue) {
    const withinBudget = limit === undefined || taken.length < limit;
    if (withinBudget && (where === undefined || where(item))) {
      taken.push(item);
    } else {
      kept.push(item);
    }
  }
  return { taken, kept };
}

/**
 * Barge-in invalidation, in the exact sense `docs/reference/board.md` gives it: drop every
 * queued visual whose `syncEpochUs` is **at or before** the barge-in epoch, keep
 * only what is strictly after it. A malformed epoch is dropped — an item we cannot
 * place in time cannot be shown to belong to the student's new turn.
 *
 * This drops QUEUED work only. Committed shapes from segments that already finished
 * are untouched here and must not be undone elsewhere; wiping them turns an
 * interruption into a punishment.
 */
function retainAfter<TEnvelope extends { readonly syncEpochUs: string }>(
  queue: readonly QueuedVisual<TEnvelope>[],
  epochUs: string,
): QueuedVisual<TEnvelope>[] {
  return queue.filter((item) => isEpochAfter(item.envelope.syncEpochUs, epochUs));
}

/* -------------------------------------------------------------------------- */
/* The quiz slice                                                              */
/* -------------------------------------------------------------------------- */

/** The QUIZ_PROMPT currently on screen, minus transport fields. */
export type QuizPrompt = Pick<
  QuizPromptEnvelope,
  "quizId" | "slideId" | "stepId" | "prompt" | "options" | "passage" | "attemptId" | "inputType" | "media"
>;
export type QuizJudgement = Pick<JudgementEnvelope, "turnId" | "stepId" | "action" | "correctness" | "relevance" | "completeness" | "praiseAllowed">;

/* -------------------------------------------------------------------------- */
/* State                                                                       */
/* -------------------------------------------------------------------------- */

export interface LessonCursor {
  readonly unitId: string;
  readonly stepId: string;
  readonly checkpoint: Checkpoint;
  readonly readingSources?: ReadingSource[];
  readonly presentation?: ReadingFocus;
  /** The recordings of the step the learner is on; each gets a play button. */
  readonly media?: MediaAsset[];
  /** The lesson's title and subtitle as its plan states them, when the worker has them. */
  readonly lessonTitle?: string;
  readonly lessonSubtitle?: string;
}

/**
 * What a TURN_STATE says about the floor: the session's state, and with `listening` whether
 * the tutor has handed the floor to the learner (`learnerTurn`).
 */
export interface TurnSignal {
  readonly state: TurnState;
  readonly learnerTurn?: boolean;
}

export interface SessionError {
  readonly code: string;
  readonly message: string;
}

/** What `/api/session/initialize` handed back, minus the token itself. */
export interface SessionIdentity {
  readonly sessionId: string;
  readonly roomName: string;
  readonly tenantId: string;
  readonly syncEpochOriginUs: string;
}

export interface TutorSessionState {
  /* --- session slice ---------------------------------------------------- */
  identity: SessionIdentity | null;
  connection: ConnectionStatus;
  turnState: TurnState;
  /**
   * The tutor has handed the floor to the learner (`TURN_STATE.learnerTurn`): a question of
   * its own is open for their answer, or a task listens for their attempt. Only ever true
   * while `turnState` is `listening`; any other state ends it.
   */
  learnerTurn: boolean;
  cursor: LessonCursor | null;
  error: SessionError | null;

  /* --- character slice (BP11 §6.2; W1 seam closed by W2-T15) ------------- */
  characterState: CharacterState;
  /** `characterProfileId` as the launch payload gave it. Null = tenant default. */
  characterProfileId: string | null;
  /** The resolved profile. NEVER null — a session always has a face. */
  characterProfile: CharacterProfile;

  /* --- queues ------------------------------------------------------------ */
  strokeQueue: readonly QueuedStrokeBatch[];
  cueQueue: readonly QueuedCharacterCue[];
  /** Epoch of the most recent BARGE_IN. Anything at or before it is invalid. */
  lastBargeInEpochUs: string | null;
  /**
   * Release is held without discarding anything: the learner's Pause, or the start card
   * still covering the board (`SessionShell`), so nothing is written before they see it.
   */
  visualReleasePaused: boolean;

  /* --- quiz slice ---------------------------------------------------------- */
  /** The quiz on screen. Cleared when the cursor leaves its step, or on answer. */
  quiz: QuizPrompt | null;
  /** Verdict for the visible attempt only; retry attempts begin without one. */
  quizJudgement: QuizJudgement | null;
  /** Chosen option per quiz, so tapped cards stay chosen and disabled. Client-only. */
  quizAnswers: Readonly<Record<string, string>>;

  /* --- session actions --------------------------------------------------- */
  setIdentity: (identity: SessionIdentity) => void;
  setConnection: (connection: ConnectionStatus) => void;
  /**
   * A TURN_STATE. `learnerTurn` is read with `listening` only: given, it says whose turn it
   * is; absent, the learner's turn stands as it was. Any other state ends their turn.
   */
  setTurnState: (turnState: TurnState, learnerTurn?: boolean) => void;
  setCursor: (cursor: LessonCursor) => void;
  setError: (error: SessionError | null) => void;
  setCharacterState: (characterState: CharacterState) => void;
  /**
   * Called ONCE, at boot, from the initialize response. BP11 §4.3 forbids a
   * mid-session character switch, so there is no second caller — and the id and
   * the resolved profile are set in one action so they cannot drift apart.
   */
  setCharacterProfileId: (characterProfileId: string | null) => void;

  /* --- queue actions ----------------------------------------------------- */
  enqueueStrokeBatch: (envelope: StrokeBatchEnvelope) => void;
  enqueueCharacterCue: (envelope: CharacterCueEnvelope) => void;
  drainStrokeQueue: (options?: DrainOptions<QueuedStrokeBatch>) => QueuedStrokeBatch[];
  drainCueQueue: (options?: DrainOptions<QueuedCharacterCue>) => QueuedCharacterCue[];
  /** Drop queued strokes at or before `epochUs`. Returns how many went. */
  dropStrokesBefore: (epochUs: string) => number;
  /** Drop queued cues at or before `epochUs`. Returns how many went. */
  dropCuesBefore: (epochUs: string) => number;
  /** Both queues at once — what W1-T20's BARGE_IN handler calls. */
  dropBefore: (epochUs: string) => { strokes: number; cues: number };
  /** `dropBefore` plus recording the epoch, so late arrivals stay rejected. */
  registerBargeIn: (epochUs: string) => { strokes: number; cues: number };
  setVisualReleasePaused: (paused: boolean) => void;
  clearQueues: () => void;
  /** Full teardown: back to the initial state, queues included. */
  resetSession: () => void;

  /* --- quiz actions ------------------------------------------------------- */
  setQuizPrompt: (quiz: QuizPrompt | null) => void;
  applyQuizJudgement: (judgement: QuizJudgement) => void;
  /** Record the tapped option. The verdict is the tutor's voice, never this side. */
  answerQuiz: (quizId: string, optionId: string) => void;
}

/**
 * The tutor is listening before it has anything to say, and the cursor has not
 * entered a step until the worker publishes LESSON_CURSOR — hence `null`, rather
 * than a fabricated first step.
 */
const INITIAL_STATE = {
  identity: null,
  connection: CONNECTION_STATUS.idle,
  turnState: TURN_STATE.listening,
  learnerTurn: false,
  cursor: null,
  error: null,
  characterState: CHARACTER_STATE.idle,
  characterProfileId: null,
  characterProfile: DEFAULT_CHARACTER_PROFILE,
  strokeQueue: [] as readonly QueuedStrokeBatch[],
  cueQueue: [] as readonly QueuedCharacterCue[],
  lastBargeInEpochUs: null,
  visualReleasePaused: false,
  quiz: null,
  quizJudgement: null,
  quizAnswers: {} as Readonly<Record<string, string>>,
} satisfies Omit<
  TutorSessionState,
  | "setQuizPrompt"
  | "applyQuizJudgement"
  | "answerQuiz"
  | "setIdentity"
  | "setConnection"
  | "setTurnState"
  | "setCursor"
  | "setError"
  | "setCharacterState"
  | "setCharacterProfileId"
  | "enqueueStrokeBatch"
  | "enqueueCharacterCue"
  | "drainStrokeQueue"
  | "drainCueQueue"
  | "dropStrokesBefore"
  | "dropCuesBefore"
  | "dropBefore"
  | "registerBargeIn"
  | "setVisualReleasePaused"
  | "clearQueues"
  | "resetSession"
>;

export const useTutorSessionStore = create<TutorSessionState>()(
  subscribeWithSelector((set, get) => ({
    ...INITIAL_STATE,

    setIdentity: (identity) => set({ identity }),
    setConnection: (connection) => set({ connection }),
    setTurnState: (turnState, learnerTurn) =>
      set((state) => ({
        turnState,
        learnerTurn: turnState === TURN_STATE.listening ? learnerTurn ?? state.learnerTurn : false,
      })),
    setCursor: (cursor) =>
      set((state) => {
        const next: Partial<TutorSessionState> = { cursor };
        // The quiz belongs to a step. Leaving that step takes it off screen.
        // Comparing step ids (not "did the step change") means a QUIZ_PROMPT that
        // lands a beat before its own LESSON_CURSOR survives.
        if (state.quiz !== null && state.quiz.stepId !== cursor.stepId) {
          next.quiz = null;
          next.quizJudgement = null;
        }
        return next;
      }),
    setError: (error) => set({ error }),
    setCharacterState: (characterState) => set({ characterState }),
    setCharacterProfileId: (characterProfileId) =>
      set({ characterProfileId, characterProfile: resolveCharacterProfile(characterProfileId) }),

    enqueueStrokeBatch: (envelope) =>
      set((state) => {
        if (
          state.lastBargeInEpochUs !== null &&
          !isEpochAfter(envelope.syncEpochUs, state.lastBargeInEpochUs)
        ) {
          return state;
        }
        return { strokeQueue: [...state.strokeQueue, { envelope, enqueuedAtMs: Date.now() }] };
      }),

    enqueueCharacterCue: (envelope) =>
      set((state) => {
        if (
          state.lastBargeInEpochUs !== null &&
          !isEpochAfter(envelope.syncEpochUs, state.lastBargeInEpochUs)
        ) {
          return state;
        }
        return { cueQueue: [...state.cueQueue, { envelope, enqueuedAtMs: Date.now() }] };
      }),

    drainStrokeQueue: (options) => {
      const { taken, kept } = drainQueue(get().strokeQueue, options);
      if (taken.length) {
        set({ strokeQueue: kept });
      }
      return taken;
    },

    drainCueQueue: (options) => {
      const { taken, kept } = drainQueue(get().cueQueue, options);
      if (taken.length) {
        set({ cueQueue: kept });
      }
      return taken;
    },

    dropStrokesBefore: (epochUs) => {
      const before = get().strokeQueue;
      const after = retainAfter(before, epochUs);
      const dropped = before.length - after.length;
      if (dropped) {
        set({ strokeQueue: after });
      }
      return dropped;
    },

    dropCuesBefore: (epochUs) => {
      const before = get().cueQueue;
      const after = retainAfter(before, epochUs);
      const dropped = before.length - after.length;
      if (dropped) {
        set({ cueQueue: after });
      }
      return dropped;
    },

    dropBefore: (epochUs) => ({
      strokes: get().dropStrokesBefore(epochUs),
      cues: get().dropCuesBefore(epochUs),
    }),

    registerBargeIn: (epochUs) => {
      const dropped = get().dropBefore(epochUs);
      set({ lastBargeInEpochUs: epochUs });
      return dropped;
    },

    setVisualReleasePaused: (visualReleasePaused) => set({ visualReleasePaused }),

    clearQueues: () => set({ strokeQueue: [], cueQueue: [] }),

    resetSession: () => set({ ...INITIAL_STATE }),

    setQuizPrompt: (quiz) => set((state) => ({
      quiz,
      quizJudgement: quiz !== null && state.quiz?.quizId === quiz.quizId && state.quiz.stepId === quiz.stepId && state.quiz.attemptId === quiz.attemptId ? state.quizJudgement : null,
    })),

    applyQuizJudgement: (judgement) => set((state) => {
      const quiz = state.quiz;
      if (!quiz || judgement.stepId !== quiz.stepId) return state;
      // For a submitted UI attempt, the worker uses attemptId as evidence turnId.
      // An old verdict must never close the fresh retry that followed it.
      if (quiz.attemptId && judgement.turnId !== quiz.attemptId) return state;
      return { quizJudgement: judgement };
    }),

    answerQuiz: (quizId, optionId) =>
      set((state) => ({
        quizAnswers: { ...state.quizAnswers, [quizId]: optionId },
        // The prompt has done its job; `quizAnswers` remembers the chosen option.
        quiz: state.quiz !== null && state.quiz.quizId === quizId ? null : state.quiz,
        quizJudgement: state.quiz !== null && state.quiz.quizId === quizId ? null : state.quizJudgement,
      })),
  })),
);

/* -------------------------------------------------------------------------- */
/* Selectors                                                                   */
/* -------------------------------------------------------------------------- */

/**
 * Length selectors, not queue selectors. Subscribing to the array itself wakes the
 * subscriber on every enqueue with a fresh reference; subscribing to the length
 * lets `subscribeWithSelector` skip the notification when nothing really changed.
 */
export const selectStrokeQueueLength = (state: TutorSessionState): number =>
  state.strokeQueue.length;
export const selectCueQueueLength = (state: TutorSessionState): number => state.cueQueue.length;
export const selectTurnState = (state: TutorSessionState): TurnState => state.turnState;
export const selectLearnerTurn = (state: TutorSessionState): boolean => state.learnerTurn;
export const selectConnection = (state: TutorSessionState): ConnectionStatus => state.connection;
export const selectCursor = (state: TutorSessionState): LessonCursor | null => state.cursor;
export const selectCharacterState = (state: TutorSessionState): CharacterState =>
  state.characterState;
/**
 * The whole profile, not its id. Every entry in `CHARACTER_PROFILES` is frozen and
 * `resolveCharacterProfile` returns the same object for the same id, so this
 * selector is reference-stable and a subscriber is not woken by an unrelated set.
 */
export const selectCharacterProfile = (state: TutorSessionState): CharacterProfile =>
  state.characterProfile;

export const selectQuiz = (state: TutorSessionState): QuizPrompt | null => state.quiz;
export const selectQuizJudgement = (state: TutorSessionState): QuizJudgement | null => state.quizJudgement;
export const selectQuizAnswers = (state: TutorSessionState): Readonly<Record<string, string>> =>
  state.quizAnswers;
/**
 * The release rule's second half (`docs/reference/board.md`): a visual is runnable only when
 * its epoch is strictly later than the last barge-in. The first half — "its audio
 * segment has started playing" — needs the audio playhead, which lives in W1-T12.
 * Both must hold, so the manager ANDs this with its own segment test.
 */
export function isRunnableAfterBargeIn(state: TutorSessionState, syncEpochUs: string): boolean {
  const barge = state.lastBargeInEpochUs;
  return barge === null || isEpochAfter(syncEpochUs, barge);
}

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W2-T15): the character slice, and what is still open     */
/* -------------------------------------------------------------------------- */
/*
 * W1-T05 left this slice as `characterState` + `cueQueue` and named three things
 * Week 2 would add. Two of the three are here now:
 *
 *   DONE  characterProfileId, and the resolved `characterProfile` behind it.
 *   OPEN  the loaded 2D runtime handle (Lottie / Rive). The character is a portrait
 *         with a state ring (ADR-020), so there is no runtime to hold.
 *         When there is, it belongs on `characterProfile` and nowhere else, so the
 *         avatar vendor plugs in at one place.
 *   OPEN  `visemesDroppedForBudget`, BP9's mobile fallback counter. Nothing drops
 *         visemes for budget today, and a counter nothing increments is a lie in
 *         a dashboard. It lands with the fallback, not before it.
 *
 * `CHARACTER_PROFILES` holds one entry, BP11 §4.2's tenant default. The
 * per-tenant catalogue is a TCY deliverable and has not landed, so a launch that
 * names a profile we do not know resolves to the default WITH THE REQUESTED ID
 * KEPT — visible in `data-character-profile` on the stage — rather than silently
 * pretending it was never asked for. When the catalogue lands, that is the one
 * value to change: populate `CHARACTER_PROFILES` (statically, or from a
 * server-rendered payload on the initialize response) and every consumer follows.
 *
 * Two rules survive that extension. The character is 2D and cue-driven — no camera
 * track is ever published, in either direction. And any queue added here gets the
 * same three operations as the two above (enqueue / drain / dropBefore), because
 * `registerBargeIn` has to be able to invalidate it in a single call.
 *
 * NOT RESTRUCTURED, deliberately. BP11 §6.2 sketches a `CharacterSlice` with its
 * own `lastBargeInEpochUs`. Adopting that shape literally would give this store TWO
 * barge-in epochs, and the whole reason the mouth and the ink live in one store is
 * that ONE `registerBargeIn` call invalidates both. The sketch is a shape; the
 * invariant is the rule.
 */
