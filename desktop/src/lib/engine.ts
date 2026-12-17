/**
 * 引擎生命周期 — 选空闲端口 → 子进程启动 uvicorn → 轮询 /health → 退出时 kill。
 *
 * 默认实现走 Tauri（pickFreePort/engineCwd 用 @tauri-apps/api/core invoke；
 * defaultSpawn 优先调用 Rust start_local_engine，开发模式回退 @tauri-apps/plugin-shell "python-uvicorn"；
 * pollHealth 在本地桌面端优先走 Rust TCP 探针 check_engine_health，回退 @tauri-apps/plugin-http / window.fetch）。
 * 所有依赖可注入，测试打桩 spawn/fetch/端口，不联网、不依赖 Tauri 运行时。
 */

import { fetch as pluginFetch } from "@tauri-apps/plugin-http";
import { setEngineAuthToken } from "./engineApi";
import { isTauri } from "./state";

export interface EngineChild {
  kill: () => Promise<void> | void;
}

export interface EngineDeps {
  pickFreePort: () => Promise<number>;
  cwdProvider: () => Promise<string>;
  spawnProcess: (args: string[], cwd: string) => Promise<EngineChild>;
  fetcher: (url: string) => Promise<Response>;
  sleep: (ms: number) => Promise<void>;
  maxAttempts?: number;
}

export interface EngineHandle {
  port: number;
  baseUrl: string;
  stop: () => Promise<void>;
}

export const ENGINE_HEALTH_MAX_ATTEMPTS = 120;
export const ENGINE_HEALTH_INTERVAL_MS = 500;

/** 选空闲端口（默认：Rust 命令 pick_free_port，绑定 127.0.0.1:0 取系统分配端口）。 */
export async function pickFreePort(): Promise<number> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<number>("pick_free_port");
}

/** 引擎子进程工作目录（默认：Rust 命令 engine_cwd，开发模式对应项目根目录）。 */
export async function engineCwd(): Promise<string> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<string>("engine_cwd");
}

/** 默认 spawn：优先调用 Rust 原生命令启动独立引擎，失败时平滑回退至 python-uvicorn（开发环境）。 */
export async function defaultSpawn(args: string[], cwd: string): Promise<EngineChild> {
  const { invoke } = await import("@tauri-apps/api/core");

  // 提取 port 参数
  const portIdx = args.indexOf("--port");
  const port = portIdx !== -1 && portIdx + 1 < args.length ? parseInt(args[portIdx + 1], 10) : 8000;

  try {
    // 1. 优先调用 Rust 原生指令启动本地独立引擎（保留系统环境变量，Windows 下不弹黑框）
    await invoke<string>("start_local_engine", { port });
    try {
      const token = await invoke<string>("get_engine_auth_token");
      if (token) setEngineAuthToken(token);
    } catch {
      /* 测试桩或旧版宿主未实现该命令时保持向后兼容 */
    }
    return {
      kill: async () => {
        try {
          await invoke("stop_local_engine");
        } catch {
          /* 忽略停止错误 */
        }
      },
    };
  } catch (nativeErr) {
    // 仅开发模式允许调用 Rust 封装的本地 Python 引擎回退，彻底杜绝 WebView 任意 python 参数执行
    if (import.meta.env.DEV) {
      console.warn("原生独立引擎不可用，开发模式尝试 Rust start_dev_python_engine:", nativeErr);
      await invoke<string>("start_dev_python_engine", { port, cwd });
      try {
        const token = await invoke<string>("get_engine_auth_token");
        if (token) setEngineAuthToken(token);
      } catch {
        /* ignore */
      }
      return {
        kill: async () => {
          try {
            await invoke("stop_local_engine");
          } catch {
            /* ignore */
          }
        },
      };
    }
    throw nativeErr;
  }
}

function defaultFetcher(input: string | URL | Request, init?: RequestInit): Promise<Response> {
  if (isTauri()) {
    return pluginFetch(input as any, init);
  }
  return window.fetch(input as any, init);
}

/** 轮询 /health 直到 ok 或超时（桌面端优先走原生 TCP 探针，回退 HTTP 探测）。 */
export async function pollHealth(
  baseUrl: string,
  deps?: Partial<EngineDeps>,
): Promise<void> {
  const fetcher = deps?.fetcher ?? defaultFetcher;
  const sleep = deps?.sleep ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)));
  const maxAttempts = deps?.maxAttempts ?? ENGINE_HEALTH_MAX_ATTEMPTS;

  let port = 0;
  let isLocal = false;
  try {
    const u = new URL(baseUrl);
    isLocal = u.hostname === "127.0.0.1" || u.hostname === "localhost";
    port = parseInt(u.port, 10);
  } catch {
    /* 忽略非标准 URL 解析 */
  }

  for (let i = 0; i < maxAttempts; i++) {
    try {
      if (isLocal && port && !deps?.fetcher && isTauri()) {
        const { invoke } = await import("@tauri-apps/api/core");
        const ok = await invoke<boolean>("check_engine_health", { port });
        if (ok) return;
      } else {
        const resp = await fetcher(`${baseUrl}/health`);
        if (resp.ok) {
          if (typeof resp.json === "function") {
            const data = await resp.json();
            if (data && data.status === "ok") return;
          } else {
            return;
          }
        }
      }
    } catch (err) {
      const msg = typeof err === "string" ? err : (err as Error)?.message || "";
      // 若宿主明确报告引擎子进程已提前崩溃退出，立即失败透传日志路径，避免空等超时
      if (msg.includes("提前退出")) {
        throw new Error(msg);
      }
      /* 引擎尚未就绪，重试 */
    }
    await sleep(ENGINE_HEALTH_INTERVAL_MS);
  }
  throw new Error(`引擎健康检查超时：${baseUrl}/health`);
}

/** 启动引擎：选端口 → 取 cwd → 优先启动本地引擎进程（回退 uvicorn）→ 轮询健康 → 返回 handle。 */
export async function startEngine(deps?: Partial<EngineDeps>): Promise<EngineHandle> {
  const pickPort = deps?.pickFreePort ?? pickFreePort;
  const cwdProvider = deps?.cwdProvider ?? engineCwd;
  const spawn = deps?.spawnProcess ?? defaultSpawn;

  const port = await pickPort();
  const cwd = await cwdProvider();
  const args = [
    "-m",
    "uvicorn",
    "engine.app.main:app",
    "--host",
    "127.0.0.1",
    "--port",
    String(port),
  ];
  const child = await spawn(args, cwd);
  const baseUrl = `http://127.0.0.1:${port}`;
  try {
    await pollHealth(baseUrl, deps);
  } catch (err) {
    try {
      await child.kill();
    } catch {
      /* 清理失败不覆盖原始健康检查错误 */
    }
    throw err;
  }
  return {
    port,
    baseUrl,
    stop: async () => {
      await child.kill();
    },
  };
}
