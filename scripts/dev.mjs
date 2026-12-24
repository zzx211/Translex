#!/usr/bin/env node
/**
 * Development / preview entry point:
 *   npm run dev -- --host 127.0.0.1 --port 7100
 * Starts (or reuses) FastAPI backend + Vite dev server with /api (incl. SSE) proxy.
 * If a backend already owns the target data directory (instance-info.json + healthy check),
 * Vite proxies directly to that existing backend instead of spawning a second model/worker.
 */
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function argValue(name, fallback) {
  const argv = process.argv.slice(2);
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === name && argv[i + 1]) return argv[i + 1];
    if (argv[i].startsWith(`${name}=`)) return argv[i].slice(name.length + 1);
  }
  return fallback;
}

const cliHost = argValue("--host", "127.0.0.1");
const cliPort = Number(argValue("--port", process.env.PORT || "5173"));

function isPortFree(port) {
  return new Promise((resolve) => {
    const srv = net.createServer();
    srv.once("error", () => resolve(false));
    srv.once("listening", () => srv.close(() => resolve(true)));
    srv.listen(port, "127.0.0.1");
  });
}

async function pickBackendPort(preferred) {
  for (let p = preferred; p < preferred + 30; p++) {
    if (await isPortFree(p)) return p;
  }
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.once("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const addr = srv.address();
      srv.close(() => resolve(addr.port));
    });
  });
}

function findExistingBackendPort(venvPy) {
  const helper = path.join(ROOT, "scripts", "instance_query.py");
  if (!fs.existsSync(helper)) return null;
  try {
    const r = spawnSync(venvPy, [helper], { cwd: ROOT, encoding: "utf-8", timeout: 8000 });
    if (r.status === 0 && r.stdout) {
      const d = JSON.parse(r.stdout.trim() || "{}");
      if (d && d.port) return Number(d.port);
    }
  } catch {}
  return null;
}

function ensurePythonEnv() {
  const venvPy = path.join(ROOT, ".venv", "bin", "python");
  if (fs.existsSync(venvPy)) return venvPy;
  console.log("[dev] 未检测到 .venv，正在自动创建 Python 虚拟环境…");
  const r = spawnSync("python3", ["-m", "venv", path.join(ROOT, ".venv")], { cwd: ROOT, stdio: "inherit" });
  if (r.status !== 0) {
    console.error("[dev] 创建虚拟环境失败，请确认已安装 Python 3.11+。");
    process.exit(1);
  }
  const install = spawnSync(venvPy, ["-m", "pip", "install", "-r", path.join(ROOT, "backend", "requirements.txt")], {
    cwd: ROOT,
    stdio: "inherit",
  });
  if (install.status !== 0) process.exit(1);
  return venvPy;
}

function ensureFrontendDeps() {
  const viteBin = path.join(ROOT, "frontend", "node_modules", ".bin", "vite");
  if (fs.existsSync(viteBin)) return;
  console.log("[dev] 正在安装前端依赖…");
  const lock = path.join(ROOT, "frontend", "package-lock.json");
  const cmd = fs.existsSync(lock) ? "ci" : "install";
  const r = spawnSync("npm", ["--prefix", path.join(ROOT, "frontend"), cmd], { cwd: ROOT, stdio: "inherit" });
  if (r.status !== 0) process.exit(1);
}

async function main() {
  if (process.platform !== "darwin" && !process.env.ALLOW_NON_MACOS_DEV) {
    console.warn("[dev] 提示：本应用第一版面向 macOS 优化，当前非 macOS 环境仅作兼容性调试。");
  }
  const venvPy = ensurePythonEnv();
  ensureFrontendDeps();

  const existingPort = findExistingBackendPort(venvPy);
  let backendPort;
  let backend = null;
  const baseEnv = { ...process.env, PYTHONUNBUFFERED: "1" };

  if (existingPort) {
    backendPort = existingPort;
    console.log(`[dev] 复用已在运行的文献库后端: http://127.0.0.1:${backendPort}（不重复启动后端与模型，避免任务争抢）`);
  } else {
    backendPort = await pickBackendPort(Number(process.env.AT_BACKEND_PORT || 18787));
    const env = { ...baseEnv, ACADEMIC_TRANSLATOR_PORT: String(backendPort), AT_BACKEND_PORT: String(backendPort) };
    console.log(`[dev] 启动 FastAPI 后端: http://127.0.0.1:${backendPort}（与 ./start.sh 共用文献库数据目录）`);
    backend = spawn(
      venvPy,
      [
        "-m", "uvicorn", "app.asgi:app",
        "--app-dir", path.join(ROOT, "backend"),
        "--host", "127.0.0.1",
        "--port", String(backendPort),
        "--no-access-log", "--timeout-graceful-shutdown", "5",
      ],
      { cwd: ROOT, env, stdio: "inherit", detached: false }
    );
  }

  const env = { ...baseEnv, AT_BACKEND_PORT: String(backendPort) };
  const viteBin = path.join(ROOT, "frontend", "node_modules", "vite", "bin", "vite.js");
  const extra = process.argv.slice(2).filter((a, idx, arr) => {
    if (a === "--port" || a === "--host") return false;
    if (idx > 0 && (arr[idx - 1] === "--port" || arr[idx - 1] === "--host")) return false;
    if (a.startsWith("--port=") || a.startsWith("--host=")) return false;
    return true;
  });
  const viteArgs = [viteBin, "--host", cliHost, "--port", String(cliPort), "--strictPort", ...extra];
  console.log(`[dev] 启动前端开发服务器: http://${cliHost}:${cliPort}`);
  const vite = spawn(process.execPath, viteArgs, { cwd: path.join(ROOT, "frontend"), env, stdio: "inherit", detached: false });

  const managedChildren = backend ? [vite, backend] : [vite];
  let shuttingDown = false;
  const shutdown = (code = 0) => {
    if (shuttingDown) return;
    shuttingDown = true;
    // Only signal children we spawned; never kill an external backend reused via proxy.
    for (const ch of managedChildren) {
      try { ch.kill("SIGTERM"); } catch {}
    }
    const forceTimer = setTimeout(() => {
      for (const ch of managedChildren) {
        try { if (ch.exitCode === null && ch.signalCode === null) ch.kill("SIGKILL"); } catch {}
      }
      process.exit(code);
    }, backend ? 15000 : 8000);

    let remaining = managedChildren.length;
    const onExit = () => {
      remaining -= 1;
      if (remaining <= 0) {
        clearTimeout(forceTimer);
        process.exit(code);
      }
    };
    for (const ch of managedChildren) {
      if (ch.exitCode !== null || ch.signalCode !== null) onExit();
      else ch.once("exit", onExit);
    }
  };

  process.on("SIGINT", () => shutdown(0));
  process.on("SIGTERM", () => shutdown(0));
  if (backend) {
    backend.on("exit", (code) => {
      if (!shuttingDown) {
        console.error(`[dev] 后端进程退出（code=${code}）`);
        shutdown(code || 1);
      }
    });
  }
  vite.on("exit", (code) => {
    if (!shuttingDown) shutdown(code || 0);
  });
}

main().catch((err) => {
  console.error("[dev] 启动失败:", err);
  process.exit(1);
});
