/**
 * PDF page count and encryption detection from raw bytes (W2-T10 steps 3 and 4).
 *
 * Zero dependencies on purpose. Adding a real parser (pypdf on the worker,
 * pdfjs-dist on the web) is a decision with a cost — bundle weight, a parser
 * with its own CVE history reading attacker-controlled input inside the web
 * app — and docs/contributing/agentic/dev-loop.md step 7 says a decision between viable
 * alternatives gets an ADR, not a quiet dependency add. What is here is a byte
 * scan, and its limits are documented rather than hidden.
 *
 * The session asset route checks encryption before estimating page count.
 * These are bounded byte heuristics, not semantic PDF extraction or an
 * authoritative parser for arbitrary documents. The proposed TCY curriculum
 * preparation pipeline requires a separate isolated parser/validation boundary.
 */

/**
 * Bytes searched for the linearization parameter dictionary.
 *
 * ISO 32000 F.2.2: a linearized file's first object comes immediately after the
 * header, so it is inside the first kilobyte in practice. A window, not a
 * tunable.
 */
const LINEARIZED_WINDOW_BYTES = 2048;

/**
 * How far either side of a `/Type /Pages` token to look for that node's `/Count`.
 *
 * Either side, because PDF dictionary entries have no defined order and a writer
 * may emit `/Count 12 /Type /Pages /Kids [...]`.
 */
const DICTIONARY_WINDOW_BYTES = 512;

/** Latin-1 so every byte maps to exactly one char and offsets survive. */
function toLatin1(bytes: Uint8Array): string {
  return new TextDecoder("latin1").decode(bytes);
}

/**
 * The three page-count signals, each unreliable in a different way.
 *
 * `null` means "this signal had nothing to say", which is different from 0.
 */
export interface PdfPageSignals {
  /**
   * (1) `/Linearized ... /N <pages>` in the first object.
   *
   * The most reliable signal when present, because a linearized file states its
   * page count as a fact about itself. Absent from most files that were not
   * web-optimised.
   */
  readonly linearizedN: number | null;
  /**
   * (2) The maximum `/Count` on a `/Type /Pages` node.
   *
   * ISO 32000 7.7.3.2: the root page tree node carries `/Count` = the number of
   * leaf pages beneath it. The MAXIMUM rather than the first, because
   * intermediate tree nodes also carry `/Count`. Anchored on `/Type /Pages`
   * rather than on `/Count` alone, because `/Count` also appears on
   * `/Type /Outlines`. Blind to a page tree written into an object stream.
   */
  readonly pagesNodeCount: number | null;
  /**
   * (3) Occurrences of `/Type /Page` (not `/Pages`).
   *
   * Overcounts when incremental updates leave superseded page objects behind, or
   * when the literal text appears inside a content stream. Undercounts to ZERO
   * when the producer packed page dictionaries into an ISO 32000 7.5.7 object
   * stream, which Word, Print-to-PDF and Ghostscript routinely do.
   */
  readonly pageObjectCount: number | null;
}

/** Read every `/Count <int>` inside a window around each `/Type /Pages` token. */
function maxPagesNodeCount(text: string): number | null {
  const typePages = /\/Type\s*\/Pages(?![A-Za-z0-9])/g;
  let best: number | null = null;
  let match: RegExpExecArray | null;
  while ((match = typePages.exec(text)) !== null) {
    const from = Math.max(0, match.index - DICTIONARY_WINDOW_BYTES);
    const to = Math.min(text.length, match.index + DICTIONARY_WINDOW_BYTES);
    const window = text.slice(from, to);
    const counts = window.matchAll(/\/Count\s+(\d+)/g);
    for (const count of counts) {
      const value = Number.parseInt(count[1], 10);
      if (Number.isFinite(value) && (best === null || value > best)) {
        best = value;
      }
    }
  }
  return best;
}

/** Collect all three signals. Exported so a test can assert each one separately. */
export function readPdfPageSignals(bytes: Uint8Array): PdfPageSignals {
  const text = toLatin1(bytes);

  const head = text.slice(0, LINEARIZED_WINDOW_BYTES);
  let linearizedN: number | null = null;
  if (/\/Linearized(?![A-Za-z0-9])/.test(head)) {
    const n = /\/N\s+(\d+)/.exec(head);
    if (n) {
      const value = Number.parseInt(n[1], 10);
      linearizedN = Number.isFinite(value) && value > 0 ? value : null;
    }
  }

  const pagesNodeCount = maxPagesNodeCount(text);

  const pageObjects = text.match(/\/Type\s*\/Page(?![A-Za-z0-9s])/g);
  const pageObjectCount = pageObjects === null || pageObjects.length === 0
    ? null
    : pageObjects.length;

  return { linearizedN, pagesNodeCount, pageObjectCount };
}

