/**
 * 本地引擎 API 客户端 — 与本地 Python 引擎进程的 HTTP 通信。
 *
 * 采用 @tauri-apps/plugin-http fetch（Tauri 原生通道，绕开 CORS 与安全限制）。
 * 覆盖项目管理、资料摄取与删除、行业标准离线知识包管理、模板大纲、流式写作、审阅修订、自洽核验、导出与模型连通探测等接口。
 */
import { fetch as pluginFetch } from "@tauri-apps/plugin-http";
import { isTauri } from "./state";

let _engineAuthToken = "";

/** 设置本地引擎会话鉴权令牌（由 Tauri 启动引擎后下发） */
export function setEngineAuthToken(token: string): void {
  _engineAuthToken = (token || "").trim();
}

/** 读取当前本地引擎会话鉴权令牌 */
export function getEngineAuthToken(): string {
  return _engineAuthToken;
}

function withEngineAuthHeaders(extra?: Record<string, string>): Record<string, string> {
  const h: Record<string, string> = {
    "Content-Type": "application/json",
    ...(extra || {}),
  };
  if (_engineAuthToken && !h["X-Engine-Token"] && !h["Authorization"]) {
    h["X-Engine-Token"] = _engineAuthToken;
  }
  return h;
}

function engineFetch(input: string | URL, init?: RequestInit): Promise<Response> {
  if (
    isTauri() ||
    (pluginFetch && typeof (pluginFetch as any).mock !== "undefined")
  ) {
    return pluginFetch(input, init);
  }
  if (typeof window !== "undefined" && window.fetch) {
    return window.fetch(input, init);
  }
  return pluginFetch(input, init);
}

export class EngineApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = "EngineApiError";
    this.status = status;
  }
}

export interface ProjectOut {
  id: number;
  name: string;
  created_at: string;
}

export interface MaterialOut {
  id: number;
  source_id: string;
  filename: string;
  ext: string;
  chunk_count: number;
  size_bytes: number;
  created_at: string;
}

export interface IngestResult {
  source_id: string;
  filename: string;
  ext: string;
  chunk_count: number;
  size_bytes: number;
  status: string;
  error?: string | null;
}

export interface UploadFileItem {
  filename: string;
  content_base64: string;
}

export interface GenericStatus {
  installed: boolean;
  version?: string;
  installed_at?: string;
}

export interface GenericUpdateResult {
  status: string;
  version: string;
}

export interface TemplateItem {
  report_type: string;
  total_words_max?: number;
  notes?: string;
  writing_order?: number[];
  writing_order_reason?: string;
}

export interface LLMConfig {
  api_key: string;
  base_url: string;
  model: string;
}

export interface OutlineRequest {
  project?: string;
  report_type: string;
  llm_config: LLMConfig;
}

export interface ChapterInfo {
  seq: number;
  title: string;
}

export interface OutlineResult {
  outline_md: string;
  chapters: ChapterInfo[];
  writing_order?: number[];
  writing_order_reason?: string;
}

function joinUrl(baseUrl: string, path: string): string {
  return `${baseUrl.replace(/\/$/, "")}${path}`;
}

function extractApiErrorDetail(payload: any, fallback: string): string {
  if (!payload || typeof payload !== "object") return fallback;
  const raw = payload.detail ?? payload.message;
  if (typeof raw === "string" && raw.trim()) return raw;
  if (Array.isArray(raw) && raw.length > 0) {
    const parts = raw
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object") {
          const loc = Array.isArray(item.loc) ? item.loc.join(".") : "";
          const msg = item.msg || item.message || JSON.stringify(item);
          return loc ? `${loc}: ${msg}` : String(msg);
        }
        return String(item);
      })
      .filter(Boolean);
    if (parts.length > 0) return parts.join("; ");
  }
  return fallback;
}

async function request<T>(
  baseUrl: string,
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const headers = withEngineAuthHeaders(options.headers as Record<string, string> | undefined);

  let resp: Response;
  try {
    resp = await engineFetch(joinUrl(baseUrl, path), { ...options, headers });
  } catch (e) {
    throw new EngineApiError(0, `引擎通信失败：${(e as Error).message}`);
  }

  if (resp.status === 204) {
    return undefined as unknown as T;
  }

  if (!resp.ok) {
    let msg = `引擎错误 ${resp.status}`;
    try {
      const j = await resp.json();
      msg = extractApiErrorDetail(j, msg);
    } catch {
      /* 非 JSON 响应 */
    }
    throw new EngineApiError(resp.status, msg);
  }

  return resp.json();
}

