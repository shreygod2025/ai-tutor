/* apps/web/public/workers/canvas-parser.js  —  W1-T11
 *
 * Off-main-thread parser and validator for tutor draw commands.
 * Classic worker (not a module worker), served as a static asset so Next.js never
 * folds it into the main chunk and every mobile browser we target can load it.
 * Protocol: tutor.canvas.worker.v1 (BP3, .architecture_blueprint/3_three_clock_sync.md).
 *
 * ─────────────────────────────────────────────────────────────────────────────
 * WHY THIS FILE OWNS NOTHING — READ BEFORE ADDING A CONSTANT
 * ─────────────────────────────────────────────────────────────────────────────
 * This file cannot import @tutor/contracts: it is a static classic worker with no
 * bundler in front of it. And the guard that keeps limits.json honest,
 * .agents/hooks/verify-limits.py, only scans .ts, .tsx and .py — it never opens a
 * .js file.
 *
 * So a cap hardcoded HERE would be drift that NO gate can see. It would not fail a
 * commit, it would not fail CI, and it would not fail review, because the number
 * would look right on the day it was typed. Months later limits.json says one
 * thing, the board obeys another, and the only symptom is strokes silently
 * disappearing on a phone.
 *
 * The rule that removes that failure mode entirely:
 *
 *   THIS FILE CONTAINS NO NUMERIC LITERAL AND NO ENUM LIST OF ITS OWN.
 *
 * Every cap and the complete draw-op set arrive in an INIT message from
 * apps/web/lib/canvas/canvasParserClient.ts, which imports them from
 * @tutor/contracts and is scanned by the hook. Before INIT arrives this worker
 * REFUSES to parse — refusing is loud, and guessing is not. If you need a new
 * threshold, add it to packages/contracts/limits.json and pass it through INIT.
 * Do not type it below. There is no exception that is worth the class of bug.
 *
 * Validation is deliberately shape-generic rather than a switch over op names: a
 * per-op switch would be a copy of LIMITS.enums.drawOp living in an unscanned
 * file, which is the same drift by another route. An op outside the injected set
 * is REJECTED and reported, never coerced into a neighbouring op (P-R23).
 */

/* --------------------------------------------------------------------------- */
/* Injected configuration — every value here comes from INIT                    */
/* --------------------------------------------------------------------------- */

/** Protocol string echoed on every response. Supplied by INIT; null until then. */
let protocol = null;

/** { maxCommandsPerBatch, maxPointsPerStroke, maxTextLength } from LIMITS.canvas. */
let caps = null;

/** Set built from LIMITS.enums.drawOp. The closed set; nothing else is drawable. */
let drawOps = null;

/** Batch ids marked by ABORT_BATCH and not yet consumed. */
const abortedBatches = new Set();

/**
 * Epoch floor set by ABORT_ALL. Any batch whose syncEpochUs is at or before this
 * is stale work from a turn the student interrupted, so it is aborted rather than
 * parsed. Same test the store applies to the queues, on the same authoritative
 * clock — wall time would disagree with the audio timeline under load.
 */
let abortEpochUs = null;

/** Decimal integer, optional sign. Guards BigInt(), which accepts "" as zero. */
const INTEGER_PATTERN = /^[+-]?\d+$/;

function isCap(value) {
  return typeof value === "number" && Number.isSafeInteger(value);
}

function isEpochString(value) {
  return typeof value === "string" && INTEGER_PATTERN.test(value.trim());
}

/** True when `epochUs` is at or before `floorUs`. Both must already be validated. */
function isAtOrBefore(epochUs, floorUs) {
  return BigInt(epochUs.trim()) <= BigInt(floorUs.trim());
}

function reply(message) {
  message.protocol = protocol;
  self.postMessage(message);
}

/* --------------------------------------------------------------------------- */
/* Command validation                                                           */
/* --------------------------------------------------------------------------- */

