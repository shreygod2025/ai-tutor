import { NextResponse } from "next/server";
import { readSessionAccess } from "@/lib/auth/sessionAccess";
import { ASSET_ID_PATTERN, buildAssetKey } from "@/lib/storage/assetKey";
import { getStorage } from "@/lib/storage/storage";
import { assetResponse } from "@/lib/media/assetResponse";
import { loadSessionContext } from "@/lib/db/sessionContext";
import { sessionLessonAssetKey } from "@/lib/lessons/repository";

export const runtime = "nodejs";

export async function GET(request: Request, context: { params: Promise<{ assetId: string }> }) {
  const access = await readSessionAccess();
  if (!access) return new NextResponse(null, { status: 401 });
  const { assetId } = await context.params;
  if (!ASSET_ID_PATTERN.test(assetId)) return new NextResponse(null, { status: 404 });
  try {
    // A recording or image of the lesson this session is pinned to, else the session's own upload.
    const sharedKey = await sessionLessonAssetKey(access.sessionId, access.tenantId, assetId);
    if (sharedKey && !(await loadSessionContext(access.sessionId, access.tenantId))) return new NextResponse(null, { status: 404 });
    const key = sharedKey ?? buildAssetKey({ tenantId: access.tenantId, sessionId: access.sessionId, assetId });
    const object = await getStorage().get(key);
    if (!object) return new NextResponse(null, { status: 404 });
    return assetResponse(request, object);
  } catch (error) {
    console.error("[asset] storage read failed", error);
    return new NextResponse(null, { status: 503 });
  }
}