/** 列出所有项目 */
export async function listProjects(baseUrl: string): Promise<ProjectOut[]> {
  return request<ProjectOut[]>(baseUrl, "/projects", { method: "GET" });
}

/** 创建新项目 */
export async function createProject(baseUrl: string, name: string): Promise<ProjectOut> {
  return request<ProjectOut>(baseUrl, "/projects", {
    method: "POST",
    body: JSON.stringify({ name }),
  });
}

/** 删除项目 */
export async function deleteProject(baseUrl: string, name: string): Promise<void> {
  return request<void>(baseUrl, `/projects/${encodeURIComponent(name)}`, {
    method: "DELETE",
  });
}

/** 列出项目下的所有资料 */
export async function listMaterials(baseUrl: string, projectName: string): Promise<MaterialOut[]> {
  return request<MaterialOut[]>(baseUrl, `/projects/${encodeURIComponent(projectName)}/materials`, {
    method: "GET",
  });
}

/** 摄取资料（本地文件绝对路径列表） */
export async function ingestMaterials(
  baseUrl: string,
  projectName: string,
  filePaths: string[],
): Promise<IngestResult[]> {
  return request<IngestResult[]>(baseUrl, `/projects/${encodeURIComponent(projectName)}/materials/ingest`, {
    method: "POST",
    body: JSON.stringify({ file_paths: filePaths }),
  });
}

/** 通过 Base64 文件流将工程底稿导入本地项目目录 */
export async function uploadMaterials(
  baseUrl: string,
  projectName: string,
  files: UploadFileItem[],
): Promise<IngestResult[]> {
  return request<IngestResult[]>(
    baseUrl,
    `/projects/${encodeURIComponent(projectName)}/materials/upload`,
    {
      method: "POST",
      body: JSON.stringify({ files }),
    },
  );
}

/** 扫描项目本地 files 目录并摄取资料 */
export async function scanMaterials(
  baseUrl: string,
  projectName: string,
): Promise<IngestResult[]> {
  return request<IngestResult[]>(
    baseUrl,
    `/projects/${encodeURIComponent(projectName)}/materials/scan`,
    {
      method: "POST",
    },
  );
}

/** 删除资料 */
export async function deleteMaterial(
  baseUrl: string,
  projectName: string,
  sourceId: string,
): Promise<void> {
  return request<void>(
    baseUrl,
    `/projects/${encodeURIComponent(projectName)}/materials/${encodeURIComponent(sourceId)}`,
    {
      method: "DELETE",
    },
  );
}

/** 获取通用知识包状态 */
export async function getGenericStatus(baseUrl: string): Promise<GenericStatus> {
  return request<GenericStatus>(baseUrl, "/generic/status", { method: "GET" });
}

/** 从本机磁盘离线安装行业标准通用知识包（SHA-256 完整性校验） */
export async function installGenericKnowledge(
  baseUrl: string,
  packPath: string,
  version: string,
  expectedSha256?: string,
): Promise<GenericUpdateResult> {
  return request<GenericUpdateResult>(baseUrl, "/generic/install", {
    method: "POST",
    body: JSON.stringify({
      pack_path: packPath,
      version,
      expected_sha256: expectedSha256 ?? null,
    }),
  });
}

/** 获取 15 类标准报告模板列表 */
export async function getTemplates(baseUrl: string): Promise<TemplateItem[]> {
  return request<TemplateItem[]>(baseUrl, "/writing/templates", {
    method: "GET",
  });
}

