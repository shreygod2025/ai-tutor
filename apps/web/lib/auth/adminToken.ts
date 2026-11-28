/**
 * The administrator's token: a TCY platform JWT with the `admin` role. Its `org` claim is
 * the only tenant an administrator's request ever touches.
 *
 * A read may reuse a token while it is valid. An action that changes data names what it
 * does (`once`): the token's `jti` is claimed for that one action, so it cannot be replayed
 * or turned on another target.
 */
import type { PlatformJwtClaims } from "@tutor/contracts";

import { AuthError, verifyPlatformJwt } from "@/lib/auth/verifyPlatformJwt";
import { bodyDigest } from "@/lib/auth/jtiReplayStore";
import { ServiceError } from "@/lib/lessons/http";

const UNAVAILABLE = new Set<AuthError["code"]>(["JWKS_UNAVAILABLE", "REPLAY_STORE_UNAVAILABLE"]);

export async function adminClaims(
  request: Request,
  options: { once?: string } = {},
): Promise<PlatformJwtClaims> {
  const token = /^Bearer (\S+)$/i.exec(request.headers.get("authorization") ?? "")?.[1];
  if (!token) throw new ServiceError("unauthorized", 401);
  let claims: PlatformJwtClaims;
  try {
    claims = await verifyPlatformJwt(token, {
      bodyDigest: bodyDigest(options.once ?? "admin-read"),
      claimReplay: options.once !== undefined,
    });
  } catch (error) {
    if (!(error instanceof AuthError)) throw error;
    if (UNAVAILABLE.has(error.code)) throw new ServiceError("auth_unavailable", 503);
    if (error.code === "DUPLICATE_INIT") throw new ServiceError("token_used_for_another_action", 409);
    throw new ServiceError("unauthorized", 401);
  }
  if (claims.role !== "admin") throw new ServiceError("unauthorized", 403);
  return claims;
}
