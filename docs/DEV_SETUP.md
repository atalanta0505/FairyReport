# FairyReport 开发环境配置与接续开发指引 (Windows · v1.7.0)

本文档面向需要在 Windows 电脑上克隆或接续开发 **FairyReport v1.7.0**（基于 **FastAPI + Vue 3 + Pinia + Tauri 2 + 本地三源 RAG + MCP Server**）的开发者。按照本指南可在 15~30 分钟内完成全套依赖搭建并跑通调试与全量验证门禁。

---

## 一、 整体架构与开发栈速览

FairyReport 由两大核心子系统组成：

1. **本地智能计算引擎与 MCP Server（`engine/`）**：
   - 技术栈：Python 3.10+（推荐 3.11 / 3.14）、FastAPI (`>=0.132.0`)、Pydantic Settings (`.env` 支持)、SQLAlchemy 2（SQLite WAL）、FastEmbed（`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`）、ChromaDB、`python-docx`、`openpyxl`、官方 MCP SDK；
   - 职责：多格式工程底稿解析与向量入库、本地规程与可选联网 RAG 检索、大纲与章节流式撰写、跨章节自洽性核验、出版级 Word / Markdown 导出及标准 MCP 工具链。
2. **桌面客户端与 Web 前端（`desktop/`）**：
   - 技术栈：Vue 3.5 + TypeScript 5.9 + Vite 8 + Pinia 4 + Vitest 5（含 `happy-dom` + `@vue/test-utils` 组件测试）+ 原生 CSS；
   - 桌面壳层：Tauri 2 (Rust)，内置单实例锁、Windows Job Object 引擎生命周期托管、Windows DPAPI API Key 加密落盘与 CSPRNG 会话令牌。

---

## 二、 前置工具安装

### 1. Python 3.11+（后端环境）
1. 安装 [Python 3.11+ Windows Installer (64-bit)](https://www.python.org/downloads/windows/)，安装时务必勾选 **Add python.exe to PATH**；
2. 验证：`python --version`、`python -m pip --version`。

### 2. Node.js 22 LTS 与 npm（前端环境）
1. 安装 [Node.js 22+ LTS (Windows Installer)](https://nodejs.org/zh-cn/download)（本项目 `desktop/` 使用标准 `npm` 与 `desktop/package-lock.json`，**无需安装 pnpm**）；
2. 验证：`node -v`（要求 `>= 22.12.0`）、`npm -v`。

### 3. Visual Studio C++ 构建工具与 Rust（桌面端环境，可选）
> 若仅开发后端逻辑、前端界面或 Word 导出，可跳过本节直接使用下方「工作流 1（浏览器联调）」。修改 `desktop/src-tauri/` 或打包 Windows `.exe` 时需安装本节工具。

1. 安装 [Visual Studio Build Tools](https://visualstudio.microsoft.com/zh-hans/visual-cpp-build-tools/)，勾选 **「使用 C++ 的桌面开发」**；
2. 安装 [Rust (`rustup-init.exe`)](https://www.rust-lang.org/zh-CN/tools/install)，完成后执行 `rustc --version` 与 `cargo --version` 验证。

---

## 三、 获取源码与安装依赖

### 1. 克隆仓库并安装 Python 依赖
```powershell
git clone https://github.com/atalanta0505/FairyReport.git
cd FairyReport

python -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```
*(说明：如需精确复现本版验证通过的后端依赖版本，可参考仓库根目录的 `requirements-engine.lock`。)*

> **离线向量模型说明**：引擎默认使用 `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` 多语言语义向量模型，优先从 `data/fastembed_models/` 离线加载（如缺失则自动按 `HF_ENDPOINT` 拉取，或可在无 AVX2 / 缺少 VC++ 运行库环境下无损降级至纯 Python 词汇哈希嵌入器）。

### 2. 安装前端依赖
```powershell
cd desktop
npm ci
cd ..
```

### 3. 配置个人环境变量（`.env`，可选）
桌面工作台可在 UI「设置」页直接选择 17 家供应商并配置 API Key（经 Windows DPAPI 加密落盘）。若需调试 MCP `draft_chapter_with_engine` 或覆盖数据目录，可复制 `.env.example` 生成本地 `.env`：
```powershell
Copy-Item .env.example .env
```
在 `.env` 中配置通用 BYOK 环境变量（支持任意 OpenAI 兼容或 Anthropic 原生接口，同时向后兼容 `DEEPSEEK_*` / `OPENAI_*`）：
```ini
LLM_API_KEY=sk-your-api-key-here
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-chat
```
*(注：`.env` 已被 `.gitignore` 严格排除，切勿提交或打印密钥。)*

---

## 四、 两种开发调试工作流

### 工作流 1：轻量浏览器热重载联调（推荐日常开发）
1. **终端 1（启动本地计算引擎）**：
   ```powershell
   python -m engine.app.main --host 127.0.0.1 --port 8001
   ```
2. **终端 2（启动 Vite 8 前端开发服务器，监听端口 `1420`）**：
   ```powershell
   cd desktop
   npm run dev
   ```
3. 打开浏览器访问 `http://localhost:1420/`，即可直接体验与调试全部五步工作流。

### 工作流 2：Tauri 2 原生桌面端联调
```powershell
cd desktop
npm run tauri dev
```
Tauri 会自动启动 Vite（`http://localhost:1420`）、编译 Rust 壳层并拉起原生桌面窗口。

---

## 五、 全量验证门禁与自动化测试

提交前请运行仓库内置的一键全量验证门禁（包含前端单测与 Vue DOM 组件测试、TypeScript 类型检查、Vite 生产构建、后端与 MCP 全量 Pytest、Rust `cargo check`）：

```powershell
# 全量 5 项门禁
powershell -NoProfile -File scripts\verify.ps1

# 快速模式（跳过 Vite 生产构建）
powershell -NoProfile -File scripts\verify.ps1 -Fast

# 附加检查：Rust 单元测试 + Clippy 零告警 + 版本号与指南同步检查
Push-Location desktop\src-tauri; cargo test; cargo clippy --all-targets -- -D warnings; Pop-Location
python scripts\check_guides.py
```

当前 v1.7.0 自动化测试基线：
- **后端 & MCP (`python -m pytest engine/tests`)**：225+ 项测试；
- **前端 & Vue DOM 组件 (`npm --prefix desktop run test`)**：201+ 项 Vitest 测试（含 `happy-dom` + `@vue/test-utils`）；
- **Rust Tauri 壳层 (`cargo test`)**：6 项核心单测（DPAPI、CSPRNG、原子写入、便携模式探测）。

---

## 六、 本地打包 Windows 绿色便携版

```powershell
# 1. 编译后端独立 sidecar EXE（自动校验构建机 VC++ >= 14.40 运行库）
python scripts/build_engine.py

# 2. 编译 Tauri Release 桌面端
npm --prefix desktop run tauri build

# 3. 校验版本号并导出指南 Word 文档
python scripts/check_guides.py
python scripts/export_beginner_guide_docx.py
python scripts/export_user_guide_docx.py

# 4. 打包绿色便携 ZIP 与 SHA256SUMS.txt（严格校验离线向量模型与 15 套模板完整性）
python scripts/pack_portable.py
```
产物输出至 `dist/FairyReport-Local-v1.7.0-Windows-x64.zip` 与 `dist/SHA256SUMS.txt`。
