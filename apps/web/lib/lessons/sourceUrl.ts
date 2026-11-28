/**
 * Where a lesson's files may be fetched from.
 *
 * A lesson PDF and the recordings and images it links are fetched by this server, so
 * the URL is checked before any request is made: `https` only, no credentials, no
 * port, a host on the allowed list, and a host that resolves to no private address.
 */
import { isIP } from "node:net";
import { promises as dns } from "node:dns";

import { LIMITS } from "@tutor/contracts";

export type LessonSourceUrlCode = "invalid_url" | "host_not_allowed" | "private_address";

export class LessonSourceUrlError extends Error {
  constructor(readonly code: LessonSourceUrlCode) {
    super(code);
    this.name = "LessonSourceUrlError";
  }
}

export type ResolveHost = (hostname: string) => Promise<readonly string[]>;

function isPrivateAddress(address: string): boolean {
  if (address === "::1" || address === "0.0.0.0") return true;
  if (
    address.startsWith("fc") ||
    address.startsWith("fd") ||
    address.startsWith("fe8") ||
    address.startsWith("fe9") ||
    address.startsWith("fea") ||
    address.startsWith("feb")
  )
    return true;
  if (isIP(address) !== 4) return false;
  const [a, b] = address.split(".").map(Number);
  return (
    a === 10 ||
    a === 127 ||
    a === 0 ||
    (a === 169 && b === 254) ||
    (a === 172 && b >= 16 && b <= 31) ||
    (a === 192 && b === 168) ||
    (a === 100 && b >= 64 && b <= 127) ||
    a >= 224
  );
}

async function systemResolve(hostname: string): Promise<readonly string[]> {
  return (await dns.lookup(hostname, { all: true, verbatim: true })).map((entry) => entry.address);
}

/** The URL, once it is one this server may fetch a lesson file from. */
export async function validateLessonSourceUrl(
  raw: string,
  resolveHost: ResolveHost = systemResolve,
  allowedHosts: readonly string[] = LIMITS.session.htmlIngestion.allowedHosts,
): Promise<URL> {
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    throw new LessonSourceUrlError("invalid_url");
  }
  if (url.protocol !== "https:" || url.username || url.password || url.port) {
    throw new LessonSourceUrlError("invalid_url");
  }
  if (!allowedHosts.includes(url.hostname)) {
    throw new LessonSourceUrlError("host_not_allowed");
  }
  const addresses = await resolveHost(url.hostname);
  if (addresses.length === 0 || addresses.some(isPrivateAddress)) {
    throw new LessonSourceUrlError("private_address");
  }
  return url;
}