/** 生成结构化大纲 */
export async function generateOutline(
  baseUrl: string,
  req: OutlineRequest,
): Promise<OutlineResult> {
  return request<OutlineResult>(baseUrl, "/writing/outline", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

/** 在系统资源管理器中打开项目 files 目录 */
export async function openProjectDir(
  baseUrl: string,
  projectName: string,
): Promise<{ path: string }> {
  return request<{ path: string }>(
    baseUrl,
    `/projects/${encodeURIComponent(projectName)}/open-folder`,
    {
      method: "POST",
    },
  );
}

export interface ChaptersData {
  chapters: Record<string, string>;
  updated_at?: string;
}

export interface ChapterStreamRequest {
  project?: string;
  report_type: string;
  outline_md: string;
  chapter_seq: number;
  stream?: boolean;
  llm_config: LLMConfig;
  topic?: string;
  predecessor_chapters?: Record<string, string>;
  writing_hint?: string;
  include_web?: boolean;
}

/** 获取项目持久化大纲数据 */
export async function getProjectOutline(
  baseUrl: string,
  projectName: string,
): Promise<OutlineResult & { report_type?: string; updated_at?: string }> {
  return request<OutlineResult & { report_type?: string; updated_at?: string }>(
    baseUrl,
    `/projects/${encodeURIComponent(projectName)}/outline`,
    {
      method: "GET",
    },
  );
}

/** 保存项目大纲数据 */
export async function saveProjectOutline(
  baseUrl: string,
  projectName: string,
  data: {
    report_type: string;
    outline_md: string;
    chapters?: ChapterInfo[];
    writing_order?: number[];
    writing_order_reason?: string;
    updated_at?: string;
  },
): Promise<OutlineResult & { report_type?: string; updated_at?: string }> {
  return request<OutlineResult & { report_type?: string; updated_at?: string }>(
    baseUrl,
    `/projects/${encodeURIComponent(projectName)}/outline`,
    {
      method: "POST",
      body: JSON.stringify(data),
    },
  );
}

/** 获取项目所有章节内容 */
export async function getProjectChapters(
  baseUrl: string,
  projectName: string,
): Promise<ChaptersData> {
  return request<ChaptersData>(
    baseUrl,
    `/projects/${encodeURIComponent(projectName)}/chapters`,
    {
      method: "GET",
    },
  );
}

/** 保存项目单章内容 */
export async function saveProjectChapter(
  baseUrl: string,
  projectName: string,
  seq: number,
  text: string,
): Promise<ChaptersData> {
  return request<ChaptersData>(
    baseUrl,
    `/projects/${encodeURIComponent(projectName)}/chapters/${seq}`,
    {
      method: "POST",
      body: JSON.stringify({ text }),
    },
  );
}

/** 删除项目单章内容 */
export async function deleteProjectChapter(
  baseUrl: string,
  projectName: string,
  seq: number,
): Promise<{ ok: boolean; seq: number }> {
  return request<{ ok: boolean; seq: number }>(
    baseUrl,
    `/projects/${encodeURIComponent(projectName)}/chapters/${seq}`,
    {
      method: "DELETE",
    },
  );
}

export interface WritingProgressEvent {
  type: "stage" | "thought" | "chunk";
  stage?: string;
  message?: string;
  chunk?: string;
}

interface SseStreamHandlers {
  signal?: AbortSignal;
  headers?: Record<string, string>;
  errorPrefix?: string;
  wrapStreamErrorAsApiError?: boolean;
  defaultStreamErrorMsg?: string;
  allowRawMultilineContinuation?: boolean;
  ignorePlainTextFallback?: boolean;
  onStage?: (stage: string, message: string) => void;
  onThought?: (thought: string) => void;
  onChunk?: (chunk: string) => void;
  onDoneObject?: (parsed: Record<string, any>) => void;
  onDoneSignal?: () => void;
  onDirectJsonFallback?: (obj: Record<string, any>, rawText?: string) => void;
  onPlainFallbackText?: (fullText: string) => void;
}

/**
 * 统一底层 SSE 流式请求与多模态降级解析器：
 * 兼容 ReadableStream (getReader)、文本块回退 (resp.text) 与直接 JSON 回退 (resp.json)。
 */
async function consumeSseEndpoint(
  baseUrl: string,
  path: string,
  body: unknown,
  handlers: SseStreamHandlers,
): Promise<void> {
  const resp = await engineFetch(joinUrl(baseUrl, path), {
    method: "POST",
    headers: withEngineAuthHeaders(handlers.headers),
    body: JSON.stringify(body),
    signal: handlers.signal,
  });

  if (!resp.ok) {
    let detail = handlers.errorPrefix ? `HTTP ${resp.status}` : `引擎错误 ${resp.status}`;
    try {
      const j = await resp.json();
      detail = extractApiErrorDetail(j, detail);
    } catch {
      /* ignore non-JSON error body */
    }
    const fullMsg = handlers.errorPrefix ? `${handlers.errorPrefix}: ${detail}` : detail;
    throw new EngineApiError(resp.status, fullMsg);
  }

  const dispatchPayload = (content: string): boolean => {
    if (content === "[DONE]") {
      handlers.onDoneSignal?.();
      return true;
    }
    if (content.startsWith("{")) {
      try {
        const parsed = JSON.parse(content);
        if (parsed && typeof parsed === "object") {
          if (parsed.error) {
            if (handlers.wrapStreamErrorAsApiError) {
              throw new EngineApiError(
                parsed.status || 500,
                parsed.error || handlers.defaultStreamErrorMsg || "流式服务异常",
              );
            }
            throw new Error(parsed.error);
          }
          if (parsed.type === "stage") {
            handlers.onStage?.(parsed.stage, parsed.message);
            return false;
          }
          if (parsed.type === "thought") {
            handlers.onThought?.(parsed.thought || parsed.chunk || "");
            return false;
          }
          if (parsed.type === "chunk") {
            handlers.onChunk?.(parsed.chunk || "");
            return false;
          }
          if (parsed.type === "done") {
            handlers.onDoneObject?.(parsed);
            return true;
          }
        }
      } catch (err) {
        if (
          err instanceof Error &&
          !(err instanceof SyntaxError) &&
          err.message !== "Unexpected token"
        ) {
          throw err;
        }
      }
    }
    if (!handlers.ignorePlainTextFallback) {
      handlers.onChunk?.(content);
    }
    return false;
  };

  if (resp.body && typeof (resp.body as any).getReader === "function") {
    const reader = (resp.body as any).getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");

        let eventEndIndex: number;
        while ((eventEndIndex = buffer.indexOf("\n\n")) !== -1) {
          const rawEvent = buffer.slice(0, eventEndIndex);
          buffer = buffer.slice(eventEndIndex + 2);
          if (!rawEvent.trim()) continue;

          for (const line of rawEvent.split("\n")) {
            if (line.startsWith("data:")) {
              const content = line.slice(5).replace(/^\s/, "");
              if (dispatchPayload(content)) return;
            } else if (
              handlers.allowRawMultilineContinuation &&
              !line.startsWith(":") &&
              line.length > 0
            ) {
              handlers.onChunk?.("\n" + line);
            }
          }
        }
      }

      if (buffer.trim()) {
        for (const line of buffer.trim().split("\n")) {
          if (line.startsWith("data:")) {
            const content = line.slice(5).replace(/^\s/, "");
            if (dispatchPayload(content)) return;
          }
        }
      }
    } finally {
      try {
        await reader.cancel();
      } catch {
        /* ignore */
      }
      try {
        reader.releaseLock();
      } catch {
        /* ignore */
      }
    }
  } else if (typeof resp.text === "function") {
    const fullText = (await resp.text()).replace(/\r\n/g, "\n");
    let hasSseData = false;
    for (const block of fullText.split("\n\n")) {
      const trimmed = block.trim();
      if (trimmed.startsWith("data:")) {
        hasSseData = true;
        const content = trimmed.slice(5).replace(/^\s/, "");
        if (dispatchPayload(content)) return;
      }
    }
    if (!hasSseData && fullText.trim()) {
      if (fullText.trim().startsWith("{")) {
        try {
          const directObj = JSON.parse(fullText);
          if (directObj && typeof directObj === "object") {
            handlers.onDirectJsonFallback?.(directObj, fullText);
          }
        } catch {
          /* ignore */
        }
      }
      handlers.onPlainFallbackText?.(fullText);
    }
  } else if (typeof resp.json === "function") {
    try {
      const directObj = await resp.json();
      if (directObj && typeof directObj === "object") {
        handlers.onDirectJsonFallback?.(directObj);
      }
    } catch {
      /* ignore */
    }
  }
}