/**
 * Shape-generic validation. Anything carrying `points` obeys maxPointsPerStroke,
 * anything carrying `text` obeys maxTextLength, whichever op it claims to be. The
 * per-op payload contract is passthrough for Week One (see StrokeCommandSchema in
 * packages/contracts/src/envelopes.ts), and the SVG adapter re-validates what
 * this worker validated — both, deliberately.
 */
function validateCommand(command) {
  if (!command || typeof command !== "object" || Array.isArray(command)) {
    return { ok: false, error: "command_not_object" };
  }

  const op = command.op;
  if (typeof op !== "string") {
    return { ok: false, error: "missing_op" };
  }
  if (!drawOps.has(op)) {
    // Rejected, not coerced. An unknown op is a contract violation, and quietly
    // mapping it to something drawable would teach a student the wrong picture.
    return { ok: false, error: "unsupported_op:" + op };
  }

  const points = command.points;
  if (points !== undefined) {
    if (!Array.isArray(points)) {
      return { ok: false, error: "points_not_array" };
    }
    if (points.length > caps.maxPointsPerStroke) {
      return { ok: false, error: "points_overflow" };
    }
  }

  const text = command.text;
  if (text !== undefined) {
    if (typeof text !== "string") {
      return { ok: false, error: "text_not_string" };
    }
    if (text.length > caps.maxTextLength) {
      return { ok: false, error: "text_overflow" };
    }
  }

  /* ------------------------------------------------------------------------- */
  /* INTEGRATION POINT (W1-T11): real geometry expansion                        */
  /* ------------------------------------------------------------------------- */
  /*
   * Week One passes the payload through: the command is validated, normalised to
   * a plain object, and handed to the adapter as-is. When freehand point streams
   * are expanded into outlines here (perfect-freehand, or whatever ADR-019 picks
   * alongside the board engine), the tunables that expansion needs — stroke size,
   * thinning, smoothing, streamline — go into LIMITS.canvas and arrive through
   * INIT with everything else. The rule at the top of this file does not bend for
   * the geometry: no literal defaults, here or in a helper.
   */
  return { ok: true, command: Object.assign({}, command) };
}

/* --------------------------------------------------------------------------- */
/* Batch processing                                                             */
/* --------------------------------------------------------------------------- */

function processBatch(batch, requestId) {
  if (caps === null || drawOps === null) {
    // Refusing is the point: parsing with guessed caps is how silent drift starts.
    return { type: "BATCH_ERROR", requestId, batchId: null, error: "not_initialized" };
  }
  if (!batch || typeof batch !== "object") {
    return { type: "BATCH_ERROR", requestId, batchId: null, error: "batch_not_object" };
  }

  const batchId = batch.batchId;
  if (typeof batchId !== "string" || !batchId.length) {
    return { type: "BATCH_ERROR", requestId, batchId: null, error: "missing_batchId" };
  }

  if (abortedBatches.has(batchId)) {
    abortedBatches.delete(batchId);
    return { type: "BATCH_ABORTED", requestId, batchId, reason: "abort_batch" };
  }

  const syncEpochUs = batch.syncEpochUs;
  if (!isEpochString(syncEpochUs)) {
    return { type: "BATCH_ERROR", requestId, batchId, error: "sync_epoch_invalid" };
  }
  if (abortEpochUs !== null && isAtOrBefore(syncEpochUs, abortEpochUs)) {
    return { type: "BATCH_ABORTED", requestId, batchId, reason: "abort_all" };
  }

  const commandsIn = batch.commands;
  if (!Array.isArray(commandsIn)) {
    return { type: "BATCH_ERROR", requestId, batchId, error: "commands_not_array" };
  }
  if (commandsIn.length > caps.maxCommandsPerBatch) {
    return { type: "BATCH_ERROR", requestId, batchId, error: "commands_overflow" };
  }

  const commands = [];
  const errors = [];
  // `.entries()` gives the index without an index variable — the loop needs the
  // position to report which command failed, and this file may not spell a number.
  for (const [index, incoming] of commandsIn.entries()) {
    if (abortedBatches.has(batchId)) {
      abortedBatches.delete(batchId);
      return { type: "BATCH_ABORTED", requestId, batchId, reason: "abort_batch" };
    }
    const result = validateCommand(incoming);
    if (result.ok) {
      commands.push(result.command);
    } else {
      // A rejected command drops out of the batch and is reported; the rest of the
      // batch still applies. One bad op does not blank the board mid-explanation.
      errors.push({ index, error: result.error });
    }
  }

  return { type: "BATCH_PARSED", requestId, batchId, syncEpochUs, commands, errors };
}

