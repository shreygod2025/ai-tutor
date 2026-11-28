/**
 * The object-storage seam (W2-T10, P-R29 step 5).
 *
 * This is the same shape the worker uses for its providers — see
 * `workers/agent/src/tutor_agent/ports.py`: a types-only port with zero
 * behaviour, and the vendor SDK confined to one adapter behind it. The reason
 * is identical. Week 4 puts this on TCY's VM with client-owned keys; when the
 * bucket moves, the change is a new file next to `S3StorageAdapter.ts` and
 * nothing above this line moves.
 *
 * WHAT DOES NOT BELONG HERE
 * -------------------------
 * No URL of any kind. There is deliberately no `publicUrl()`, no
 * `presignedUrl()` and no `endpoint` on this interface, because P-R29 step 6
 * ("never a public URL") is not a policy the callers are asked to remember — it
 * is a method that does not exist. A presigned GET is a public URL with a
 * timer: it leaks the bucket host and an object key that literally spells
 * `tenant:<id>/session:<id>`, it survives in history and `Referer`, and it
 * cannot be revoked before it expires. The board references an `assetId` and
 * the browser fetches a same-origin proxy; see `ASSET_ID_CONTRACT` in
 * `apps/web/lib/storage/assetKey.ts`.
 *
 * Nothing here reads the environment either. `storageConfig.ts` is the only
 * door, mirroring the rule at the top of `tutor_agent/config.py`.
 */

/** Bytes plus the type they were STORED as. Never a client-declared type. */
export interface StoredObject {
  /** The canonical key, exactly as `LIMITS.upload.storagePathTemplate` filled it. */
  readonly key: string;
  readonly bytes: Uint8Array;
  /**
   * The MIME type the server sniffed from the bytes at upload time.
   *
   * Load-bearing: this is the only value an asset proxy may echo in a
   * `Content-Type` header. The client's declared type and the filename
   * extension are attacker-authored strings that travelled in the same request
   * as the bytes they claim to describe, and are never persisted.
   */
  readonly contentType: string;
}

/** What `head()` can answer without moving the bytes. */
export interface StoredObjectHead {
  readonly key: string;
  readonly contentType: string;
  readonly byteLength: number;
}

/**
 * The four operations the upload path and its future readers need.
 *
 * Implementations MUST:
 *   - treat `key` as opaque and canonical; any escaping a backing store needs
 *     (NTFS cannot hold the `:` in the template) happens inside the adapter, so
 *     the key persisted in metadata never drifts from the key on the wire;
 *   - return `null` rather than throw for a missing object;
 *   - throw on transport or credential failure, so a caller cannot mistake
 *     "storage is down" for "the object is not there".
 */
export interface StoragePort {
  /** Human-readable driver name, for logs and the upload response. */
  readonly driver: string;
  put(key: string, bytes: Uint8Array, contentType: string): Promise<void>;
  get(key: string): Promise<StoredObject | null>;
  head(key: string): Promise<StoredObjectHead | null>;
  delete(key: string): Promise<void>;
  /** Delete every object whose key starts with `prefix`; returns how many were deleted. */
  deletePrefix(prefix: string): Promise<number>;
}
