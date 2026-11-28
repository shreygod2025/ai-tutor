import { beforeEach, expect, it, vi } from "vitest";
import { randomUUID } from "node:crypto";
import { LIMITS } from "@tutor/contracts";
const mocks = vi.hoisted(() => ({
  claims: { role: "admin", org: "signed-tenant" },
  query: vi.fn(),
}));
vi.mock("@/lib/auth/verifyPlatformJwt", () => ({
  verifyPlatformJwt: async () => mocks.claims,
  AuthError: class extends Error {},
}));
vi.mock("@/lib/db/client", () => ({ query: mocks.query }));
import { GET } from "@/app/api/admin/session-costs/route";
import { csvCell } from "@/lib/csv";
beforeEach(() => {
  mocks.claims.role = "admin";
  mocks.query.mockReset();
  mocks.query.mockResolvedValue([
    {
      id: "session-1",
      user_id: '=HYPERLINK("evil")',
      topic_title: "Reading",
      started_at: new Date(),
      ended_at: new Date(),
      duration_seconds: 20,
      metered_usd: null,
      pricing_status: "unpriced",
      cap_hit: false,
    },
  ]);
});
it("requires an admin token and scopes the query to its signed tenant", async () => {
  expect((await GET(new Request("https://tutor.test"))).status).toBe(401);
  mocks.claims.role = "student";
  expect(
    (await GET(new Request("https://tutor.test", { headers: { Authorization: "Bearer token" } })))
      .status,
  ).toBe(403);
  mocks.claims.role = "admin";
  const response = await GET(
    new Request("https://tutor.test?tenantId=other", {
      headers: { Authorization: "Bearer token" },
    }),
  );
  expect(mocks.query.mock.calls[0][1][0]).toBe("signed-tenant");
  expect((await response.json()).sessions[0]).toMatchObject({
    meteredUsd: null,
    pricingStatus: "unpriced",
  });
});
it("reports tokens, speech units and the rupee figure for a priced session", async () => {
  mocks.query.mockResolvedValueOnce([
    {
      id: "session-2",
      user_id: "student",
      topic_title: "Reading",
      started_at: new Date(),
      ended_at: new Date(),
      end_reason: "completed",
      duration_seconds: 905,
      metered_usd: "0.012345",
      pricing_status: "priced",
      cap_hit: false,
      input_tokens: "10432",
      cached_input_tokens: "7011",
      output_tokens: "2100",
      stt_seconds: "312.0000",
      tts_characters: "4321.0000",
      priced_usd: "0.012345",
      unpriced_meters: null,
      latency: { turns: 31, voiceLoopP50Ms: 870, voiceLoopP95Ms: 1140, llmFirstTokenP95Ms: 620 },
    },
  ]);
  const response = await GET(
    new Request("https://tutor.test", { headers: { Authorization: "Bearer token" } }),
  );
  const inrPerUsd = LIMITS.cost.calculator.defaultInrPerUsd;
  expect((await response.json()).sessions[0]).toMatchObject({
    endReason: "completed",
    voiceLoopTurns: 31,
    voiceLoopP50Ms: 870,
    voiceLoopP95Ms: 1140,
    inputTokens: 10432,
    cachedInputTokens: 7011,
    outputTokens: 2100,
    sttSeconds: 312,
    ttsCharacters: 4321,
    meteredUsd: 0.012345,
    meteredInr: 0.012345 * inrPerUsd,
    inrPerUsd,
    unpricedMeters: "",
  });
  expect(mocks.query.mock.calls[0][1].slice(4)).toEqual([
    "stt",
    "tts",
    ...LIMITS.enums.pricingStatus,
  ]);
});
it("shows the priced part and the missing meter when a session has no total", async () => {
  mocks.query.mockResolvedValueOnce([
    {
      id: "session-3",
      user_id: "student",
      topic_title: "Writing",
      started_at: new Date(),
      ended_at: new Date(),
      end_reason: "disconnected",
      duration_seconds: 600,
      metered_usd: null,
      pricing_status: "unpriced",
      cap_hit: false,
      input_tokens: "4000",
      cached_input_tokens: "1000",
      output_tokens: "1000",
      stt_seconds: "200.0000",
      tts_characters: "3000.0000",
      priced_usd: "0.004000",
      unpriced_meters: "tts",
    },
  ]);
  const response = await GET(
    new Request("https://tutor.test?format=csv", { headers: { Authorization: "Bearer token" } }),
  );
  const [header, line] = (await response.text()).split("\r\n");
  const cell = (name: string) => line.split(",")[header.split(",").indexOf(csvCell(name))];
  expect(cell("meteredUsd")).toBe(csvCell(""));
  expect(cell("meteredInr")).toBe(csvCell(""));
  expect(cell("pricedUsd")).toBe(csvCell("0.004"));
  expect(cell("unpricedMeters")).toBe(csvCell("tts"));
  expect(cell("inputTokens")).toBe(csvCell("4000"));
  expect(cell("endReason")).toBe(csvCell("disconnected"));
  // A session that ended before any reply was measured has no reply time.
  expect(cell("voiceLoopP95Ms")).toBe(csvCell(""));
});
it("CSV preserves unpriced status and neutralizes formula text", async () => {
  const response = await GET(
    new Request("https://tutor.test?format=csv", { headers: { Authorization: "Bearer token" } }),
  );
  const csv = await response.text();
  expect(csv).toContain("unpriced");
  expect(csv).toContain("'=HYPERLINK");
  expect(response.headers.get("cache-control")).toBe("no-store");
  expect(csvCell(" @SUM(1)")).toContain("' @SUM");
});
it("paginates equal timestamps with the exact database timestamp and UUID", async () => {
  const timestamp = "2026-09-13T00:00:00.123456Z";
  const rows = Array.from({ length: LIMITS.billing.maxListRows + 1 }, () => ({
    id: randomUUID(),
    user_id: "student",
    topic_title: "Reading",
    started_at: new Date(timestamp),
    cursor_at: timestamp,
    ended_at: new Date(),
    duration_seconds: 1,
    metered_usd: "0.1",
    pricing_status: "priced",
    cap_hit: false,
  }));
  mocks.query.mockResolvedValueOnce(rows);
  const response = await GET(
    new Request("https://tutor.test", { headers: { Authorization: "Bearer token" } }),
  );
  const body = await response.json();
  const cursor = JSON.parse(Buffer.from(body.nextCursor, "base64url").toString("utf8"));
  expect(cursor).toEqual({ at: timestamp, id: rows[LIMITS.billing.maxListRows - 1].id });
  expect(body.sessions).toHaveLength(LIMITS.billing.maxListRows);
  await GET(
    new Request(`https://tutor.test?cursor=${body.nextCursor}`, {
      headers: { Authorization: "Bearer token" },
    }),
  );
  expect(mocks.query.mock.calls[1][1].slice(1, 3)).toEqual([timestamp, cursor.id]);
});
it("rejects a non-hex cursor UUID before querying Postgres", async () => {
  const cursor = Buffer.from(
    JSON.stringify({
      at: "2026-09-13T00:00:00.123456Z",
      id: "gggggggg-gggg-gggg-gggg-gggggggggggg",
    }),
  ).toString("base64url");
  const response = await GET(
    new Request(`https://tutor.test?cursor=${cursor}`, {
      headers: { Authorization: "Bearer token" },
    }),
  );
  expect(response.status).toBe(400);
  expect(mocks.query).not.toHaveBeenCalled();
});
it("says no end reason for a session still running", async () => {
  mocks.query.mockResolvedValueOnce([
    {
      id: "session-4",
      user_id: "student",
      started_at: new Date(),
      ended_at: null,
      end_reason: "error",
      duration_seconds: null,
      metered_usd: null,
      pricing_status: "priced",
      cap_hit: false,
    },
  ]);
  const response = await GET(
    new Request("https://tutor.test", { headers: { Authorization: "Bearer token" } }),
  );
  expect((await response.json()).sessions[0]).toMatchObject({ endReason: null, pricingStatus: "in_progress" });
});
