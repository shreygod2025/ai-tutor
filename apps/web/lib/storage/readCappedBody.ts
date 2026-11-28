/**
 * The streaming size gate (W2-T10 step 1, P-R29) and the early type refusal
 * (step 2).
 *
 * WHY THIS IS HAND-WRITTEN AND NOT CONFIGURATION. Next 15 has no body-size
 * option for a Route Handler. `experimental.serverActions.bodySizeLimit` applies
 * to Server Actions only (node_modules/next/dist/server/app-render/action-handler.js)
 * and `experimental.middlewareClientMaxBodySize` applies to the middleware body
 * clone (node_modules/next/dist/server/body-streams.js); the route segment config
 * surface is dynamic / dynamicParams / revalidate / fetchCache / runtime /
 * preferredRegion / maxDuration and nothing else. Setting either of those two
 * would read, in review, as a control that exists. The cap has to be code.
 *
 * WHY `request.arrayBuffer()` / `request.formData()` ARE NOT USED. Both buffer
 * the entire body before the caller sees byte one, which structurally defeats
 * step 1. That is the single easiest way to ship a route that looks correct and
 * enforces nothing, so the raw-bytes wire shape is a requirement of the endpoint
 * and not a preference — see the note in the route handler.
 *
 * WHAT THE GATE ACTUALLY BUYS, stated precisely so the claim is defensible: the
 * bytes still arrive at the process, because the socket delivers them. What is
 * prevented is AGGREGATING, PARSING AND STORING them. That is what "refused
 * before the body is read further" means here.
 *
 * WHY `reader.cancel()` IS MANDATORY AND `return` IS NOT ENOUGH. Next builds the
 * request stream straight off the Node `IncomingMessage`
 * (node_modules/next/dist/server/base-http/node.js: the 'data' handler is
 * attached in `start()` and enqueues with the default queuing strategy). There
 * is no backpressure to the socket. Stop reading without cancelling and the
 * stream's internal queue keeps growing in memory — the 413 would have protected
 * nothing. Every refusal path below cancels.
 */

/** Why a capped read stopped early. */
export type CappedBodyFailure = "too_large" | "type_refused" | "empty";

export type CappedBodyResult =
  | { readonly ok: true; readonly bytes: Uint8Array; readonly byteLength: number }
  | { readonly ok: false; readonly failure: CappedBodyFailure; readonly bytesRead: number };

export interface CappedBodyOptions {
  /** `LIMITS.upload.maxBytes`. Passed in; never read from limits.json here. */
  readonly maxBytes: number;
  /**
   * Bytes to accumulate before the prefix check runs. The route passes
   * `SIGNATURE_WINDOW_BYTES`.
   */
  readonly prefixBytes: number;
  /**
   * Called ONCE, as soon as `prefixBytes` bytes are in hand (or at end of
   * stream, whichever comes first). Returning false aborts the read with
   * `type_refused` and cancels the reader, so a wrong-typed file is refused
   * without draining the rest of the body.
   */
  readonly acceptPrefix: (prefix: Uint8Array) => boolean;
}

function concat(chunks: readonly Uint8Array[], total: number): Uint8Array {
  const out = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    out.set(chunk, offset);
    offset += chunk.length;
  }
  return out;
}

/**
 * Read a request body with a hard byte cap and a prefix type check.
 *
 * The counter is the load-bearing gate, not `Content-Length`. Measured on this
 * repo's Node (v22.15.0): a `Request` built with a `Uint8Array` body reports
 * `content-length` as `null`, and a chunked transfer has no such header at all.
 * The route checks the header first as a fast path — it lets an oversized upload
 * be refused without touching the stream — but a caller that omits or lies about
 * it is caught here.
 *
 * The buffer that comes back is bounded by `maxBytes` by construction, which is
 * what makes the PDF scans in `pdfInspect.ts` safe to run over it.
 */
export async function readCappedBody(
  body: ReadableStream<Uint8Array> | null,
  options: CappedBodyOptions,
): Promise<CappedBodyResult> {
  if (body === null) {
    return { ok: false, failure: "empty", bytesRead: 0 };
  }

  const reader = body.getReader();
  const chunks: Uint8Array[] = [];
  let received = 0;
  let prefixChecked = false;

  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      if (value === undefined || value.length === 0) {
        continue;
      }

      received += value.length;
      // Counted BEFORE the chunk is kept, so the buffer never exceeds the cap
      // by a whole chunk.
      if (received > options.maxBytes) {
        await reader.cancel();
        return { ok: false, failure: "too_large", bytesRead: received };
      }
      chunks.push(value);

      if (!prefixChecked && received >= options.prefixBytes) {
        prefixChecked = true;
        const prefix = concat(chunks, received).subarray(0, options.prefixBytes);
        if (!options.acceptPrefix(prefix)) {
          await reader.cancel();
          return { ok: false, failure: "type_refused", bytesRead: received };
        }
      }
    }
  } finally {
    // Releasing the lock is not the same as cancelling, and both refusal paths
    // above have already cancelled. This is for the success and throw paths.
    reader.releaseLock();
  }

  if (received === 0) {
    return { ok: false, failure: "empty", bytesRead: 0 };
  }

  const bytes = concat(chunks, received);

  // A body shorter than the prefix window never had its prefix checked above.
  // Check it now rather than letting a two-byte upload skip step 2 entirely.
  if (!prefixChecked && !options.acceptPrefix(bytes)) {
    return { ok: false, failure: "type_refused", bytesRead: received };
  }

  return { ok: true, bytes, byteLength: received };
}
