/**
 * The service routes' shared HTTP helpers: one error shape, one bounded body reader.
 *
 * The lesson routes, the worker's internal routes and the admin cost view all answer a
 * failure as `{ code, message }` with the status the error names; the body reader caps
 * what is buffered before anything is parsed.
 */
import { NextResponse } from "next/server";
import { LIMITS } from "@tutor/contracts";

export class ServiceError extends Error {
  constructor(
    readonly code: string,
    readonly status: number,
  ) {
    super(code);
  }
}

/** The response for a failure: a `ServiceError`'s own code and status, else a 503. */
export function serviceFailure(error: unknown) {
  const code = error instanceof ServiceError ? error.code : "persistence_unavailable";
  if (!(error instanceof ServiceError)) {
    const details = error as { name?: unknown; code?: unknown } | null;
    console.error("[service] operation failed", {
      name: typeof details?.name === "string" ? details.name : "unknown",
      code: typeof details?.code === "string" ? details.code : "unknown",
    });
  }
  return NextResponse.json(
    { code, message: code.replaceAll("_", " ") },
    {
      status: error instanceof ServiceError ? error.status : 503,
      headers: { "Cache-Control": "no-store" },
    },
  );
}

/** The request body as text, refused with a 413 once it passes `maxBytes`. */
export async function readBoundedText(request: Request, maxBytes: number): Promise<string> {
  const reader = request.body?.getReader();
  if (!reader) throw new ServiceError("malformed_request", 400);
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > maxBytes) throw new ServiceError("request_too_large", 413);
      chunks.push(value);
    }
    return Buffer.concat(chunks).toString("utf8");
  } catch (error) {
    await reader.cancel().catch(() => undefined);
    if (error instanceof ServiceError) throw error;
    throw new ServiceError("malformed_request", 400);
  } finally {
    reader.releaseLock();
  }
}

/** A JSON body of at most `LIMITS.materials.maxJsonBytes`, parsed. */
export async function readJsonBody(request: Request): Promise<unknown> {
  if (!request.headers.get("content-type")?.includes("application/json"))
    throw new ServiceError("json_required", 415);
  const text = await readBoundedText(request, LIMITS.materials.maxJsonBytes);
  try {
    return JSON.parse(text);
  } catch {
    throw new ServiceError("malformed_request", 400);
  }
}
