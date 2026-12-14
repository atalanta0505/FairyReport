import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setActivePinia, createPinia } from "pinia";
import { formatLlmHttpError, useSettingsStore } from "../stores/settings";

const { mockFetch, pluginState } = vi.hoisted(() => ({
  mockFetch: vi.fn(),
  pluginState: { plainBrowserMode: false },
}));

vi.mock("@tauri-apps/plugin-http", () => ({
  get fetch() {
    return pluginState.plainBrowserMode
      ? () => Promise.reject(new TypeError("Cannot read properties of undefined (reading 'invoke')"))
      : mockFetch;
  },
}));

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(body),
  } as unknown as Response;
}

beforeEach(() => {
  setActivePinia(createPinia());
  mockFetch.mockReset();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("Settings Store - 通用 BYOK 多供应商配置与动态拉取", () => {
  it("初始化默认值对齐 DeepSeek 官方标准模型且默认关闭联网检索", () => {
    const store = useSettingsStore();
    expect(store.llmProviderId).toBe("deepseek");
    expect(store.llmBaseUrl).toBe("https://api.deepseek.com");
    expect(store.llmModel).toBe("deepseek-chat");
    expect(store.availableModels).toContain("deepseek-chat");
    expect(store.availableModels).toContain("deepseek-reasoner");
    expect(store.includeWebSearch).toBe(false);
  });

  it("已下线的旧模型名被剔除，且拉取成功时以官方清单为唯一真源", async () => {
    mockFetch.mockResolvedValue(
      jsonResponse({
        object: "list",
        data: [
          { id: "deepseek-chat", object: "model" },
          { id: "deepseek-v4-flash", object: "model" },
        ],
      })
    );

    const store = useSettingsStore();
    store.llmKey = "sk-test-mock-key";

    const models = await store.fetchRemoteModels();
    expect(models).toEqual(["deepseek-chat"]);
    expect(store.availableModels).not.toContain("deepseek-v4-flash");
    // 不再把硬编码兜底清单并回来
    expect(store.availableModels).toEqual(["deepseek-chat"]);
  });

  it("fetchRemoteModels 在未提供 API Key 时给出友好拦截", async () => {
    const store = useSettingsStore();
    store.llmKey = "";
    await expect(store.fetchRemoteModels()).rejects.toThrow(
      "请先输入 API Key，再拉取官方模型列表"
    );
  });

  it("fetchRemoteModels 成功向官方 /models 端点拉取并合并模型列表", async () => {
    mockFetch.mockResolvedValue(
      jsonResponse({
        object: "list",
        data: [
          { id: "deepseek-flash", object: "model" },
          { id: "deepseek-v4-pro", object: "model" },
          { id: "deepseek-custom-exp", object: "model" },
        ],
      })
    );

    const store = useSettingsStore();
    store.llmKey = "sk-test-mock-key";
    store.llmBaseUrl = "https://api.deepseek.com";

    const models = await store.fetchRemoteModels();
    expect(models).toEqual([
      "deepseek-flash",
      "deepseek-v4-pro",
      "deepseek-custom-exp",
    ]);
    expect(store.availableModels).toContain("deepseek-custom-exp");

    const call = mockFetch.mock.calls[0];
    expect(call[0]).toBe("https://api.deepseek.com/models");
    expect((call[1]?.headers as any)["Authorization"]).toBe(
      "Bearer sk-test-mock-key"
    );
  });

  it("纯浏览器环境下（无 __TAURI_INTERNALS__ 且 plugin-http 非 mock）自动回退至 globalThis.fetch", async () => {
    const origFetch = globalThis.fetch;
    pluginState.plainBrowserMode = true;
    try {
      const browserFetch = vi.fn().mockResolvedValue(
        jsonResponse({
          object: "list",
          data: [{ id: "deepseek-chat", object: "model" }],
        })
      );
      globalThis.fetch = browserFetch as any;

      const store = useSettingsStore();
      store.llmKey = "sk-browser-key";
      const models = await store.fetchRemoteModels();
      expect(models).toEqual(["deepseek-chat"]);
      expect(browserFetch).toHaveBeenCalledTimes(1);
    } finally {
      pluginState.plainBrowserMode = false;
      globalThis.fetch = origFetch;
    }
  });

  it("testLlmConnection 优先通过本地引擎 /writing/test-llm 执行真实计费与额度探针", async () => {
    mockFetch.mockResolvedValue(
      jsonResponse({
        ok: true,
        model: "deepseek-chat",
        provider: "openai",
        latency_ms: 128,
        reply_preview: "就绪",
      })
    );

    const store = useSettingsStore();
    store.llmKey = "sk-test-valid-key";
    store.llmBaseUrl = "https://api.deepseek.com";
    store.llmModel = "deepseek-chat";

    const res = await store.testLlmConnection("http://127.0.0.1:8001");
    expect(res).toEqual({ model: "deepseek-chat", latencyMs: 128 });
    expect(mockFetch.mock.calls[0][0]).toBe("http://127.0.0.1:8001/writing/test-llm");
  });

  it("testLlmConnection 无引擎地址时回退直连探测，且遇到 402 准确给出账户余额不足指引", async () => {
    mockFetch.mockResolvedValue(
      jsonResponse(
        { error: { message: "Insufficient Balance", type: "invalid_request_error" } },
        402
      )
    );

    const store = useSettingsStore();
    store.llmKey = "sk-zero-balance-123456";
    store.llmBaseUrl = "https://api.deepseek.com";
    store.llmModel = "deepseek-flash";

    await expect(store.testLlmConnection()).rejects.toThrow("大模型账户余额不足（上游返回 402）");
  });

  it("formatLlmHttpError 严格脱敏上游回显的明文 API Key", () => {
    const rawKey = "sk-live-secret987654";
    const msg = formatLlmHttpError(
      401,
      `Incorrect API key provided: ${rawKey}`,
      "invalid_api_key",
      rawKey
    );
    expect(msg).toContain("API Key 无效或已失效（上游返回 401）");
    expect(msg).not.toContain(rawKey);
    expect(msg).toContain("sk***7654");
  });
});
