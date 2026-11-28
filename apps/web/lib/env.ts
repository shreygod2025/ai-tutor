import fs from "node:fs";
import path from "node:path";

let loaded = false;

function repoRoot(): string {
  let dir = process.cwd();
  for (let i = 0; i < 8; i += 1) {
    if (fs.existsSync(path.join(dir, "AGENTS.md"))) {
      return dir;
    }
    dir = path.resolve(dir, "..");
  }
  return process.cwd();
}

/**
 * One `.env` value as python-dotenv reads it for the worker, so both sides agree: a
 * value wrapped in matching single or double quotes loses the quotes; an unquoted
 * value loses a trailing ` # comment`. `STORAGE_DRIVER='s3'` is `s3`, not `'s3'`.
 */
export function parseEnvValue(raw: string): string {
  const value = raw.trim();
  const quote = value[0];
  if ((quote === '"' || quote === "'") && value.length >= 2 && value.endsWith(quote)) {
    return value.slice(1, -1);
  }
  const comment = value.search(/\s#/);
  return comment === -1 ? value : value.slice(0, comment).trim();
}

/** Next.js only auto-loads apps/web/.env*; also pull the repo-root `.env`. */
export function loadRepoEnv(): void {
  // Vitest sets NODE_ENV=test: a test gets the environment it sets, never a developer's `.env`.
  if (loaded || process.env.NODE_ENV === "test") {
    return;
  }
  loaded = true;
  const file = path.join(repoRoot(), ".env");
  if (!fs.existsSync(file)) {
    return;
  }
  for (const line of fs.readFileSync(file, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#") || !trimmed.includes("=")) {
      continue;
    }
    const eq = trimmed.indexOf("=");
    const key = trimmed.slice(0, eq).trim().replace(/^export\s+/, "");
    const value = parseEnvValue(trimmed.slice(eq + 1));
    if (!(key in process.env) || process.env[key] === "") {
      process.env[key] = value;
    }
  }
}

loadRepoEnv();
