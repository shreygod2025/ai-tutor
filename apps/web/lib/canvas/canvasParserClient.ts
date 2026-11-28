/**
 * W1-T11 — the typed half of the canvas parser.
 *
 * `apps/web/public/workers/canvas-parser.js` is a static classic worker: it cannot
 * import @tutor/contracts, and `.agents/hooks/verify-limits.py` never opens a .js
 * file, so any constant living there would be drift no gate could catch. THIS
 * module is therefore the one that owns the values. It imports every cap and the
 * complete draw-op set from @tutor/contracts, ships them to the worker in an INIT
 * message, and wraps BP3's postMessage protocol in a promise API.
 *
 * The division of labour, stated once:
 *
 *   canvas-parser.js      no numbers, no enums, refuses to parse before INIT
 *   canvasParserClient.ts every number and the enum, all imported, all scanned
 *
 * Parsing runs off the main thread because a tutor turn can emit hundreds of draw
 * primitives, and a long task on the UI thread competes with WebRTC audio decode,
 * React commit and the character runtime — which shows up as audio underruns and a
 * missed barge-in, not as a slow board (`docs/reference/board.md`, ADR-003, P-R21).
 */
import {
  LIMITS,
  StrokeCommandSchema,
  type StrokeBatchEnvelope,
  type StrokeCommand,
} from "@tutor/contracts";
import { z } from "zod";

/** BP3's protocol id. The worker echoes whatever INIT gave it; a mismatch throws. */
export const CANVAS_WORKER_PROTOCOL = "tutor.canvas.worker.v1";

/**
 * `LIMITS.paths.canvasParser` is a repo path (`apps/web/public/…`); the browser
 * wants the served URL. Derive one from the other rather than writing the URL out
 * a second time — the whole point of pinning the path in limits.json is that it
 * appears exactly once.
 */
const PUBLIC_SEGMENT = "/public/";

export function canvasParserUrl(): string {
  const repoPath = LIMITS.paths.canvasParser;
  const at = repoPath.indexOf(PUBLIC_SEGMENT);
  if (at < 0) {
    throw new Error(
      `LIMITS.paths.canvasParser (${repoPath}) is not under a public/ directory, so it ` +
        "is not served as a static asset. Fix packages/contracts/limits.json.",
    );
  }
  // Keep PUBLIC_SEGMENT's trailing slash as the URL's leading one.
  return repoPath.slice(at + PUBLIC_SEGMENT.length - 1);
}

/* -------------------------------------------------------------------------- */
/* Wire types                                                                  */
/* -------------------------------------------------------------------------- */

const CommandErrorSchema = z.object({
  index: z.number().int().nonnegative(),
  error: z.string(),
});

/** One command the worker refused, and why. `unsupported_op:<op>` is the P-R23 case. */
export type CommandError = z.infer<typeof CommandErrorSchema>;

const nullableString = z.string().nullable().optional();

const InitAckSchema = z.object({
  type: z.literal("INIT_ACK"),
  protocol: nullableString,
  requestId: nullableString,
  opCount: z.number().int().nonnegative(),
});

const InitErrorSchema = z.object({
  type: z.literal("INIT_ERROR"),
  protocol: nullableString,
  requestId: nullableString,
  error: z.string(),
});

const BatchParsedSchema = z.object({
  type: z.literal("BATCH_PARSED"),
  protocol: nullableString,
  requestId: nullableString,
  batchId: z.string(),
  syncEpochUs: z.string(),
  commands: z.array(z.unknown()),
  errors: z.array(CommandErrorSchema),
  parseMs: z.number(),
});

const BatchAbortedSchema = z.object({
  type: z.literal("BATCH_ABORTED"),
  protocol: nullableString,
  requestId: nullableString,
  batchId: z.string(),
  reason: z.string(),
});

const BatchErrorSchema = z.object({
  type: z.literal("BATCH_ERROR"),
  protocol: nullableString,
  requestId: nullableString,
  batchId: z.string().nullable(),
  error: z.string(),
});

const AbortAckSchema = z.object({
  type: z.literal("ABORT_ACK"),
  protocol: nullableString,
  requestId: nullableString,
  batchId: z.string().nullable(),
});

const AbortAllAckSchema = z.object({
  type: z.literal("ABORT_ALL_ACK"),
  protocol: nullableString,
  requestId: nullableString,
  epochUs: z.string().nullable(),
});

const PongSchema = z.object({
  type: z.literal("PONG"),
  protocol: nullableString,
  requestId: nullableString,
  t: z.number(),
  initialized: z.boolean(),
});

