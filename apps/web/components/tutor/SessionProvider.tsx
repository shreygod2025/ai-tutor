"use client";

/**
 * W2-T14 — `SessionProvider`, the first of BP9 §11's seven components.
 *
 * BP9 gives it one responsibility line: "Zustand store, LiveKit connection, session
 * lifecycle". Two of those three already exist and are 900 lines deep inside
 * `lib/ui/SessionShell.tsx`, which owns the `Room`, the envelope router and the
 * playhead feed. THIS FILE DOES NOT COPY THEM, and that is a decision rather than
 * an omission: a parallel second copy of the LiveKit lifecycle would duplicate the
 * barge-in ordering `docs/reference/board.md` fixes, no web test renders either copy
 * (`vitest.config.mts` is `environment: "node"`), and the two would drift silently.
 *
 * So the split is:
 *
 *   HERE          the store wiring that runs before any transport exists — reading
 *                 and validating the boot payload, publishing identity and the
 *                 character profile into the store, and handing every descendant a
 *                 typed session context instead of a prop chain.
 *   INJECTED      the transport itself, through `SessionLifecycle`. Whoever owns
 *                 the `Room` passes its three verbs in; this component never
 *                 constructs one, so there is exactly one LiveKit lifecycle in the
 *                 app no matter how many providers are mounted.
 *
 * NOT ONE VALUE IS TYPED HERE.
 */
import React from "react";
import {
  InitializeSessionResponseSchema,
  type InitializeSessionResponse,
  type SessionPreferences,
} from "@tutor/contracts";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import {
  CONNECTION_STATUS,
  selectConnection,
  selectCursor,
  selectTurnState,
  useTutorSessionStore,
  type CharacterProfile,
  type ConnectionStatus,
  type LessonCursor,
} from "@/store/useTutorSessionStore";
import type { TurnState } from "@tutor/contracts";

/* -------------------------------------------------------------------------- */
/* The boot payload — pure, so it is testable without a DOM                    */
/* -------------------------------------------------------------------------- */

/**
 * Where `app/page.tsx` parks the `/api/session/initialize` response.
 *
 * Exported because `SessionShell` currently computes the same key privately. The
 * join that moves the boot read in here deletes that copy; until then the key is
 * named once so the two cannot disagree about where the payload lives.
 */
export function sessionBootStorageKey(sessionId: string): string {
  return `tutor.session.${sessionId}`;
}

/**
 * The upload target `UploadButton` posts to (BP2a §5 step 1).
 *
 * Kept as the single path builder used by the provider and upload UI.
 */
export function sessionAssetsPath(sessionId: string): string {
  return `/api/session/${encodeURIComponent(sessionId)}/assets`;
}

export type BootPayloadOutcome =
  | { readonly ok: true; readonly boot: InitializeSessionResponse }
  | { readonly ok: false; readonly reason: "missing" | "unreadable" | "off_contract" };

/** Just enough of `Storage` to read one key. Injectable, so tests need no DOM. */
export interface BootPayloadSource {
  getItem(key: string): string | null;
}

/**
 * Read the initialize response back out of session storage and prove it still
 * matches the contract.
 *
 * The three failure modes are distinguished on purpose: "missing" means the student
 * deep-linked past the planner, "unreadable" means storage was corrupted, and
 * "off_contract" means the server and this build disagree about the response shape
 * — which is a deployment mismatch and reads very differently in a log.
 */
export function readSessionBootPayload(
  sessionId: string,
  storage: BootPayloadSource | null,
): BootPayloadOutcome {
  if (storage === null) {
    return { ok: false, reason: "missing" };
  }
  const raw = storage.getItem(sessionBootStorageKey(sessionId));
  if (raw === null) {
    return { ok: false, reason: "missing" };
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return { ok: false, reason: "unreadable" };
  }
  const checked = InitializeSessionResponseSchema.safeParse(parsed);
  if (!checked.success) {
    return { ok: false, reason: "off_contract" };
  }
  return { ok: true, boot: checked.data };
}

/** Copy a student can act on. One sentence, no stack trace (BP2a §8). */
export const BOOT_FAILURE_MESSAGE: Readonly<
  Record<Exclude<BootPayloadOutcome, { ok: true }>["reason"], string>
> = Object.freeze({
  missing: "Missing session payload. Start from the home page.",
  unreadable: "Session payload is unreadable. Start from the home page.",
  off_contract: "Session payload did not match the contract. Start from the home page.",
});

/* -------------------------------------------------------------------------- */
/* The context                                                                 */
/* -------------------------------------------------------------------------- */

/**
 * The transport verbs, injected rather than implemented.
 *
 * Deliberately three and no more. Anything else a caller might want — the `Room`
 * itself, the audio element, the pending-segment list — is transport internals, and
 * exposing them through a context is how a second component starts driving the
 * connection and the barge-in order stops being one place's responsibility.
 */
