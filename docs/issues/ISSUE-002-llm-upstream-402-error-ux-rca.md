# ISSUE-002：章节写作阶段仅提示“上游返回 402”（大模型账户余额不足）且设置页缺乏额度探针根因与牵连分析及根治方案

- **关联 Issue**：`https://github.com/atalanta0505/FairyReport/issues/2`
- **文档状态**：已归档并进入工程实施
- **适用版本**：`v1.6.5` 及后续版本
- **涉及模块**：`engine/app/writing/llm_client.py`、`engine/app/writing/router.py`、`engine/mcp_server.py`、`desktop/src/lib/engineApi.ts`、`desktop/src/stores/settings.ts`、`desktop/src/views/Settings.vue`、`docs/USER_GUIDE.md`

---

## 一、问题现象还原

用户在完成「系统设置」API Key 配置、「第 1 步：项目与资料」底稿识别入库以及「第 2 步：模板与大纲」大纲生成后，进入「第 3 步：章节写作」启动第一章《第一章 项目单位及拟建项目情况》撰写时，界面左上角弹出红色错误横幅：

```text
生成章节失败: 上游返回 402
```

用户困惑点在于：**前序设置、资料识别、大纲生成全部正常通过，唯独写正文时突然失败且仅显示“上游返回 402”**，无法判断是软件缺陷还是外部账号问题。

---

## 二、深度根因分析

### 1. 直接原因：上游错误映射层丢弃了厂商响应体且未转译 HTTP 业务状态码

在 `engine/app/writing/llm_client.py` 的 `_map_error()` 中：

```python
if isinstance(e, httpx.HTTPStatusError):
    status = e.response.status_code
    if _is_retryable_status(status):
        return LLMError(502, f"上游返回 {status}")
    return LLMError(status, f"上游返回 {status}")
```

- 在 DeepSeek 开放平台（`https://api.deepseek.com`）、OpenRouter、Moonshot 等主流大模型厂商协议中，**HTTP `402 Payment Required` 代表 API 账户可用余额不足（`Insufficient Balance`，如新注册未充值、早期赠送额度已过期，或触发了子密钥设定的月度消费限额）**；此外部分厂商还会通过 `400 Arrearage`（阿里云百炼欠费）或 `429 insufficient_quota`（OpenAI / 部分聚合网关配额耗尽）表达同类语义。
- `_map_error()` 既未读取 `e.response` JSON 中的 `error.message` / `error.code`，也未对 `401 / 402 / 403 / 404 / 429` 做中文业务语义解释，仅输出 `上游返回 402`，导致非技术背景的工程咨询用户无法自助定位。

### 2. 交互链路根因：前序三步均未触发真实计费推理，形成“配置一切正常”的误导闭环

```mermaid
flowchart LR
    S0["设置页：获取最新模型\nGET /models（不扣费、不查余额）\n0 元账户仍返回 200 OK ✅"] --> S1["第 1 步：资料识别\n本地离线解析 + 本地向量化\n不调用大模型 API ✅"]
    S1 --> S2["第 2 步：法定报告大纲\n《项目申请书》直接加载本地内置模板\n不调用大模型 API ✅"]
    S2 --> S3["第 3 步：撰写第一章\n首次发起 POST /chat/completions\n上游校验余额为 0 -> 返回 HTTP 402 ❌"]
```

1. **设置页验证深度不足**：现行 `Settings.vue` 仅提供「🔄 获取最新模型」（`GET /models`）。各大模型厂商的 `/models` 接口仅校验密钥格式与身份合法性，不检查账户余额，因此 `0 元` 账户同样显示绿色 `✅ 已成功获取官方模型`。
2. **第 1 步与第 2 步零计费调用**：第 1 步完全本地离线运行；第 2 步除「智库专报」外的 14 类法定规程报告（包括用户截图中的《项目申请书》）均走 `outline.py` 本地标准模板直出，未触发任何大模型推理请求。
3. **故障延迟暴露**：配置缺陷（余额为 0、所填自定义模型 ID 不可对话、子 Key 无对应模型权限）被推迟到第 3 步正式写报告时才暴露，用户体验落差大。

---

## 三、全链路牵连分析（Blast-Radius Matrix）

围绕 `LLMClient` 错误映射与设置页连通性探针，逐一核查全部 7 个上下游牵连面：

