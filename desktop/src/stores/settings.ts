import { defineStore } from "pinia";
import { ref } from "vue";
import { testLlmConnection as apiTestLlmConnection } from "../lib/engineApi";
import { readState, writeState } from "../lib/state";

export const DEFAULT_ENGINE_URL = "";
export const DEFAULT_LLM_BASE_URL = "https://api.deepseek.com";
export const DEFAULT_LLM_MODEL = "deepseek-flash";
/** 官方已下线的旧模型名：虽仍可调用，但会被新模型顶替，不应再出现在清单或默认值里。 */
export const DEPRECATED_MODELS = ["deepseek-v4-flash"];
/** 仅当拉取官方 /models 失败时使用的兜底清单；成功时一律以官方返回为准。 */
export const BUILTIN_MODELS = ["deepseek-flash", "deepseek-v4-pro"];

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

/** 将上游大模型 HTTP 错误状态码与详情转译为直观中文排障提示（严格脱敏密钥）。 */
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
    return `大模型账户余额不足（上游返回 ${status}）：当前 API Key 所属平台账户可用余额为 0、未充值或已达消费限额。请登录对应大模型开放平台（如 DeepSeek 平台 https://platform.deepseek.com）查看余额并充值后重试${suffix}`;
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

function normalizeProviderEndpoint(rawBaseUrl: string): {
  base: string;
  isAnthropic: boolean;
  host: string;
} {
  let base = (rawBaseUrl || DEFAULT_LLM_BASE_URL).trim().replace(/\/+$/, "");
  let isAnthropic = false;
  let host = "";
  try {
    const u = new URL(base);
    host = u.hostname.toLowerCase();
    const path = u.pathname.replace(/\/+$/, "");
    if (host === "api.anthropic.com") {
      isAnthropic = true;
      if (!path) base = `${base}/v1`;
    } else if (host === "generativelanguage.googleapis.com") {
      if (!path) base = `${base}/v1beta/openai`;
      else if (path === "/v1beta") base = `${base}/openai`;
    } else if (host === "openrouter.ai") {
      if (!path) base = `${base}/api/v1`;
      else if (path === "/api") base = `${base}/v1`;
    } else if (host === "dashscope.aliyuncs.com" && !path) {
      base = `${base}/compatible-mode/v1`;
    } else if (
      [
        "api.openai.com",
        "api.siliconflow.cn",
        "api.siliconflow.com",
        "api.moonshot.cn",
        "api.moonshot.ai",
        "api.x.ai",
      ].includes(host) &&
      !path
    ) {
      base = `${base}/v1`;
    }
  } catch {
    /* 非标准 URL 保持原样 */
  }
  return { base, isAnthropic, host };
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
      (typeof (globalThis as any).__TAURI_INTERNALS__ !== "undefined" ||
        typeof (http.fetch as any).mock !== "undefined")
    ) {
      return http.fetch;
    }
  } catch {
    // 回退到全局 fetch（如测试环境或纯 Web 调试）
  }
  return globalThis.fetch.bind(globalThis);
}

export const useSettingsStore = defineStore("settings", () => {
  const engineUrl = ref<string>(DEFAULT_ENGINE_URL);
  const llmKey = ref<string>("");
  const llmBaseUrl = ref<string>(DEFAULT_LLM_BASE_URL);
  const llmModel = ref<string>(DEFAULT_LLM_MODEL);
  const availableModels = ref<string[]>([...BUILTIN_MODELS]);

  async function load() {
    try {
      const s = await readState();
      engineUrl.value = s.engineUrl !== undefined ? s.engineUrl : DEFAULT_ENGINE_URL;
      llmKey.value = s.llmKey || "";
      // 兼容旧配置自动平滑迁移
      if (!s.llmBaseUrl || s.llmBaseUrl === "https://api.deepseek.com/v1") {
        llmBaseUrl.value = DEFAULT_LLM_BASE_URL;
      } else {
        llmBaseUrl.value = s.llmBaseUrl;
      }
      if (!s.llmModel || DEPRECATED_MODELS.includes(s.llmModel)) {
        llmModel.value = DEFAULT_LLM_MODEL;
      } else {
        llmModel.value = s.llmModel;
      }
    } catch {
      /* 保持默认 */
    }
  }

  async function save() {
    await writeState({
      engineUrl: engineUrl.value,
      llmKey: llmKey.value,
      llmBaseUrl: llmBaseUrl.value,
      llmModel: llmModel.value,
    });
  }

  async function fetchRemoteModels(): Promise<string[]> {
    const key = llmKey.value.trim();
    if (!key) {
      throw new Error("请先输入 API Key，再拉取官方模型列表");
    }
    const { base, isAnthropic } = normalizeProviderEndpoint(llmBaseUrl.value);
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
    if (data && Array.isArray(data.data)) {
      // 官方为唯一真源：不再把硬编码兜底清单并回来，只剔除已下线的旧名
      const official = sanitizeModels(data.data.map((m: any) => m?.id));
      if (official.length > 0) {
        // 保留用户手输的自定义 ID，避免拉取后从选择器里消失
        const custom =
          llmModel.value && !official.includes(llmModel.value) && !DEPRECATED_MODELS.includes(llmModel.value)
            ? [llmModel.value]
            : [];
        availableModels.value = sanitizeModels([...official, ...custom]);
        // 当前选中项已失效（下线或不在清单）时，回落到官方首选
        if (!availableModels.value.includes(llmModel.value)) {
          llmModel.value = official[0];
        }
        return official;
      }
    }
    throw new Error("官方返回的模型列表为空");
  }

  /**
   * 发起极轻量级真实对话与可用额度连通探针（提前拦截 402 余额不足 / 401 密钥失效 / 404 模型不存在）。
   * 若本地或云端引擎已就绪则优先走引擎 `/writing/test-llm`（与正式写作链路 100% 同构），否则回退直连探测。
   */
  async function testLlmConnection(
    activeEngineBaseUrl?: string,
  ): Promise<{ model: string; latencyMs: number }> {
    const key = llmKey.value.trim();
    if (!key) {
      throw new Error("请先输入 API Key，再测试对话与额度");
    }
    const model = (llmModel.value || DEFAULT_LLM_MODEL).trim();
    if (!model) {
      throw new Error("请先选择或输入模型 ID");
    }
    const rawBase = (llmBaseUrl.value || DEFAULT_LLM_BASE_URL).trim();

    if (activeEngineBaseUrl && activeEngineBaseUrl.trim()) {
      const res = await apiTestLlmConnection(activeEngineBaseUrl.trim(), {
        api_key: key,
        base_url: rawBase,
        model,
      });
      return { model: res.model, latencyMs: res.latency_ms };
    }

    const { base, isAnthropic, host } = normalizeProviderEndpoint(rawBase);
    const doFetch = await getHttpFetch();
    const t0 = Date.now();
    const shortModel = model.toLowerCase().split("/").pop() || "";
    const isModernOpenAi =
      host === "api.openai.com" ||
      ["gpt-5", "gpt-6", "o1", "o3", "o4"].some((p) => shortModel.startsWith(p));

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
    llmKey,
    llmBaseUrl,
    llmModel,
    availableModels,
    load,
    save,
    fetchRemoteModels,
    testLlmConnection,
  };
});
