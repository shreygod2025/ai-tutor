"use client";

/**
 * Development-only observation log (ADR-041).
 *
 * Holds the `DEV_TRACE` entries the worker publishes when it runs with `TUTOR_DEV_TRACE`:
 * what it extracted from the lesson document and what each tutor turn is grounded in.
 * Kept out of `useTutorSessionStore` on purpose — nothing in the lesson reads this, so
 * nothing in the lesson can come to depend on it. An empty log means the worker did not
 * opt in, and the board shows no toggle at all.
 */

import { create } from "zustand";

import { LIMITS, type DevTraceEnvelope } from "@tutor/contracts";

export type DevTraceEntry = Pick<
  DevTraceEnvelope,
  "sequence" | "category" | "title" | "detail" | "refs"
> & {
  /** Worker clock at publish, microseconds. A replayed entry keeps its first one. */
  readonly syncEpochUs: string;
  /** Browser clock on first arrival, for the time column. */
  readonly receivedAtMs: number;
};

interface DevTraceState {
  entries: readonly DevTraceEntry[];
  /** Add one entry; a replay of an entry already held is ignored. */
  apply: (envelope: DevTraceEnvelope) => void;
  clear: () => void;
}

/** The worker replays its whole log when a browser joins, so identity is not the clock. */
const keyOf = (entry: Pick<DevTraceEntry, "sequence" | "title">) => `${entry.sequence}:${entry.title}`;

export const useDevTraceStore = create<DevTraceState>()((set) => ({
  entries: [],
  apply: (envelope) =>
    set((state) => {
      const key = keyOf(envelope);
      if (state.entries.some((entry) => keyOf(entry) === key)) return state;
      const entry: DevTraceEntry = {
        sequence: envelope.sequence,
        category: envelope.category,
        title: envelope.title,
        detail: envelope.detail,
        refs: envelope.refs,
        syncEpochUs: envelope.syncEpochUs,
        receivedAtMs: Date.now(),
      };
      return { entries: [...state.entries, entry].slice(-LIMITS.datachannel.devTrace.maxEntries) };
    }),
  clear: () => set({ entries: [] }),
}));
