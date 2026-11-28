import fs from "node:fs";
import path from "node:path";
import { loadEnvConfig } from "@next/env";
import type { NextConfig } from "next";

function repoRoot(): string {
  let dir = process.cwd();
  for (let i = 0; i < 6; i += 1) {
    if (fs.existsSync(path.join(dir, "AGENTS.md"))) {
      return dir;
    }
    dir = path.resolve(dir, "..");
  }
  return process.cwd();
}

loadEnvConfig(repoRoot());

const nextConfig: NextConfig = {
  transpilePackages: ["@tutor/contracts"],
  turbopack: {
    root: repoRoot(),
  },
};

export default nextConfig;