/** 流式写作单章（SSE 透传，支持中止取消与阶段/思考/正文事件回调） */
export function streamChapterWriting(
  baseUrl: string,
  req: ChapterStreamRequest,
  onChunk: (chunk: string) => void,
  onDone: (finalText?: string) => void,
  onError: (err: Error) => void,
  onProgress?: (event: WritingProgressEvent) => void,
): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  let doneCalled = false;
  let sawTerminal = false;
  const notifyDone = (finalText?: string) => {
    sawTerminal = true;
    if (!doneCalled) {
      doneCalled = true;
      onDone(finalText);
    }
  };

  (async () => {
    try {
      await consumeSseEndpoint(
        baseUrl,
        "/writing/chapter",
        { ...req, stream: true },
        {
          signal,
          allowRawMultilineContinuation: true,
          onStage: (stage, message) => onProgress?.({ type: "stage", stage, message }),
          onThought: (chunk) => onProgress?.({ type: "thought", chunk }),
          onChunk: (chunk) => {
            onProgress?.({ type: "chunk", chunk });
            onChunk(chunk);
          },
          onDoneSignal: () => notifyDone(),
          onDoneObject: (parsed) => {
            const cleanedText =
              typeof parsed.text === "string" && parsed.text.length > 0 ? parsed.text : undefined;
            notifyDone(cleanedText);
          },
        },
      );
      if (!sawTerminal) {
        throw new EngineApiError(502, "写作流意外中断（未收到完成信号），已保护既有正文不被残缺内容覆盖");
      }
    } catch (err) {
      if (!signal.aborted) {
        onError(err as Error);
      }
    }
  })();

  return () => {
    controller.abort();
  };
}

