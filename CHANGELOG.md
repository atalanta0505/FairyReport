# 更新记录

## v1.7.0 — 2026-12-14

- **全面安全基线加固（本地引擎 + Tauri 壳层 + 前端防 XSS）**：
  - 桌面端内置严格安全头（CSP 去除 `unsafe-inline` 脚本放行）与最小权限 Tauri capabilities；前端 Markdown/Mermaid 渲染路径全面清理潜在 XSS 注入向量与 SVG 样式注入；
  - 本地引擎启用 `TrustedHostMiddleware`（防 DNS Rebinding）、前置跨站 Origin 拦截（防 CSRF）与会话级随机 `ENGINE_AUTH_TOKEN` 鉴权，并严格限制所有上传、目录扫描、打开外链与 MCP 导出（`export_consulting_docx` 锁定于 `ENGINE_DATA_DIR/exports/`）的路径越界、UNC 共享路径、符号链接穿越与压缩包体积上限；
  - 桌面端（含安装版与便携版）持久化 `llmKey` 改为 **Windows DPAPI**（`CryptProtectData` / `CryptUnprotectData`）加密落盘，拒绝明文写入；跨机或跨用户解密失败时安全清空内存密钥并在设置页醒目提醒重新录入。
- **隐私优先的默认离线策略与通用 BYOK 开放模型生态**：
  - 联网检索改为 **默认关闭（`include_web=False`）**，可在桌面端设置页或 MCP 工具参数中按需显式开启；开启联网时自动清洗外发查询词中的涉密项目名称与企业实体标识；
  - 设置页升级为 **开放通用 BYOK 目录**（内置 17 家国内外主流平台及本地推理服务：DeepSeek、阿里通义千问、智谱 BigModel、月之暗面 Kimi、火山引擎方舟、硅基流动、腾讯混元、百度千帆、MiniMax、OpenAI、Anthropic Claude、Google Gemini、xAI Grok、OpenRouter、Ollama、LM Studio / vLLM 及自定义网关），默认模型对齐官方 `deepseek-chat`，支持一键拉取 `/models`、任意自定义模型 ID 与本地免 Key 推理；
  - 本地引擎与 MCP Server 正式支持通过 `.env` 文件读取 `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL`（向后兼容 `DEEPSEEK_*` 与 `OPENAI_*`）。
- **数据完整性、核心写作 / 核验 / OOXML 导出与桌面端体验修复**：
  - SQLite 启用 WAL 模式与 `busy_timeout`，ChromaDB 向量缓存加并发锁并妥善释放 Windows 文件句柄，项目大纲 / 章节 / 审阅 JSON 改用原子临时文件 + `fsync` + 原子替换写入（损坏文件自动备份 `.corrupt.<ts>`）；
  - 修复 Markdown 分块代码块 `#` 误切与跨块表头丢失、自洽核验用地单位换算与税前/税后 FIRR 混淆、专家审阅 fail-closed 解析与 ReDoS 风险、`||` 空单元格粘连及工程标题误拆；修复 `docx_builder.py` XML 非法控制字符与 8 处 ECMA-376 OOXML 子元素顺序问题；
  - Tauri 桌面端启用单实例保护（`tauri-plugin-single-instance`）、Windows `BCryptGenRandom` CSPRNG 令牌、Windows Job Object 进程树绑定防僵尸引擎、5 MB 滚动日志与引擎标准错误捕获；修复前端多张 Mermaid 流程图 `<defs>` ID 冲突、切页丢失流式状态、竞态防抖与诊断严重度徽标映射。
- **全栈依赖升级、模板元数据补齐与自动化测试扩充**：
  - 升级前端核心工具链至 `Vue 3.5.47`、`Pinia 4.1`、`Vite 8.4`、`Vitest 5.1`、`vue-tsc 3.4`、`@tauri-apps/* 2.13`（`npm audit` 零高危/中危漏洞），新增基于 `happy-dom` + `@vue/test-utils` 的真实 Vue DOM 组件集成测试；后端同步升级依赖下限至 `fastapi>=0.132.0`、`setuptools>=77.0.3` 并提供 `requirements-engine.lock`；
  - 补齐全部 15 类内置模板的 `total_words_max`、`per_chapter_max` 与分章 `word_budget` 配额；加固 CI 发布流水线（GitHub Actions 全量 40 位 SHA 锁定、前置全量验证门禁、`SHA256SUMS.txt` 与 SLSA 构建溯源证明）。

## v1.6.6 — 2026-12-10

