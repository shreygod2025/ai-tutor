// The watching the operator's lesson commands share (scripts/prewarm-lessons.mjs,
// scripts/prepare-demo-lessons.mjs): ask the web app for the lessons every poll until each
// one watched has an outcome or the deadline passes, and print the progress line each time
// it changes.

export const MS = 1000;

/** Minutes and seconds since `since`, as the commands print them. */
export function elapsed(since) {
  const seconds = Math.round((Date.now() - since) / MS);
  return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}

/**
 * The outcome of each of `ids`, by id; an id with none was still open at the deadline.
 *
 * `list()` answers what the web app says now; `settle(id, now)` gives an id's outcome from
 * that answer, or undefined while it is still open; `progress(outcome)` sums the outcomes up,
 * and `log` prints that sum each time it changes.
 */
export async function watch({ ids, list, settle, progress, deadline, pollMs, log = console.log }) {
  let reported = "";
  const outcome = new Map();
  while (ids.length > outcome.size && Date.now() < deadline) {
    await new Promise((wake) => setTimeout(wake, pollMs));
    const now = await list();
    for (const id of ids) {
      if (outcome.has(id)) continue;
      const settled = settle(id, now);
      if (settled !== undefined) outcome.set(id, settled);
    }
    const line = progress(outcome);
    if (line !== reported) {
      log(line);
      reported = line;
    }
  }
  return outcome;
}
