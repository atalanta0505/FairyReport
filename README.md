<div align="center">

<img src="desktop/src-tauri/icons/icon.png" alt="FairyReport Logo" width="96" />

# FairyReport 🧚‍♂️

**本地优先的智能工程咨询报告工作台 & 零 Key 国产 MCP 工具链**  
*北京新纪元建投数智科技有限公司研发团队自主研发 · 面向中国工程咨询协会及全行业公益开放共享（MIT 开源协议）*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Tauri 2](https://img.shields.io/badge/Desktop-Tauri_2_%2B_Vue_3-24c8db.svg)](desktop/)
[![FastAPI](https://img.shields.io/badge/Engine-FastAPI_%2B_Python-009688.svg)](engine/)
[![MCP Ready](https://img.shields.io/badge/MCP-Server_Ready-7c3aed.svg)](docs/MCP_GUIDE.md)
[![ModelScope MCP](https://img.shields.io/badge/ModelScope_MCP-斐语报告-624aff.svg)](https://www.modelscope.cn/mcp/servers/atalanta0505/FairyReport)
[![Portable Release](https://img.shields.io/badge/Windows_便携版-v1.6.5_免安装-success.svg)](https://101.42.9.223/download)

[**简体中文**](README.md) | [**English**](README_EN.md) | [**🌐 官方网站与在线手册**](https://101.42.9.223/) | [**📦 GitHub Releases 下载**](https://github.com/atalanta0505/FairyReport/releases/tag/v1.6.5) | [**🚀 Gitee 国内镜像**](https://gitee.com/atalanta0505/FairyReport) | [**📄 直接预览 Word 样稿**](examples/demo_energy_storage_feasibility.docx) | [**🧩 魔搭 MCP 广场**](https://www.modelscope.cn/mcp/servers/atalanta0505/FairyReport) | [**🔌 国产 MCP 接入指南**](docs/MCP_GUIDE.md)

</div>

---

## ✨ 10 秒看懂 FairyReport 解决什么问题

用通用网页大模型（DeepSeek / 通义千问 / Kimi / 豆包等）直接写 **可行性研究报告、项目建议书、产业/园区规划、投标技术方案、深度研报或万字长文档** 时，最头疼的不是“写不出字”，而是 **四大工程顽疾**：

1. **前后章节数据打架（最致命）**：第一章写“总投资 1.2 亿元、建设期 24 个月”，第七章变成“总投资 10,500 万元、工期 3 年”，人工通读核对极其痛苦；
2. **Word 排版灾难**：Markdown 贴进 Word/WPS 后多级标题和正文粘在一行、没有标准粗细三线表、参考文献编号全乱；
3. **章节骨架失控**：写着写着遗漏行业标准规定的必填论证项与比选表；
4. **出处难溯源与隐私担忧**：项目底稿不敢上传云端、正文引用的数据与政策文件无法回溯核查。

**FairyReport** 通过 **“独立本地桌面工作台（Tauri 2）” + “零 Key 标准 MCP Server（可直挂国产桌面端 Agent）”** 双形态，用确定性规则引擎补齐大模型短板：

![FairyReport 跨章节数值冲突拦截与出版级导出核心演示](docs/images/demo_highlight.gif)

> 📄 **零下载先验货**：点击仓库内的模拟演示成品 [**demo_energy_storage_feasibility.docx**](examples/demo_energy_storage_feasibility.docx)（*注：公开标准教学模拟样稿，非真实项目文件*），直接查看软件编译出的封面、目录、标准三线表与 `[1][2]` 自动编号参考文献。

![普通 Markdown 粘贴与 FairyReport 出版级导出对比](docs/images/before_after_docx.png)

---

## 🚀 两种使用方式（零门槛，纯国产直连）

### 方式一：给你的 Cherry Studio / Trae 国内版 / 腾讯 WorkBuddy 装上 MCP 外挂（零额外 API Key）

如果你平时已经在用 **Cherry Studio（配 DeepSeek / 通义千问 / 硅基流动 / Kimi）**、**Trae 国内版**、**阿里 Qoder** 或 **腾讯 WorkBuddy**，**不需要单独再配 API Key**，即可把 FairyReport 的 **15 类标准报告大纲、跨章数值核验、出版级三线表 Word 编译** 直接挂给客户端现有模型调用！

#### 推荐接入 A：图形界面 3 步挂载（无需懂 Python，国内零依赖）
1. 从下方下载并解压 Windows 绿色便携包至任意目录（例如 `D:\Tools\FairyReport`）；
2. 打开 **Cherry Studio** ➔ 左下角 **「设置」** ➔ **「MCP 服务器」** ➔ **「添加服务器」**（或在 Cherry Studio 内置 **「魔搭 MCP 同步」** 中直接搜索 **「斐语报告」**）；
3. 填入以下 3 项并打开开关即可点亮绿灯：
   - **名称**：`fairyreport`
   - **类型**：`STDIO`
   - **命令**：`D:/Tools/FairyReport/fairyreport-engine.exe`（参数填 `--mcp`）

#### 推荐接入 B：极速轻量化 Python 方式（仅装核心工具，免下 407 MB 大包）
如果你只需要 **15 类报告蓝图 + 跨章数值核验 + 出版级三线表 Word 导出 + 权威联网检索**，无需安装重型本地向量模型（核心依赖已与 `[rag]` 扩展解耦，清华源秒装）：

```bash
# 克隆仓库（国内可使用 Gitee 极速镜像）
git clone https://gitee.com/atalanta0505/FairyReport.git
cd FairyReport

# 仅安装核心 MCP 轻量依赖（清华源极速安装，不含重型向量模型）
pip install -e . -i https://pypi.tuna.tsinghua.edu.cn/simple

# 如需启用本地 PDF/Word/Excel 离线向量建库，再按需追加 [rag] 扩展：
pip install -e ".[rag]" -i https://pypi.tuna.tsinghua.edu.cn/simple
```

<details>
<summary>展开查看标准 JSON 配置示例（Cherry Studio / Trae 国内版 / 腾讯 WorkBuddy / 阿里 Qoder）</summary>

**方式 1：便携包零 Python 环境直接挂载（推荐）**
```json
{
  "mcpServers": {
    "fairyreport": {
      "command": "D:/Tools/FairyReport/fairyreport-engine.exe",
      "args": ["--mcp"]
    }
  }
}
```

**方式 2：Python 虚拟环境源码挂载（Windows / macOS / Linux）**
```json
{
  "mcpServers": {
    "fairyreport": {
      "command": "python",
      "args": ["-m", "engine.mcp_server"],
      "cwd": "D:/Repo/FairyReport"
    }
  }
}
```

</details>

*(完整客户端图文配置与零代码大白话对话示例，详见 [**🔌 国产 MCP 多客户端接入指南 (docs/MCP_GUIDE.md)**](docs/MCP_GUIDE.md) 及 [**🧩 魔搭社区 MCP 广场 · 斐语报告**](https://www.modelscope.cn/mcp/servers/atalanta0505/FairyReport)。)*

| 给你的大模型装上什么能力 | 对应 MCP 工具 | 是否需额外 Key | 核心说明 |
| :--- | :--- | :---: | :--- |
| **15 套权威骨架不跑偏** | `list_report_templates` / `get_report_blueprint` | **否** | 返回 15 类专业报告标准章节大纲、字数配额与 12 项三线表规范 |
| **本地文件夹秒变参考库** | `ingest_project_materials` | **否** | 传入文件或文件夹路径，自动递归解析本地 PDF/Word/Excel/TXT 建库 |
| **双源实时查证带出处** | `retrieve_report_evidence` | **否** | 开箱即用 **本地底稿 `【源】` + 免 Key 权威联网 `【网】`**，支持自由扩展本地标准向量库 `【标】` |
| **揪出前后数字打架** | `verify_report_consistency` | **否** | 自动换算亿元/万元、公顷/亩、年/月，毫秒级抓出跨章总投资/用地/工期/FIRR 冲突 |
| **一键出三线表 Word** | `export_consulting_docx` | **否** | 自动拆分标题粘连，编译带封面、目录、标准三线表与 `[1][2]` 参考文献的 `.docx` |
| *(可选)* 超长章节后台卸载 | `draft_chapter_with_engine` | 可选（配 `.env`） | 将超长单章生成卸载给本地引擎配置的 DeepSeek 等模型后台运行 |

---

### 方式二：Windows 绿色免安装独立桌面端（无需懂代码，解压双击即用）

专为工程咨询师、规划师、投研与研究人员打造：**免注册、免登录、纯本地存储**，支持放进 U 盘或移动硬盘随身携带。

| 下载渠道 | 获取方式 | 说明 | 包体大小 |
| :--- | :--- | :--- | :---: |
| **🌐 官方网站下载页（HTTPS）** | [https://101.42.9.223/download](https://101.42.9.223/download) | 图文指引、样稿预览与 SHA-256 校验码 | `407 MB` |
| **📦 GitHub Releases（推荐直链）** | [下载 FairyReport v1.6.5 便携包](https://github.com/atalanta0505/FairyReport/releases/tag/v1.6.5) | 官方 HTTPS 通道，附完整 SHA-256 校验值 | `407 MB` |
| **⚡ 夸克网盘（国内分流）** | [点击获取 FairyReport-Local-v1.6.5-Windows-x64.zip](https://pan.quark.cn/s/e5c9d5a33c8c) | 免提取码 | `407 MB` |
| **☁️ 百度网盘（国内分流）** | [点击获取 FairyReport-Local-v1.6.5-Windows-x64.zip](https://pan.baidu.com/s/1IroAZAqSjjhP2hbhPoI7ZA?pwd=t8ii) | 提取码：`t8ii` | `407 MB` |
| **🚀 Gitee 国内代码镜像** | [gitee.com/atalanta0505/FairyReport](https://gitee.com/atalanta0505/FairyReport) | 国内无代理极速浏览文档、校验码与克隆源码 | 源码仓 |

> [!TIP]
> **下载前必看 2 条实用提示**：
> 1. **为什么压缩包有 407 MB？** 便携包已完整内置独立 Python 运行时与 **`~150 MB` 离线中文语义向量模型**，无需在电脑上安装 Python 或连外网下载模型，解压双击 `FairyReport.exe` 即可离线建库。
> 2. **首次双击安全提示放行**：因开源个人项目未采购商业代码签名证书，Windows Defender 首次运行时可能弹出“已保护你的电脑”，点击 **「更多信息」➔「仍要运行」** 即可正常启动（下载前可按 Release 内的 SHA-256 核对文件完整性）。

> **三步开工**：① 解压压缩包 ➔ ② 双击 `FairyReport.exe` ➔ ③ 右上角「设置」填入你自己的国产大模型 API Key（原生支持 **DeepSeek、通义千问 Qwen、Kimi、硅基流动** 及任意兼容标准接口协议的本地/私有化模型，[点击查看 3 步获取密钥指引](docs/USER_GUIDE.md#四系统设置与大模型配置)）。

---

## 🖥️ 五步全流程工作台实机预览

*(以下全部界面均基于 **100% 脱敏教学模拟案例**《XX 工业园区 50MW/100MWh 共享储能电站可行性研究报告（功能演示模拟样稿）》实机截取，所有主体与投资额均为功能测试模拟参数，非真实项目文件。)*

| Step 1 项目资料本地建库 | Step 2 规范大纲骨架锁定 |
| :---: | :---: |
| ![Step 1 项目资料本地建库](docs/images/step1_materials.png) | ![Step 2 规范大纲骨架锁定](docs/images/step2_outline.png) |
| 多格式工程底稿（PDF/Word/Excel/TXT）本地解析切片与离线向量化入库 | 15 类标准报告网格选型、定位说明与交互式多级大纲骨架锁定 |

| Step 3 章节流式撰写与三线表实时排版 | Step 4 专家诊断与数值校核精准销号 |
| :---: | :---: |
| ![Step 3 章节流式撰写](docs/images/step3_writing.png) | ![Step 4 专家诊断与数值校核](docs/images/step4_review.png) |
| 骨架锁定流式撰文、绿色溯源胶囊（`【源/网】`）与标准工程经济三线表 | 多维专家质检、数值校核抓错、4 态章节徽标与段落级定向局部修复 |

| Step 5 跨章节指标自洽核验与出版级 Word 导出 |
| :---: |
| ![Step 5 跨章节自洽核验与导出](docs/images/step5_export.png) |
| 实打实揪出前后章节总投资（`1.2 亿元` vs `10,500 万元`）与工期冲突，按 GB/T 7714 自动编号参考文献并一键导出出版级 `.docx` |

---

## 🛠️ 核心技术亮点

### 1. ⚖️ 纯确定性跨章节数值自洽核验引擎（`engine/app/writing/context_verifier.py`）
- 无需消耗额外大模型 Token，通过正则与上下文语境识别抽取各章 **总投资、建设用地、总建筑面积、建设工期、财务内部收益率（FIRR）、资本金内部收益率、达产年营业收入** 等关键指标；
- 支持 **跨单位自动换算比对**（如 `1.2 亿元` ↔ `12,000 万元`、`25 亩` ↔ `1.67 公顷`、`2 年` ↔ `24 个月`），并区分“本项目基准估算”与“敏感性分析情景”，精准拦截真实前后打架。

### 2. 📄 出版级 Word（`.docx`）排版与三线表编译器（`engine/app/export/docx_builder.py`）
- **12 项规定动作标准三线表**：主要技术经济指标、场址比选、工艺路线比选、设备清单、投资估算、财务评价、风险矩阵等自动编译为“顶底粗线、表头细线”的标准三线表；
- **多级标题粘连智能拆分**：基于 50+ 种工程技术特征词与公文序号规则，自动切分大模型常见的“标题与正文连写”顽疾，100% 映射为 Word/WPS 原生 `Heading` 样式；
- **GB/T 7714 参考文献自动重编号**：全书引用按首次出现顺序统一编号为 `[1]`, `[2]`, `[3]...`，文末独立生成《参考文献》章并保留原始 URL。

### 3. 🔍 本地底稿 + 权威联网双源开箱即用 RAG（支持扩展行业标准库）
- **工程底稿向量库（`【源:文件名】`）**：自动解析本地 PDF / Word / Excel / TXT 项目底稿，通过 ChromaDB + FastEmbed 离线向量化持久化；
- **免 Key 权威联网检索（`【网:标题】`）**：百度优先、必应备用的免 Key 公网检索，内置自媒体黑名单过滤，优先采信官方公示与权威统计资料；
- **可扩展行业标准向量库接口（`【标:标准全称】`）**：开源版已内置 15 类权威报告大纲 JSON 与封面模板，并保留完整 `GenericStore` 本地向量库扩展接口，支持用户自行导入单位内部规范与公开国标库。

<details>
<summary>展开查看内置支持的 15 类主流专业报告模板清单</summary>

内置模板位于 `generic_knowledge/templates/` 与 `pattern/`，开箱即用：
1. **可行性研究报告**（目标 50,000 字）
2. **初步可行性研究报告**（预可行性研究）
3. **项目建议书**（立项申报）
4. **资金申请报告**（项目资金申报论证）
5. **项目申请书(报告)**（企业投资核准类项目）
6. **政府和社会资本合作项目特许经营方案**
7. **项目评估报告**（第三方独立复核评估）
8. **投资机会研究报告**（产业与投资机会鉴别）
9. **后评价报告**（全流程回顾与综合效益评价）
10. **社会评价报告**（利益相关者与社会互适性评估）
11. **产业发展规划报告**（产业定位、技术路线与空间布局）
12. **企业发展规划报告**（战略愿景、业务布局与资源保障）
13. **园区发展规划报告**（空间规划、产城融合与基础设施）
14. **专题研究报告**（重大工程关键技术与专项课题论证）
15. **智库专报**（战略前瞻与对策建言，目标 5,000 字）

</details>

| 模块 | 技术选型 | 说明 |
| :--- | :--- | :--- |
| **桌面壳层** | **Tauri 2 (Rust)** | 轻量、原生跨平台桌面体验 |
| **前端界面** | **Vue 3 + TypeScript + Vite + Pinia** | 组件化架构、响应式状态管理与实时排版预览 |
| **后端与 MCP 引擎** | **Python 3.10+ / FastAPI / Official MCP SDK** | 同时支持桌面 HTTP/SSE 流式接口与标准 MCP `stdio` / `streamable-http` 协议 |
| **本地存储与向量库** | **SQLite + ChromaDB + FastEmbed（可选扩展）** | 纯本地离线持久化存储，保护商业敏感与内部非公开底稿隐私安全 |
| **大模型集成** | **国产主流与兼容协议自适应客户端** | 原生支持 DeepSeek、通义千问 Qwen、Kimi、硅基流动，以及任意标准兼容接口或本地私有化模型 |
| **文档编译** | **python-docx / openpyxl** | 出版级封面、目录、原生标题样式与标准三线表自动构建 |

---

## 💻 开发者从源码快速启动

- **Python**：`>= 3.10` ｜ **Node.js**：`>= 18.0.0` ｜ **Rust**（仅编译 Tauri 安装包时需要）：`cargo >= 1.75`
- 完整新机环境搭建详见 [**开发与调试环境搭建指引 (docs/DEV_SETUP.md)**](docs/DEV_SETUP.md)。

```bash
# 1. 创建并激活 Python 虚拟环境
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux / macOS:
source .venv/bin/activate

# 2. 安装完整依赖（国内推荐使用清华 PyPI 镜像）
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 3. 安装前端依赖（可选，仅桌面工作台开发时需要）
cd desktop && npm install && cd ..
```

```bash
# 模式 A：启动本地 Web / 桌面开发工作台
python -m uvicorn engine.app.main:app --host 127.0.0.1 --port 8001
# 另开终端（浏览器极速调试，无需 Rust）：
cd desktop && npm run dev

# 模式 B：启动 MCP Server（STDIO 或 Streamable HTTP）
python -m engine.mcp_server
python -m engine.mcp_server --transport streamable-http --port 8002
```

全量质量门禁（前端单测、类型检查、构建、后端与 MCP 全量 Pytest、Rust 编译检查）：
```powershell
powershell -NoProfile -File scripts\verify.ps1
```

---

## 📖 文档导航与数据安全承诺

- 🔌 [**国产 MCP 多客户端接入指南 (docs/MCP_GUIDE.md)**](docs/MCP_GUIDE.md)（Cherry Studio / Trae 国内版 / 阿里 Qoder / 腾讯 WorkBuddy）
- 📖 [**快速上手操作指南 (docs/BEGINNER_GUIDE.md)**](docs/BEGINNER_GUIDE.md)
- 📘 [**用户操作详细手册 (docs/USER_GUIDE.md)**](docs/USER_GUIDE.md)
- 🛠️ [**新电脑开发环境搭建指引 (docs/DEV_SETUP.md)**](docs/DEV_SETUP.md)

**隐私承诺**：所有上传的项目底稿、向量索引与生成报告均纯本地存储于 `data/` 目录，绝不上传至任何第三方云端；API Key 仅保存于本地客户端或 `.env` 中，严禁打印与远端传输。

---

## 📄 开源许可证

本项目由 **北京新纪元建投数智科技有限公司研发团队** 自主研发并基于 [MIT License](LICENSE) 作为公益项目面向工程咨询行业免费开源共享。官方网站与版本更新详见 [https://101.42.9.223/](https://101.42.9.223/)，欢迎全行业同仁免费使用与交流指正！