- **修复跨章方案锁定未定义变量阻断 Bug（[#3](https://github.com/atalanta0505/FairyReport/issues/3)）**：修复《可行性研究报告》《初步可行性研究报告》等含多方案比选小节的模板在完成前序比选章后，撰写后续章节时报 `name 'ch_pattern' is not defined` 的问题；统一对齐 `outline.py` 章边界解析单一事实源，并新增覆盖全部 15 类内置模板全书顺序逐章构建回归测试与全仓编译期 `symtable` 未定义符号守卫测试。
- **大模型上游错误精准中文转译与设置页「⚡ 测试对话与额度」探针（[#2](https://github.com/atalanta0505/FairyReport/issues/2)）**：将上游 HTTP `402`（账户余额不足/未充值）、`401`（密钥无效）、`403`（权限/区域受限）、`404`（模型名或接口不存在）、`429`（频率限流或配额耗尽）转译为直观中文排障指引（严格脱敏回显密钥）；在设置页新增「⚡ 测试对话与额度」真实推理连通性探针（及 `/writing/test-llm` 端点），在设置阶段即可提前拦截账户 `0 元` 欠费或模型不可用问题。
- **受限 Windows 终端 ONNX 运行库加固与纯 Python 零 DLL 向量无损自动降级（[#1](https://github.com/atalanta0505/FairyReport/issues/1)）**：构建期强制校验并双写绑定新版 `VC++ 2015–2022` 运行库（`msvcp140.dll >= 14.40`）至 `onnxruntime/capi` 同级目录，启动初期静默预加载；当老旧 CPU、无 `AVX2` 政务云桌面或高密级内网杀软拦截导致 `onnxruntime_pybind11_state` 初始化失败（`WinError 1114`）时，自动平滑降级为纯 Python 384 维中英文 N-gram 特征哈希嵌入器并实现跨向量库空间隔离，确保 `.docx` / `.pdf` / `.xlsx` 底稿解析、入库与检索写作 100% 不中断。

## v1.6.5 — 2026-11-01

- 全面开源免费化与免注册改造：移除云端注册/登录拦截与云端网关，启动直达五步主工作台。
- 内置 15 套标准报告模板开箱即用：未同步云端知识包时自动加载本地内置 `generic_knowledge/templates/`，清理非公开政策文献与私有服务器部署资产。
- 新增零 Key 宿主驱动 MCP Server（`engine.mcp_server`），便携包内的 `fairyreport-engine.exe --mcp` 原生内置 MCP 能力与 `.portable` 便携数据目录自动识别，无需 Python 环境即可接入 Cherry Studio、Claude Desktop、Trae、Cursor 等客户端。
- 全面兼容国内外主流大模型协议：原生支持 DeepSeek、通义千问、Kimi、硅基流动，以及 OpenAI、Anthropic Claude、Google Gemini、OpenRouter。

## v1.6.4 — 2026-10-06

- 修复应用图标：原为 1×1 占位图，Windows 图标空白，macOS/Linux 直接编译失败。
- 发布流程简化为 Windows 便携版：打 tag 后自动编译、自动打包 `FairyReport-Local-v<版本>-Windows-x64.zip`、自动写入本说明。
- 不再发布 macOS / Linux 桌面版，也不再产出未签名的安装包。

## v1.6.3 — 2026-10-06

- 修复设置页模型选择：清单以 DeepSeek 官方 `/models` 返回为唯一真源，不再把硬编码清单并回；剔除已下线的旧模型名 `deepseek-v4-flash`。
- 设置页模型选择由 `datalist` 改为下拉框 + 「自定义模型 ID」入口（原写法会按输入内容过滤，导致下拉只显示部分模型）。
- 修复云端网关默认白名单为已下线旧名导致 `/api/llm/chat` 默认返回 422 的问题，改为 `deepseek-flash,deepseek-v4-pro`。
- 仓库工程化：新增一键门禁脚本 `scripts/verify.ps1`（前端测试 / 类型检查 / 构建 / 后端测试 / Rust 检查），压缩项目规则文档。

## v1.6.2 — 2026-09-30

- 修复开发包缺少 `desktop/dist` 的问题，补全版本号。

## v1.6.1 — 2026-09-29

- 智库专报：升级多层标题防线，根治目录二丢失与长小节标题与正文粘连。
- 对齐 DeepSeek 官方生态（模型命名与端点）。

## v1.6.0 — 2026-09-28

- 新增 15 类报告模板与智库专报写作流水线。
- 标题与正文多层语义解耦；导出对齐出版级排版。
