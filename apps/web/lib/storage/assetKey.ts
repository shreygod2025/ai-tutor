/**
 * Storage keys and the `assetId` contract (W2-T10, P-R29 steps 5 and 6).
 *
 * The template is `LIMITS.upload.storagePathTemplate` and is filled the same way
 * `apps/web/app/api/session/initialize/route.ts` fills
 * `LIMITS.livekit.studentIdentityTemplate` — `.replace("{name}", value)` on the
 * value from limits.json. It is never retyped here; `.agents/hooks/verify-limits.py`
 * would fail the commit if it were.
 */
import { randomUUID } from "node:crypto";
import { LIMITS } from "@tutor/contracts";

/* -------------------------------------------------------------------------- */
/* The assetId contract — read this before building W2-T12                     */
/* -------------------------------------------------------------------------- */
/**
 * What an `assetId` is, and what a consumer may assume about it.
 *
 * 1. FORMAT. A v4 UUID string, lower-case, minted by `crypto.randomUUID()` on
 *    the server. It matches `ASSET_ID_PATTERN` below. It is NEVER taken from the
 *    request: a client-supplied id is a cross-tenant overwrite and a path
 *    traversal in one substitution.
 *
 * 2. SCOPE. An `assetId` is meaningless on its own. It resolves only in the
 *    context of the (tenantId, sessionId) pair it was uploaded under, because
 *    the storage key is `tenant:{tenantId}/session:{sessionId}/asset:{assetId}`.
 *    A reader must therefore re-derive the key from the CALLER's verified
 *    tenant, never from anything the caller sends. Two tenants that somehow
 *    guessed the same uuid would still read different objects.
 *
 * 3. HOW THE BOARD USES IT (W2-T11, already landed). `STROKE_BATCH` carries
 *    `{ op: "image", assetId, x, y, w, h, alt? }`; `NativeSvgAdapter.tsx` renders
 *    `<image href={`/api/assets/${encodeURIComponent(assetId)}`}>`. That proxy
 *    route DOES NOT EXIST YET — see the INTEGRATION POINT at the foot of this
 *    file. It is W2-T12's, not this task's.
 *
 * 4. WHAT THE ID IS NOT. Not a URL, not a bucket path, not a presigned link,
 *    and not a capability: possession of an `assetId` must never be sufficient
 *    to read the bytes. Authorization is re-checked on every read.
 *
 * 5. WHERE THE TYPE COMES FROM. `AssetMetadata.contentType` — the value the
 *    server sniffed from the bytes. A consumer must not infer a type from the
 *    filename, the `alt` text, or a client-declared `Content-Type`.
 */
export const ASSET_ID_CONTRACT = "tenant:{tenantId}/session:{sessionId}/asset:{assetId}" as const;

/** A minted assetId. Lower-case v4 UUID; nothing else is accepted on a read. */
export const ASSET_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/**
 * Characters a template value may contain.
 *
 * Deliberately an allowlist and deliberately narrow. The template is filled by
 * string substitution, so a value carrying `/` or `..` does not "escape a
 * directory" in some later sanitiser — it changes which tenant's prefix the
 * object lands in. `org` is signed by TCY and a session id is a uuid, so this
 * costs nothing legitimate today; it is here so that it still costs nothing
 * when someone widens what may reach this function.
 */
const TEMPLATE_TOKEN = /^[A-Za-z0-9_-]+$/;

/** A key segment longer than this is a bug or an attack, never a real id. */
const MAX_TOKEN_LENGTH = LIMITS.upload.maxStorageTokenChars;

export class InvalidKeyTokenError extends Error {
  constructor(readonly field: string, readonly value: string) {
    super(`${field} is not a valid storage-key token`);
  }
}

function requireToken(field: string, value: string): string {
  if (value.length === 0 || value.length > MAX_TOKEN_LENGTH || !TEMPLATE_TOKEN.test(value)) {
    throw new InvalidKeyTokenError(field, value);
  }
  return value;
}

/** Mint a new asset id. The ONLY place an assetId is created. */
export function mintAssetId(): string {
  return randomUUID();
}

export interface AssetKeyParts {
  /** MUST be the JWT `org` claim (P-R02). Never a body field, query or header. */
  tenantId: string;
  sessionId: string;
  assetId: string;
}

/**
 * Fill `LIMITS.upload.storagePathTemplate`.
 *
 * Every part is validated before substitution, so this function either returns a
 * key of exactly the templated shape or throws. There is no "sanitise and
 * continue" branch: a rejected token means the caller passed something it should
 * not have, and continuing would write the object somewhere unpredictable.
 */
export function buildAssetKey(parts: AssetKeyParts): string {
  return LIMITS.upload.storagePathTemplate
    .replace("{tenantId}", requireToken("tenantId", parts.tenantId))
    .replace("{sessionId}", requireToken("sessionId", parts.sessionId))
    .replace("{assetId}", requireToken("assetId", parts.assetId));
}

/** The prefix every upload of one session is stored under: the template up to its asset. */
export function sessionAssetPrefix(parts: Omit<AssetKeyParts, "assetId">): string {
  return LIMITS.upload.storagePathTemplate
    .split("{assetId}")[0]
    .replace("{tenantId}", requireToken("tenantId", parts.tenantId))
    .replace("{sessionId}", requireToken("sessionId", parts.sessionId));
}

/**
 * Sidecar key holding the asset's metadata.
 *
 * A suffix on the object key rather than a row in Postgres, because
 * `migrations/0001_session_records.sql` has no assets table and migrations are
 * not this task's to write. It keeps the sniffed type, the byte length and the
 * digest inside the same tenant-prefixed prefix as the bytes they describe, so a
 * reader that is authorised for one is authorised for the other by construction.
 * See the INTEGRATION POINT below for what replaces it.
 */
export function metadataKey(assetKey: string): string {
  return `${assetKey}.meta.json`;
}

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W2-T10): what plugs in after this                        */
/* -------------------------------------------------------------------------- */
/*
 * 1. THE ASSET PROXY, `apps/web/app/api/assets/[assetId]/route.ts`, does not
 *    exist. `NativeSvgAdapter.tsx:129` already points at it. It must:
 *      - re-derive the key from the CALLER's verified tenant and the session the
 *        connection belongs to, never from the request;
 *      - answer with `AssetMetadata.contentType` and nothing else, plus
 *        `X-Content-Type-Options: nosniff` and `Cache-Control: private, no-store`;
 *      - never redirect to the bucket and never mint a presigned URL.
 *    Its authorization is an open decision (an inline SVG `<image href>` cannot
 *    carry an Authorization header and apps/web sets no cookie today), so it
 *    needs an ADR per docs/contributing/agentic/dev-loop.md step 7. That is W2-T12's work.
 *
 * 2. THE `session_assets` TABLE replaces the `.meta.json` sidecar when a
 *    migration owner adds one: (asset_id pk, tenant_id, session_id, content_type,
 *    byte_length, sha256, width, height, created_at). `AssetMetadata` in
 *    `assetMetadata.ts` is already that row's shape. Keep `tenant_id` sourced
 *    from the JWT `org` claim, and filter every read on it.
 *
 * 3. RETENTION. BP10 section 8's sweep and the deletion endpoint are Week 4.
 *    `StoragePort.delete()` is here so that neither needs a new seam.
 */