export interface ReviewIssue {
  id?: string;
  severity: "error" | "warning" | "suggestion" | string;
  category?: string;
  message?: string;
  dimension?: string;
  description?: string;
  location?: string;
  quote?: string;
  snippet?: string;
  suggestion?: string;
  chapterSeq?: number;
  chapterTitle?: string;
}

export interface NumericalCheckItem {
  parameter?: string;
  extracted_value?: string;
  indicator_name?: string;
  mentioned_value?: string;
  reference_value?: string;
  is_consistent?: boolean;
  status?: "normal" | "abnormal" | "pending" | string;
  note?: string;
  notes?: string;
  chapterSeq?: number;
  chapterTitle?: string;
}

export interface ExpertReviewResult {
  status: "通过" | "需补充" | "风险警告" | string;
  score?: number;
  summary?: string;
  issues?: ReviewIssue[];
  initial_issues_count?: number;
  numerical_checks?: NumericalCheckItem[];
  data_gap_checklist?: string[];
  suggestions?: string;
  raw?: string;
  parse_error?: string | null;
  updated_at?: string;
}

export interface ReviewsData {
  reviews: Record<string, ExpertReviewResult>;
  updated_at?: string;
}

export interface ReviewChapterRequest {
  chapter_text: string;
  report_type?: string;
  chapter_title?: string;
  mode?: "fast" | "all" | "compliance" | "numeric" | "technical";
  llm_config: LLMConfig;
}

export interface ReviewProgressEvent {
  type: "stage" | "thought" | "chunk" | "done";
  stage?: string;
  message?: string;
  chunk?: string;
  review?: ExpertReviewResult;
}

export interface ReviseChapterRequest {
  chapter_text: string;
  instruction: string;
  llm_config: LLMConfig;
  chapter_title?: string;
  report_type?: string;
  chapter_budget?: number;
}

export interface ReviseParagraphRequest {
  paragraph_text: string;
  instruction: string;
  llm_config: LLMConfig;
  chapter_title?: string;
  report_type?: string;
}

export type ReviseStreamProgress =
  | { type: "stage"; stage: string; message: string }
  | { type: "thought"; thought: string; chunk?: string }
  | { type: "chunk"; chunk: string }
  | { type: "done"; revised_text: string };

