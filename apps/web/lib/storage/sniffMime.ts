/**
 * MIME sniffing from bytes (W2-T10 step 2, P-R29).
 *
 * docs/operations/security.md says it flatly: "Never trust the `Content-Type` header; it is
 * attacker-supplied." The filename extension is worse — it reaches the server
 * only as a string the uploader typed, and on the way back out it is what a
 * naive proxy uses to pick a response `Content-Type`, which is the stored-XSS
 * path. So neither is read anywhere in this module. The sniffed type is the only
 * value that is persisted, and the only value an asset proxy may echo.
 *
 * The patterns are the WHATWG MIME Sniffing Standard's, unchanged
 * (https://mimesniff.spec.whatwg.org/, "Matching an image type pattern" and
 * "Identifying a resource with an unknown MIME type"). They are spelled as hex
 * so that a reader can check them against the spec table byte for byte.
 *
 * WHAT SNIFFING CAN AND CANNOT DO — state this honestly, because the difference
 * decides where the real defence lives:
 *
 *   It CAN bound the type. A GIF or a ZIP declared as `image/png` is refused
 *   here, and that is the whole of step 2.
 *
 *   It CANNOT exclude polyglots. `FF D8 FF` followed by appended HTML is a valid
 *   JPEG to every sniffer alive, and SVG, HTML and JavaScript are all valid
 *   UTF-8 with no binary data byte, so they sniff as `text/plain` and are
 *   ACCEPTED by the exclusion rule below. That is not a bug in this file and no
 *   amount of pattern-matching fixes it. The damage is bounded by the RESPONSE:
 *   an asset proxy must always answer with the stored sniffed type plus
 *   `X-Content-Type-Options: nosniff`, and must never emit `text/html` or
 *   `image/svg+xml`. See the assetId contract in `assetKey.ts`.
 *
 * Membership is tested against `LIMITS.upload.allowedMimeTypes` and not against
 * the table below, so removing a type from limits.json removes it from the
 * endpoint even though this file could still recognise it.
 */
import { LIMITS } from "@tutor/contracts";

/**
 * Bytes needed to decide every signature in the table.
 *
 * A length, not a tunable: the longest pattern (WebP) ends at index 13. Every
 * one of the four binary types is therefore decided from the first chunk, before
 * anything has been buffered.
 */
export const SIGNATURE_WINDOW_BYTES = 14;

interface SignaturePattern {
  readonly mime: string;
  /** Expected bytes. Positions whose mask is 0x00 are ignored. */
  readonly bytes: readonly number[];
  readonly mask: readonly number[];
}

const IGNORE = 0x00;
const EXACT = 0xff;

/**
 * Signature table. Offset 0 only — never "somewhere in the first 1024 bytes".
 *
 * Tolerating leading junk (the Acrobat leniency convention for `%PDF-`) is
 * exactly what lets one file satisfy two sniffers with two different answers,
 * which is the class of bug sniffing exists to close.
 */
const SIGNATURES: readonly SignaturePattern[] = [
  {
    // "\xFF\xD8\xFF" — SOI plus the indicator byte of the next marker.
    mime: "image/jpeg",
    bytes: [0xff, 0xd8, 0xff],
    mask: [EXACT, EXACT, EXACT],
  },
  {
    // "\x89PNG\r\n\x1A\n"
    mime: "image/png",
    bytes: [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a],
    mask: [EXACT, EXACT, EXACT, EXACT, EXACT, EXACT, EXACT, EXACT],
  },
  {
    // "RIFF" + four ignored size bytes + "WEBPVP".
    //
    // Checking through byte 13 (the "VP") rather than stopping at "WEBP" at byte
    // 11 is what rejects a non-WebP RIFF container such as a WAV or an AVI.
    // Every real WebP chunk fourcc is VP8 / VP8L / VP8X, so the "VP" always
    // holds.
    mime: "image/webp",
    bytes: [0x52, 0x49, 0x46, 0x46, 0x00, 0x00, 0x00, 0x00, 0x57, 0x45, 0x42, 0x50, 0x56, 0x50],
    mask: [
      EXACT,
      EXACT,
      EXACT,
      EXACT,
      IGNORE,
      IGNORE,
      IGNORE,
      IGNORE,
      EXACT,
      EXACT,
      EXACT,
      EXACT,
      EXACT,
      EXACT,
    ],
  },
  {
    // "%PDF-"
    mime: "application/pdf",
    bytes: [0x25, 0x50, 0x44, 0x46, 0x2d],
    mask: [EXACT, EXACT, EXACT, EXACT, EXACT],
  },
];

/** UTF-8 byte order mark. Stripped, not rejected: it is ordinary in Windows text. */
const UTF8_BOM = [0xef, 0xbb, 0xbf] as const;

/** UTF-16 byte order marks. Recognised so they can be refused deliberately. */
const UTF16_BOMS: readonly (readonly number[])[] = [
  [0xfe, 0xff],
  [0xff, 0xfe],
];

