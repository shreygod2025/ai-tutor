import { existsSync, readFileSync } from "node:fs";
import { spawn } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const repositoryRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");

export function resolveAgentPython(platform = process.platform, root = repositoryRoot) {
  const relativePath =
    platform === "win32"
      ? "workers/agent/.venv/Scripts/python.exe"
      : "workers/agent/.venv/bin/python";
  const roots = [root];
  const dotGit = resolve(root, ".git");
  if (existsSync(dotGit)) {
    try {
      const match = readFileSync(dotGit, "utf8").match(/^gitdir:\s*(.+)$/m);
      if (match) {
        roots.push(resolve(dirname(resolve(root, match[1])), "..", ".."));
      }
    } catch {
      // A normal checkout has a .git directory, not a readable pointer file.
    }
  }
  const venvPython = roots.map((candidate) => resolve(candidate, relativePath)).find(existsSync);
  return venvPython
    ? { command: venvPython, isFallback: false }
    : { command: "python", isFallback: true };
}

const requestedArgs = process.argv.slice(2);
const { command, isFallback } = resolveAgentPython();

if (requestedArgs.includes("--print-python")) {
  console.log(command);
  process.exit(0);
}

if (isFallback) {
  console.warn("Warning: agent venv Python was not found; falling back to 'python' from PATH.");
}

const child = spawn(command, ["-m", "tutor_agent", ...requestedArgs], {
  cwd: repositoryRoot,
  stdio: "inherit",
});

child.on("error", (error) => {
  console.error(`Unable to start agent with ${command}: ${error.message}`);
  process.exitCode = 1;
});

child.on("exit", (code, signal) => {
  if (signal) {
    process.kill(process.pid, signal);
    return;
  }
  process.exitCode = code ?? 1;
});
