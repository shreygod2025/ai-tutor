// Local development supervisor. No shell evaluation of .env or provider calls.
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { delimiter, dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { setTimeout as delay } from "node:timers/promises";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const webPort = 4173;
const webUrl = `http://localhost:${webPort}`;
process.chdir(root);
const args = new Set(process.argv.slice(2));
const allowed = new Set(["--help", "-h", "--setup", "--stop"]);
if ([...args].some((arg) => !allowed.has(arg))) {
  console.error("Unknown option. Run ./dev.sh --help.");
  process.exit(2);
}
if (args.has("--help") || args.has("-h")) {
  console.log(`Usage: ./dev.sh [--setup | --stop]

  (no options)  Install missing dependencies, start local services, migrate,
                and run the web app and tutor worker together.
  --setup       Install dependencies and download worker models, then exit.
  --stop        Stop the four local Docker services; keep their data volumes.

Requires Node 22 (>=22.12), npm >=10.8, Python >=3.11 (3.12 preferred), and Docker Compose.
Open ${webUrl}. Ctrl+C stops the web app and worker.
Docker services stay running for quick restarts; use --stop to stop them.
Provider keys/models come from .env. Local endpoints override .env for this run.
DEV_POSTGRES_PORT defaults to 5433. PYTHON can select a Python executable.
LIVEKIT_WORKER_PORT defaults to 8081; change it if another app uses that port.
Dependency stamps and web/worker logs live in the ignored .dev/ directory.`);
  process.exit(0);
}
if (args.has("--setup") && args.has("--stop")) {
  console.error("Choose --setup or --stop, not both.");
  process.exit(2);
}

const children = new Set();
let stopping = false;
let workerFailure;
const state = resolve(root, ".dev");
const python = resolve(root, "workers/agent/.venv/bin/python");
const services = ["livekit", "redis", "postgres", "minio"];
const compose = ["compose", "--file", resolve(root, "docker-compose.yml")];

function launch(command, commandArgs, { capture = false, logName, env = process.env } = {}) {
  const child = spawn(command, commandArgs, {
    cwd: root,
    env,
    detached: true,
    stdio: [
      "ignore",
      capture || logName ? "pipe" : "inherit",
      capture || logName ? "pipe" : "inherit",
    ],
  });
  children.add(child);
  let output = "";
  if (logName) writeFileSync(resolve(state, logName), "", { mode: 0o600 });
  for (const stream of [child.stdout, child.stderr]) {
    stream?.on("data", (data) => {
      if (capture) output += data;
      if (logName) {
        writeFileSync(resolve(state, logName), data, { flag: "a", mode: 0o600 });
        (stream === child.stderr ? process.stderr : process.stdout).write(data);
      }
    });
  }
  const done = new Promise((resolveDone) => {
    child.once("error", () => resolveDone({ code: 1, output }));
    child.once("close", (code) => resolveDone({ code: code ?? 1, output }));
  });
  // Keep process groups until close (including descendants holding log pipes).
  done.then(() => children.delete(child));
  return { child, done };
}

async function run(command, commandArgs, options = {}) {
  const result = await launch(command, commandArgs, options).done;
  if (stopping) throw new Error("Startup interrupted.");
  if (result.code !== 0)
    throw new Error(options.failure ?? `${command} failed (exit ${result.code}).`);
  return result.output.trim();
}

function signalGroup(child, signal) {
  if (!child.pid) return;
  try {
    process.kill(-child.pid, signal);
  } catch (error) {
    if (error.code !== "ESRCH") throw error;
  }
}

async function shutdown(code) {
  if (stopping) return;
  stopping = true;
  for (const child of children) signalGroup(child, "SIGTERM");
  const deadline = Date.now() + 5000;
  while (children.size && Date.now() < deadline) await delay(100);
  for (const child of children) signalGroup(child, "SIGKILL");
  process.exit(code);
}
process.on("SIGINT", () => void shutdown(130));
process.on("SIGTERM", () => void shutdown(143));

function fingerprint(paths) {
  const hash = createHash("sha256").update(
    `${process.platform}:${process.arch}:${process.version}`,
  );
  for (const path of paths) hash.update(readFileSync(resolve(root, path)));
  return hash.digest("hex");
}

function currentStamp(name, expected) {
  const path = resolve(state, name);
  return existsSync(path) && readFileSync(path, "utf8") === expected;
}

async function install() {
  mkdirSync(state, { recursive: true, mode: 0o700 });
  const npmVersion = await run("npm", ["--version"], {
    capture: true,
    failure: "Install npm >=10.8.",
  });
  const [major, minor] = npmVersion.split(".").map(Number);
  if (major < 10 || (major === 10 && minor < 8)) throw new Error("npm >=10.8 is required.");
  const npmStamp = fingerprint([
    "package.json",
    "package-lock.json",
    "apps/web/package.json",
    "packages/contracts/package.json",
  ]);
  if (!existsSync("node_modules/.bin/next") || !currentStamp("npm.stamp", npmStamp)) {
    console.log("Installing locked npm workspace dependencies...");
    await run("npm", ["ci", "--no-audit", "--no-fund"]);
    writeFileSync(resolve(state, "npm.stamp"), npmStamp);
  }
  if (!existsSync(python)) {
    const candidates = process.env.PYTHON
      ? [process.env.PYTHON]
      : ["python3.12", "python3.11", "python3.13", "python3"];
    let interpreter;
    for (const candidate of candidates) {
      const result = await launch(
        candidate,
        ["-c", "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"],
        { capture: true },
      ).done;
      if (result.code === 0) {
        interpreter = candidate;
        break;
      }
    }
    if (!interpreter)
      throw new Error("Install Python >=3.11 (3.12 preferred), or set PYTHON to its executable.");
    console.log(`Creating worker virtual environment with ${interpreter}...`);
    await run(interpreter, ["-m", "venv", "workers/agent/.venv"]);
  }
  const pythonStamp = fingerprint([
    "workers/agent/pyproject.toml",
    "workers/agent/.venv/pyvenv.cfg",
  ]);
  if (!currentStamp("python.stamp", pythonStamp)) {
    console.log("Installing worker dependencies...");
    const uv = await launch("uv", ["--version"], { capture: true }).done;
    if (uv.code === 0) {
      await run("uv", [
        "--quiet",
        "pip",
        "install",
        "--python",
        python,
        "-e",
        "./workers/agent[dev]",
      ]);
    } else {
      await run(python, ["-m", "pip", "install", "-e", "./workers/agent[dev]"]);
    }
    writeFileSync(resolve(state, "python.stamp"), pythonStamp);
  }
  process.env.PATH = `${dirname(python)}${delimiter}${process.env.PATH}`;
  if (!currentStamp("models.stamp", pythonStamp)) {
    console.log("Downloading LiveKit worker models (cached after first setup)...");
    await run(python, ["-m", "livekit.agents", "download-files"]);
    writeFileSync(resolve(state, "models.stamp"), pythonStamp);
  }
}

async function requireFreePort(port) {
  await new Promise((resolvePort, reject) => {
    const server = createServer();
    server.once("error", () =>
      reject(new Error(`Port ${port} is already in use. Stop its owner before running ./dev.sh.`)),
    );
    server.listen(port, "0.0.0.0", () => server.close(resolvePort));
  });
}

async function waitForHttp(url) {
  const deadline = Date.now() + 120_000;
  while (Date.now() < deadline) {
    if (workerFailure) throw workerFailure;
    if (stopping) throw new Error("Startup interrupted.");
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(1500) });
      await response.body?.cancel();
      if (response.ok) return;
    } catch {
      /* The child is still starting. */
    }
    await delay(500);
  }
  throw new Error(`Timed out waiting for ${url}. Check .dev/web.log and .dev/agent.log.`);
}

