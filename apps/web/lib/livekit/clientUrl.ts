/** Client-safe LiveKit signaling URL selection. No server environment imports. */
const LOCAL_LIVEKIT_URL = "ws://127.0.0.1:7880";

/**
 * An explicitly configured secure endpoint is authoritative (Railway serves
 * web and LiveKit on different hosts). The same-origin Caddy fallback remains
 * available for local phone testing with an insecure development endpoint.
 */
export function livekitUrlForPage(
  configuredUrl: string,
  page: Pick<Location, "protocol" | "hostname" | "host">,
): string {
  if (new URL(configuredUrl).protocol === "wss:") {
    return configuredUrl;
  }
  if (page.hostname === "localhost" || page.hostname === "127.0.0.1") {
    return LOCAL_LIVEKIT_URL;
  }
  if (page.protocol === "https:") {
    return `wss://${page.host}`;
  }
  return configuredUrl;
}
