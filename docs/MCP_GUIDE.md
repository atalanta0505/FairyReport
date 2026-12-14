# FairyReport MCP Server 纯国产客户端接入指南

**FairyReport MCP Server**（个人独立原创开源，官网：`https://fairywords.com/`）将桌面工作台的四大核心专业能力封装为标准 **Model Context Protocol (MCP)** 工具，支持无缝挂载至国内直连的主流桌面 AI 客户端（**Cherry Studio、腾讯 WorkBuddy、豆包电脑版、阿里千问桌面端 / Qoder、Trae 国内版** 等），**全程无需外网、无需额外大模型 API Key**。

> [!TIP]
> **零额外 API Key 设计（Host-LLM Mode）**
> 挂载 FairyReport MCP Server 后，默认**不需要在 FairyReport 里配置任何大模型 API Key**——由你当前客户端自带的国产模型（如 **DeepSeek、通义千问 Qwen、Kimi、硅基流动、豆包** 等）负责推理与正文写作；FairyReport 负责提供确定性专业能力：**15 类标准报告大纲骨架、本地底稿+权威联网双源检索（可扩展本地行业标准向量库）、跨章节工程经济指标自洽核验、以及出版级三线表 Word（`.docx`）编译导出**。

---

## 一、 两种零门槛准备方式（国内直连）

### 方式 A：零 Python 环境直接使用 Windows 绿色便携包（推荐普通办公与咨询用户）

