import { timingSafeEqual } from "node:crypto";
import { serverEnv } from "@/lib/config";
import { loadSessionContext } from "@/lib/db/sessionContext";
import { ASSET_ID_PATTERN, buildAssetKey } from "@/lib/storage/assetKey";
import { getStorage } from "@/lib/storage/storage";
import { assetResponse } from "@/lib/media/assetResponse";
import { sessionLessonAssetKey } from "@/lib/lessons/repository";

export const runtime = "nodejs";

/** The worker reads a lesson's file or a learner's upload, for a live, persisted session only. */
export async function GET(request: Request, context: { params: Promise<{ sessionId: string; assetId: string }> }) {
  const expected = Buffer.from(serverEnv.WORKER_SHARED_SECRET ?? serverEnv.LIVEKIT_API_SECRET);
  const supplied = Buffer.from(request.headers.get("authorization")?.replace(/^Bearer\s+/i, "") ?? "");
  if (!expected.length || expected.length !== supplied.length || !timingSafeEqual(expected, supplied)) return new Response(null, { status: 401 });
  const { sessionId, assetId } = await context.params;
  const tenantId = new URL(request.url).searchParams.get("tenantId");
  if (!ASSET_ID_PATTERN.test(sessionId) || !ASSET_ID_PATTERN.test(assetId) || !tenantId) return new Response(null, { status: 400 });
  try {
    const handoff = await loadSessionContext(sessionId, tenantId);
    if (!handoff) return new Response(null, { status: 404 });
    // A file of the lesson this session is pinned to, else an upload under this live
    // session's own namespace: never another session's key.
    const key = (await sessionLessonAssetKey(sessionId, tenantId, assetId))
      ?? buildAssetKey({ sessionId, tenantId, assetId });
    const object = await getStorage().get(key);
    return object ? assetResponse(request, object) : new Response(null, { status: 404 });
  } catch { return new Response(null, { status: 503 }); }
}
