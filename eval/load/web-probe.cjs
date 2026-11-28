// The web app's own measure of itself during a local load run (eval/load/stack.mjs).
// Loaded with NODE_OPTIONS="--require <this file>" into `next start`; does nothing unless
// LOAD_WEB_PROBE names a file. Once a second it appends one JSON line: the process's CPU
// time, its memory, how busy its event loop was and how late the loop ran timers.
"use strict";
const fs = require("node:fs");
const { monitorEventLoopDelay, performance } = require("node:perf_hooks");

const file = process.env.LOAD_WEB_PROBE;
if (file) {
  const delay = monitorEventLoopDelay({ resolution: 10 });
  delay.enable();
  let utilization = performance.eventLoopUtilization();
  const timer = setInterval(() => {
    const cpu = process.cpuUsage();
    const memory = process.memoryUsage();
    const busy = performance.eventLoopUtilization(utilization);
    utilization = performance.eventLoopUtilization();
    const line = {
      t: Date.now(),
      pid: process.pid,
      cpuUserUs: cpu.user,
      cpuSystemUs: cpu.system,
      rssBytes: memory.rss,
      heapUsedBytes: memory.heapUsed,
      loopUtilization: Math.round(busy.utilization * 1000) / 1000,
      loopDelayP50Ms: Math.round(delay.percentile(50) / 1e4) / 100,
      loopDelayP99Ms: Math.round(delay.percentile(99) / 1e4) / 100,
      loopDelayMaxMs: Math.round(delay.max / 1e4) / 100,
    };
    delay.reset();
    try {
      fs.appendFileSync(file, `${JSON.stringify(line)}\n`);
    } catch {
      // A probe that cannot write measures nothing; the server is unaffected.
    }
  }, 1000);
  timer.unref();
}
