import { LIMITS } from "@tutor/contracts";
import { sniffSignature } from "@/lib/storage/sniffMime";

const M = LIMITS.session.media;

/** The MIME type of a lesson's recording or image, from its container signature; never a file extension or a remote Content-Type. */
export function lessonMediaMime(bytes: Uint8Array): string | null {
  const image = sniffSignature(bytes);
  if (image && M.imageMimeTypes.includes(image)) return image;
  const ascii = (start: number, end: number) => Buffer.from(bytes.subarray(start, end)).toString("ascii");
  if (ascii(0, 4) === "RIFF" && ascii(8, 12) === "WAVE") return "audio/wav";
  if (ascii(0, 4) === "OggS") return "audio/ogg";
  if (ascii(0, 3) === "ID3" || (bytes.length > 1 && bytes[0] === 0xff && (bytes[1] & 0xe0) === 0xe0 && (bytes[1] & 0x06) !== 0)) return "audio/mpeg";
  if (ascii(4, 8) === "ftyp" && ["M4A ", "M4B "].includes(ascii(8, 12))) return "audio/mp4";
  return null;
}