| 编号 | 牵连模块 / 文件 | 交互关系与潜在风险 | 约束与防回归策略 |
| :--- | :--- | :--- | :--- |
| **1** | **凭据脱敏安全红线**<br>`writing/llm_client.py`、`AGENTS.md` | 部分上游厂商或中转网关在 `401` 错误消息中会回显用户传入的明文密钥（如 `Incorrect API key provided: sk-xxxx...`）。若直接拼接上游 `error.message` 返回前端或日志，可能造成密钥明文暴露。 | 新增 `_sanitize_upstream_message(msg, api_key)`：<br>1. 精确替换当前 `api_key` 明文为 `mask_key(api_key)`；<br>2. 正则擦除任意 `(?:sk-\|AIza)[A-Za-z0-9_\-]{6,}` 令牌片段；<br>3. 过滤 Nginx/Cloudflare 网关返回的 `<!DOCTYPE` / `<html` 原始网页标签并截断至 160 字符以内。 |
| **2** | **流式 SSE 与非流式 JSON 双路径一致性**<br>`writing/llm_client.py`、`writing/router.py`、`desktop/src/lib/engineApi.ts` | `/writing/chapter`（`stream=true/false`）、`/writing/outline`、`/writing/review(_stream)`、`/writing/revise(_stream)`、`/writing/revise-paragraph(-stream)` 共 9 个端点均捕获 `LLMError`。 | 1. 核实 `chat_stream_iter` 在 `resp.status_code >= 400` 时已执行 `resp.read()`，与 `_post_json` 一样可安全读取 `e.response` JSON；<br>2. 统一在 `_map_error()` 生成带 `上游返回 <status>` 标记的中文指引，`LLMError.status_code` 映射规则（`5xx` / 瞬时 `429` ➔ `502`；超时 ➔ `504`；其余 `4xx` ➔ 原状态码）保持 100% 不变，确保 `test_writing_router.py` 与 `test_writing_unit.py` 既有断言全部兼容。 |
| **3** | **跨厂商欠费错误与重试退避交互**<br>`writing/llm_client.py` | DeepSeek/OpenRouter 欠费返回 `402`（不重试）；但 OpenAI 或部分兼容网关欠费返回 `429` 且 `code="insufficient_quota"`，若按普通 `429` 重试 3 次会白白卡顿 `2+4+8=14` 秒；阿里云百炼欠费可能返回 `400 Arrearage`。 | 新增 `_is_quota_or_balance_exhausted(status, msg, code)`：<br>1. 统一识别 `402`、`insufficient_quota`、`insufficient balance`、`arrearage`、`余额不足`、`欠费` 等跨厂商余额耗尽特征，输出一致的充值排障提示；<br>2. 当 `429` 明确为永久性 `insufficient_quota` 配额耗尽时跳过无意义退避重试，立即快速失败；普通瞬时限流 `429` 仍保持 `1+3` 指数退避重试。 |
| **4** | **可选自带 Key 的 MCP 章节起草工具**<br>`engine/mcp_server.py`（`draft_chapter_with_engine`） | 该工具内部调用 `LLMClient` 与 `ChapterWriter.write_chapter()`，原先未捕获 `LLMError`，一旦环境变量 Key 余额不足会直接向 MCP 宿主抛出未处理异常。 | 在 `draft_chapter_with_engine` 中捕获 `LLMError`，返回与其他 MCP 工具一致的结构化字典 `{"status": "error", "http_status": e.status_code, "error": e.detail}`。 |
| **5** | **设置页对话与额度探针跨模型协议兼容**<br>`writing/router.py`（`POST /writing/test-llm`）、`Settings.vue`、`settings.ts` | 不同厂商模型对最小推理请求有特殊限制：例如 OpenAI `o1/o3/o4/gpt-5` 推理模型使用 `max_completion_tokens` 且包含内部思维链 Token，若传 `max_tokens=1` 会触发 `400` 报错；Anthropic Claude 走 `/v1/messages` + `x-api-key`。 | 1. 后端新增 `POST /writing/test-llm` 端点，直接复用 `LLMClient.chat()`（自动适配 OpenAI 现代推理模型 `max_completion_tokens=32`、常规模型 `max_tokens=8`、Anthropic `/v1/messages` 及 Gemini `/v1beta/openai`）；<br>2. 前端 `settings.ts` 新增 `testLlmConnection(engineBaseUrl?)`：优先走引擎 `/writing/test-llm` 保持与写作链路 100% 同构（覆盖云端远程引擎与本地引擎），无引擎地址时支持前端直连回退，并在 `Settings.vue` 提供「⚡ 测试对话与额度」按钮与耗时/结果反馈。 |
| **6** | **前端设置页 `/models` 拉取报错与既有测试**<br>`desktop/src/stores/settings.ts`、`desktop/src/tests/settings.test.ts` | `settings.test.ts` 对默认值、已下线模型过滤、空 Key 报错文案及 `Authorization` 请求头有精确断言。 | 保留 `fetchRemoteModels()` 原有全部参数校验与返回值结构，仅在其 `!resp.ok` 分支补充 `401 / 402 / 403 / 404 / 429` 中文友好转译，不触碰任何既有通过路径。 |
| **7** | **用户手册与版本一致性门禁**<br>`docs/USER_GUIDE.md`、`scripts/check_guides.py` | `check_guides.py` 严禁指南中出现非当前 `desktop/package.json` 版本（`v1.6.5`）的其他 `v\d+\.\d+\.\d+` 字符串。 | 在 `docs/USER_GUIDE.md` 第四章设置说明与第七章 FAQ 同步补充「测试对话与额度」及 `402 / 401 / 404 / 429` 排障指引，遵循 Obsidian Markdown 规范并重新导出同步 `FairyReport_用户操作手册.docx`。 |

