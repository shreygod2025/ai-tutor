/**
 * Who may publish a lesson, and which caller is the tutor worker.
 *
 * A publisher is a server-side identity configured in `TCY_MATERIAL_CREDENTIALS`: the
 * credential names the tenant, so no request body or header ever does. The worker's
 * internal routes are authenticated with the shared worker secret.
 */
import { createHash, timingSafeEqual } from "node:crypto";
import { z } from "zod";
import { LIMITS } from "@tutor/contracts";
import { serverEnv } from "@/lib/config";

const Credentials = z.array(
  z
    .object({
      id: z.string().min(1),
      tenantId: z.string().min(1),
      tokenSha256: z.string().regex(/^[a-f0-9]{64}$/),
      scopes: z.array(z.enum(LIMITS.enums.materialServiceScope)).min(1),
    })
    .strict(),
);
export type PublisherIdentity = z.infer<typeof Credentials>[number];

type Scope = (typeof LIMITS.enums.materialServiceScope)[number];
/** Publishes, withdraws and reads lessons: the first scope. Approves documents: the second. */
export const [PUBLISH_SCOPE, REVIEW_SCOPE] = LIMITS.enums.materialServiceScope;

/** The configured publisher the bearer token belongs to, when it holds `scope`; else null. */
export function publisherIdentity(request: Request, scope: Scope = PUBLISH_SCOPE): PublisherIdentity | null {
  const token = /^Bearer (\S+)$/i.exec(request.headers.get("authorization") ?? "")?.[1];
  if (!token) return null;
  let configured: z.infer<typeof Credentials>;
  try {
    configured = Credentials.parse(JSON.parse(serverEnv.TCY_MATERIAL_CREDENTIALS ?? "[]"));
  } catch {
    throw new Error("publisher credential configuration invalid");
  }
  const digest = createHash("sha256").update(token).digest();
  return (
    configured.find(
      (identity) =>
        timingSafeEqual(Buffer.from(identity.tokenSha256, "hex"), digest) &&
        identity.scopes.includes(scope),
    ) ?? null
  );
}

export function workerAuthorized(request: Request): boolean {
  const expected = serverEnv.WORKER_SHARED_SECRET ?? serverEnv.LIVEKIT_API_SECRET;
  const token = /^Bearer (\S+)$/i.exec(request.headers.get("authorization") ?? "")?.[1];
  if (!expected || !token) return false;
  return timingSafeEqual(
    createHash("sha256").update(expected).digest(),
    createHash("sha256").update(token).digest(),
  );
}