const WorkerResponseSchema = z.discriminatedUnion("type", [
  InitAckSchema,
  InitErrorSchema,
  BatchParsedSchema,
  BatchAbortedSchema,
  BatchErrorSchema,
  AbortAckSchema,
  AbortAllAckSchema,
  PongSchema,
]);

type WorkerResponse = z.infer<typeof WorkerResponseSchema>;

/* -------------------------------------------------------------------------- */
/* Public results                                                              */
/* -------------------------------------------------------------------------- */

export interface ParsedBatch {
  readonly status: "parsed";
  readonly batchId: string;
  readonly syncEpochUs: string;
  /** Commands that passed the worker AND this module's re-validation. */
  readonly commands: readonly StrokeCommand[];
  /** Everything rejected, with its position in the original batch. */
  readonly errors: readonly CommandError[];
  readonly parseMs: number;
}

export interface AbortedBatch {
  readonly status: "aborted";
  readonly batchId: string;
  /** `abort_batch` for a targeted abort, `abort_all` for barge-in invalidation. */
  readonly reason: string;
}

export type ParseOutcome = ParsedBatch | AbortedBatch;

/** A batch the worker could not process at all — distinct from per-command errors. */
export class CanvasParserError extends Error {
  readonly code: string;
  readonly batchId: string | null;

  constructor(code: string, batchId: string | null, message?: string) {
    super(message ?? `canvas parser: ${code}`);
    this.name = "CanvasParserError";
    this.code = code;
    this.batchId = batchId;
  }
}

/* -------------------------------------------------------------------------- */
/* Client                                                                      */
/* -------------------------------------------------------------------------- */

interface Pending {
  readonly resolve: (response: WorkerResponse) => void;
  readonly reject: (reason: unknown) => void;
}

/** True when this runtime can host the worker at all. False during SSR. */
export function supportsCanvasParser(): boolean {
  return typeof Worker !== "undefined";
}

let requestCounter = 0;

function nextRequestId(): string {
  const cryptoRef = globalThis.crypto;
  if (cryptoRef && typeof cryptoRef.randomUUID === "function") {
    return cryptoRef.randomUUID();
  }
  requestCounter += 1;
  return `req-${requestCounter}`;
}

/**
 * Promise-shaped façade over the worker.
 *
 * Every message carries a `requestId` and every response echoes it, so replies are
 * matched by id rather than by arrival order — a barge-in can interleave an
 * ABORT_ALL between a PARSE_BATCH and its answer, and order-based matching would
 * hand the wrong result to the wrong caller at exactly the worst moment.
 *
 * There is deliberately no per-request timeout. The worker answers every message
 * it understands, and `terminate()` rejects whatever is still outstanding; a
 * timeout constant here would be a number this repo has nowhere to put.
 */
export class CanvasParserClient {
  private readonly worker: Worker;
  private readonly pending = new Map<string, Pending>();
  private readonly readyPromise: Promise<void>;
  private terminated = false;

  constructor(worker?: Worker) {
    if (worker === undefined && !supportsCanvasParser()) {
      throw new CanvasParserError(
        "worker_unsupported",
        null,
        "Web Workers are unavailable here. Construct CanvasParserClient in the browser.",
      );
    }
    // Classic worker on purpose: no { type: "module" }. It is served as a static
    // asset for mobile browser reach, and a module worker would need the bundler
    // this file exists to avoid.
    this.worker = worker ?? new Worker(canvasParserUrl());
    this.worker.onmessage = (event: MessageEvent) => this.onMessage(event.data);
    this.worker.onerror = (event: ErrorEvent) => this.failAll(event.message);
    this.readyPromise = this.sendInit();
  }

  /** Resolves once the worker has accepted INIT and will parse. */
  ready(): Promise<void> {
    return this.readyPromise;
  }

  /**
   * Parse and validate one STROKE_BATCH off the main thread.
   *
   * Resolves `{ status: "parsed" }` even when individual commands were rejected —
   * a bad op does not blank the board mid-explanation, it lands in `errors`.
   * Resolves `{ status: "aborted" }` when barge-in invalidated the batch, and
   * rejects with `CanvasParserError` when the batch itself was unusable.
   */
  async parseBatch(batch: StrokeBatchEnvelope): Promise<ParseOutcome> {
    await this.readyPromise;
    const response = await this.request("PARSE_BATCH", { batch });
    if (response.type === "BATCH_ABORTED") {
      return { status: "aborted", batchId: response.batchId, reason: response.reason };
    }
    if (response.type !== "BATCH_PARSED") {
      throw this.asError(response, batch.batchId);
    }
    return this.revalidate(response);
  }

  /** Mark one batch aborted. It is dropped whether or not parsing has begun. */
  async abortBatch(batchId: string): Promise<void> {
    await this.request("ABORT_BATCH", { batchId });
  }