/** 流式全维专家审阅章节（SSE 透传，支持取消信号与阶段/思考/诊断事件回调；未收到结构化结果时失败闭环） */
export async function streamChapterReview(
  baseUrl: string,
  req: ReviewChapterRequest,
  onProgress?: (event: ReviewProgressEvent) => void,
  signal?: AbortSignal,
): Promise<{ raw: string; review: ExpertReviewResult }> {
  let finalReview: ExpertReviewResult | null = null;
  let rawBuffer = "";

  await consumeSseEndpoint(baseUrl, "/writing/review_stream", req, {
    signal,
    onStage: (stage, message) => onProgress?.({ type: "stage", stage, message }),
    onThought: (chunk) => onProgress?.({ type: "thought", chunk }),
    onChunk: (chunk) => {
      rawBuffer += chunk;
      onProgress?.({ type: "chunk", chunk });
    },
    onDoneObject: (parsed) => {
      finalReview = parsed.review as ExpertReviewResult;
      if (parsed.raw) rawBuffer = parsed.raw;
      onProgress?.({ type: "done", review: finalReview });
    },
    onDirectJsonFallback: (directObj, rawText) => {
      if (directObj.review) {
        finalReview = directObj.review;
        rawBuffer = directObj.raw || JSON.stringify(directObj.review);
      } else if (directObj.status) {
        finalReview = directObj as ExpertReviewResult;
        rawBuffer = rawText || JSON.stringify(directObj);
      }
    },
  });

  if (!finalReview) {
    throw new EngineApiError(
      502,
      rawBuffer ? "专家审阅流中断，未能解析出结构化诊断结论" : "专家审阅未返回有效结果，请重试",
    );
  }

  return { raw: rawBuffer, review: finalReview };
}

/** 针对章节执行流式 AI 定向修改与润色（支持取消信号；拒绝空修订或异常断流覆盖正文） */
export async function reviseChapterStream(
  baseUrl: string,
  req: ReviseChapterRequest,
  onProgress?: (progress: ReviseStreamProgress) => void,
  signal?: AbortSignal,
): Promise<{ revised_text: string }> {
  let finalRevisedText = "";
  let rawBuffer = "";
  let sawTerminal = false;

  await consumeSseEndpoint(baseUrl, "/writing/revise_stream", req, {
    signal,
    headers: { Accept: "text/event-stream" },
    errorPrefix: "AI智能修订失败",
    wrapStreamErrorAsApiError: true,
    defaultStreamErrorMsg: "智能修订服务异常",
    onStage: (stage, message) => onProgress?.({ type: "stage", stage, message }),
    onThought: (th) => onProgress?.({ type: "thought", thought: th, chunk: th }),
    onChunk: (chunk) => {
      rawBuffer += chunk;
      onProgress?.({ type: "chunk", chunk });
    },
    onDoneSignal: () => {
      sawTerminal = true;
    },
    onDoneObject: (parsed) => {
      sawTerminal = true;
      finalRevisedText = parsed.revised_text || rawBuffer;
      onProgress?.({ type: "done", revised_text: finalRevisedText });
    },
    onDirectJsonFallback: (directObj) => {
      if (directObj.revised_text) {
        sawTerminal = true;
        finalRevisedText = directObj.revised_text;
      }
    },
    onPlainFallbackText: (fullText) => {
      if (!finalRevisedText && fullText.trim()) {
        sawTerminal = true;
        finalRevisedText = rawBuffer || fullText;
      }
    },
  });

  const revised = (finalRevisedText || rawBuffer).trim();
  if (!sawTerminal || !revised) {
    throw new EngineApiError(502, "AI 修订流意外中断或返回空内容，已保留原章节正文");
  }
  return { revised_text: revised };
}

