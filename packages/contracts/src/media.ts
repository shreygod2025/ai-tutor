import { z } from "zod";
import { LIMITS } from "./limits";

/** Browser-safe reference to approved bytes stored inside the session boundary. */
export const MediaAssetSchema = z.object({
  id: z.string().min(1),
  assetId: z.string().uuid(),
  kind: z.enum(LIMITS.enums.mediaKind),
  title: z.string().min(1),
  mimeType: z.string().min(1),
  sha256: z.string().regex(/^[a-f0-9]{64}$/).optional(),
  alt: z.string().optional(),
}).strict();
export type MediaAsset = z.infer<typeof MediaAssetSchema>;
