"use client";
import { useState } from "react";
import styles from "./costs.module.css";
import { LIMITS } from "@tutor/contracts";
type Session = {
  sessionId: string;
  studentId: string;
  categoryId: string | null;
  categoryName: string | null;
  topicId: string | null;
  topicName: string | null;
  startedAt: string;
  endReason: string | null;
  durationSeconds: number | null;
  inputTokens: number;
  cachedInputTokens: number;
  outputTokens: number;
  sttSeconds: number;
  ttsCharacters: number;
  meteredUsd: number | null;
  meteredInr: number | null;
  inrPerUsd: number;
  pricedUsd: number;
  unpricedMeters: string;
  pricingStatus: string;
  voiceLoopP95Ms: number | null;
};
const MS_PER_SECOND = 1000;
const whole = new Intl.NumberFormat();
export default function SessionCostsPage() {
  const [token, setToken] = useState("");
  const [rows, setRows] = useState<Session[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [before, setBefore] = useState<string | null>(null);
  async function load(older = false) {
    setBusy(true);
    setError("");
    try {
      const suffix = older && before ? `?cursor=${encodeURIComponent(before)}` : "";
      const response = await fetch(LIMITS.paths.adminSessionCosts + suffix, {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.message ?? "Could not load session costs");
      setRows(older ? (prior) => [...prior, ...body.sessions] : body.sessions);
      setBefore(body.nextCursor);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load session costs");
    } finally {
      setBusy(false);
    }
  }
  /** One session's notes, the same sheet the learner downloads, under the admin token. */
  async function downloadNotes(sessionId: string) {
    setBusy(true);
    setError("");
    try {
      const response = await fetch(LIMITS.paths.adminSessionNotes.replace("{sessionId}", encodeURIComponent(sessionId)), {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      });
      if (!response.ok) throw new Error("Could not download the session's notes");
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = `notes-${sessionId}.pdf`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not download the session's notes");
    } finally {
      setBusy(false);
    }
  }
  async function download() {
    setBusy(true);
    setError("");
    try {
      const response = await fetch(`${LIMITS.paths.adminSessionCosts}?format=csv`, {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      });
      if (!response.ok) throw new Error("Could not export session costs");
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = "tutor-session-costs.csv";
      link.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not export session costs");
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className={styles.page} style={{ maxWidth: 1080, margin: "auto", padding: 32, lineHeight: 1.6 }}>
      <h1>Session costs</h1>
      <p>
        Use a current administrator token. Access is limited to its signed tenant. In-progress
        and unpriced sessions are labelled explicitly. Rupee figures are the dollar figures at{" "}
        {LIMITS.cost.calculator.defaultInrPerUsd} INR per USD. When a meter has no confirmed rate the
        session has no total; the priced part is shown with the meter that is missing. Reply time
        is how long the learner waited for the tutor to start answering, for 95 in 100 turns of
        the session; the target is {LIMITS.slo.voiceLoopP95Ms / MS_PER_SECOND} s.
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void load();
        }}
      >
        <label>
          Administrator token{" "}
          <input
            type="password"
            autoComplete="off"
            value={token}
            disabled={busy}
            onChange={(e) => {
              setToken(e.target.value);
              setRows([]);
              setBefore(null);
            }}
            required
          />
        </label>{" "}
        <button disabled={busy}>Load costs</button>{" "}
        <button type="button" disabled={busy || !token} onClick={() => void download()}>
          Export latest CSV
        </button>
      </form>
      <p>Exports contain up to {LIMITS.billing.maxExportRows} latest sessions.</p>
      {error && <p role="alert">{error}</p>}
      <div style={{ overflowX: "auto" }}>
        <table style={{ width: "100%", textAlign: "left", borderCollapse: "collapse" }}>
          <thead>
            <tr>
              {[
                "Notes",
                "Student",
                "Category",
                "Topic",
                "Started",
                "Duration",
                "Ended",
                "Tokens in (cached)",
                "Tokens out",
                "Speech heard",
                "Speech spoken",
                "Cost (USD)",
                "Cost (INR)",
                "Reply time",
                "Status",
              ].map((title) => (
                <th key={title} style={{ padding: 12, borderBottom: "1px solid #aaa" }}>
                  {title}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.sessionId}>
                <td>
                  <button type="button" disabled={busy || !token} onClick={() => void downloadNotes(row.sessionId)}>
                    PDF
                  </button>
                </td>
                <td>{row.studentId}</td>
                <td>{row.categoryName ?? row.categoryId ?? "—"}</td>
                <td>{row.topicName ?? row.topicId ?? "—"}</td>
                <td>{new Date(row.startedAt).toLocaleString()}</td>
                <td>{row.durationSeconds === null ? "—" : `${row.durationSeconds}s`}</td>
                <td>{row.endReason === null ? "—" : row.endReason.replaceAll("_", " ")}</td>
                <td>
                  {whole.format(row.inputTokens)} ({whole.format(row.cachedInputTokens)})
                </td>
                <td>{whole.format(row.outputTokens)}</td>
                <td>{Math.round(row.sttSeconds)}s</td>
                <td>{whole.format(row.ttsCharacters)} chars</td>
                <td>
                  {row.pricingStatus === "priced" && row.meteredUsd !== null
                    ? row.meteredUsd.toFixed(6)
                    : row.pricingStatus === "unpriced"
                      ? `${row.pricedUsd.toFixed(6)} + unpriced ${row.unpricedMeters}`
                      : "—"}
                </td>
                <td>
                  {row.pricingStatus === "priced" && row.meteredInr !== null
                    ? row.meteredInr.toFixed(2)
                    : "—"}
                </td>
                <td>
                  {row.voiceLoopP95Ms === null
                    ? "—"
                    : `${(row.voiceLoopP95Ms / MS_PER_SECOND).toFixed(2)} s${
                        row.voiceLoopP95Ms > LIMITS.slo.voiceLoopP95Ms ? " (over target)" : ""
                      }`}
                </td>
                <td>{row.pricingStatus.replaceAll("_", " ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {before && (
        <button disabled={busy} onClick={() => void load(true)}>
          Load older sessions
        </button>
      )}
    </main>
  );
}
