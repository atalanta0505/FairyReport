/**
 * 通用 BYOK (Bring Your Own Key) 多厂商大模型服务商与模型目录。
 *
 * 覆盖国际主流、国内主流、本地私有化及自定义 OpenAI 兼容网关；
 * 仅作默认快捷选项，支持动态拉取 `/models` 或任意自定义模型 ID。
 */

export type LlmProviderRegion = "cn" | "intl" | "local" | "custom";
export type LlmProtocol = "openai" | "anthropic";

export interface LlmProviderPreset {
  id: string;
  name: string;
  region: LlmProviderRegion;
  baseUrl: string;
  protocol: LlmProtocol;
  defaultModel: string;
  models: string[];
  requiresApiKey: boolean;
  keyPlaceholder: string;
  note?: string;
}

export const LLM_PROVIDERS: LlmProviderPreset[] = [
  // ── 国内主流大模型平台 ──
  {
    id: "deepseek",
    name: "DeepSeek（深度求索）",
    region: "cn",
    baseUrl: "https://api.deepseek.com",
    protocol: "openai",
    defaultModel: "deepseek-chat",
    models: ["deepseek-chat", "deepseek-reasoner", "deepseek-flash", "deepseek-v4-pro"],
    requiresApiKey: true,
    keyPlaceholder: "sk-...",
  },
  {
    id: "dashscope",
    name: "阿里云百炼 / 通义千问 (DashScope)",
    region: "cn",
    baseUrl: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    protocol: "openai",
    defaultModel: "qwen-max",
    models: ["qwen-max", "qwen-plus", "qwen-turbo", "qwen3-max", "qwen3-235b-a22b", "qwq-plus"],
    requiresApiKey: true,
    keyPlaceholder: "sk-...",
  },
  {
    id: "bigmodel",
    name: "智谱 AI (BigModel / GLM)",
    region: "cn",
    baseUrl: "https://open.bigmodel.cn/api/paas/v4",
    protocol: "openai",
    defaultModel: "glm-4-plus",
    models: ["glm-4-plus", "glm-4.5", "glm-4-long", "glm-4-flash", "glm-z1-air"],
    requiresApiKey: true,
    keyPlaceholder: "api-key...",
  },
  {
    id: "moonshot",
    name: "月之暗面 Kimi (Moonshot)",
    region: "cn",
    baseUrl: "https://api.moonshot.cn/v1",
    protocol: "openai",
    defaultModel: "kimi-k2-0711-preview",
    models: ["kimi-k2-0711-preview", "moonshot-v1-128k", "moonshot-v1-32k", "moonshot-v1-auto"],
    requiresApiKey: true,
    keyPlaceholder: "sk-...",
  },
  {
    id: "volcengine",
    name: "火山引擎方舟 / 豆包 (Ark)",
    region: "cn",
    baseUrl: "https://ark.cn-beijing.volces.com/api/v3",
    protocol: "openai",
    defaultModel: "doubao-1-5-pro-256k-250115",
    models: [
      "doubao-1-5-pro-256k-250115",
      "doubao-1-5-thinking-pro-250415",
      "doubao-seed-1-6-250615",
      "deepseek-r1-250528",
    ],
    requiresApiKey: true,
    keyPlaceholder: "ark-api-key（也可填接入点 ep-... 作为模型 ID）",
  },
  {
    id: "siliconflow",
    name: "硅基流动 (SiliconFlow)",
    region: "cn",
    baseUrl: "https://api.siliconflow.cn/v1",
    protocol: "openai",
    defaultModel: "deepseek-ai/DeepSeek-V3",
    models: [
      "deepseek-ai/DeepSeek-V3",
      "deepseek-ai/DeepSeek-R1",
      "Qwen/Qwen3-235B-A22B",
      "Qwen/Qwen2.5-72B-Instruct",
    ],
    requiresApiKey: true,
    keyPlaceholder: "sk-...",
  },
  {
    id: "hunyuan",
    name: "腾讯混元 (Hunyuan)",
    region: "cn",
    baseUrl: "https://api.hunyuan.cloud.tencent.com/v1",
    protocol: "openai",
    defaultModel: "hunyuan-turbos-latest",
    models: ["hunyuan-turbos-latest", "hunyuan-t1-latest", "hunyuan-large", "hunyuan-standard"],
    requiresApiKey: true,
    keyPlaceholder: "sk-...",
  },
  {
    id: "qianfan",
    name: "百度智能云千帆 (Qianfan V2)",
    region: "cn",
    baseUrl: "https://qianfan.baidubce.com/v2",
    protocol: "openai",
    defaultModel: "ernie-4.5-turbo-128k",
    models: ["ernie-4.5-turbo-128k", "ernie-x1-turbo-32k", "deepseek-v3", "deepseek-r1"],
    requiresApiKey: true,
    keyPlaceholder: "bce-v3/...",
  },
  {
    id: "minimax",
    name: "MiniMax 开放平台",
    region: "cn",
    baseUrl: "https://api.minimax.chat/v1",
    protocol: "openai",
    defaultModel: "MiniMax-Text-01",
    models: ["MiniMax-Text-01", "MiniMax-M1", "abab6.5s-chat"],
    requiresApiKey: true,
    keyPlaceholder: "eyJ...",
  },

  // ── 国际主流大模型平台 ──
  {
    id: "openai",
    name: "OpenAI (GPT / o 系列)",
    region: "intl",
    baseUrl: "https://api.openai.com/v1",
    protocol: "openai",
    defaultModel: "gpt-4.1",
    models: ["gpt-4.1", "gpt-4.1-mini", "gpt-4o", "gpt-5", "o3", "o4-mini"],
    requiresApiKey: true,
    keyPlaceholder: "sk-proj-...",
  },
  {
    id: "anthropic",
    name: "Anthropic Claude（原生协议）",
    region: "intl",
    baseUrl: "https://api.anthropic.com/v1",
    protocol: "anthropic",
    defaultModel: "claude-sonnet-4-5",
    models: [
      "claude-sonnet-4-5",
      "claude-opus-4-1",
      "claude-3-7-sonnet-latest",
      "claude-3-5-haiku-latest",
    ],
    requiresApiKey: true,
    keyPlaceholder: "sk-ant-...",
  },
  {
    id: "gemini",
    name: "Google Gemini (OpenAI 兼容)",
    region: "intl",
    baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai",
    protocol: "openai",
    defaultModel: "gemini-2.5-pro",
    models: ["gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash"],
    requiresApiKey: true,
    keyPlaceholder: "AIza...",
  },
  {
    id: "xai",
    name: "xAI (Grok)",
    region: "intl",
    baseUrl: "https://api.x.ai/v1",
    protocol: "openai",
    defaultModel: "grok-3",
    models: ["grok-3", "grok-3-mini", "grok-4"],
    requiresApiKey: true,
    keyPlaceholder: "xai-...",
  },
  {
    id: "openrouter",
    name: "OpenRouter（多模型聚合路由）",
    region: "intl",
    baseUrl: "https://openrouter.ai/api/v1",
    protocol: "openai",
    defaultModel: "anthropic/claude-sonnet-4",
    models: [
      "anthropic/claude-sonnet-4",
      "openai/gpt-4.1",
      "google/gemini-2.5-pro",
      "deepseek/deepseek-chat-v3-0324",
      "deepseek/deepseek-r1",
    ],
    requiresApiKey: true,
    keyPlaceholder: "sk-or-...",
  },

  // ── 本地私有化与自定义网关 ──
  {
    id: "ollama",
    name: "Ollama 本地部署（零外发隐私模式）",
    region: "local",
    baseUrl: "http://127.0.0.1:11434/v1",
    protocol: "openai",
    defaultModel: "qwen2.5:14b",
    models: ["qwen2.5:14b", "qwen3:14b", "deepseek-r1:14b", "llama3.3:70b"],
    requiresApiKey: false,
    keyPlaceholder: "本地 Ollama 无需填写 Key（留空自动填占位符）",
    note: "完全离线运行于本机 GPU/CPU，工程数据零外发。",
  },
  {
    id: "lmstudio",
    name: "LM Studio / vLLM 本地服务",
    region: "local",
    baseUrl: "http://127.0.0.1:1234/v1",
    protocol: "openai",
    defaultModel: "local-model",
    models: ["local-model"],
    requiresApiKey: false,
    keyPlaceholder: "本地服务可留空或填任意占位符",
    note: "支持 LM Studio / vLLM / One-API / LiteLLM 等局域网私有部署。",
  },
  {
    id: "custom",
    name: "自定义 OpenAI 兼容网关 / 企业中台",
    region: "custom",
    baseUrl: "",
    protocol: "openai",
    defaultModel: "",
    models: [],
    requiresApiKey: true,
    keyPlaceholder: "填写企业网关或中转站 API Key",
    note: "支持任意兼容 OpenAI `/v1/chat/completions` 的私有或第三方服务。",
  },
];

