import { NextResponse } from "next/server";
import { LIMITS } from "@tutor/contracts";
import { adminClaims } from "@/lib/auth/adminToken";
import { query } from "@/lib/db/client";
import { csvCell } from "@/lib/csv";
import { ServiceError, serviceFailure } from "@/lib/lessons/http";
const [PRICED, UNPRICED] = LIMITS.enums.pricingStatus;
const METER_STT = "stt";
const METER_TTS = "tts";
/** A summed column is null until a session has breakdown rows. */
const count = (value: string | null | undefined) =>
  value === null || value === undefined ? 0 : Number(value);
export async function GET(request: Request) {
  try {
    // Read-only requests may reuse a currently valid admin token; no launch nonce is consumed.
    const claims = await adminClaims(request);
    const url = new URL(request.url);
    const csv = url.searchParams.get("format") === "csv";
    let cursor: { at: string; id: string } | null = null;
    try {
      if (url.searchParams.has("cursor")) {
        cursor = JSON.parse(
          Buffer.from(url.searchParams.get("cursor")!, "base64url").toString("utf8"),
        );
        if (
          !cursor ||
          typeof cursor.at !== "string" ||
          Number.isNaN(Date.parse(cursor.at)) ||
          typeof cursor.id !== "string" ||
          !/^[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/iu.test(cursor.id)
        )
          throw new Error("cursor");
      }
    } catch {
      throw new ServiceError("invalid_request", 400);
    }
    const limit = csv ? LIMITS.billing.maxExportRows : LIMITS.billing.maxListRows;
    const rows = await query<{
      id: string;
      user_id: string;
      topic_id: string | null;
      topic_title: string | null;
      category_id: string | null;
      category_name: string | null;
      started_at: Date;
      cursor_at: string;
      ended_at: Date | null;
      end_reason: string | null;
      duration_seconds: number | null;
      metered_usd: string | null;
      pricing_status: string;
      cap_hit: boolean;
      input_tokens: string | null;
      cached_input_tokens: string | null;
      output_tokens: string | null;
      stt_seconds: string | null;
      tts_characters: string | null;
      priced_usd: string | null;
      unpriced_meters: string | null;
      latency: { turns?: number; voiceLoopP50Ms?: number; voiceLoopP95Ms?: number } | null;
    }>(
      // One row per session, with its usage summed from the per-meter breakdown: the
      // tokens, the speech units, the part of the cost that is priced and the meters
      // that are not.
      `SELECT s.id,s.user_id,s.topic_id,s.topic_title,s.category_id,s.category_name,s.started_at,to_char(s.started_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS cursor_at,s.ended_at,s.end_reason,s.duration_seconds,s.metered_usd,s.pricing_status,s.cap_hit,s.latency,
        b.input_tokens,b.cached_input_tokens,b.output_tokens,b.stt_seconds,b.tts_characters,b.priced_usd,b.unpriced_meters
      FROM sessions s
      LEFT JOIN LATERAL (
        SELECT SUM(input_tokens) AS input_tokens,SUM(cached_input_tokens) AS cached_input_tokens,SUM(output_tokens) AS output_tokens,
          SUM(units) FILTER (WHERE meter=$5) AS stt_seconds,SUM(units) FILTER (WHERE meter=$6) AS tts_characters,
          SUM(metered_usd) FILTER (WHERE pricing_status=$7) AS priced_usd,
          string_agg(DISTINCT meter, ',' ORDER BY meter) FILTER (WHERE pricing_status=$8) AS unpriced_meters
        FROM session_cost_breakdown WHERE session_id=s.id
      ) b ON true
      WHERE s.tenant_id=$1 AND ($2::timestamptz IS NULL OR (s.started_at,s.id)<($2::timestamptz,$3::uuid)) ORDER BY s.started_at DESC,s.id DESC LIMIT $4`,
      [claims.org, cursor?.at ?? null, cursor?.id ?? null, limit + 1, METER_STT, METER_TTS, PRICED, UNPRICED],
    );
    if (!rows) throw new Error("cost persistence unavailable");
    const page = rows.slice(0, limit);
    const last = page.at(-1);
    const inrPerUsd = LIMITS.cost.calculator.defaultInrPerUsd;
    const sessions = page.map((row) => {
      const meteredUsd = !row.ended_at || row.metered_usd === null ? null : Number(row.metered_usd);
      return {
        sessionId: row.id,
        studentId: row.user_id,
        categoryId: row.category_id,
        categoryName: row.category_name,
        topicId: row.topic_id,
        topicName: row.topic_title,
        startedAt: row.started_at.toISOString(),
        endedAt: row.ended_at?.toISOString() ?? null,
        // Why it ended (`LIMITS.enums.endReason`); null while the lesson runs.
        endReason: row.ended_at ? row.end_reason : null,
        durationSeconds: row.duration_seconds,
        inputTokens: count(row.input_tokens),
        cachedInputTokens: count(row.cached_input_tokens),
        outputTokens: count(row.output_tokens),
        sttSeconds: count(row.stt_seconds),
        ttsCharacters: count(row.tts_characters),
        meteredUsd,
        // The rupee figure is the dollar figure at the configured rate, stated beside it.
        meteredInr: meteredUsd === null ? null : meteredUsd * inrPerUsd,
        inrPerUsd,
        // What is priced when a meter is not: never presented as the session's cost.
        pricedUsd: count(row.priced_usd),
        unpricedMeters: row.unpriced_meters ?? "",
        pricingStatus: row.ended_at ? row.pricing_status : "in_progress",
        capHit: row.cap_hit,
        // How fast the tutor answered: learner quiet to tutor audio, measured at the worker.
        voiceLoopTurns: row.latency?.turns ?? null,
        voiceLoopP50Ms: row.latency?.voiceLoopP50Ms ?? null,
        voiceLoopP95Ms: row.latency?.voiceLoopP95Ms ?? null,
      };
    });
    if (csv) {
      const keys = [
        "sessionId",
        "studentId",
        "categoryId",
        "categoryName",
        "topicId",
        "topicName",
        "startedAt",
        "endedAt",
        "endReason",
        "durationSeconds",
        "inputTokens",
        "cachedInputTokens",
        "outputTokens",
        "sttSeconds",
        "ttsCharacters",
        "meteredUsd",
        "meteredInr",
        "inrPerUsd",
        "pricedUsd",
        "unpricedMeters",
        "pricingStatus",
        "capHit",
        "voiceLoopTurns",
        "voiceLoopP50Ms",
        "voiceLoopP95Ms",
      ] as const;
      const content = [
        keys.map(csvCell).join(","),
        ...sessions.map((row) => keys.map((key) => csvCell(row[key])).join(",")),
      ].join("\r\n");
      return new Response(content, {
        headers: {
          "Content-Type": "text/csv; charset=utf-8",
          "Content-Disposition": 'attachment; filename="tutor-session-costs.csv"',
          "Cache-Control": "no-store",
          "X-Content-Type-Options": "nosniff",
        },
      });
    }
    const nextCursor =
      rows.length > limit && last
        ? Buffer.from(JSON.stringify({ at: last.cursor_at, id: last.id })).toString("base64url")
        : null;
    return NextResponse.json(
      { sessions, nextCursor },
      { headers: { "Cache-Control": "no-store" } },
    );
  } catch (error) {
    return serviceFailure(error);
  }
}