---

## 四、根治方案实施清单

1. **后端 `engine/app/writing/llm_client.py`**：
   - 新增 `_sanitize_upstream_message()`、`_extract_upstream_error_info()`、`_is_quota_or_balance_exhausted()` 与 `_format_upstream_http_error()`；
   - 升级 `_map_error(e, api_key=...)`、`_retry` 与 `chat_stream_iter`，向调用方输出脱敏后的中文精准错误指引（保留 `上游返回 <status>` 状态标识），并对 `429 insufficient_quota` 跳过无效重试；
   - 新增 `LLMClient.ping()` 轻量级真实推理与额度连通性探针（`temperature=0.0`，常规模型 `max_tokens=8`，OpenAI 推理模型 `max_completion_tokens=32`）。
2. **后端 `engine/app/writing/router.py` & `engine/mcp_server.py`**：
   - 新增 `POST /writing/test-llm` 端点（接收 `LLMTestRequest(llm_config)`，返回 `{"ok": True, "model": ..., "provider": ..., "latency_ms": ..., "reply_preview": ...}`；遇到 `401/402/404` 等按 `_map_llm_error` 标准 HTTP 状态码与中文详情返回）；
   - 在 `mcp_server.py:draft_chapter_with_engine` 补充 `LLMError` 结构化捕获返回。
3. **前端 `desktop/src/lib/engineApi.ts`、`desktop/src/stores/settings.ts`、`desktop/src/views/Settings.vue`**：
   - `engineApi.ts` 新增 `testLlmConnection(baseUrl, llmConfig)`；
   - `settings.ts` 新增 `formatLlmHttpError()` 与 `testLlmConnection(engineBaseUrl?)`；
   - `Settings.vue` 新增「⚡ 测试对话与额度」按钮与状态提示，并在「🔄 获取最新模型」成功后提示模型列表不校验余额、建议点按测试确认额度。
4. **文档 `docs/USER_GUIDE.md` & Word 手册同步**：
   - 在第七章 FAQ 新增 `Q5` 大模型接口报错（`402 余额不足`、`401 密钥无效`、`404 模型不存在`、`429 频率限流`）速查指引。

---

## 五、验证计划

1. **后端目标单测（`test_writing_unit.py`、`test_writing_router.py`）**：
   - 验证上游返回 `402`（含 DeepSeek `{"error": {"message": "Insufficient Balance"}}`）时，流式与非流式均返回 `大模型账户余额不足（上游返回 402）` 及充值指引；
   - 验证上游返回 `401` 且响应体回显明文 `sk-...` 时，错误消息提示 API Key 无效且明文密钥已被严格脱敏掩码；
   - 验证上游返回 `404`、`429 insufficient_quota`（不空等重试，1 次即快速返回余额/配额指引）与瞬时 `429 rate_limit`（保持 `1+3` 次重试）；
   - 验证 `POST /writing/test-llm` 在正常返回与 `402` 欠费场景下的端到端响应。
2. **前端目标单测（`desktop/src/tests/settings.test.ts`）**：
   - 验证 `testLlmConnection` 通过引擎 `/writing/test-llm` 正常探针通过与 `402` 余额不足错误透传，以及无引擎时的直连探针回退。
3. **全量门禁**：
   - `python scripts/check_guides.py` + `python scripts/export_user_guide_docx.py`；
   - `powershell -NoProfile -File scripts\verify.ps1` 五项全量门禁。