/**
 * The page count to enforce the cap against, or `null` when nothing can be said.
 *
 * DECISION, and the alternative it beat. The obvious rule is "any disagreement
 * between the signals is indeterminate, reject". This takes the MAXIMUM of the
 * signals that spoke instead, and reserves `null` for "no signal spoke at all".
 *
 * Why the maximum: `LIMITS.upload.maxPdfPages` is a BOUND, and the safe estimate
 * of a bound is the largest candidate. Taking the maximum can never accept a
 * file that any signal says is over the cap, which is the property that matters.
 * Treating a 3-versus-4 disagreement as indeterminate would reject ordinary
 * files — an incremental save leaves superseded page objects behind and makes
 * signals (2) and (3) disagree routinely — and every one of those rejections is
 * a student who cannot upload their homework.
 *
 * Why `null` still exists and still means REJECT: docs/operations/security.md step 4
 * already sets the precedent for this file type — "content that cannot be
 * scanned is not accepted" — and the cap exists to bound downstream cost on a
 * free student base, where "unknown" silently means "could be 900 pages".
 *
 * HONEST ABOUT THE FALSE REJECTIONS: a PDF whose page tree lives entirely in an
 * object stream (ISO 32000 7.5.7) produces no signal at all and is refused as
 * `pdf_page_count_indeterminate`, even though it is a perfectly ordinary file.
 * That will happen to real uploads. If the rate turns out to be unacceptable,
 * the fix is a real PDF parser and it is an ADR, not a quiet dependency add.
 * The seam is marked at the foot of this file.
 */
export function estimatePdfPageCount(bytes: Uint8Array): number | null {
  const signals = readPdfPageSignals(bytes);
  const spoke = [signals.linearizedN, signals.pagesNodeCount, signals.pageObjectCount].filter(
    (value): value is number => value !== null && value > 0,
  );
  if (spoke.length === 0) {
    return null;
  }
  return Math.max(...spoke);
}

/**
 * Is this PDF encrypted?
 *
 * ISO 32000 7.5.5 Table 15: the trailer dictionary's `Encrypt` entry is required
 * if the document is encrypted. The fact that makes a byte scan work at all is
 * 7.6: encryption applies to STRINGS AND STREAMS only, so dictionary keys and
 * name objects stay plaintext. `/Encrypt` is therefore literally readable in the
 * bytes of every encrypted PDF — including the cross-reference-stream files
 * (7.5.8) that have no `trailer` keyword at all, because the xref stream
 * object's own dictionary is uncompressed and only its data is flated.
 *
 * A whole-buffer scan rather than a trailer parse, on purpose. A false positive
 * (the byte sequence occurring inside compressed stream data) refuses a good
 * file, which is the safe direction. A false negative is not possible for a
 * genuinely encrypted PDF, which is the direction that would matter.
 *
 * The lookahead excludes nothing real: `/EncryptMetadata` only ever appears
 * inside an encryption dictionary, so a file containing it is encrypted anyway,
 * but anchoring on a name-object boundary keeps this from firing on a longer
 * unrelated name.
 */
export function isEncryptedPdf(bytes: Uint8Array): boolean {
  return /\/Encrypt(?![A-Za-z0-9])/.test(toLatin1(bytes));
}

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W2-T10): a real PDF parser, if the byte scan is not enough */
/* -------------------------------------------------------------------------- */
/*
 * `estimatePdfPageCount` returns null — and the endpoint answers
 * `pdf_page_count_indeterminate` — for any PDF whose page tree was written into
 * an object stream. That is a producer-dependent property, not a version one:
 * Word, Print-to-PDF and Ghostscript use object streams; older pdfTeX output
 * often does not.
 *
 * MEASURE IT BEFORE REPLACING IT. eval/upload/ fixtures (W2-T17) are where a
 * false-reject rate gets a number. If that number is unacceptable, the
 * replacement is a parser behind this same two-function interface —
 * `estimatePdfPageCount` and `isEncryptedPdf` are the whole surface — and it
 * needs an ADR recording what the byte scan could not do. Nothing outside this
 * file changes.
 */