async function main() {
  const [major, minor] = process.versions.node.split(".").map(Number);
  if (major < 22 || (major === 22 && minor < 12)) throw new Error("Node 22 (>=22.12) is required.");
  if (!existsSync(".env")) {
    writeFileSync(".env", readFileSync(".env.example"), { flag: "wx", mode: 0o600 });
    console.log("Created .env from .env.example. Configure the provider keys before running a lesson.");
  }
  process.loadEnvFile(".env");
  const port = process.env.DEV_POSTGRES_PORT || "5433";
  const workerPort = process.env.LIVEKIT_WORKER_PORT || "8081";
  if (!/^\d+$/.test(port) || Number(port) < 1 || Number(port) > 65535) {
    throw new Error("DEV_POSTGRES_PORT must be a valid TCP port.");
  }
  if (!/^\d+$/.test(workerPort) || Number(workerPort) < 1 || Number(workerPort) > 65535) {
    throw new Error("LIVEKIT_WORKER_PORT must be a valid TCP port.");
  }
  process.env.LIVEKIT_WORKER_PORT = workerPort;
  // This command owns a local Compose stack. Never migrate a remote DATABASE_URL
  // or send the browser to a stale phone-demo address from an operator's .env.
  Object.assign(process.env, {
    NODE_ENV: "development",
    POSTGRES_PORT: port,
    LIVEKIT_URL: "ws://127.0.0.1:7880",
    LIVEKIT_API_KEY: "devkey",
    LIVEKIT_API_SECRET: "secret",
    NEXT_PUBLIC_LIVEKIT_URL: "ws://127.0.0.1:7880",
    DATABASE_URL: `postgres://tutor:tutor@127.0.0.1:${port}/tutor`,
    REDIS_URL: "redis://127.0.0.1:6379",
    MINIO_ENDPOINT: "http://127.0.0.1:9000",
    MINIO_ROOT_USER: "tutor",
    MINIO_ROOT_PASSWORD: "tutor-minio-dev",
    PLATFORM_ALLOWED_ORIGIN: webUrl,
    TUTOR_WEB_INTERNAL_URL: `http://127.0.0.1:${webPort}`,
  });
  if (args.has("--stop")) {
    await run("docker", [...compose, "stop", ...services]);
    console.log("Local Docker services stopped. Data volumes retained.");
    return;
  }
  if (!args.has("--setup")) {
    await run("docker", ["info"], {
      capture: true,
      failure:
        "Docker is not running. Start Docker Desktop (or your Docker daemon), then rerun ./dev.sh.",
    });
    await run("docker", ["compose", "version"], {
      capture: true,
      failure: "Docker Compose v2 or newer is required.",
    });
    await requireFreePort(webPort);
    await requireFreePort(Number(workerPort));
  }
  await install();
  if (args.has("--setup")) {
    console.log("Setup complete. Run ./dev.sh.");
    return;
  }
  // The provider stack is configuration (limits.json session.providers); the health
  // check only asks whether this shell holds the keys for it.
  await run(python, ["-c", "from tutor_agent.health import check_or_exit; check_or_exit()"]);
  console.log(`Starting LiveKit, Redis, Postgres (:${port}), and MinIO...`);
  await run("docker", [...compose, "up", "-d", "--wait", "--wait-timeout", "120", ...services]);
  console.log("Applying local database migrations...");
  await run("npm", ["run", "db:migrate"]);
  for (const [command, commandArgs, logName] of [
    [
      process.execPath,
      [
        "node_modules/next/dist/bin/next",
        "dev",
        "apps/web",
        "--turbopack",
        "--port",
        String(webPort),
      ],
      "web.log",
    ],
    [python, ["-m", "tutor_agent", "start"], "agent.log"],
  ]) {
    launch(command, commandArgs, { logName }).done.then(({ code }) => {
      if (stopping) return;
      workerFailure = new Error(
        `${logName === "web.log" ? "Web app" : "Worker"} exited (code ${code}). See .dev/${logName}.`,
      );
      console.error(workerFailure.message);
      void shutdown(code || 1);
    });
  }
  await Promise.all([
    waitForHttp(`http://127.0.0.1:${webPort}/api/healthz`),
    waitForHttp(`http://127.0.0.1:${workerPort}/`),
  ]);
  console.log(
    `\nReady: ${webUrl}\nLogs: .dev/web.log and .dev/agent.log\nCtrl+C stops web + worker. ./dev.sh --stop stops Docker services.`,
  );
}

main().catch(async (error) => {
  if (!stopping) console.error(`dev: ${error.message}`);
  await shutdown(1);
});
