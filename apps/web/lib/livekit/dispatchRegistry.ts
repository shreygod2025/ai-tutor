/**
 * Remembers what `session.initialize` dispatched, so a session whose tutor never
 * arrived can ask for it again.
 *
 * Why this exists: `createDispatch` succeeding only means the SFU accepted the
 * request. Assigning it to a worker is a second step that can fail silently —
 * a worker restarting, a load flap, stale SFU state after a worker swap — and
 * the student is then alone in a room with a mic open and nobody listening.
 * The browser notices (no tutor participant after
 * `LIMITS.session.tutorJoinTimeoutSeconds`) and calls `/api/session/redispatch`.
 *
 * The handoff is kept server-side so the re-dispatch carries exactly the payload
 * the JWT-verified initialize call built; the browser sends only its LiveKit
 * token, which proves it belongs to that room. Process memory, keyed on
 * `globalThis` so Next.js dev bundles share one map; entries expire with the
 * room token. A multi-instance deployment moves this to Redis (W2 jti cache).
 */
import { LIMITS, type AgentDispatchHandoff } from "@tutor/contracts";

export interface DispatchEntry {
  readonly roomName: string;
  readonly handoff: AgentDispatchHandoff;
  readonly expiresAtMs: number;
  attempts: number;
  lastDispatchAtMs: number;
}

type Registry = Map<string, DispatchEntry>;

const KEY = "__tutorDispatchRegistry";

function registry(): Registry {
  const holder = globalThis as typeof globalThis & { [KEY]?: Registry };
  holder[KEY] ??= new Map();
  return holder[KEY];
}

const MS_PER_SECOND = 1000;

export function rememberDispatch(
  sessionId: string,
  entry: { roomName: string; handoff: AgentDispatchHandoff },
  nowMs: number = Date.now(),
): void {
  const store = registry();
  for (const [key, value] of store) {
    if (value.expiresAtMs <= nowMs) store.delete(key);
  }
  store.set(sessionId, {
    ...entry,
    expiresAtMs: nowMs + LIMITS.livekit.tokenTtlSeconds * MS_PER_SECOND,
    attempts: 0,
    lastDispatchAtMs: nowMs,
  });
}

export function lookupDispatch(sessionId: string): DispatchEntry | undefined {
  return registry().get(sessionId);
}

export type RedispatchVerdict = "ok" | "unknown_session" | "expired" | "too_soon" | "exhausted";

/** Pure decision, so the rate limit and the attempt cap are testable without LiveKit. */
export function redispatchVerdict(
  entry: DispatchEntry | undefined,
  nowMs: number = Date.now(),
): RedispatchVerdict {
  if (entry === undefined) return "unknown_session";
  if (entry.expiresAtMs <= nowMs) return "expired";
  if (entry.attempts >= LIMITS.session.tutorRedispatchMaxAttempts) return "exhausted";
  const minGapMs = LIMITS.session.tutorRedispatchMinIntervalSeconds * MS_PER_SECOND;
  if (nowMs - entry.lastDispatchAtMs < minGapMs) return "too_soon";
  return "ok";
}

export function noteRedispatch(entry: DispatchEntry, nowMs: number = Date.now()): void {
  entry.attempts += 1;
  entry.lastDispatchAtMs = nowMs;
}

/** Tests only. */
export function clearDispatchRegistry(): void {
  registry().clear();
}
