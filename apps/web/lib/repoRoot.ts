import fs from "node:fs";
import path from "node:path";

/**
 * The repository root, found by walking up from the process's working directory.
 *
 * WHY IT IS SEARCHED AND NOT COMPUTED. `process.cwd()` is not one value: `next
 * dev -w web` runs from `apps/web`, `npm exec --workspace web -- next start`
 * runs from wherever npm put it, and vitest runs from the workspace it was
 * invoked in. A relative `../../content` is therefore correct in one of those
 * and silently wrong in the others — and "silently wrong" here means a lesson
 * that cannot find TCY's material at launch time on the deployed service only.
 *
 * `AGENTS.md` is the marker because it is at the root, is checked in, and is not
 * a file any workspace would shadow. The same walk already existed in
 * `next.config.ts` and `lib/env.ts`; this is the copy library code imports, so a
 * fourth one never gets written.
 */
const MAX_DEPTH = 8;

let cached: string | null = null;

export function repoRoot(): string {
  if (cached !== null) return cached;
  let dir = process.cwd();
  for (let depth = 0; depth < MAX_DEPTH; depth += 1) {
    if (fs.existsSync(path.join(dir, "AGENTS.md"))) {
      cached = dir;
      return dir;
    }
    const parent = path.resolve(dir, "..");
    if (parent === dir) break;
    dir = parent;
  }
  cached = process.cwd();
  return cached;
}

/** A repo-relative POSIX path (as `limits.json` records them) as an absolute path. */
export function repoPath(relative: string): string {
  return path.join(repoRoot(), ...relative.split("/"));
}
