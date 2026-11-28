/** The tutor worker's side of the internal routes, for the integration tests. */
import { serverEnv } from "@/lib/config";

/** The bearer the worker sends, read from the same environment the routes check it against. */
export const workerSecret = () => serverEnv.WORKER_SHARED_SECRET ?? serverEnv.LIVEKIT_API_SECRET;
