/** Single HTTP byte ranges let a student seek a private listening clip. */
export function assetResponse(request: Request, object: { bytes: Uint8Array; contentType: string }): Response {
  const size = object.bytes.length;
  const headers = new Headers({
    "Content-Type": object.contentType, "X-Content-Type-Options": "nosniff",
    "Cache-Control": "private, no-store", "Content-Security-Policy": "default-src 'none'; sandbox",
    "Accept-Ranges": "bytes",
  });
  const range = request.headers.get("range");
  let start = 0, end = size - 1;
  if (range) {
    const match = /^bytes=(\d*)-(\d*)$/.exec(range);
    if (match && (match[1] || match[2])) {
      start = match[1] ? Number(match[1]) : Math.max(0, size - Number(match[2]));
      end = match[1] && match[2] ? Math.min(size - 1, Number(match[2])) : size - 1;
    } else start = size;
    if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start < 0 || start > end || start >= size) {
      headers.set("Content-Range", `bytes */${size}`);
      return new Response(null, { status: 416, headers });
    }
    headers.set("Content-Range", `bytes ${start}-${end}/${size}`);
  }
  headers.set("Content-Length", String(end - start + 1));
  return new Response(Buffer.from(object.bytes.subarray(start, end + 1)), { status: range ? 206 : 200, headers });
}
