/**
 * Environment for the storage adapters (W2-T10).
 *
 * WHY THIS IS NOT IN `apps/web/lib/config.ts`, which is otherwise "the Next.js
 * app's only door to process.env": that file is owned by another lane this
 * week and a second agent editing it concurrently is how a merge loses a
 * variable. These fields are written in the exact shape `ServerEnvSchema`
 * expects so the join is a copy, not a redesign, and the handoff names them for
 * a human. The rule the module docstring states still holds — every read below
 * is `process.env.X || undefined`, validated once, cached, and nothing outside
 * `lib/storage/` reads these names.
 *
 * NOTHING HERE MAY EVER REACH `publicEnv`. `STORAGE_SECRET_ACCESS_KEY` is a
 * credential and `STORAGE_ENDPOINT` is a bucket host; both in the browser is
 * exactly what P-R29 step 6 forbids, and `.agents/hooks/verify-forbidden.py`
 * exists because that mistake is easy to make quietly.
 */
import "@/lib/env";
import path from "node:path";
import { z } from "zod";

/** Matches the MinIO service Compose publishes (docker-compose.yml, ports 9000/9001). */
const DEFAULT_STORAGE_ENDPOINT = "http://127.0.0.1:9000";

/**
 * MinIO ignores the region but SigV4 does not: the signature is computed over
 * it, so the client and the server must agree on a string. `us-east-1` is what
 * MinIO answers with by default, which is why it is the value here.
 */
const DEFAULT_STORAGE_REGION = "us-east-1";

const DEFAULT_STORAGE_BUCKET = "tutor-uploads";

/** Repo-local, dev-only. Add `.uploads/` to .gitignore — see the handoff. */
const DEFAULT_UPLOAD_FS_ROOT = path.resolve(process.cwd(), ".uploads");

const StorageEnvSchema = z.object({
  /**
   * Which adapter `getStorage()` builds.
   *
   * `fs` is the default so that `npm run test`, a fresh clone and a laptop with
   * no Docker all work with zero configuration. `s3` is the real path: MinIO in
   * Compose today, whatever W4 puts on TCY's VM tomorrow. One adapter serves
   * both because MinIO speaks the S3 API.
   */
  STORAGE_DRIVER: z.enum(["fs", "s3"]).default("fs"),
  /** Root directory for the `fs` driver. Never served directly by the web server. */
  UPLOAD_FS_ROOT: z.string().min(1).default(DEFAULT_UPLOAD_FS_ROOT),
  /** S3-compatible endpoint. For MinIO this is required; for real AWS, omit it. */
  STORAGE_ENDPOINT: z.string().min(1).default(DEFAULT_STORAGE_ENDPOINT),
  STORAGE_BUCKET: z.string().min(1).default(DEFAULT_STORAGE_BUCKET),
  STORAGE_REGION: z.string().min(1).default(DEFAULT_STORAGE_REGION),
  /**
   * Credentials. Deliberately NO defaults, unlike `LIVEKIT_API_KEY`/`SECRET` in
   * lib/config.ts: those defaults ("devkey"/"secret") are LiveKit's own
   * published dev values, whereas hardcoding the Compose MinIO password here
   * would put a credential in a source file that the secrets scan in
   * `scripts/git-hooks/pre_commit.py` is there to catch. The Compose values
   * live in docker-compose.yml; export them, or run the `fs` driver.
   */
  STORAGE_ACCESS_KEY_ID: z.string().min(1).optional(),
  STORAGE_SECRET_ACCESS_KEY: z.string().min(1).optional(),
  /**
   * Mandatory for MinIO. Virtual-host-style buckets need a DNS name per bucket,
   * which the Compose network does not provide, so the request must be
   * `http://host:9000/<bucket>/<key>` rather than `http://<bucket>.host:9000/`.
   */
  STORAGE_FORCE_PATH_STYLE: z.boolean().default(true),
});

export type StorageEnv = z.infer<typeof StorageEnvSchema>;

let cached: StorageEnv | undefined;

function parseBoolean(raw: string | undefined): boolean | undefined {
  if (raw === undefined || raw === "") {
    return undefined;
  }
  return !["0", "false", "no", "off"].includes(raw.trim().toLowerCase());
}

/** Validated storage environment. Server-only; throws if reached from a bundle. */
export function storageEnv(): StorageEnv {
  if (typeof window !== "undefined") {
    throw new Error(
      "storageEnv() was read from client code. It holds bucket credentials and " +
        "must never be bundled for the browser.",
    );
  }
  if (cached) {
    return cached;
  }
  const parsed = StorageEnvSchema.safeParse({
    STORAGE_DRIVER: process.env.STORAGE_DRIVER || undefined,
    UPLOAD_FS_ROOT: process.env.UPLOAD_FS_ROOT || undefined,
    STORAGE_ENDPOINT: process.env.STORAGE_ENDPOINT || undefined,
    STORAGE_BUCKET: process.env.STORAGE_BUCKET || undefined,
    STORAGE_REGION: process.env.STORAGE_REGION || undefined,
    STORAGE_ACCESS_KEY_ID: process.env.STORAGE_ACCESS_KEY_ID || undefined,
    STORAGE_SECRET_ACCESS_KEY: process.env.STORAGE_SECRET_ACCESS_KEY || undefined,
    STORAGE_FORCE_PATH_STYLE: parseBoolean(process.env.STORAGE_FORCE_PATH_STYLE),
  });
  if (!parsed.success) {
    throw new Error(`Invalid storage environment: ${parsed.error.message}`);
  }
  cached = parsed.data;
  return cached;
}

/** Drop the cache. Tests only — `vi.stubEnv` cannot reach a memoised value. */
export function resetStorageEnvCache(): void {
  cached = undefined;
}

/** Redacted, log-safe summary. Mirrors `describeServerEnv()` in lib/config.ts. */
export function describeStorageEnv(): string {
  const env = storageEnv();
  const presence = (v: string | undefined) => (v ? "present" : "missing");
  return [
    `driver=${env.STORAGE_DRIVER}`,
    `bucket=${env.STORAGE_BUCKET}`,
    `endpoint=${env.STORAGE_ENDPOINT}`,
    `region=${env.STORAGE_REGION}`,
    `access_key=${presence(env.STORAGE_ACCESS_KEY_ID)}`,
    `secret_key=${presence(env.STORAGE_SECRET_ACCESS_KEY)}`,
    `path_style=${env.STORAGE_FORCE_PATH_STYLE}`,
  ].join(" ");
}
