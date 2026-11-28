import { SignJWT, jwtVerify } from "jose";
import { cookies } from "next/headers";
import { z } from "zod";
import { LIMITS } from "@tutor/contracts";
import { serverEnv } from "@/lib/config";

export const SESSION_ACCESS_COOKIE = "tutor_session_access";

const SessionAccessSchema = z.object({
  sessionId: z.string().uuid(),
  tenantId: z.string().min(1),
  studentId: z.string().min(1),
});

export type SessionAccess = z.infer<typeof SessionAccessSchema>;

function signingKey(): Uint8Array {
  return new TextEncoder().encode(serverEnv.LIVEKIT_API_SECRET);
}

export async function mintSessionAccess(access: SessionAccess): Promise<string> {
  return new SignJWT(access)
    .setProtectedHeader({ alg: "HS256", typ: "JWT" })
    .setIssuedAt()
    .setExpirationTime(`${LIMITS.livekit.tokenTtlSeconds}s`)
    .setAudience("tutor-session-access")
    .sign(signingKey());
}

export async function readSessionAccess(): Promise<(SessionAccess & { expiresAt: number }) | null> {
  const token = (await cookies()).get(SESSION_ACCESS_COOKIE)?.value;
  if (!token) return null;
  try {
    const { payload } = await jwtVerify(token, signingKey(), {
      audience: "tutor-session-access",
      algorithms: ["HS256"],
      clockTolerance: LIMITS.jwt.clockToleranceSeconds,
    });
    if (!payload.exp || payload.exp <= Math.floor(Date.now() / 1000)) return null;
    return { ...SessionAccessSchema.parse(payload), expiresAt: payload.exp };
  } catch {
    return null;
  }
}