export interface SessionLifecycle {
  /** Gesture-gated: it must be called from a user tap (BP9 §7.1, iOS Safari). */
  connect(): void | Promise<void>;
  endSession(): void;
  toggleMute(): void | Promise<void>;
}

export interface SessionContextValue {
  readonly sessionId: string;
  /** Null until the boot payload has been read and validated. */
  readonly boot: InitializeSessionResponse | null;
  /** Student-safe copy when the payload could not be used. */
  readonly bootError: string | null;
  readonly acceptBootstrap: (boot: InitializeSessionResponse) => void;
  readonly connection: ConnectionStatus;
  readonly turnState: TurnState;
  readonly cursor: LessonCursor | null;
  /** BP11 §4.2's resolved profile. Never null — a session always has a face. */
  readonly characterProfile: CharacterProfile;
  /** `POST` target for `UploadButton`. */
  readonly assetsPath: string;
  /** Null when no transport owner has been injected yet. */
  readonly lifecycle: SessionLifecycle | null;
  /** ADR-028: provider + voice this session was started with. Null until boot. */
  readonly preferences: SessionPreferences | null;
  /** ADR-028: the header title. Null until boot, or when the server sent none. */
  readonly lessonTitle: string | null;
  /** ADR-028: the learner's first name for the chat label. Null until boot, or when unknown. */
  readonly studentFirstName: string | null;
}

const SessionContext = createContext<SessionContextValue | null>(null);

/**
 * Read the session context.
 *
 * Throws outside a provider rather than returning a blank session, because a
 * component that silently believes it has no session renders an empty board and
 * looks like a transport bug.
 */
export function useSession(): SessionContextValue {
  const value = useContext(SessionContext);
  if (value === null) {
    throw new Error("useSession must be called inside <SessionProvider>");
  }
  return value;
}

export interface SessionProviderProps {
  readonly sessionId: string;
  /** Injected by whoever owns the `Room`. Omit and the verbs are simply absent. */
  readonly lifecycle?: SessionLifecycle | null;
  /** Defaults to `window.sessionStorage`. Injectable for tests and SSR. */
  readonly storage?: BootPayloadSource | null;
  readonly children: ReactNode;
}

/**
 * Publishes the boot payload into the store, then hands the session down.
 *
 * The store writes are the point. `setIdentity` is what the sync manager and the
 * envelope router read; `setCharacterProfileId` is W2-T15's per-tenant profile,
 * which reached this response, the database and nothing else until now.
 */
export function SessionProvider({
  sessionId,
  lifecycle = null,
  storage,
  children,
}: SessionProviderProps) {
  const [boot, setBoot] = useState<InitializeSessionResponse | null>(null);
  const [bootError, setBootError] = useState<string | null>(null);

  const connection = useTutorSessionStore(selectConnection);
  const turnState = useTutorSessionStore(selectTurnState);
  const cursor = useTutorSessionStore(selectCursor);
  const characterProfile = useTutorSessionStore((state) => state.characterProfile);

  const acceptBootstrap = useCallback((response: InitializeSessionResponse) => {
    const checked = InitializeSessionResponseSchema.safeParse(response);
    if (!checked.success || checked.data.sessionId !== sessionId) return;
    setBoot(checked.data);
    setBootError(null);
    const store = useTutorSessionStore.getState();
    store.setIdentity({sessionId: checked.data.sessionId, roomName: checked.data.roomName, tenantId: checked.data.tenantId, syncEpochOriginUs: checked.data.syncEpochOriginUs});
    store.setCharacterProfileId(checked.data.characterProfileId);
    store.setConnection(CONNECTION_STATUS.initializing);
  }, [sessionId]);

  useEffect(() => {
    let source: BootPayloadSource | null = storage ?? null;
    try { source ??= typeof window === "undefined" ? null : window.sessionStorage; } catch { /* Shell resolves authenticated bootstrap. */ }
    const outcome = readSessionBootPayload(sessionId, source);
    if (!outcome.ok) {
      setBootError(BOOT_FAILURE_MESSAGE[outcome.reason]);
      return;
    }
    acceptBootstrap(outcome.boot);
  }, [acceptBootstrap, sessionId, storage]);

  const value = useMemo<SessionContextValue>(
    () => ({
      sessionId,
      boot,
      bootError,
      acceptBootstrap,
      connection,
      turnState,
      cursor,
      characterProfile,
      assetsPath: sessionAssetsPath(sessionId),
      lifecycle,
      preferences: boot?.preferences ?? null,
      lessonTitle: boot?.lessonTitle ?? null,
      studentFirstName: boot?.studentFirstName ?? null,
    }),
    [acceptBootstrap, boot, bootError, characterProfile, connection, cursor, lifecycle, sessionId, turnState],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