function startsWith(bytes: Uint8Array, prefix: readonly number[]): boolean {
  if (bytes.length < prefix.length) {
    return false;
  }
  return prefix.every((b, i) => bytes[i] === b);
}

function matches(bytes: Uint8Array, pattern: SignaturePattern): boolean {
  if (bytes.length < pattern.bytes.length) {
    return false;
  }
  for (let i = 0; i < pattern.bytes.length; i += 1) {
    if ((bytes[i] & pattern.mask[i]) !== pattern.bytes[i]) {
      return false;
    }
  }
  return true;
}

/**
 * A "binary data byte" as the MIME Sniffing Standard defines it:
 * 0x00-0x08, 0x0B, 0x0E-0x1A, 0x1C-0x1F.
 *
 * Note the two gaps, and that they are deliberate in the spec: 0x0C (form feed)
 * and 0x1B (escape) are NOT binary data bytes.
 */
export function isBinaryDataByte(byte: number): boolean {
  return (
    (byte >= 0x00 && byte <= 0x08) ||
    byte === 0x0b ||
    (byte >= 0x0e && byte <= 0x1a) ||
    (byte >= 0x1c && byte <= 0x1f)
  );
}

function containsBinaryDataByte(bytes: Uint8Array): boolean {
  for (let i = 0; i < bytes.length; i += 1) {
    if (isBinaryDataByte(bytes[i])) {
      return true;
    }
  }
  return false;
}

/**
 * Signature match against a PREFIX of the upload.
 *
 * Returns the matched type, or `null` when no signature applies. `null` does not
 * mean "reject": `text/plain` has no signature and is decided by exclusion once
 * the whole (already size-capped) buffer is in hand.
 */
export function sniffSignature(prefix: Uint8Array): string | null {
  for (const pattern of SIGNATURES) {
    if (matches(prefix, pattern)) {
      return pattern.mime;
    }
  }
  return null;
}

/**
 * Can this upload still turn out to be an allowed type?
 *
 * Called on the FIRST chunk so the route can refuse a wrong-typed file without
 * draining the rest of the body. It answers "no" only when it is certain: no
 * signature matched AND the prefix already contains a binary data byte, so the
 * `text/plain` exclusion rule cannot rescue it either.
 *
 * A short first chunk (fewer than `SIGNATURE_WINDOW_BYTES` bytes) is never
 * refused here — a truncated PNG header would otherwise be rejected as text.
 * The full decision still runs in `sniffMimeType`.
 */
export function canStillBeAllowed(prefix: Uint8Array): boolean {
  if (prefix.length < SIGNATURE_WINDOW_BYTES) {
    return true;
  }
  if (sniffSignature(prefix) !== null) {
    return true;
  }
  return !containsBinaryDataByte(prefix);
}

/**
 * The full decision, over the complete (size-capped) buffer.
 *
 * Order is signatures first, then `text/plain` by exclusion — a file that
 * matches a signature is that type even if its bytes would also decode as text.
 *
 * `text/plain` is accepted only when ALL of the following hold:
 *   - no signature matched;
 *   - there is no UTF-16 BOM (see below);
 *   - the bytes contain no binary data byte;
 *   - the bytes decode as UTF-8 with `fatal: true`.
 *
 * UTF-16 is refused on purpose rather than sniffed as text. Everything
 * downstream that reads an uploaded text asset — the tutor, the board's `alt`
 * text — treats it as UTF-8, and accepting a UTF-16 file would store bytes that
 * every later reader mis-decodes while the stored type claims otherwise.
 * Refusing is visible and recoverable ("save this file as UTF-8"); accepting is
 * silent corruption.
 *
 * @returns the sniffed type, or `null` when nothing matched.
 */
export function sniffMimeType(bytes: Uint8Array): string | null {
  const signature = sniffSignature(bytes);
  if (signature !== null) {
    return signature;
  }
  for (const bom of UTF16_BOMS) {
    if (startsWith(bytes, bom)) {
      return null;
    }
  }
  const body = startsWith(bytes, UTF8_BOM) ? bytes.subarray(UTF8_BOM.length) : bytes;
  if (containsBinaryDataByte(body)) {
    return null;
  }
  try {
    new TextDecoder("utf-8", { fatal: true }).decode(body);
  } catch {
    return null;
  }
  return "text/plain";
}

/**
 * Membership against `LIMITS.upload.allowedMimeTypes`.
 *
 * Separate from sniffing so that limits.json stays the authority on WHAT is
 * allowed while this file stays the authority on WHAT IT IS. Narrowing the list
 * in limits.json narrows the endpoint with no code change.
 */
export function isAllowedMimeType(mime: string | null): mime is string {
  return mime !== null && (LIMITS.upload.allowedMimeTypes as readonly string[]).includes(mime);
}
