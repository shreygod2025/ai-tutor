import { describe, expect, it } from "vitest";
import { livekitUrlForPage } from "@/lib/livekit/clientUrl";

describe("LiveKit signaling endpoint selection", () => {
  it("preserves the separate secure LiveKit endpoint on a hosted HTTPS page", () => {
    expect(livekitUrlForPage("wss://livekit.example.test/rtc", {
      protocol: "https:", hostname: "web.example.test", host: "web.example.test",
    })).toBe("wss://livekit.example.test/rtc");
  });
  it("also honors an explicit secure endpoint during localhost testing", () => {
    expect(livekitUrlForPage("wss://livekit.example.test", {
      protocol: "http:", hostname: "localhost", host: "localhost:4173",
    })).toBe("wss://livekit.example.test");
  });
  it("retains the HTTPS Caddy fallback for phone testing against local LiveKit", () => {
    expect(livekitUrlForPage("ws://127.0.0.1:7880", {
      protocol: "https:", hostname: "phone.example.test", host: "phone.example.test:8443",
    })).toBe("wss://phone.example.test:8443");
  });
  it("retains direct local desktop signaling", () => {
    expect(livekitUrlForPage("ws://192.168.1.4:7880", {
      protocol: "http:", hostname: "localhost", host: "localhost:4173",
    })).toBe("ws://127.0.0.1:7880");
  });
});
