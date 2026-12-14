import { defineStore } from "pinia";
import { ref } from "vue";
import { testLlmConnection as apiTestLlmConnection } from "../lib/engineApi";
import {
  DEFAULT_PROVIDER_ID,
  LLM_PROVIDERS,
  detectProviderIdFromUrl,
  getProviderById,
  isLocalNoKeyBaseUrl,
  normalizeProviderEndpoint,
} from "../lib/llmProviders";
import { getLastSecretDecryptError, isTauri, readState, writeState } from "../lib/state";

export const DEFAULT_ENGINE_URL = "";
export const DEFAULT_LLM_BASE_URL = "https://api.deepseek.com";
export const DEFAULT_LLM_MODEL = "deepseek-chat";
/** 官方已下线的旧模型名：不应再出现在默认或动态清单里。 */
export const DEPRECATED_MODELS = ["deepseek-v4-flash"];
/** 默认厂商兜底模型清单；切换厂商或拉取官方 /models 时动态更新。 */
export const BUILTIN_MODELS = [
  ...(getProviderById(DEFAULT_PROVIDER_ID)?.models ?? ["deepseek-chat", "deepseek-reasoner"]),
];

export { LLM_PROVIDERS };

const SECRET_TOKEN_RE = /\b(?:sk-[A-Za-z0-9_-]{6,}|AIza[A-Za-z0-9_-]{8,})\b/g;

function maskToken(tok: string): string {
  if (!tok) return "(empty)";
  if (tok.length <= 6) return `${tok.slice(0, 2)}***`;
  return `${tok.slice(0, 2)}***${tok.slice(-4)}`;
}

function sanitizeUpstreamMessage(rawMsg?: string, apiKey?: string): string {
  let cleaned = String(rawMsg || "").replace(/\s+/g, " ").trim();
  if (!cleaned) return "";
  const low = cleaned.toLowerCase();
  if (low.startsWith("<!doctype") || low.startsWith("<html") || low.includes("<body")) {
    return "";
  }
  if (apiKey && apiKey.length >= 4 && cleaned.includes(apiKey)) {
    cleaned = cleaned.split(apiKey).join(maskToken(apiKey));
  }
  cleaned = cleaned.replace(SECRET_TOKEN_RE, (m) => maskToken(m));
  if (cleaned.length > 160) {
    cleaned = `${cleaned.slice(0, 157)}...`;
  }
  return cleaned;
}

/** 将上游大模型 HTTP 错误状态码与详情转译为厂商中立的中文排障提示（严格脱敏密钥）。 */
export function formatLlmHttpError(
  status: number,
  rawDetail?: string,
  rawCode?: string,
  apiKey?: string,
): string {
  const msg = sanitizeUpstreamMessage(rawDetail, apiKey);
  const code = sanitizeUpstreamMessage(rawCode, apiKey);
  const suffix = msg ? `（平台详情：${msg}）` : "";
  const hay = `${msg} ${code}`.toLowerCase();
  const isQuotaExhausted =
    status === 402 ||
    [
      "insufficient balance",
      "insufficient_balance",
      "insufficient_quota",
      "insufficient quota",
      "insufficient credits",
      "arrearage",
      "account is in overdue",
      "余额不足",
      "可用余额",
      "欠费",
      "额度不足",
    ].some((k) => hay.includes(k));

  if (isQuotaExhausted) {
    return `大模型账户余额不足（上游返回 ${status}）：当前 API Key 所属平台账户可用余额为 0、未充值或已达消费限额。请登录所配置大模型服务商的开放平台控制台查看账户余额/配额并充值后重试${suffix}`;
  }
  if (status === 401) {
    return `API Key 无效或已失效（上游返回 401）：请核对 API Key 是否完整复制（无多余空格），并确认 Base URL 与密钥所属平台一致${suffix}`;
  }
  if (status === 403) {
    return `大模型接口拒绝访问（上游返回 403）：当前 API Key 无权调用所选模型、账号未完成实名认证或网络区域受限${suffix}`;
  }
  if (status === 404) {
    return `模型名称或接口地址不存在（上游返回 404）：请核对 Base URL，并点击「获取最新模型」重新选择有效的模型 ID${suffix}`;
  }
  if (status === 429) {
    return `大模型请求过于频繁触发限流（上游返回 429）：请稍候数十秒再试或切换其他模型${suffix}`;
  }
  if (status >= 500) {
    return `大模型厂商服务端繁忙或临时故障（上游返回 ${status}）：请稍后重试${suffix}`;
  }
  return msg || `请求失败 (上游返回 ${status})`;
}

