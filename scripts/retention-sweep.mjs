// The retention sweep's clock. Asks the web app to erase every session older than
// LIMITS.privacy.retentionDays and to delete every checkpoint receipt older than
// LIMITS.materials.checkpoint.idempotencyRetentionSeconds, then waits
// LIMITS.privacy.sweepIntervalSeconds and asks again.
// `--once` runs one sweep and exits, for a scheduler that keeps its own clock.
import { readFile } from "node:fs/promises";

const limits = JSON.parse(
  await readFile(new URL("../packages/contracts/limits.json", import.meta.url), "utf8"),
);
const base = process.env.TUTOR_WEB_INTERNAL_URL;
const secret = process.env.WORKER_SHARED_SECRET;
if (!base || !secret) throw new Error("TUTOR_WEB_INTERNAL_URL and WORKER_SHARED_SECRET are required");
const once = process.argv.includes("--once");

async function sweep() {
  const swept = { erased: 0, receipts: 0 };
  for (;;) {
    const response = await fetch(`${base}/api/internal/retention/sweep`, {
      method: "POST",
      headers: { Authorization: `Bearer ${secret}` },
    });
    if (!response.ok) throw new Error(`the web app refused the sweep: ${response.status}`);
    const batch = await response.json();
    swept.erased += batch.erased;
    swept.receipts += batch.receipts ?? 0;
    // A batch that removed nothing has nothing left it can remove.
    if (!batch.remaining || !(batch.erased || batch.receipts)) return swept;
  }
}

for (;;) {
  try {
    const swept = await sweep();
    console.log(`retention sweep: ${swept.erased} sessions erased, ${swept.receipts} checkpoint receipts deleted`);
  } catch (error) {
    console.error(`retention sweep failed: ${error instanceof Error ? error.message : error}`);
    if (once) process.exit(1);
  }
  if (once) break;
  await new Promise((resolve) => setTimeout(resolve, limits.privacy.sweepIntervalSeconds * 1000));
}