  /**
   * Barge-in invalidation (W1-T20). `epochUs` is the BARGE_IN envelope's
   * `syncEpochUs`: every batch at or before it is stale, including ones already
   * queued in the worker's message channel. Committed shapes are untouched —
   * this aborts pending parse work only.
   */
  async abortAll(epochUs?: string): Promise<void> {
    await this.request("ABORT_ALL", epochUs === undefined ? {} : { epochUs });
  }

  /** Liveness probe. Answered before INIT, so it also reports readiness. */
  async ping(): Promise<{ t: number; initialized: boolean }> {
    const response = await this.request("PING", {});
    if (response.type !== "PONG") {
      throw this.asError(response, null);
    }
    return { t: response.t, initialized: response.initialized };
  }

  /** Tear down the worker and reject anything still outstanding. */
  terminate(): void {
    if (this.terminated) {
      return;
    }
    this.terminated = true;
    this.worker.terminate();
    this.failAll("terminated");
  }

  /* --- internals --------------------------------------------------------- */

  private sendInit(): Promise<void> {
    // The only place these values cross into the worker. All imported, none typed.
    const message = {
      protocol: CANVAS_WORKER_PROTOCOL,
      caps: {
        maxCommandsPerBatch: LIMITS.canvas.maxCommandsPerBatch,
        maxPointsPerStroke: LIMITS.canvas.maxPointsPerStroke,
        maxTextLength: LIMITS.canvas.maxTextLength,
      },
      drawOps: LIMITS.enums.drawOp,
    };
    return this.request("INIT", message).then((response) => {
      if (response.type !== "INIT_ACK") {
        throw this.asError(response, null);
      }
      if (response.opCount !== LIMITS.enums.drawOp.length) {
        throw new CanvasParserError(
          "draw_op_count_mismatch",
          null,
          "The worker did not accept the full draw-op set from limits.json.",
        );
      }
      if (response.protocol !== CANVAS_WORKER_PROTOCOL) {
        throw new CanvasParserError("protocol_mismatch", null);
      }
    });
  }

  private request(type: string, payload: Record<string, unknown>): Promise<WorkerResponse> {
    if (this.terminated) {
      return Promise.reject(new CanvasParserError("terminated", null));
    }
    const requestId = nextRequestId();
    return new Promise<WorkerResponse>((resolve, reject) => {
      this.pending.set(requestId, { resolve, reject });
      this.worker.postMessage({ type, requestId, ...payload });
    });
  }

  private onMessage(data: unknown): void {
    const parsed = WorkerResponseSchema.safeParse(data);
    if (!parsed.success) {
      return;
    }
    const response = parsed.data;
    const requestId = response.requestId;
    if (typeof requestId !== "string") {
      return;
    }
    const waiting = this.pending.get(requestId);
    if (waiting === undefined) {
      return;
    }
    this.pending.delete(requestId);
    waiting.resolve(response);
  }

  private failAll(reason: string): void {
    for (const waiting of this.pending.values()) {
      waiting.reject(new CanvasParserError("worker_failed", null, reason));
    }
    this.pending.clear();
  }

  private asError(response: WorkerResponse, batchId: string | null): CanvasParserError {
    const code =
      "error" in response && typeof response.error === "string" ? response.error : response.type;
    const id = "batchId" in response ? response.batchId : batchId;
    return new CanvasParserError(code, id ?? batchId);
  }

  /**
   * Re-validate what the worker validated. The worker checks the injected op set;
   * this checks the same commands against `StrokeCommandSchema` — the Zod enum the
   * contracts package derives from `LIMITS.enums.drawOp`. Two independent readings
   * of one source, which is what makes "rejected, never coerced" hold even if the
   * INIT message were ever wrong. `docs/reference/board.md`: the worker validates, the
   * adapter re-validates, both deliberately.
   */
  private revalidate(response: z.infer<typeof BatchParsedSchema>): ParsedBatch {
    const commands: StrokeCommand[] = [];
    const errors: CommandError[] = [...response.errors];
    for (const [index, candidate] of response.commands.entries()) {
      const checked = StrokeCommandSchema.safeParse(candidate);
      if (checked.success) {
        commands.push(checked.data);
      } else {
        const issue = checked.error.issues[0];
        errors.push({ index, error: `client_rejected:${issue?.code ?? "invalid"}` });
      }
    }
    return {
      status: "parsed",
      batchId: response.batchId,
      syncEpochUs: response.syncEpochUs,
      commands,
      errors,
      parseMs: response.parseMs,
    };
  }
}

/** Convenience factory: construct, and await INIT. */
export async function createCanvasParserClient(): Promise<CanvasParserClient> {
  const client = new CanvasParserClient();
  await client.ready();
  return client;
}
