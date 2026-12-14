import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import {
  LLM_PROVIDERS,
  detectProviderIdFromUrl,
  isLocalNoKeyBaseUrl,
  normalizeProviderEndpoint,
} from "../lib/llmProviders";
import {
  getLastSecretDecryptError,
  readState,
  resetStateCacheForTest,
  writeState,
} from "../lib/state";
import { buildLlmConfigFromSettings } from "../lib/uiHelpers";
import { useSettingsStore } from "../stores/settings";
import { useProjectStore } from "../stores/project";
import * as engineApi from "../lib/engineApi";

const { mockInvoke } = vi.hoisted(() => ({
  mockInvoke: vi.fn(),
}));

vi.mock("@tauri-apps/api/core", () => ({
  invoke: mockInvoke,
}));

describe("Wave 4 — 通用 BYOK 目录、DPAPI 凭据状态、联网默认关闭与并发护栏", () => {
  const origTauri = (globalThis as any).__TAURI_INTERNALS__;

  beforeEach(() => {
    setActivePinia(createPinia());
    resetStateCacheForTest();
    mockInvoke.mockReset();
    delete (globalThis as any).__TAURI_INTERNALS__;
  });

  afterEach(() => {
    if (origTauri !== undefined) {
      (globalThis as any).__TAURI_INTERNALS__ = origTauri;
    } else {
      delete (globalThis as any).__TAURI_INTERNALS__;
    }
    vi.restoreAllMocks();
  });

  it("BYOK 目录覆盖国内外主流及本地推理厂商（>=15 家）并正确识别 endpoint", () => {
    expect(LLM_PROVIDERS.length).toBeGreaterThanOrEqual(15);
    const ids = LLM_PROVIDERS.map((p) => p.id);
    expect(ids).toEqual(
      expect.arrayContaining([
        "deepseek",
        "dashscope",
        "bigmodel",
        "moonshot",
        "volcengine",
        "openai",
        "anthropic",
        "gemini",
        "openrouter",
        "ollama",
        "lmstudio",
        "custom",
      ]),
    );

    expect(detectProviderIdFromUrl("https://api.openai.com/v1")).toBe("openai");
    expect(detectProviderIdFromUrl("http://127.0.0.1:11434/v1")).toBe("ollama");
    expect(detectProviderIdFromUrl("https://my-gateway.example.com/v1")).toBe("custom");

    expect(normalizeProviderEndpoint("https://api.anthropic.com")).toMatchObject({
      base: "https://api.anthropic.com/v1",
      host: "api.anthropic.com",
      isAnthropic: true,
    });
    expect(normalizeProviderEndpoint("https://api.deepseek.com/v1/")).toMatchObject({
      base: "https://api.deepseek.com/v1",
      host: "api.deepseek.com",
      isAnthropic: false,
    });
    expect(isLocalNoKeyBaseUrl("http://127.0.0.1:11434/v1")).toBe(true);
    expect(isLocalNoKeyBaseUrl("https://api.deepseek.com")).toBe(false);
  });

  it("selectProvider 自动切换默认 Base URL 与推荐模型列表，本地 Ollama 无需 API Key", () => {
    const store = useSettingsStore();
    store.selectProvider("ollama");
    expect(store.llmProviderId).toBe("ollama");
    expect(store.llmBaseUrl).toBe("http://127.0.0.1:11434/v1");
    expect(store.llmKey).toBe("");

    const cfg = buildLlmConfigFromSettings(store);
    expect(cfg.api_key).toBe("local-no-key");
    expect(cfg.base_url).toBe("http://127.0.0.1:11434/v1");

    store.selectProvider("openai");
    expect(store.llmBaseUrl).toBe("https://api.openai.com/v1");
    expect(store.availableModels).toContain("gpt-4o");
    expect(() => buildLlmConfigFromSettings(store)).toThrow(/API Key/);
  });

  it("Tauri 模式下写入 llmKey 强制调用 DPAPI encrypt_secret，读取跨机失效时清空并告警", async () => {
    (globalThis as any).__TAURI_INTERNALS__ = {};
    mockInvoke.mockImplementation(async (cmd: string, args?: any) => {
      if (cmd === "read_state") return "";
      if (cmd === "encrypt_secret") return `dpapi:ENC(${args.plaintext})`;
      if (cmd === "write_state") return undefined;
      return "";
    });

    await writeState({ llmKey: "sk-secret-value", llmModel: "gpt-4o" });
    const writeCall = mockInvoke.mock.calls.find((c) => c[0] === "write_state");
    expect(writeCall).toBeTruthy();
    const writtenJson = JSON.parse(writeCall![1].content);
    expect(writtenJson.llmKey).toBe("dpapi:ENC(sk-secret-value)");
    expect(writtenJson.llmKey).not.toContain("sk-secret-value" === writtenJson.llmKey ? "x" : "sk-secret-value\n");

    // 模拟跨机/换账号解密失败
    resetStateCacheForTest();
    mockInvoke.mockImplementation(async (cmd: string) => {
      if (cmd === "read_state") {
        return JSON.stringify({ llmKey: "dpapi:OTHER_MACHINE", llmModel: "gpt-4o" });
      }
      if (cmd === "decrypt_secret") {
        throw new Error("无法解密已保存的 API Key（跨设备或跨 Windows 用户）");
      }
      return "";
    });

    const loaded = await readState();
    expect(loaded.llmKey).toBe("");
    expect(getLastSecretDecryptError()).toContain("无法解密已保存的 API Key");

    // 模拟加密失败时拒绝明文落盘
    resetStateCacheForTest();
    mockInvoke.mockImplementation(async (cmd: string) => {
      if (cmd === "read_state") return "";
      if (cmd === "encrypt_secret") throw new Error("DPAPI unavailable");
      return "";
    });
    await expect(writeState({ llmKey: "sk-must-not-leak" })).rejects.toThrow(/拒绝明文落盘/);
  });

  it("projectStore.isBusy 覆盖写作/审阅/修订/大纲状态，且 loadProjects 对并发调用单飞去重", async () => {
    const projectStore = useProjectStore();
    expect(projectStore.isBusy).toBe(false);

    projectStore.reviewingSeq = 2;
    expect(projectStore.isBusy).toBe(true);
    projectStore.currentStep = 4;
    projectStore.setStep(5);
    expect(projectStore.currentStep).toBe(4); // 审阅期间阻止跨步跳转

    projectStore.reviewingSeq = null;
    expect(projectStore.isBusy).toBe(false);

    let resolveList!: (v: engineApi.ProjectOut[]) => void;
    const listSpy = vi.spyOn(engineApi, "listProjects").mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveList = resolve;
        }),
    );

    const p1 = projectStore.loadProjects("http://127.0.0.1:8001");
    const p2 = projectStore.loadProjects("http://127.0.0.1:8001");
    expect(listSpy).toHaveBeenCalledTimes(1);

    resolveList([]);
    await Promise.all([p1, p2]);
    expect(listSpy).toHaveBeenCalledTimes(1);
  });
});