从 [GitHub Releases](https://github.com/atalanta0505/FairyReport/releases/tag/v1.7.0) 或国内网盘下载并解压 `FairyReport-Local-v1.7.0-Windows-x64.zip` 至任意本地目录（例如 `D:/Tools/FairyReport`），无需安装 Python 或任何依赖。包内 `fairyreport-engine.exe` 已内置完整 MCP Server、离线中文向量模型与 15 类标准模板。

> **便携数据互通**：便携包自带 `.portable` 标记，通过 MCP 写入的项目资料与导出的 `.docx` 自动保存在 `<解压目录>/data/`，与 `FairyReport.exe` 桌面工作台数据共享（亦可通过 `ENGINE_DATA_DIR` 环境变量自定义目录）。

### 方式 B：轻量化 Python 源码安装（免下 405 MB，国内清华源秒装）

如果你只需要 **15 类报告大纲 + 跨章数值自洽核验 + 出版级三线表 Word 编译 + 权威联网检索**，核心 MCP 依赖已与重型本地向量模型解耦，克隆源码后使用清华 PyPI 源几秒即可安装完毕：

```bash
# 1. 从 GitHub 克隆代码
git clone https://github.com/atalanta0505/FairyReport.git
cd FairyReport

# 2. 创建并激活虚拟环境（推荐 Python >= 3.10）
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate

# 3. 轻量核心安装（不含重型向量模型，清华源极速完成）
pip install -e . -i https://pypi.tuna.tsinghua.edu.cn/simple

# 4. （可选）如需启用本地 PDF/Word/Excel 离线向量入库，追加安装 [rag] 扩展：
pip install -e ".[rag]" -i https://pypi.tuna.tsinghua.edu.cn/simple
```

---

## 二、 主流国产客户端接入方法（图形界面优先）

### 1. Cherry Studio（首选主力 · 图形界面 3 步点亮绿灯）

**方法 1：直接通过界面填 3 格挂载便携包（推荐，零代码）**
1. 打开 **Cherry Studio**（模型建议配置 **DeepSeek / 通义千问 / 硅基流动 / Kimi**），点击左下角 **「设置」** ➔ **「MCP 服务器」** ➔ **「添加服务器」**；
2. 按以下 3 项填写后点击保存并开启开关，状态灯变绿即接入成功：
   - **名称**：`fairyreport`
   - **类型**：选择 `STDIO`
   - **命令**：填写解压后的引擎绝对路径 `D:/Tools/FairyReport/fairyreport-engine.exe`
   - **参数**：填写 `--mcp`
3. 回到对话窗口，在输入框下方的工具图标中勾选 `fairyreport` 即可直接用大白话调用。

**方法 2：通过内置「魔搭 MCP 同步」一键导入**
- 在 Cherry Studio 的 **「MCP 服务器」** 页面选择 **「从魔搭 MCP 广场同步」**，搜索 **「斐语报告 / FairyReport」**（或访问 [魔搭社区 MCP 广场 · 斐语报告](https://www.modelscope.cn/mcp/servers/atalanta0505/FairyReport)）即可查看与导入。

<details>
<summary>展开查看 Cherry Studio 标准 JSON 配置（高级 / 源码方式）</summary>

**便携包 JSON 配置：**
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

**Python 虚拟环境 JSON 配置：**
```json
{
  "mcpServers": {
    "fairyreport": {
      "command": "D:/Repo/FairyReport/.venv/Scripts/python.exe",
      "args": ["-m", "engine.mcp_server"],
      "cwd": "D:/Repo/FairyReport",
      "env": {
        "ENGINE_DATA_DIR": "D:/Repo/FairyReport/data"
      }
    }
  }
}
```

</details>

---

### 2. Trae 国内版 / 阿里 Qoder（开发者常用 AI IDE）

- **Trae 国内版（`trae.cn`）**：点击右上角 **「设置 / AI 管理」** ➔ **「MCP」** ➔ **「+ 手动添加」**，粘贴下方 JSON 配置即可使用（支持在对话框直接甩项目文件夹路径，自动解析底稿并编译 Word）。
- **阿里 Qoder / 千问桌面端**：按 `Ctrl+Shift+,` 打开设置 ➔ **MCP ➔ My Servers ➔ + Add**，或从 **魔搭 MCP 广场** 搜索「斐语报告」导入。

<details>
<summary>展开查看 Trae 国内版 / 阿里 Qoder JSON 配置</summary>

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

</details>

---

### 3. 腾讯 WorkBuddy / 豆包电脑版（国产办公桌面 Agent）

- **腾讯 WorkBuddy**：打开侧边栏 **「专家·技能·连接器 ➔ 连接器 ➔ 自定义连接器」**（或编辑 `~/.workbuddy/mcp.json`），填入本地便携包命令 `D:/Tools/FairyReport/fairyreport-engine.exe` 与参数 `["--mcp"]`，点击 **「信任」** 并启用。
- **豆包电脑版**：进入桌面客户端 **「技能 / 自定义连接器」**，添加本地 `stdio` 命令指向便携包 `fairyreport-engine.exe --mcp` 或本地虚拟环境 `fairyreport-mcp`。

---

### 4. Streamable HTTP 模式（供本地网关或远程容器挂载）

如需通过本地 HTTP 端点连接（默认监听 `127.0.0.1:8002`）：

```bash
# 便携包启动方式：
D:/Tools/FairyReport/fairyreport-engine.exe --mcp --transport streamable-http --host 127.0.0.1 --port 8002

# Python 源码启动方式：
python -m engine.mcp_server --transport streamable-http --port 8002
```

---

## 三、 开箱即用的大白话对话示例（不用背英文工具名）

挂载成功后，直接在 Cherry Studio / Trae 国内版 / 腾讯 WorkBuddy 里说大白话，模型会自动按步骤调度工具：

### 场景 1：把整个底稿文件夹甩给它，一键撰文 + 抓跨章数字冲突 + 出三线表 Word
> “我的模拟测试底稿都在 `D:/演示项目底稿` 这个文件夹里，请你全部读进去，按《可行性研究报告》标准拟一份大纲，报告名暂定《XX 工业园区 50MW/100MWh 共享储能电站可行性研究报告（演示模拟样稿）》。”
>
> *(确认大纲后继续说)*：“先帮我写出第一章《总论》和第七章《投资估算与资金筹措》，重点核对两章的总投资额、占地面积和建设工期有没有前后打架，修正一致后导出成标准三线表 Word 文档。”

### 场景 2：已有 Markdown 长文，只做“跨章数据体检 + 一键编译出版级 Word”
> “这是我刚写好的两章报告草稿（粘贴 Markdown），请帮我用 FairyReport 检查里面的总投资、工期、收益率指标前后是否一致；核对无误后，直接帮我编译成带封面、自动目录、标准三线表和规范参考文献的 `.docx` 文档。”

---

## 四、 MCP 工具清单速查

<details>
<summary>展开查看全部 7 个 MCP 工具及关键参数（供开发者调试参考）</summary>

| 工具名称 | 核心用途 | 关键输入参数 |
| :--- | :--- | :--- |
| `list_report_templates` | 查看支持的全部 15 类专业报告名称、总字数上限与推荐写作顺序 | 无参数 |
| `get_report_blueprint` | 获取指定报告类型的权威标准章节骨架（`outline_md`）、单章配额及三线表规范 | `report_type`（如 `"可行性研究报告"`） |
| `ingest_project_materials` | 将本地 `.pdf` / `.docx` / `.xlsx` / `.txt` / `.md` 底稿切片并向量入库（需便携包或 `[rag]` 扩展） | `project`、`file_paths`（支持传单个文件或整个文件夹路径） |
| `retrieve_report_evidence` | 执行多源证据检索（本地底稿 `【源:...】` + 可选权威联网 `【网:...】`，默认关闭联网保护涉密底稿，传 `include_web=true` 按需开启；支持扩展标准库 `【标:...】`） | `query`、`project`、`chapter_title`、`report_type`、`include_web` |
| `verify_report_consistency` | 跨章节核验总投资、用地面积、建筑面积、建设工期、FIRR、营业收入自洽性（自动换算亿元/万元、公顷/亩、年/月） | `chapters`（如 `{"1": "# 第一章...", "7": "# 第七章..."}`） |
| `export_consulting_docx` | 将各章 Markdown 一键编译为带封面、目录、标准三线表、标题防粘连与 GB/T 7714 参考文献的 `.docx`（输出严格限定于 `ENGINE_DATA_DIR/exports/` 目录内，防止路径穿越） | `chapters`、`title`、`project`、`report_type`、`author_org` |
| `draft_chapter_with_engine` | *(可选)* 当环境变量或 `.env` 配有 `LLM_API_KEY`（兼容 `DEEPSEEK_API_KEY` / `OPENAI_API_KEY`）时，将超长单章卸载给本地引擎后台生成 | `report_type`、`outline_md`、`chapter_seq`、`chapter_title`、`topic`、`include_web` |

</details>
