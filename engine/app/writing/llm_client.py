"""
LLM 客户端 — httpx 直连 OpenAI 兼容 chat/completions 及 Anthropic 原生 /v1/messages。

- Key 只从请求 llm_config 取，不落盘、日志脱敏
- 自动补全常见国内外云厂商缺失的 /v1（OpenAI、SiliconFlow、Moonshot、OpenRouter、DashScope、Gemini 等），
  同时保持 DeepSeek 与自定义测试桩 URL 原样不变
- 按厂商协议层自适应（OpenAI、Google Gemini、Anthropic Claude）自动过滤不兼容的采样惩罚参数，防止 400 报错
- 原生兼容 Anthropic Claude 官方接口（https://api.anthropic.com -> /v1/messages + x-api-key）
- 非流式 chat()、回调流式 chat_stream() 与生成器流式 chat_stream_iter()（SSE 透传）
- 1+3 指数退避重试（上游 5xx/瞬时 429/超时/连接错误）；4xx 及配额耗尽型 429 不重试
- 上游 5xx/瞬时 429/连接错误 → 502；超时 → 504；其余 4xx 透传原状态码
- HTTP 传输层可注入（测试用 MockTransport，不联网）
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import threading
import time
from typing import Iterator
from urllib.parse import urlparse, urlunparse

import httpx

_logger = logging.getLogger(__name__)

MAX_RETRIES = 4  # 1 initial + 3 retries
RETRY_DELAYS = [2, 4, 8]  # 秒；测试可 monkeypatch 为 0
RETRY_DEADLINE_SECONDS = 90.0
ANTHROPIC_DEFAULT_MAX_TOKENS = 8192
ANTHROPIC_VERSION = "2023-06-01"

_BLOCKED_METADATA_HOSTS = frozenset({
    "169.254.169.254",
    "169.254.170.2",
    "100.100.100.200",
    "fd00:ec2::254",
    "metadata.google.internal",
    "metadata.goog",
    "metadata.azure.internal",
})

# ── 可注入 HTTP 传输层（测试用 MockTransport 替换）与默认连接池 ──
_transport: httpx.BaseTransport | None = None
_POOLED_CLIENT_LOCK = threading.Lock()
_POOLED_CLIENT: httpx.Client | None = None


def _get_shared_http_client() -> httpx.Client:
    """复用默认 httpx 连接池（仅在非测试注入态启用）；测试注入 _transport 时使用独立短生命周期客户端。"""
    global _POOLED_CLIENT
    with _POOLED_CLIENT_LOCK:
        if _POOLED_CLIENT is None or _POOLED_CLIENT.is_closed:
            _POOLED_CLIENT = httpx.Client(
                timeout=120.0,
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            )
        return _POOLED_CLIENT


def set_transport(transport: httpx.BaseTransport | None) -> None:
    global _transport
    _transport = transport


def _validate_llm_base_url(cleaned: str) -> None:
    """校验 LLM Base URL 协议与主机边界（放行本地 Ollama/LM Studio，拦截云元数据 SSRF 与非 HTTP 协议）。"""
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise LLMError(422, "llm_config.base_url 必须为合法的 http:// 或 https:// 地址")
    host = parsed.hostname.lower().rstrip(".")
    if host in _BLOCKED_METADATA_HOSTS:
        raise LLMError(400, f"禁止将 LLM Base URL 指向云元数据地址：{host}")
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
        if ip.is_link_local:
            raise LLMError(400, f"禁止将 LLM Base URL 指向链路本地元数据地址：{host}")
    except ValueError:
        pass


def _redact_url_credentials(url: str) -> str:
    """清除 URL 中可能夹带的用户口令与查询串，防止 ping 返回泄露凭据。"""
    try:
        p = urlparse(url)
        host = p.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = f"{host}:{p.port}" if p.port else host
        return urlunparse((p.scheme, netloc, p.path, "", "", ""))
    except Exception:
        return url


class LLMError(Exception):
    """LLM 调用失败（已映射为 HTTP 状态码）。"""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def mask_key(key: str) -> str:
    """脱敏 API Key：保留前 2 与后 4 字符。"""
    if not key:
        return "(empty)"
    if len(key) <= 6:
        return key[:2] + "***"
    return f"{key[:2]}***{key[-4:]}"


def normalize_llm_base_url(raw_url: str) -> tuple[str, str]:
    """规范化国内外主流大模型 Base URL 并识别协议类型（'openai' | 'anthropic'）。

    仅对已知要求特定路径前缀的官方云域名做无损补全；
    DeepSeek 官方域名与任意本地/测试桩地址保持原样不改动。
    """
    cleaned = (raw_url or "").strip().rstrip("/")
    if not cleaned:
        return cleaned, "openai"

    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").rstrip("/")

    if host == "api.anthropic.com":
        if not path:
            cleaned = f"{cleaned}/v1"
        return cleaned, "anthropic"

    if host == "generativelanguage.googleapis.com":
        if not path:
            cleaned = f"{cleaned}/v1beta/openai"
        elif path == "/v1beta":
            cleaned = f"{cleaned}/openai"
        return cleaned, "openai"

    if host == "openrouter.ai":
        if not path:
            cleaned = f"{cleaned}/api/v1"
        elif path == "/api":
            cleaned = f"{cleaned}/v1"
        return cleaned, "openai"

    if host == "dashscope.aliyuncs.com":
        if not path:
            cleaned = f"{cleaned}/compatible-mode/v1"
        return cleaned, "openai"

    v1_hosts = {
        "api.openai.com",
        "api.siliconflow.cn",
        "api.siliconflow.com",
        "api.moonshot.cn",
        "api.moonshot.ai",
        "api.x.ai",
    }
    if host in v1_hosts and not path:
        cleaned = f"{cleaned}/v1"

    return cleaned, "openai"


def _is_openai_strict_model(model: str, base_url: str) -> bool:
    """仅按模型标识判断使用 max_completion_tokens 且禁传统采样参数的 OpenAI 推理/新代模型（不按主机误杀 gpt-4o）。"""
    m = (model or "").strip().lower().split("/")[-1]
    return m.startswith(("gpt-5", "gpt-6", "o1", "o3", "o4"))


def _is_penalty_unsupported_model(model: str, base_url: str) -> bool:
    """判断上游厂商协议是否不支持 frequency_penalty / presence_penalty。"""
    m = (model or "").strip().lower().split("/")[-1]
    host = (urlparse(base_url).hostname or "").lower()
    if _is_openai_strict_model(m, base_url):
        return True
    if host == "generativelanguage.googleapis.com" or m.startswith("gemini-"):
        return True
    if "reasoner" in m or "deepseek-r1" in m or m.startswith(("claude-", "qwq-")):
        return True
    return False


def _is_stream_options_unsupported(model: str, base_url: str) -> bool:
    """判断上游流式接口是否不兼容 stream_options: {include_usage: true}。"""
    m = (model or "").strip().lower().split("/")[-1]
    host = (urlparse(base_url).hostname or "").lower()
    return host == "generativelanguage.googleapis.com" or m.startswith("gemini-")


def _is_retryable_status(status: int) -> bool:
    return status >= 500 or status == 429


_SECRET_TOKEN_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_\-]{6,}|AIza[A-Za-z0-9_\-]{8,})\b")

_QUOTA_EXHAUSTED_MARKERS = (
    "insufficient balance",
    "insufficient_balance",
    "insufficient_quota",
    "insufficient quota",
    "insufficient credits",
    "arrearage",
    "account is in overdue",
    "billing_hard_limit",
    "exceeded your current quota",
    "余额不足",
    "可用余额",
    "欠费",
    "额度不足",
)


def _sanitize_upstream_message(raw_msg: str, api_key: str = "") -> str:
    """清洗上游厂商返回的错误详情：脱敏 API Key、剔除 HTML 网关页面并限制长度。"""
    cleaned = " ".join(str(raw_msg or "").split()).strip()
    if not cleaned:
        return ""
    low = cleaned.lower()
    if low.startswith(("<!doctype", "<html")) or "<body" in low:
        return ""
    if api_key and len(api_key) >= 4 and api_key in cleaned:
        cleaned = cleaned.replace(api_key, mask_key(api_key))
    cleaned = _SECRET_TOKEN_RE.sub(lambda m: mask_key(m.group(0)), cleaned)
    if len(cleaned) > 160:
        cleaned = cleaned[:157] + "..."
    return cleaned


def _extract_upstream_error_info(
    resp: httpx.Response | None,
    api_key: str = "",
) -> tuple[str, str]:
    """从上游响应中安全提取 (message, code_or_type)，兼容 OpenAI / DeepSeek / Anthropic / DashScope 等格式。"""
    if resp is None:
        return "", ""
    msg = ""
    code = ""
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                msg = str(err.get("message") or err.get("detail") or "")
                code = str(err.get("code") or err.get("type") or "")
            elif isinstance(err, str):
                msg = err
            else:
                msg = str(data.get("message") or data.get("detail") or "")
                code = str(data.get("code") or "")
    except Exception:
        try:
            raw_text = (resp.text or "").strip()
            if raw_text and raw_text.lower() not in ("upstream error", "unauthorized"):
                msg = raw_text
        except Exception:
            pass

    return (
        _sanitize_upstream_message(msg, api_key=api_key),
        _sanitize_upstream_message(code, api_key=api_key),
    )


def _is_quota_or_balance_exhausted(status: int, msg: str, code: str) -> bool:
    """判断是否为账户欠费、余额为 0 或硬性计费配额耗尽。"""
    if status == 402:
        return True
    hay = f"{msg} {code}".lower()
    return any(marker in hay for marker in _QUOTA_EXHAUSTED_MARKERS)


def _is_retryable_http_error(resp: httpx.Response, api_key: str = "") -> bool:
    """5xx 与瞬时限流 429 可重试；明确为账户欠费/配额耗尽的 429（如 insufficient_quota）立即失败不空等。"""
    status = resp.status_code
    if not _is_retryable_status(status):
        return False
    if status == 429:
        msg, code = _extract_upstream_error_info(resp, api_key=api_key)
        if _is_quota_or_balance_exhausted(status, msg, code):
            return False
    return True


def _format_upstream_http_error(
    status: int,
    resp: httpx.Response | None,
    api_key: str = "",
) -> str:
    """将上游 HTTP 错误码与响应体转译为面向用户的中文可操作排障指引（保留 '上游返回 <status>' 诊断标识）。"""
    msg, code = _extract_upstream_error_info(resp, api_key=api_key)
    suffix = f"（平台详情：{msg}）" if msg else ""

    if _is_quota_or_balance_exhausted(status, msg, code):
        return (
            f"大模型账户余额不足（上游返回 {status}）：当前 API Key 所属平台账户可用余额为 0、"
            "未充值或已达消费限额。请登录所配置大模型服务商的开放平台控制台"
            f"查看账户余额/配额并充值后重试{suffix}"
        )
    if status == 401:
        return (
            "API Key 无效或已失效（上游返回 401）：请点击右上角「设置」核对 API Key 是否完整复制"
            f"（无多余空格），并确认 Base URL 与密钥所属平台一致{suffix}"
        )
    if status == 403:
        return (
            "大模型接口拒绝访问（上游返回 403）：当前 API Key 无权调用所选模型、"
            f"账号未完成实名认证或网络区域受限{suffix}"
        )
    if status == 404:
        return (
            "模型名称或接口地址不存在（上游返回 404）：请点击右上角「设置」核对 Base URL，"
            f"并点击「获取最新模型」重新选择有效的模型 ID{suffix}"
        )
    if status == 429:
        return (
            "大模型请求过于频繁触发限流（上游返回 429）：自动重试后仍受限，"
            f"请稍候数十秒再试或切换其他模型{suffix}"
        )
    if status in (400, 422):
        return (
            f"大模型请求参数被上游拒绝（上游返回 {status}）：请检查所选模型 ID 是否支持对话生成"
            f"或输入上下文是否超长{suffix}"
        )
    if status >= 500:
        return f"大模型厂商服务端繁忙或临时故障（上游返回 {status}）：已自动重试仍失败，请稍后重试{suffix}"
    return f"上游返回 {status}{suffix}"


def _map_error(e: Exception, api_key: str = "") -> LLMError:
    """将 httpx/openai 兼容上游异常映射为带中文排障指引的 LLMError。"""
    if isinstance(e, httpx.TimeoutException):
        return LLMError(504, f"上游超时：{type(e).__name__}（大模型响应超时，请检查网络或稍后重试）")
    if isinstance(e, httpx.HTTPStatusError):
        status = e.response.status_code
        detail = _format_upstream_http_error(status, e.response, api_key=api_key)
        if _is_retryable_http_error(e.response, api_key=api_key):
            return LLMError(502, detail)
        return LLMError(status, detail)
    # 其余 RequestError（ConnectError 等）
    return LLMError(502, f"无法连接上游：{type(e).__name__}（请检查网络连通性及设置页 Base URL 是否正确）")


def _retry(fn):
    """1+3 指数退避重试包装；仅对可重试错误（5xx/瞬时 429/超时/连接错误）重试，并受总截止时间约束。"""

    def wrapper(*args, **kwargs):
        api_key = getattr(args[0], "api_key", "") if args else ""
        deadline = time.monotonic() + RETRY_DEADLINE_SECONDS
        last_error: Exception | None = None
        for attempt in range(MAX_RETRIES):
            try:
                return fn(*args, **kwargs)
            except httpx.HTTPStatusError as e:
                last_error = e
                if not _is_retryable_http_error(e.response, api_key=api_key):
                    raise _map_error(e, api_key=api_key)  # 4xx 及永久性配额耗尽：不重试
                if attempt < MAX_RETRIES - 1:
                    delay = RETRY_DELAYS[attempt]
                    if delay > 0 and time.monotonic() + delay > deadline:
                        break
                    time.sleep(delay)
            except (httpx.TimeoutException, httpx.RequestError) as e:
                last_error = e
                if attempt < MAX_RETRIES - 1:
                    delay = RETRY_DELAYS[attempt]
                    if delay > 0 and time.monotonic() + delay > deadline:
                        break
                    time.sleep(delay)
        raise _map_error(last_error, api_key=api_key)  # type: ignore[arg-type]

    return wrapper


class LLMClient:
    """多厂商兼容大模型客户端（支持 OpenAI 兼容协议与 Anthropic 原生协议，用户自带 Key 不落盘）。"""

    def __init__(self, llm_config: dict) -> None:
        self.api_key = (llm_config.get("api_key") or "").strip()
        raw_base = (llm_config.get("base_url") or "").strip()
        self.model = (llm_config.get("model") or "").strip()
        if not self.api_key:
            raise LLMError(422, "llm_config.api_key 缺失")
        if not raw_base:
            raise LLMError(422, "llm_config.base_url 缺失")
        if not self.model:
            raise LLMError(422, "llm_config.model 缺失")
        normalized_base, provider = normalize_llm_base_url(raw_base)
        _validate_llm_base_url(normalized_base)
        self.base_url = normalized_base
        self.provider = provider
        self.last_finish_reason: str | None = None

    def _headers(self) -> dict:
        if self.provider == "anthropic":
            return {
                "x-api-key": self.api_key,
                "anthropic-version": ANTHROPIC_VERSION,
                "Content-Type": "application/json",
            }
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def _url(self) -> str:
        base = self.base_url.rstrip("/")
        if self.provider == "anthropic":
            return f"{base}/messages"
        return f"{base}/chat/completions"

    def _payload(
        self, messages, temperature, frequency_penalty, presence_penalty,
        top_p, max_tokens, stream=False,
    ) -> dict:
        if self.provider == "anthropic":
            sys_parts: list[str] = []
            anth_messages: list[dict] = []
            for msg in messages:
                role = msg.get("role", "user")
                content = msg.get("content", "")
                if role == "system":
                    if content:
                        sys_parts.append(str(content))
                else:
                    anth_messages.append({"role": role, "content": content})
            payload: dict = {
                "model": self.model,
                "messages": anth_messages or [{"role": "user", "content": ""}],
                "max_tokens": int(max_tokens) if max_tokens else ANTHROPIC_DEFAULT_MAX_TOKENS,
                "temperature": temperature,
            }
            if sys_parts:
                payload["system"] = "\n\n".join(sys_parts)
            if stream:
                payload["stream"] = True
            return payload

        is_openai_modern = _is_openai_strict_model(self.model, self.base_url)
        drop_penalties = _is_penalty_unsupported_model(self.model, self.base_url)

        payload = {
            "model": self.model,
            "messages": messages,
        }
        if not is_openai_modern:
            payload["temperature"] = temperature
            payload["top_p"] = top_p

        if not drop_penalties:
            payload["frequency_penalty"] = frequency_penalty
            payload["presence_penalty"] = presence_penalty

        if max_tokens:
            if is_openai_modern:
                payload["max_completion_tokens"] = max_tokens
            else:
                payload["max_tokens"] = max_tokens

        if stream:
            payload["stream"] = True
            if not _is_stream_options_unsupported(self.model, self.base_url):
                payload["stream_options"] = {"include_usage": True}
        return payload

    @staticmethod
    def _extract_non_stream_text(data: dict, provider: str) -> str:
        if provider == "anthropic":
            blocks = data.get("content") or []
            texts = [
                b.get("text", "")
                for b in blocks
                if isinstance(b, dict) and b.get("type") == "text"
            ]
            return "".join(texts)
        return (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""

    @_retry
    def _post_json(self, payload: dict) -> dict:
        def _send(client: httpx.Client) -> dict:
            resp = client.post(self._url(), json=payload, headers=self._headers())
            if resp.status_code >= 400:
                raise httpx.HTTPStatusError(
                    f"upstream {resp.status_code}", request=resp.request, response=resp
                )
            try:
                data = resp.json()
            except ValueError as exc:
                raise LLMError(502, "大模型上游返回了非 JSON 响应（可能为网关异常页或代理拦截）") from exc
            if not isinstance(data, dict):
                raise LLMError(502, "大模型上游返回了异常 JSON 结构")
            return data

        if _transport is not None:
            with httpx.Client(transport=_transport, timeout=120.0) as client:
                return _send(client)
        return _send(_get_shared_http_client())

    def ping(self) -> dict:
        """发起极低开销的真实推理连通与账户额度探针（提前暴露 402 余额不足 / 401 密钥无效 / 404 模型不存在）。"""
        t0 = time.perf_counter()
        probe_max_tokens = 32 if _is_openai_strict_model(self.model, self.base_url) else 8
        reply = self.chat("请仅回复：就绪", temperature=0.0, max_tokens=probe_max_tokens)
        latency_ms = max(1, int(round((time.perf_counter() - t0) * 1000)))
        return {
            "ok": True,
            "model": self.model,
            "provider": self.provider,
            "base_url": _redact_url_credentials(self.base_url),
            "latency_ms": latency_ms,
            "reply_preview": (reply or "").strip()[:32],
        }

    def chat(
        self, prompt: str, system_prompt: str = "", temperature: float = 0.2,
        frequency_penalty: float = 0.0, presence_penalty: float = 0.0,
        top_p: float = 1.0, max_tokens: int = None,
    ) -> str:
        """非流式：返回完整文本。"""
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        data = self._post_json(
            self._payload(
                messages, temperature, frequency_penalty, presence_penalty,
                top_p, max_tokens, stream=False,
            )
        )
        if self.provider == "anthropic":
            self.last_finish_reason = data.get("stop_reason")
            if self.last_finish_reason == "max_tokens":
                _logger.warning("Anthropic 模型 %s 输出达到 max_tokens 上限被截断", self.model)
        else:
            choices = data.get("choices") or []
            self.last_finish_reason = (choices[0] or {}).get("finish_reason") if choices else None
            if self.last_finish_reason == "length":
                _logger.warning("模型 %s 输出达到 max_tokens 上限（finish_reason=length）被截断", self.model)
        return self._extract_non_stream_text(data, self.provider)

    def chat_stream(
        self, messages, temperature: float = 0.2, callback=None,
        frequency_penalty: float = 0.0, presence_penalty: float = 0.0,
        top_p: float = 1.0, max_tokens: int = None,
    ) -> str:
        """流式：累积完整正文文本，callback(chunk) 实时推送。"""
        full = ""
        for chunk in self.chat_stream_iter(
            messages, temperature, frequency_penalty, presence_penalty, top_p, max_tokens
        ):
            if chunk.startswith('{"type": "thought"'):
                if callback:
                    callback(chunk)
                continue
            full += chunk
            if callback:
                callback(chunk)
        return full

    def chat_stream_iter(
        self, messages, temperature: float = 0.2,
        frequency_penalty: float = 0.0, presence_penalty: float = 0.0,
        top_p: float = 1.0, max_tokens: int = None,
    ) -> Iterator[str]:
        """流式 generator：yield 每个 thought/content chunk（str）。

        连接/首响应阶段重试 1+3；一旦 yield 开始后不再重试，错误转为 LLMError。
        """
        payload = self._payload(
            messages, temperature, frequency_penalty, presence_penalty,
            top_p, max_tokens, stream=True,
        )
        self.last_finish_reason = None
        deadline = time.monotonic() + RETRY_DEADLINE_SECONDS
        last_error: Exception | None = None
        for attempt in range(MAX_RETRIES):
            yielded = False
            try:
                client = (
                    httpx.Client(transport=_transport, timeout=120.0)
                    if _transport is not None
                    else _get_shared_http_client()
                )
                try:
                    with client.stream(
                        "POST", self._url(), json=payload, headers=self._headers()
                    ) as resp:
                        if resp.status_code >= 400:
                            resp.read()
                            raise httpx.HTTPStatusError(
                                f"upstream {resp.status_code}",
                                request=resp.request, response=resp,
                            )
                        for line in resp.iter_lines():
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].lstrip(" ")
                            if data_str.strip() == "[DONE]":
                                return
                            try:
                                obj = json.loads(data_str)
                            except (ValueError, json.JSONDecodeError):
                                continue
                            if not isinstance(obj, dict):
                                continue

                            # 中途流式错误事件（OpenAI 兼容网关或 Anthropic error 事件）立即报错，禁止静默截断
                            if obj.get("error"):
                                err_obj = obj.get("error")
                                raw_err = (
                                    err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                                )
                                clean_err = _sanitize_upstream_message(raw_err or "流式输出异常中断", api_key=self.api_key)
                                raise LLMError(502, f"大模型流式输出中断：{clean_err}")

                            if self.provider == "anthropic":
                                ev_type = obj.get("type")
                                if ev_type == "error":
                                    err_obj = obj.get("error") or {}
                                    raw_err = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                                    clean_err = _sanitize_upstream_message(raw_err or "Anthropic 流中断", api_key=self.api_key)
                                    raise LLMError(502, f"大模型流式输出中断：{clean_err}")
                                if ev_type == "message_delta":
                                    stop_r = (obj.get("delta") or {}).get("stop_reason")
                                    if stop_r:
                                        self.last_finish_reason = stop_r
                                        if stop_r == "max_tokens":
                                            _logger.warning("Anthropic 模型 %s 流式输出达到 max_tokens 上限被截断", self.model)
                                if ev_type == "message_stop":
                                    return
                                if ev_type == "content_block_delta":
                                    delta = obj.get("delta") or {}
                                    d_type = delta.get("type")
                                    if d_type == "thinking_delta" and delta.get("thinking"):
                                        yielded = True
                                        yield json.dumps(
                                            {"type": "thought", "chunk": delta["thinking"]},
                                            ensure_ascii=False,
                                        )
                                    elif d_type == "text_delta" and delta.get("text"):
                                        yielded = True
                                        yield delta["text"]
                                continue

                            choices = obj.get("choices") or []
                            if not choices:
                                continue
                            choice0 = choices[0] or {}
                            f_reason = choice0.get("finish_reason")
                            if f_reason:
                                self.last_finish_reason = f_reason
                                if f_reason == "length":
                                    _logger.warning("模型 %s 流式输出达到 max_tokens 上限（finish_reason=length）被截断", self.model)
                            delta = choice0.get("delta") or {}
                            reasoning_content = (
                                delta.get("reasoning_content")
                                or delta.get("reasoning")
                                or delta.get("thought")
                            )
                            if reasoning_content:
                                yielded = True
                                yield json.dumps(
                                    {"type": "thought", "chunk": reasoning_content},
                                    ensure_ascii=False,
                                )
                            content = delta.get("content")
                            if content:
                                yielded = True
                                yield content
                        return  # 流正常结束
                finally:
                    if _transport is not None:
                        client.close()
            except LLMError:
                raise
            except httpx.HTTPStatusError as e:
                if yielded:
                    raise _map_error(e, api_key=self.api_key)  # 已输出，不重试
                last_error = e
                if not _is_retryable_http_error(e.response, api_key=self.api_key):
                    raise _map_error(e, api_key=self.api_key)
                if attempt < MAX_RETRIES - 1:
                    delay = RETRY_DELAYS[attempt]
                    if delay > 0 and time.monotonic() + delay > deadline:
                        break
                    time.sleep(delay)
            except (httpx.TimeoutException, httpx.RequestError) as e:
                if yielded:
                    raise _map_error(e, api_key=self.api_key)
                last_error = e
                if attempt < MAX_RETRIES - 1:
                    delay = RETRY_DELAYS[attempt]
                    if delay > 0 and time.monotonic() + delay > deadline:
                        break
                    time.sleep(delay)
        raise _map_error(last_error, api_key=self.api_key)  # type: ignore[arg-type]
