import path from "node:path";
import { defineConfig } from "vitest/config";

/**
 * Client-side acceptance tests (W1-T12, W1-T13).
 *
 * These assertions were written alongside the three-clock manager and the
 * canvas adapter but lived outside the repo, which meant the done-conditions
 * for both tasks were verified once and then protected by nothing. They run
 * here now, on `npm run test`, against the real modules.
 *
 * `environment: "node"` on purpose: the clock, the port and the applier are all
 * exercised through fakes rather than a DOM, so a jsdom dependency would buy
 * nothing and slow every run.
 */
export default defineConfig({
  resolve: { alias: { "@": path.resolve(import.meta.dirname, ".") } },
  test: {
    environment: "node",
    include: ["tests/**/*.test.ts", "tests/**/*.test.tsx"],
  },
});