/* --------------------------------------------------------------------------- */
/* Message handler                                                              */
/* --------------------------------------------------------------------------- */

self.onmessage = (event) => {
  const message = event.data;
  if (!message || typeof message !== "object") {
    return;
  }
  const requestId = typeof message.requestId === "string" ? message.requestId : null;

  switch (message.type) {
    case "INIT": {
      const incomingCaps = message.caps;
      const incomingOps = message.drawOps;
      const capsValid =
        incomingCaps !== null &&
        typeof incomingCaps === "object" &&
        isCap(incomingCaps.maxCommandsPerBatch) &&
        isCap(incomingCaps.maxPointsPerStroke) &&
        isCap(incomingCaps.maxTextLength);
      // Non-empty tests are written as truthiness, not a comparison against zero:
      // zero is a numeric literal, and this file does not spell one.
      const opsValid = Boolean(
        Array.isArray(incomingOps) &&
        incomingOps.length &&
        incomingOps.every((op) => typeof op === "string" && op.length),
      );

      if (!capsValid || !opsValid || typeof message.protocol !== "string") {
        self.postMessage({
          type: "INIT_ERROR",
          protocol: typeof message.protocol === "string" ? message.protocol : null,
          requestId,
          error: capsValid ? (opsValid ? "protocol_missing" : "draw_ops_invalid") : "caps_invalid",
        });
        return;
      }

      protocol = message.protocol;
      caps = {
        maxCommandsPerBatch: incomingCaps.maxCommandsPerBatch,
        maxPointsPerStroke: incomingCaps.maxPointsPerStroke,
        maxTextLength: incomingCaps.maxTextLength,
      };
      drawOps = new Set(incomingOps);
      abortedBatches.clear();
      abortEpochUs = null;
      reply({ type: "INIT_ACK", requestId, opCount: drawOps.size });
      break;
    }

    case "PARSE_BATCH": {
      const startedAtMs = Date.now();
      const result = processBatch(message.batch, requestId);
      result.parseMs = Date.now() - startedAtMs;
      reply(result);
      break;
    }

    case "ABORT_BATCH": {
      const batchId = typeof message.batchId === "string" ? message.batchId : null;
      if (batchId !== null) {
        abortedBatches.add(batchId);
      }
      reply({ type: "ABORT_ACK", requestId, batchId });
      break;
    }

    case "ABORT_ALL": {
      // Barge-in. Clear per-batch marks and raise the epoch floor, so batches
      // already sitting in this worker's message queue are aborted on arrival
      // instead of being parsed for a turn the student has already ended.
      abortedBatches.clear();
      if (isEpochString(message.epochUs)) {
        abortEpochUs = message.epochUs.trim();
      }
      reply({ type: "ABORT_ALL_ACK", requestId, epochUs: abortEpochUs });
      break;
    }

    case "PING": {
      // Answered before INIT on purpose: it is the liveness probe, and a worker
      // that cannot say PONG is a worker the client should stop waiting on.
      reply({ type: "PONG", requestId, t: Date.now(), initialized: caps !== null });
      break;
    }

    default: {
      reply({
        type: "BATCH_ERROR",
        requestId,
        batchId: null,
        error: "unknown_message:" + String(message.type),
      });
    }
  }
};