/** 去空、去重，并剔除官方已下线的旧模型名。 */
function sanitizeModels(ids: unknown[]): string[] {
  return Array.from(
    new Set(
      ids
        .filter((id): id is string => typeof id === "string" && id.trim().length > 0)
        .map((id) => id.trim())
        .filter((id) => !DEPRECATED_MODELS.includes(id))
    )
  );
}

async function getHttpFetch() {
  try {
    const http = await import("@tauri-apps/plugin-http");
    if (
      http &&
      typeof http.fetch === "function" &&
      (isTauri() || typeof (http.fetch as any).mock !== "undefined")
    ) {
      return http.fetch;
    }
  } catch {
    // 回退到全局 fetch（测试环境或纯 Web 调试）
  }
  return globalThis.fetch.bind(globalThis);
}

export const useSettingsStore = defineStore("settings", () => {
  const engineUrl = ref<string>(DEFAULT_ENGINE_URL);
  const llmProviderId = ref<string>(DEFAULT_PROVIDER_ID);
  const llmKey = ref<string>("");
  const llmBaseUrl = ref<string>(DEFAULT_LLM_BASE_URL);
  const llmModel = ref<string>(DEFAULT_LLM_MODEL);
  const availableModels = ref<string[]>([...BUILTIN_MODELS]);
  const includeWebSearch = ref<boolean>(false);
  const secretDecryptWarning = ref<string>("");

  function selectProvider(providerId: string) {
    llmProviderId.value = providerId;
    const preset = getProviderById(providerId);
    if (!preset) return;
    if (preset.baseUrl) {
      llmBaseUrl.value = preset.baseUrl;
    }
    if (preset.models.length > 0) {
      availableModels.value = [...preset.models];
      if (!preset.models.includes(llmModel.value)) {
        llmModel.value = preset.defaultModel || preset.models[0];
      }
    } else {
      availableModels.value = llmModel.value ? [llmModel.value] : [];
    }
  }

  async function load() {
    try {
      const s = await readState();
      secretDecryptWarning.value = getLastSecretDecryptError();
      engineUrl.value = s.engineUrl !== undefined ? s.engineUrl : DEFAULT_ENGINE_URL;
      llmKey.value = s.llmKey || "";
      includeWebSearch.value = Boolean(s.includeWebSearch);

      // 兼容旧配置平滑迁移
      if (!s.llmBaseUrl || s.llmBaseUrl === "https://api.deepseek.com/v1") {
        llmBaseUrl.value = DEFAULT_LLM_BASE_URL;
      } else {
        llmBaseUrl.value = s.llmBaseUrl;
      }

      const detectedProvider = s.llmProviderId || detectProviderIdFromUrl(llmBaseUrl.value);
      llmProviderId.value = detectedProvider;
      const preset = getProviderById(detectedProvider);
      if (preset && preset.models.length > 0) {
        availableModels.value = [...preset.models];
      }

      if (!s.llmModel || DEPRECATED_MODELS.includes(s.llmModel)) {
        llmModel.value = preset?.defaultModel || DEFAULT_LLM_MODEL;
      } else {
        llmModel.value = s.llmModel;
        if (llmModel.value && !availableModels.value.includes(llmModel.value)) {
          availableModels.value = sanitizeModels([...availableModels.value, llmModel.value]);
        }
      }
    } catch {
      /* 保持默认 */
    }
  }

  async function save() {
    if (llmKey.value.trim()) {
      secretDecryptWarning.value = "";
    }
    await writeState({
      engineUrl: engineUrl.value,
      llmProviderId: llmProviderId.value,
      llmKey: llmKey.value,
      llmBaseUrl: llmBaseUrl.value,
      llmModel: llmModel.value,
      includeWebSearch: includeWebSearch.value,
    });
  }

  async function fetchRemoteModels(): Promise<string[]> {
    const rawBase = (llmBaseUrl.value || DEFAULT_LLM_BASE_URL).trim();
    const localNoKey = isLocalNoKeyBaseUrl(rawBase);
    const key = llmKey.value.trim() || (localNoKey ? "local-no-key" : "");
    if (!key) {
      throw new Error("请先输入 API Key，再拉取官方模型列表");
    }
    const { base, isAnthropic } = normalizeProviderEndpoint(rawBase);
    const url = `${base}/models`;
    const doFetch = await getHttpFetch();

    const headers: Record<string, string> = isAnthropic
      ? {
          "x-api-key": key,
          "anthropic-version": "2023-06-01",
          "Content-Type": "application/json",
        }
      : {
          Authorization: `Bearer ${key}`,
          "Content-Type": "application/json",
        };

    const resp = await doFetch(url, {
      method: "GET",
      headers,
    });

    if (!resp.ok) {
      let rawMsg = "";
      let rawCode = "";
      try {
        const errJson = await resp.json();
        rawMsg = errJson?.error?.message || errJson?.message || errJson?.detail || "";
        rawCode = errJson?.error?.code || errJson?.error?.type || errJson?.code || "";
      } catch {
        /* ignore */
      }
      throw new Error(formatLlmHttpError(resp.status, rawMsg, rawCode, key));
    }

    const data = await resp.json();
    const rawList = Array.isArray(data?.data) ? data.data : Array.isArray(data?.models) ? data.models : null;
    if (rawList) {
      const official = sanitizeModels(rawList.map((m: any) => m?.id || m?.name));
      if (official.length > 0) {
        availableModels.value = official;
        if (!availableModels.value.includes(llmModel.value)) {
          llmModel.value = official[0];
        }
        return official;
      }
    }
    throw new Error("官方返回的模型列表为空");
  }

  /**
   * 发起极轻量级真实对话与可用额度连通探针（优先走本地引擎 `/writing/test-llm`）。
   */
  async function testLlmConnection(
    activeEngineBaseUrl?: string,
  ): Promise<{ model: string; latencyMs: number }> {
    const rawBase = (llmBaseUrl.value || DEFAULT_LLM_BASE_URL).trim();
    const localNoKey = isLocalNoKeyBaseUrl(rawBase);
    const key = llmKey.value.trim() || (localNoKey ? "local-no-key" : "");
    if (!key) {
      throw new Error("请先输入 API Key，再测试对话与额度");
    }
    const model = (llmModel.value || DEFAULT_LLM_MODEL).trim();
    if (!model) {
      throw new Error("请先选择或输入模型 ID");
    }

    if (activeEngineBaseUrl && activeEngineBaseUrl.trim()) {
      const res = await apiTestLlmConnection(activeEngineBaseUrl.trim(), {
        api_key: key,
        base_url: rawBase,
        model,
      });
      return { model: res.model, latencyMs: res.latency_ms };
    }

    const { base, isAnthropic } = normalizeProviderEndpoint(rawBase);
    const doFetch = await getHttpFetch();
    const t0 = Date.now();
    const shortModel = model.toLowerCase().split("/").pop() || "";
    const isModernOpenAi = ["gpt-5", "gpt-6", "o1", "o3", "o4"].some((p) =>
      shortModel.startsWith(p),
    );

    const url = isAnthropic ? `${base}/messages` : `${base}/chat/completions`;
    const headers: Record<string, string> = isAnthropic
      ? {
          "x-api-key": key,
          "anthropic-version": "2023-06-01",
          "Content-Type": "application/json",
        }
      : {
          Authorization: `Bearer ${key}`,
          "Content-Type": "application/json",
        };
    const body = isAnthropic
      ? {
          model,
          max_tokens: 16,
          messages: [{ role: "user", content: "请仅回复：就绪" }],
        }
      : isModernOpenAi
        ? {
            model,
            max_completion_tokens: 32,
            messages: [{ role: "user", content: "请仅回复：就绪" }],
          }
        : {
            model,
            max_tokens: 8,
            temperature: 0,
            messages: [{ role: "user", content: "请仅回复：就绪" }],
          };

    const resp = await doFetch(url, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
    });

    if (!resp.ok) {
      let rawMsg = "";
      let rawCode = "";
      try {
        const errJson = await resp.json();
        rawMsg = errJson?.error?.message || errJson?.message || errJson?.detail || "";
        rawCode = errJson?.error?.code || errJson?.error?.type || errJson?.code || "";
      } catch {
        /* ignore */
      }
      throw new Error(formatLlmHttpError(resp.status, rawMsg, rawCode, key));
    }

    await resp.json();
    const latencyMs = Math.max(1, Date.now() - t0);
    return { model, latencyMs };
  }

  return {
    engineUrl,
    llmProviderId,
    llmKey,
    llmBaseUrl,
    llmModel,
    availableModels,
    includeWebSearch,
    secretDecryptWarning,
    selectProvider,
    load,
    save,
    fetchRemoteModels,
    testLlmConnection,
  };
});
