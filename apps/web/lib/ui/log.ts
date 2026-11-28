/**
 * Browser-side session log. One prefix, three levels, and a switch.
 *
 * `warn`/`error` always print: they mark a failure the student can see (blank
 * board, no tutor, silent audio) and must never be swallowed again. `info` is
 * the session's storyline (connected, tutor joined, board released). `debug`
 * is per-envelope chatter and is off unless `localStorage.tutorDebug = "1"` or
 * the page URL carries `?debug=1`.
 *
 * Every line is `[tutor] <event> {...fields}` so a log dump can be grepped by
 * event name. Values are plain data — never a token or a secret.
 */
const PREFIX = "[tutor]";

function debugEnabled(): boolean {
  if (typeof window === "undefined") return false;
  try {
    if (window.localStorage.getItem("tutorDebug") === "1") return true;
  } catch {
    // Storage blocked: fall through to the URL switch.
  }
  return new URLSearchParams(window.location.search).get("debug") === "1";
}

/**
 * The one clock the ink-against-voice ledger lines carry as `t`: wall time in epoch
 * milliseconds. It is the `Date.now()` the board's ink clock (`BoardInkClock`) reads, so
 * `voice.onset`, `ink.arrive` and `ink.commit` subtract from each other directly, and
 * from the worker's `at_ms` brain fields when both run on one machine.
 */
export function ledgerNow(): number {
  return Date.now();
}

export const tutorLog = {
  debug(event: string, fields?: Record<string, unknown>): void {
    if (!debugEnabled()) return;
    console.debug(PREFIX, event, fields ?? "");
  },
  info(event: string, fields?: Record<string, unknown>): void {
    console.info(PREFIX, event, fields ?? "");
  },
  warn(event: string, fields?: Record<string, unknown>): void {
    console.warn(PREFIX, event, fields ?? "");
  },
  error(event: string, fields?: Record<string, unknown>): void {
    console.error(PREFIX, event, fields ?? "");
  },
};
