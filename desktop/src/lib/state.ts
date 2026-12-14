/**
 * 状态持久化 — 便携模式优先落盘于 exe 同级 data/desktop-state.json，
 * 否则存至 %LOCALAPPDATA%/EngConsultSystem/desktop-state.json。
 *
 * 在 Tauri Windows 桌面端（安装版与便携版均生效），`llmKey` 落盘前自动通过
 * Windows DPAPI (CryptProtectData) 加密为 `dpapi:...` 密文，读取时自动解密；
 * 若跨机/跨账号解密失败，清空内存密钥并通过 `lastSecretDecryptError` 提示用户重新填写。
 */
import { invoke } from "@tauri-apps/api/core";

export interface PersistedState {
  engineUrl?: string;
  llmProviderId?: string;
  llmKey?: string;
  llmBaseUrl?: string;
  llmModel?: string;
  includeWebSearch?: boolean;
}

const STORAGE_KEY = "engconsult-desktop-state";
const DEFAULT_STATE: PersistedState = {};

let _cache: PersistedState | null = null;
let _readPromise: Promise<PersistedState> | null = null;
let _lastSecretDecryptError = "";

export function getLastSecretDecryptError(): string {
  return _lastSecretDecryptError;
}

export function resetStateCacheForTest(): void {
  _cache = null;
  _readPromise = null;
  _lastSecretDecryptError = "";
}

export function isTauri(): boolean {
  return typeof (globalThis as any).__TAURI_INTERNALS__ !== "undefined";
}

export async function readState(): Promise<PersistedState> {
  if (_cache) return { ..._cache };
  if (_readPromise) return _readPromise;

  _readPromise = (async () => {
    _lastSecretDecryptError = "";
    let raw = "";
    try {
      if (isTauri()) {
        raw = await invoke<string>("read_state");
      } else {
        raw = localStorage.getItem(STORAGE_KEY) || "";
      }
    } catch {
      raw = "";
    }

    const cleanRaw = (raw || "").replace(/^\uFEFF/, "").trim();
    try {
      const parsed = cleanRaw
        ? { ...DEFAULT_STATE, ...(JSON.parse(cleanRaw) as PersistedState) }
        : { ...DEFAULT_STATE };

      if (isTauri() && parsed.llmKey) {
        try {
          parsed.llmKey = await invoke<string>("decrypt_secret", { ciphertext: parsed.llmKey });
        } catch (decErr) {
          _lastSecretDecryptError =
            typeof decErr === "string"
              ? decErr
              : (decErr as Error)?.message || "无法解密已保存的 API Key，请重新填写";
          parsed.llmKey = "";
        }
      }
      _cache = parsed;
    } catch (e) {
      console.error("JSON.parse desktop-state failed:", e);
      // 备份损坏状态，避免后续读取静默丢弃诊断信息
      if (!isTauri() && cleanRaw) {
        try {
          localStorage.setItem(`${STORAGE_KEY}.corrupt`, cleanRaw);
        } catch {
          /* ignore */
        }
      }
      _cache = { ...DEFAULT_STATE };
    } finally {
      _readPromise = null;
    }
    return { ..._cache };
  })();

  return _readPromise;
}

export async function writeState(patch: Partial<PersistedState>): Promise<void> {
  if (!_cache) await readState();
  _cache = { ..._cache, ...patch };
  if (patch.llmKey !== undefined && patch.llmKey) {
    _lastSecretDecryptError = "";
  }

  const toPersist: PersistedState = { ..._cache };
  if (isTauri() && toPersist.llmKey) {
    try {
      toPersist.llmKey = await invoke<string>("encrypt_secret", { plaintext: toPersist.llmKey });
    } catch (encErr) {
      console.error("DPAPI encrypt_secret failed; refusing to store plaintext key:", encErr);
      throw new Error("本地 DPAPI 加密 API Key 失败，已拒绝明文落盘");
    }
  }

  const content = JSON.stringify(toPersist);
  try {
    if (isTauri()) {
      await invoke("write_state", { content });
    } else {
      localStorage.setItem(STORAGE_KEY, content);
    }
  } catch {
    /* 持久化失败不阻断 UI */
  }
}