export const DEFAULT_PROVIDER_ID = "deepseek";

export function getProviderById(id: string): LlmProviderPreset | undefined {
  return LLM_PROVIDERS.find((p) => p.id === id);
}

/** 规范化各厂商 Base URL（与后端 engine/app/writing/llm_client.py 同构）。 */
export function normalizeProviderEndpoint(rawBaseUrl: string): {
  base: string;
  isAnthropic: boolean;
  host: string;
} {
  let base = (rawBaseUrl || "").trim().replace(/\/+$/, "");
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
        "api.hunyuan.cloud.tencent.com",
        "api.minimax.chat",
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

/** 根据已保存的 Base URL 自动识别所属厂商预设 ID，未命中时归为 custom。 */
export function detectProviderIdFromUrl(rawBaseUrl: string): string {
  const norm = normalizeProviderEndpoint(rawBaseUrl).base.toLowerCase().replace(/\/+$/, "");
  if (!norm) return "custom";
  for (const preset of LLM_PROVIDERS) {
    if (!preset.baseUrl) continue;
    const pNorm = normalizeProviderEndpoint(preset.baseUrl).base.toLowerCase().replace(/\/+$/, "");
    if (norm === pNorm) return preset.id;
    try {
      const u1 = new URL(norm);
      const u2 = new URL(pNorm);
      if (u1.hostname.toLowerCase() === u2.hostname.toLowerCase() && u1.port === u2.port) {
        return preset.id;
      }
    } catch {
      /* ignore */
    }
  }
  return "custom";
}

export function isLocalNoKeyBaseUrl(rawBaseUrl: string): boolean {
  const pid = detectProviderIdFromUrl(rawBaseUrl);
  const preset = getProviderById(pid);
  if (preset && !preset.requiresApiKey) return true;
  try {
    const u = new URL(rawBaseUrl.trim());
    const h = u.hostname.toLowerCase();
    return h === "127.0.0.1" || h === "localhost" || h === "::1";
  } catch {
    return false;
  }
}
