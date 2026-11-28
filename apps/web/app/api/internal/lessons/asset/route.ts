import { LessonRefSchema } from "@tutor/contracts";

import { lessonAssetKey } from "@/lib/lessons/repository";
import { workerAuthorized } from "@/lib/lessons/publisherAuth";
import { assetResponse } from "@/lib/media/assetResponse";
import { ASSET_ID_PATTERN } from "@/lib/storage/assetKey";
import { getStorage } from "@/lib/storage/storage";

export const runtime = "nodejs";

/** A lesson's linked file, for the worker that transcribes or describes it. */
export async function GET(request: Request) {
  if (!workerAuthorized(request)) return new Response(null, { status: 401 });
  const params = new URL(request.url).searchParams;
  const tenantId = params.get("tenantId");
  const assetId = params.get("assetId") ?? "";
  const ref = LessonRefSchema.safeParse({
    lessonId: params.get("lessonId"),
    version: params.get("version"),
  });
  if (!tenantId || !ref.success || !ASSET_ID_PATTERN.test(assetId)) {
    return new Response(null, { status: 400 });
  }
  try {
    const key = await lessonAssetKey(tenantId, ref.data.lessonId, ref.data.version, assetId);
    const object = key ? await getStorage().get(key) : null;
    return object ? assetResponse(request, object) : new Response(null, { status: 404 });
  } catch {
    return new Response(null, { status: 503 });
  }
}