/** 针对局部段落执行外科手术式精准修订（毫秒级响应，零副作用） */
export async function reviseParagraph(
  baseUrl: string,
  req: ReviseParagraphRequest,
): Promise<{ revised_paragraph: string }> {
  return request<{ revised_paragraph: string }>(baseUrl, "/writing/revise-paragraph", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

/** 流式单段落精准重构（支持取消信号；拒绝空段落返回） */
export async function streamParagraphRevision(
  baseUrl: string,
  req: ReviseParagraphRequest,
  onProgress?: (event: ReviseStreamProgress) => void,
  signal?: AbortSignal,
): Promise<{ revised_paragraph: string }> {
  let finalRevisedParagraph = "";
  let rawBuffer = "";
  let sawTerminal = false;

  await consumeSseEndpoint(baseUrl, "/writing/revise_paragraph_stream", req, {
    signal,
    wrapStreamErrorAsApiError: true,
    defaultStreamErrorMsg: "段落精准修订服务异常",
    ignorePlainTextFallback: true,
    onStage: (stage, message) => onProgress?.({ type: "stage", stage, message }),
    onThought: (th) => onProgress?.({ type: "thought", thought: th, chunk: th }),
    onChunk: (chunk) => {
      rawBuffer += chunk;
      onProgress?.({ type: "chunk", chunk });
    },
    onDoneSignal: () => {
      sawTerminal = true;
    },
    onDoneObject: (parsed) => {
      sawTerminal = true;
      finalRevisedParagraph = parsed.revised_paragraph || rawBuffer;
      onProgress?.({ type: "done", revised_text: finalRevisedParagraph });
    },
    onDirectJsonFallback: (directObj) => {
      if (directObj.revised_paragraph) {
        sawTerminal = true;
        finalRevisedParagraph = directObj.revised_paragraph;
      }
    },
  });

  const revised = (finalRevisedParagraph || rawBuffer).trim();
  if (!sawTerminal || !revised) {
    throw new EngineApiError(502, "段落修订流意外中断或返回空内容");
  }
  return { revised_paragraph: revised };
}

/** 获取项目持久化专家审阅诊断数据 */
export async function getProjectReviews(
  baseUrl: string,
  projectName: string,
): Promise<ReviewsData> {
  return request<ReviewsData>(
    baseUrl,
    `/projects/${encodeURIComponent(projectName)}/reviews`,
    {
      method: "GET",
    },
  );
}

/** 保存项目单章专家审阅诊断结果 */
export async function saveProjectReview(
  baseUrl: string,
  projectName: string,
  seq: number,
  review: ExpertReviewResult,
): Promise<ReviewsData> {
  return request<ReviewsData>(
    baseUrl,
    `/projects/${encodeURIComponent(projectName)}/reviews/${seq}`,
    {
      method: "POST",
      body: JSON.stringify({ review }),
    },
  );
}

/** 删除项目单章专家审阅诊断结果 */
export async function deleteProjectReview(
  baseUrl: string,
  projectName: string,
  seq: number,
): Promise<{ ok: boolean; seq: number }> {
  return request<{ ok: boolean; seq: number }>(
    baseUrl,
    `/projects/${encodeURIComponent(projectName)}/reviews/${seq}`,
    {
      method: "DELETE",
    },
  );
}

export interface FullReviewData {
  summary: string;
  compliance_rate: number;
  health_status: "达标" | "待完善" | "存在重大缺陷" | string;
  issues: ReviewIssue[];
  numerical_checks: NumericalCheckItem[];
  data_gap_checklist: (string | { chapterSeq?: number; chapterTitle?: string; gap: string })[];
  chapter_evaluations: Record<string, {
    status: string;
    summary: string;
    issues_count: number;
    score?: number;
  }>;
  general_suggestions: string[];
  updated_at?: string;
}

/** 获取项目全书一体化专家审阅诊断总档案 */
export async function getProjectFullReview(
  baseUrl: string,
  projectName: string,
): Promise<FullReviewData> {
  return request<FullReviewData>(
    baseUrl,
    `/projects/${encodeURIComponent(projectName)}/full_review`,
    {
      method: "GET",
    },
  );
}

/** 保存项目全书一体化专家审阅诊断总档案 */
export async function saveProjectFullReview(
  baseUrl: string,
  projectName: string,
  data: FullReviewData,
): Promise<FullReviewData> {
  return request<FullReviewData>(
    baseUrl,
    `/projects/${encodeURIComponent(projectName)}/full_review`,
    {
      method: "POST",
      body: JSON.stringify(data),
    },
  );
}

/** 删除项目全书审阅总档案 */
export async function deleteProjectFullReview(
  baseUrl: string,
  projectName: string,
): Promise<{ ok: boolean }> {
  return request<{ ok: boolean }>(
    baseUrl,
    `/projects/${encodeURIComponent(projectName)}/full_review`,
    {
      method: "DELETE",
    },
  );
}

export interface ConsistencyItem {
  id: string;
  type: "indicator" | "citation" | "logic" | string;
  status: "pass" | "conflict" | "warning" | "info" | string;
  severity: "critical" | "high" | "medium" | "low" | string;
  title: string;
  description: string;
  affected_chapters: number[];
  suggestion: string;
  details?: Record<string, any> | null;
}

export interface ContextVerifyResponse {
  is_consistent: boolean;
  score: number;
  summary: string;
  conflicts_count: number;
  warnings_count: number;
  passed_count: number;
  items: ConsistencyItem[];
}

export interface VerifyContextRequest {
  project?: string;
  report_type?: string;
  chapters: Record<string | number, string>;
}

/** 导出前报告修改上下文与自洽性核验 */
export async function verifyContext(
  baseUrl: string,
  req: VerifyContextRequest,
): Promise<ContextVerifyResponse> {
  return request<ContextVerifyResponse>(baseUrl, "/export/verify-context", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export interface ExportDocxRequest {
  project: string;
  title: string;
  subtitle?: string;
  report_type?: string;
  chapters: Record<string | number, string>;
  include_refs?: boolean;
  author_org?: string;
  qualification?: string;
  date_str?: string;
  include_cover?: boolean;
  include_toc?: boolean;
}

/** 导出全书 Word .docx 成果文件（包含顺序编号与末尾参考文献章） */
export async function exportDocx(
  baseUrl: string,
  req: ExportDocxRequest,
): Promise<{ path: string; size_bytes: number; filename?: string }> {
  return request<{ path: string; size_bytes: number; filename?: string }>(
    baseUrl,
    "/export/docx",
    {
      method: "POST",
      body: JSON.stringify(req),
    },
  );
}

export interface ExportMdRequest {
  project: string;
  title: string;
  chapters: Record<string | number, string>;
  include_refs?: boolean;
}

/** 导出全书 Markdown .md 成果文件（包含顺序编号与末尾参考文献章） */
export async function exportMd(
  baseUrl: string,
  req: ExportMdRequest,
): Promise<{ path: string; size_bytes: number; content: string; filename?: string }> {
  return request<{ path: string; size_bytes: number; content: string; filename?: string }>(
    baseUrl,
    "/export/md",
    {
      method: "POST",
      body: JSON.stringify(req),
    },
  );
}

/** 获取本地已导出报告成果文件的流式下载链接 */
export function getExportDownloadUrl(baseUrl: string, filenameOrPath: string): string {
  const cleanBase = baseUrl.replace(/\/+$/, "");
  const cleanFname = filenameOrPath.replace(/^.*[\\\/]/, "");
  const base = `${cleanBase}/export/download/${encodeURIComponent(cleanFname)}`;
  return _engineAuthToken ? `${base}?token=${encodeURIComponent(_engineAuthToken)}` : base;
}

/** 在系统资源管理器中打开导出文件夹（或高亮选中导出的成果文件） */
export async function openExportFolder(
  baseUrl: string,
  filePath?: string,
  projectName?: string,
): Promise<{ path: string }> {
  return request<{ path: string }>(
    baseUrl,
    "/export/open-folder",
    {
      method: "POST",
      body: JSON.stringify({ path: filePath || "", project: projectName || "" }),
    },
  );
}

/** 在系统默认浏览器中打开外部 URL */
export async function openWebUrl(
  baseUrl: string,
  url: string,
): Promise<{ ok: boolean }> {
  return request<{ ok: boolean }>(
    baseUrl,
    "/writing/open-url",
    {
      method: "POST",
      body: JSON.stringify({ url }),
    },
  );
}

export interface LLMTestResult {
  ok: boolean;
  model: string;
  provider: string;
  base_url?: string;
  latency_ms: number;
  reply_preview?: string;
}

/** 发起极轻量级真实对话与账户可用额度连通探针（提前暴露 402 余额不足 / 401 密钥无效 / 404 模型不存在） */
export async function testLlmConnection(
  baseUrl: string,
  llmConfig: LLMConfig,
): Promise<LLMTestResult> {
  return request<LLMTestResult>(
    baseUrl,
    "/writing/test-llm",
    {
      method: "POST",
      body: JSON.stringify({ llm_config: llmConfig }),
    },
  );
}

