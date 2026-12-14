/**
 * 前端各步骤组件共享 UI 交互辅助函数：
 * - 外部网页安全打开（优先 Tauri shell，回退本地引擎 / window.open）
 * - LLM 配置构建（统一读取设置页密钥与默认端点）
 * - 顶部通知消息 toast 管理
 * - 引用抽屉卡片定位 & 画布内行内引用标签定位脉冲高亮
 */
import { getCurrentInstance, nextTick, onUnmounted, ref } from "vue";
import * as engineApi from "./engineApi";
import { isLocalNoKeyBaseUrl } from "./llmProviders";

export type ActionMessageType = "success" | "error" | "info";

export interface ActionMessage {
  type: ActionMessageType;
  text: string;
}

/** 创建带自动消失定时器且在卸载时自动清理的通知消息状态 */
export function useActionMessage(durationMs = 4000) {
  const actionMessage = ref<ActionMessage | null>(null);
  let timer: ReturnType<typeof setTimeout> | null = null;
  function showMsg(text: string, type: ActionMessageType = "success") {
    actionMessage.value = { type, text };
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      timer = null;
      if (actionMessage.value?.text === text) {
        actionMessage.value = null;
      }
    }, durationMs);
  }
  if (getCurrentInstance()) {
    onUnmounted(() => {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
    });
  }
  return { actionMessage, showMsg };
}

/** 从设置 store 构建标准 LLMConfig（本地 Ollama/LM Studio 允许留空 Key 自动填充占位符） */
export function buildLlmConfigFromSettings(
  settings: { llmKey: string; llmBaseUrl?: string; llmModel?: string },
  missingKeyMsg = "请先在右上角「设置」中配置 LLM API Key",
): engineApi.LLMConfig {
  const baseUrl = (settings.llmBaseUrl || "https://api.deepseek.com").trim();
  const key = (settings.llmKey || "").trim() || (isLocalNoKeyBaseUrl(baseUrl) ? "local-no-key" : "");
  if (!key) {
    throw new Error(missingKeyMsg);
  }
  return {
    api_key: key,
    base_url: baseUrl,
    model: (settings.llmModel || "deepseek-chat").trim(),
  };
}

/** 严格校验外部链接仅允许 http/https 协议，杜绝 file:/javascript:/ms-msdt: 等危险协议 */
export function isSafeHttpUrl(rawUrl: string | undefined): rawUrl is string {
  if (!rawUrl || !rawUrl.trim()) return false;
  try {
    const parsed = new URL(rawUrl.trim());
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

/** 在系统默认浏览器中打开外部链接（优先 Tauri shell，回退本地引擎或 window.open） */
export async function openExternalWebUrl(
  baseUrl: string,
  url: string | undefined,
  onMissing: () => void,
): Promise<void> {
  if (!isSafeHttpUrl(url)) {
    onMissing();
    return;
  }
  const safeUrl = url.trim();
  try {
    const { open } = await import("@tauri-apps/plugin-shell");
    await open(safeUrl);
  } catch {
    try {
      if (baseUrl) {
        await engineApi.openWebUrl(baseUrl, safeUrl);
      } else {
        window.open(safeUrl, "_blank", "noopener,noreferrer");
      }
    } catch {
      window.open(safeUrl, "_blank", "noopener,noreferrer");
    }
  }
}

/** 打开引用抽屉后滚动并脉冲高亮对应参考条目卡片 */
export function focusRefCardInDrawer(refTitle: string): void {
  nextTick(() => {
    const allCards = document.querySelectorAll(".ref-drawer-panel .ref-card-item");
    let targetCard: HTMLElement | null = null;
    for (const card of allCards) {
      const cardTitle = card.getAttribute("data-ref-title");
      if (
        cardTitle === refTitle ||
        (cardTitle && refTitle && (cardTitle.includes(refTitle) || refTitle.includes(cardTitle)))
      ) {
        targetCard = card as HTMLElement;
        break;
      }
    }
    if (targetCard) {
      targetCard.scrollIntoView({ behavior: "smooth", block: "center" });
      targetCard.classList.remove("ref-card-pulse");
      void targetCard.offsetWidth;
      targetCard.classList.add("ref-card-pulse");
      setTimeout(() => {
        targetCard?.classList.remove("ref-card-pulse");
      }, 2000);
    }
  });
}

/** 在正文编辑画布内定位行内引用标签并触发脉冲高亮，返回是否命中 */
export function locateRefTagInCanvas(canvasEl: HTMLElement | null, title: string): boolean {
  if (!canvasEl) return false;
  const tags = canvasEl.querySelectorAll(".inline-ref-tag");
  let targetTag: HTMLElement | null = null;
  for (const tag of tags) {
    const t = tag.getAttribute("data-ref-title");
    if (t === title || (t && title && (t.includes(title) || title.includes(t)))) {
      targetTag = tag as HTMLElement;
      break;
    }
  }
  if (!targetTag) return false;
  targetTag.scrollIntoView({ behavior: "smooth", block: "center" });
  targetTag.classList.remove("inline-ref-pulse");
  void targetTag.offsetWidth;
  targetTag.classList.add("inline-ref-pulse");
  setTimeout(() => {
    targetTag?.classList.remove("inline-ref-pulse");
  }, 2000);
  return true;
}
